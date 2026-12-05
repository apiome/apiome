"""The agreement store — CAG-1.1 (#6975).

Reads and writes ``apiome.agreement``, ``agreement_version`` and ``agreement_event`` (V480).

* **Every write is one transaction** (``db._guarded_tx``): the agreement row, its version snapshot
  and its event commit together or not at all.
* **Versions** — creating an agreement writes version 1; every edit writes the next number. A version
  is a write-once snapshot of the content (title, description, parties, terms, dates) with its
  SHA-256 :func:`app.agreement_model.content_hash`.
* **Events** — ``create``, ``update`` and each status transition append one row (from → to, who, why,
  the version the agreement was at).
* **Lifecycle** — only a ``draft`` is edited or deleted; :data:`app.agreement_model.TRANSITIONS` is
  the one table of allowed moves. A move from any other status is :class:`AgreementConflictError`
  with code ``invalid_transition``.
* **The activation gate** — CAG-1.4 (#6978): ``activate`` is refused (``approvals_incomplete``, with
  the ``missing`` parties) until every required party has approved the current version
  (:func:`app.agreement_negotiation_model.approval_status`). Comments, proposals and approvals are
  :mod:`app.agreement_negotiation_store`. CAG-1.5 (#6979): it is then refused
  (``signatures_incomplete``) until every required party has signed that version — and the last
  signature activates the agreement itself (:mod:`app.agreement_signing_store`), so ``activate`` only
  ever answers what is still missing.
* **After activation** — CAG-1.6 (#6980): every agreement is answered with its ``open_breaches``,
  its ``compliance_score`` and its ``health`` (:mod:`app.agreement_lifecycle_model`), and the list
  takes a dashboard ``view``. Breaches, the dashboard counts and the engine's moves are
  :mod:`app.agreement_lifecycle_store`.
* **Concurrency** — a write locks the row (``FOR UPDATE``); an edit may name the version it was
  based on, and is :class:`AgreementPreconditionError` when the agreement moved on.

Reads take ``execute_query`` (``db.execute_query`` or a transaction cursor twin); writes take ``db``.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .agreement_data_sharing_model import element_snapshot
from .agreement_lifecycle_model import (
    EXPIRING_WINDOW_DAYS,
    IN_EFFECT_STATUSES,
    agreement_health,
    compliance_score,
    utc_today,
)
from .agreement_model import TRANSITIONS, AgreementContent, content_hash, starts_from
from .agreement_negotiation_model import approval_status
from .agreement_signing_model import signature_status
from .consumer_contract_store import ConsumerActor
from .revision_deprecation import is_uuid_string

__all__ = [
    "CODE_APPROVALS_INCOMPLETE",
    "CODE_INVALID_TRANSITION",
    "CODE_NOT_A_DRAFT",
    "CODE_NOT_FOUND",
    "CODE_PRECONDITION_FAILED",
    "CODE_SIGNATURES_INCOMPLETE",
    "AgreementConflictError",
    "AgreementNotFoundError",
    "AgreementPreconditionError",
    "OPEN_BREACH_EXISTS",
    "create_agreement",
    "delete_agreement",
    "list_agreements",
    "list_events",
    "list_versions",
    "read_agreement",
    "read_version",
    "transition_agreement",
    "update_agreement",
]

CODE_NOT_FOUND = "agreement_not_found"
CODE_VERSION_NOT_FOUND = "agreement_version_not_found"
CODE_NOT_A_DRAFT = "agreement_not_a_draft"
CODE_INVALID_TRANSITION = "invalid_transition"
CODE_PRECONDITION_FAILED = "precondition_failed"
CODE_APPROVALS_INCOMPLETE = "approvals_incomplete"
CODE_SIGNATURES_INCOMPLETE = "signatures_incomplete"

ExecuteQuery = Callable[[str, Tuple[Any, ...]], List[Dict[str, Any]]]


class AgreementNotFoundError(LookupError):
    """No such agreement (or version) in this workspace."""

    def __init__(self, message: str = "Agreement not found.", *, code: str = CODE_NOT_FOUND) -> None:
        super().__init__(message)
        self.code = code


class AgreementConflictError(ValueError):
    """The agreement's status does not allow the change.

    Attributes:
        code: ``agreement_not_a_draft``, ``invalid_transition``, ``approvals_incomplete``,
            ``signatures_incomplete`` or a negotiation or signing code (``agreement_not_in_review``,
            ``already_approved``, ``already_signed``).
        status: The agreement's current status.
        details: More for the caller, e.g. ``{"missing": [party names]}`` for ``approvals_incomplete``.
    """

    def __init__(self, message: str, *, code: str, status: str, details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.details = dict(details or {})


class AgreementPreconditionError(ValueError):
    """The edit was based on a version that is no longer the current one.

    Attributes:
        current_version: The agreement's current version number.
    """

    code = CODE_PRECONDITION_FAILED

    def __init__(self, current_version: int) -> None:
        super().__init__(f"The agreement is at version {current_version}; reload it and edit again.")
        self.current_version = current_version


# ----------------------------------------------------------------------------------------- reads

_AGREEMENT_COLUMNS = """
    a.id::text AS id, a.title, a.description, a.status, a.parties, a.terms,
    a.effective_start, a.effective_end, a.renewal_date, a.legal_text, a.current_version AS version,
    a.created_by_label, a.updated_by_label, a.created_at, a.updated_at,
    (SELECT count(*) FROM apiome.agreement_breach b
      WHERE b.agreement_id = a.id AND b.resolved_at IS NULL) AS open_breaches,
    (SELECT count(DISTINCT b.term_id) FROM apiome.agreement_breach b
      WHERE b.agreement_id = a.id AND b.resolved_at IS NULL) AS breached_terms
"""

#: An agreement has an open breach (CAG-1.6) — the Violations view and the engine's compliance check.
OPEN_BREACH_EXISTS = (
    "EXISTS (SELECT 1 FROM apiome.agreement_breach b WHERE b.agreement_id = a.id AND b.resolved_at IS NULL)"
)


def _out(row: Dict[str, Any], today: Optional[date] = None) -> Dict[str, Any]:
    """An agreement row as the API answers it.

    Args:
        row: A row of :data:`_AGREEMENT_COLUMNS`.
        today: The day ``health`` is judged on; the current UTC day when left out.

    Returns:
        The agreement, with ``open_breaches``, ``compliance_score`` and ``health`` (CAG-1.6).
    """
    terms = row["terms"] or []
    open_breaches = int(row.get("open_breaches") or 0)
    return {
        "id": row["id"],
        "title": row["title"],
        "description": row.get("description"),
        "status": row["status"],
        "parties": row["parties"] or [],
        "terms": terms,
        "effective_start": row.get("effective_start"),
        "effective_end": row.get("effective_end"),
        "renewal_date": row.get("renewal_date"),
        "legal_text": row.get("legal_text"),
        "version": row["version"],
        "created_by": row.get("created_by_label"),
        "updated_by": row.get("updated_by_label"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "open_breaches": open_breaches,
        "compliance_score": compliance_score(row["status"], len(terms), int(row.get("breached_terms") or 0)),
        "health": agreement_health(row["status"], row.get("effective_end"), open_breaches, today or utc_today()),
    }


def read_agreement(execute_query: ExecuteQuery, tenant_id: str, agreement_id: str) -> Dict[str, Any]:
    """One agreement with its current content.

    Args:
        execute_query: ``db.execute_query`` or a transaction twin.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.

    Returns:
        The agreement (see :func:`_out`).

    Raises:
        AgreementNotFoundError: No such agreement in this workspace (a malformed id included).
    """
    if not is_uuid_string(str(agreement_id)):
        raise AgreementNotFoundError()
    rows = execute_query(
        f"SELECT {_AGREEMENT_COLUMNS} FROM apiome.agreement a WHERE a.tenant_id = %s::uuid AND a.id = %s::uuid",
        (tenant_id, agreement_id),
    )
    if not rows:
        raise AgreementNotFoundError()
    return _out(rows[0])


def list_agreements(
    execute_query: ExecuteQuery,
    tenant_id: str,
    *,
    statuses: Sequence[str] = (),
    party: Optional[str] = None,
    effective_from: Optional[date] = None,
    effective_to: Optional[date] = None,
    view: str = "all",
    today: Optional[date] = None,
    limit: int,
    after: Optional[Tuple[Any, str]] = None,
) -> List[Dict[str, Any]]:
    """One page of the workspace's agreements, newest first.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        statuses: Keep only these statuses (none = every status).
        party: Keep only agreements with a party of exactly this name.
        effective_from: Keep only agreements in effect on or after this day (no end = open-ended).
        effective_to: Keep only agreements in effect on or before this day (no start = open-ended).
        view: A dashboard view (CAG-1.6): ``all``; ``expiring`` — agreements in effect whose end date is
            today or within the next :data:`~app.agreement_lifecycle_model.EXPIRING_WINDOW_DAYS` days;
            ``violations`` — agreements that are violated or have an open breach.
        today: The day ``expiring`` and ``health`` count from; the current UTC day when left out.
        limit: How many rows to read (the route asks for one more than the page to see if there is more).
        after: ``(created_at, id)`` of the previous page's last row.

    Returns:
        The agreements (see :func:`_out`), ordered ``created_at DESC, id DESC``.
    """
    clauses = ["a.tenant_id = %s::uuid"]
    params: List[Any] = [tenant_id]
    if statuses:
        clauses.append("a.status = ANY(%s::text[])")
        params.append(list(statuses))
    if party:
        clauses.append("a.parties @> %s::jsonb")
        params.append(json.dumps([{"name": party}]))
    if effective_from:
        clauses.append("(a.effective_end IS NULL OR a.effective_end >= %s)")
        params.append(effective_from)
    if effective_to:
        clauses.append("(a.effective_start IS NULL OR a.effective_start <= %s)")
        params.append(effective_to)
    today = today or utc_today()
    if view == "expiring":
        clauses.append("a.status = ANY(%s::text[])")
        params.append(list(IN_EFFECT_STATUSES))
        clauses.append("a.effective_end BETWEEN %s AND %s")
        params.extend([today, today + timedelta(days=EXPIRING_WINDOW_DAYS)])
    elif view == "violations":
        clauses.append(f"(a.status = 'violated' OR {OPEN_BREACH_EXISTS})")
    if after is not None:
        clauses.append("(a.created_at, a.id) < (%s, %s::uuid)")
        params.extend(after)
    params.append(limit)
    rows = execute_query(
        f"SELECT {_AGREEMENT_COLUMNS} FROM apiome.agreement a WHERE {' AND '.join(clauses)} "
        "ORDER BY a.created_at DESC, a.id DESC LIMIT %s",
        tuple(params),
    )
    return [_out(row, today) for row in rows]


def _version_out(row: Dict[str, Any]) -> Dict[str, Any]:
    """A version row as the API answers it."""
    return {
        "number": row["number"],
        "title": row["title"],
        "description": row.get("description"),
        "parties": row["parties"] or [],
        "terms": row["terms"] or [],
        "effective_start": row.get("effective_start"),
        "effective_end": row.get("effective_end"),
        "renewal_date": row.get("renewal_date"),
        "legal_text": row.get("legal_text"),
        "data_sharing": row.get("data_sharing"),
        "content_hash": row["content_hash"],
        "author": row.get("author_label"),
        "created_at": row["created_at"],
    }


_VERSION_COLUMNS = """
    v.number, v.title, v.description, v.parties, v.terms, v.effective_start, v.effective_end,
    v.renewal_date, v.legal_text, v.data_sharing, v.content_hash, v.author_label, v.created_at
"""


def list_versions(
    execute_query: ExecuteQuery,
    tenant_id: str,
    agreement_id: str,
    *,
    limit: int,
    before: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """One page of an agreement's versions, newest first.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        limit: How many rows to read.
        before: Only versions numbered below this (the previous page's last number).

    Returns:
        The versions (see :func:`_version_out`).

    Raises:
        AgreementNotFoundError: No such agreement.
    """
    read_agreement(execute_query, tenant_id, agreement_id)
    clauses = "v.tenant_id = %s::uuid AND v.agreement_id = %s::uuid"
    params: List[Any] = [tenant_id, agreement_id]
    if before is not None:
        clauses += " AND v.number < %s"
        params.append(before)
    params.append(limit)
    rows = execute_query(
        f"SELECT {_VERSION_COLUMNS} FROM apiome.agreement_version v WHERE {clauses} ORDER BY v.number DESC LIMIT %s",
        tuple(params),
    )
    return [_version_out(row) for row in rows]


def read_version(execute_query: ExecuteQuery, tenant_id: str, agreement_id: str, number: int) -> Dict[str, Any]:
    """One version snapshot of an agreement.

    Raises:
        AgreementNotFoundError: No such agreement or version (code ``agreement_version_not_found``).
    """
    read_agreement(execute_query, tenant_id, agreement_id)
    rows = execute_query(
        f"SELECT {_VERSION_COLUMNS} FROM apiome.agreement_version v "
        "WHERE v.tenant_id = %s::uuid AND v.agreement_id = %s::uuid AND v.number = %s",
        (tenant_id, agreement_id, number),
    )
    if not rows:
        raise AgreementNotFoundError(f"Version {number} not found.", code=CODE_VERSION_NOT_FOUND)
    return _version_out(rows[0])


def list_events(
    execute_query: ExecuteQuery,
    tenant_id: str,
    agreement_id: str,
    *,
    limit: int,
    after: Optional[Tuple[Any, str]] = None,
) -> List[Dict[str, Any]]:
    """One page of an agreement's events, newest first.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        limit: How many rows to read.
        after: ``(at, id)`` of the previous page's last event.

    Returns:
        ``{id, action, from_status, to_status, version, reason, party, actor, at}`` rows (``party`` is
        the party an ``approve`` event is for).

    Raises:
        AgreementNotFoundError: No such agreement.
    """
    read_agreement(execute_query, tenant_id, agreement_id)
    clauses = "e.tenant_id = %s::uuid AND e.agreement_id = %s::uuid"
    params: List[Any] = [tenant_id, agreement_id]
    if after is not None:
        clauses += " AND (e.at, e.id) < (%s, %s::uuid)"
        params.extend(after)
    params.append(limit)
    rows = execute_query(
        "SELECT e.id::text AS id, e.action, e.from_status, e.to_status, e.version, e.reason, e.party, "
        "e.actor_label AS actor, e.at FROM apiome.agreement_event e "
        f"WHERE {clauses} ORDER BY e.at DESC, e.id DESC LIMIT %s",
        tuple(params),
    )
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------------------- writes


def _cursor_query(cursor: Any) -> ExecuteQuery:
    """An ``execute_query`` twin running on the transaction's cursor, so a read sees its writes."""

    def run(query: str, params: Tuple[Any, ...]) -> List[Dict[str, Any]]:
        cursor.execute(query, params)
        return [dict(row) for row in cursor.fetchall()]

    return run


def _user_id(actor: ConsumerActor) -> Optional[str]:
    """The acting user's id when a person acted (an API key stores no user)."""
    if actor.kind != "user" or not actor.user_id or not is_uuid_string(str(actor.user_id)):
        return None
    return str(actor.user_id)


def _label(actor: ConsumerActor) -> str:
    """The acting principal as text, kept after the user row is gone."""
    return actor.label or "unknown"


def _data_sharing_snapshot(cursor: Any, tenant_id: str, agreement_id: str) -> List[Dict[str, Any]]:
    """The agreement's live data-sharing elements as a version stores them — CAG-2.1 (#6981).

    Args:
        cursor: The transaction's cursor (it sees the transaction's own writes).
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.

    Returns:
        :func:`app.agreement_data_sharing_model.element_snapshot` per element, in order; empty when the
        agreement shares no schema.
    """
    cursor.execute(
        """
        SELECT class_schema_id::text AS class_schema_id, project_slug, version_label, class_name,
               included_properties, access_level, handling_requirements, usage_limits
          FROM apiome.agreement_data_sharing
         WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid
         ORDER BY position
        """,
        (tenant_id, agreement_id),
    )
    return [element_snapshot(dict(row)) for row in cursor.fetchall()]


def _insert_version(
    cursor: Any, tenant_id: str, agreement_id: str, number: int, content: AgreementContent, actor: ConsumerActor
) -> None:
    """Write the write-once snapshot ``number`` of the content.

    The snapshot also carries the agreement's data-sharing elements (CAG-2.1), read from
    ``agreement_data_sharing`` in the same transaction; they join the content hash only when there
    are some, so the hash of an agreement that shares no schema is what it was before.
    """
    snap = content.snapshot()
    data_sharing = _data_sharing_snapshot(cursor, tenant_id, agreement_id)
    if data_sharing:
        snap["data_sharing"] = data_sharing
    cursor.execute(
        """
        INSERT INTO apiome.agreement_version
          (tenant_id, agreement_id, number, title, description, parties, terms,
           effective_start, effective_end, renewal_date, legal_text, data_sharing, content_hash,
           author_id, author_label)
        VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s, %s, %s::jsonb, %s, %s::uuid, %s)
        """,
        (
            tenant_id,
            agreement_id,
            number,
            snap["title"],
            snap["description"],
            json.dumps(snap["parties"]),
            json.dumps(snap["terms"]),
            snap["effective_start"],
            snap["effective_end"],
            snap["renewal_date"],
            snap.get("legal_text"),
            json.dumps(data_sharing) if data_sharing else None,
            content_hash(snap),
            _user_id(actor),
            _label(actor),
        ),
    )


def _insert_event(
    cursor: Any,
    tenant_id: str,
    agreement_id: str,
    action: str,
    from_status: Optional[str],
    to_status: str,
    version: int,
    actor: ConsumerActor,
    reason: Optional[str] = None,
    party: Optional[str] = None,
) -> None:
    """Append one lifecycle event (``party`` names the party an ``approve`` event is for)."""
    cursor.execute(
        """
        INSERT INTO apiome.agreement_event
          (tenant_id, agreement_id, action, from_status, to_status, version, reason, party, actor_id, actor_label)
        VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s, %s, %s::uuid, %s)
        """,
        (
            tenant_id,
            agreement_id,
            action,
            from_status,
            to_status,
            version,
            (reason or "").strip() or None,
            party,
            _user_id(actor),
            _label(actor),
        ),
    )


def _write_content(
    cursor: Any, tenant_id: str, agreement_id: str, number: int, content: AgreementContent, actor: ConsumerActor
) -> None:
    """Replace the live content with ``content`` as version ``number`` and write its snapshot.

    The caller has locked the row, checked the status allows the change and writes the event.
    """
    snap = content.snapshot()
    cursor.execute(
        """
        UPDATE apiome.agreement
           SET title = %s, description = %s, parties = %s::jsonb, terms = %s::jsonb,
               effective_start = %s, effective_end = %s, renewal_date = %s, legal_text = %s,
               current_version = %s,
               updated_by = %s::uuid, updated_by_label = %s, updated_at = CURRENT_TIMESTAMP
         WHERE tenant_id = %s::uuid AND id = %s::uuid
        """,
        (
            snap["title"],
            snap["description"],
            json.dumps(snap["parties"]),
            json.dumps(snap["terms"]),
            snap["effective_start"],
            snap["effective_end"],
            snap["renewal_date"],
            snap.get("legal_text"),
            number,
            _user_id(actor),
            _label(actor),
            tenant_id,
            agreement_id,
        ),
    )
    _insert_version(cursor, tenant_id, agreement_id, number, content, actor)


def _missing_approvals(cursor: Any, tenant_id: str, agreement_id: str, version: int) -> List[str]:
    """The required parties that have not approved ``version`` of the agreement (CAG-1.4).

    Args:
        cursor: The transaction's cursor (the agreement row is locked).
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        version: The agreement's current version.

    Returns:
        Their names, in the agreement's order; empty when the agreement can be activated.
    """
    cursor.execute(
        "SELECT parties FROM apiome.agreement WHERE tenant_id = %s::uuid AND id = %s::uuid",
        (tenant_id, agreement_id),
    )
    parties = dict(cursor.fetchone())["parties"] or []
    cursor.execute(
        "SELECT party, version FROM apiome.agreement_approval "
        "WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid AND version = %s",
        (tenant_id, agreement_id, version),
    )
    approvals = [dict(row) for row in cursor.fetchall()]
    return approval_status(parties, approvals, version)["missing"]


def _missing_signatures(cursor: Any, tenant_id: str, agreement_id: str, version: int) -> List[str]:
    """The required parties that have not signed ``version`` of the agreement (CAG-1.5).

    Args:
        cursor: The transaction's cursor (the agreement row is locked).
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        version: The agreement's current version.

    Returns:
        Their names, in the agreement's order; empty when every required party has signed.
    """
    cursor.execute(
        "SELECT parties FROM apiome.agreement WHERE tenant_id = %s::uuid AND id = %s::uuid",
        (tenant_id, agreement_id),
    )
    parties = dict(cursor.fetchone())["parties"] or []
    cursor.execute(
        "SELECT party, version FROM apiome.agreement_signature "
        "WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid AND version = %s",
        (tenant_id, agreement_id, version),
    )
    signatures = [dict(row) for row in cursor.fetchall()]
    return signature_status(parties, signatures, version)["missing"]


def _set_status(
    cursor: Any,
    tenant_id: str,
    agreement_id: str,
    action: str,
    version: int,
    actor: ConsumerActor,
    reason: Optional[str] = None,
    from_status: Optional[str] = None,
) -> None:
    """Move a locked agreement along :data:`TRANSITIONS` and append the move's event.

    The caller has locked the row and checked that the agreement is in the status ``action`` starts from.
    Activating the successor draft of a manual renewal also marks that renewal ``renewed`` (CAG-2.3).

    Args:
        cursor: The transaction's cursor.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        action: A key of :data:`app.agreement_model.TRANSITIONS`.
        version: The agreement's current version.
        actor: Who moves it.
        reason: Why, kept on the event.
        from_status: The status it leaves, when the action starts from more than one
            (:data:`app.agreement_model.ALSO_FROM`); the action's own start when left out.
    """
    start, to_status = TRANSITIONS[action]
    from_status = from_status or start
    cursor.execute(
        """
        UPDATE apiome.agreement
           SET status = %s, updated_by = %s::uuid, updated_by_label = %s, updated_at = CURRENT_TIMESTAMP
         WHERE tenant_id = %s::uuid AND id = %s::uuid
        """,
        (to_status, _user_id(actor), _label(actor), tenant_id, agreement_id),
    )
    _insert_event(cursor, tenant_id, agreement_id, action, from_status, to_status, version, actor, reason)
    if action == "activate":
        # CAG-2.3 (#6983): activating a manual renewal's successor completes that renewal.
        cursor.execute(
            """
            UPDATE apiome.agreement_renewal
               SET status = 'renewed', renewed_at = CURRENT_TIMESTAMP, new_version = %s,
                   decided_by = %s::uuid, decided_by_label = %s
             WHERE tenant_id = %s::uuid AND new_agreement_id = %s::uuid AND status = 'pending'
            """,
            (version, _user_id(actor), _label(actor), tenant_id, agreement_id),
        )


def _lock(cursor: Any, tenant_id: str, agreement_id: str) -> Dict[str, Any]:
    """Lock an agreement's row for a change and return its status and version.

    Raises:
        AgreementNotFoundError: No such agreement in this workspace.
    """
    if not is_uuid_string(str(agreement_id)):
        raise AgreementNotFoundError()
    cursor.execute(
        "SELECT status, current_version FROM apiome.agreement WHERE tenant_id = %s::uuid AND id = %s::uuid FOR UPDATE",
        (tenant_id, agreement_id),
    )
    row = cursor.fetchone()
    if row is None:
        raise AgreementNotFoundError()
    return dict(row)


def _require_draft(locked: Dict[str, Any], doing: str) -> None:
    """Refuse a change only a draft allows."""
    if locked["status"] != "draft":
        raise AgreementConflictError(
            f"Only a draft agreement can be {doing}; this one is {locked['status']}.",
            code=CODE_NOT_A_DRAFT,
            status=locked["status"],
        )


def _insert_agreement_row(cursor: Any, tenant_id: str, content: AgreementContent, actor: ConsumerActor) -> str:
    """Insert a new draft's ``agreement`` row at version 1 and return its id.

    The caller writes version 1 (:func:`_insert_version`) and the ``create`` event — after anything
    the snapshot should carry, such as data sharing copied into a renewal's successor (CAG-2.3).
    """
    snap = content.snapshot()
    cursor.execute(
        """
        INSERT INTO apiome.agreement
          (tenant_id, title, description, status, parties, terms, effective_start, effective_end,
           renewal_date, legal_text, current_version, created_by, updated_by, created_by_label,
           updated_by_label)
        VALUES (%s::uuid, %s, %s, 'draft', %s::jsonb, %s::jsonb, %s, %s, %s, %s, 1, %s::uuid, %s::uuid, %s, %s)
        RETURNING id::text AS id
        """,
        (
            tenant_id,
            snap["title"],
            snap["description"],
            json.dumps(snap["parties"]),
            json.dumps(snap["terms"]),
            snap["effective_start"],
            snap["effective_end"],
            snap["renewal_date"],
            snap.get("legal_text"),
            _user_id(actor),
            _user_id(actor),
            _label(actor),
            _label(actor),
        ),
    )
    return str(dict(cursor.fetchone())["id"])


def create_agreement(
    db: Any, tenant_id: str, content: AgreementContent, *, actor: ConsumerActor, reason: Optional[str] = None
) -> Dict[str, Any]:
    """Save a new draft with version 1 and a ``create`` event.

    Args:
        db: The database (``_guarded_tx``).
        tenant_id: The caller's tenant.
        content: The validated content.
        actor: Who creates it.
        reason: Kept on the ``create`` event, e.g. the template the draft was made from (CAG-1.3).

    Returns:
        The agreement (see :func:`read_agreement`).
    """

    def work(cursor: Any) -> Dict[str, Any]:
        agreement_id = _insert_agreement_row(cursor, tenant_id, content, actor)
        _insert_version(cursor, tenant_id, agreement_id, 1, content, actor)
        _insert_event(cursor, tenant_id, agreement_id, "create", None, "draft", 1, actor, reason)
        return read_agreement(_cursor_query(cursor), tenant_id, agreement_id)

    return db._guarded_tx(work)


def update_agreement(
    db: Any,
    tenant_id: str,
    agreement_id: str,
    content: AgreementContent,
    *,
    actor: ConsumerActor,
    expected_version: Optional[int] = None,
) -> Dict[str, Any]:
    """Replace a draft's content: the next version and an ``update`` event.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        content: The whole new content.
        actor: Who edits it.
        expected_version: The version the edit was based on (from ``If-Match``); ``None`` skips the check.

    Returns:
        The agreement after the edit.

    Raises:
        AgreementNotFoundError: No such agreement.
        AgreementConflictError: It is not a draft (``agreement_not_a_draft``).
        AgreementPreconditionError: ``expected_version`` is not the current version.
    """

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        _require_draft(locked, "edited")
        current = int(locked["current_version"])
        if expected_version is not None and expected_version != current:
            raise AgreementPreconditionError(current)
        number = current + 1
        _write_content(cursor, tenant_id, agreement_id, number, content, actor)
        _insert_event(cursor, tenant_id, agreement_id, "update", "draft", "draft", number, actor)
        return read_agreement(_cursor_query(cursor), tenant_id, agreement_id)

    return db._guarded_tx(work)


def transition_agreement(
    db: Any,
    tenant_id: str,
    agreement_id: str,
    action: str,
    *,
    actor: ConsumerActor,
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    """Move an agreement along its lifecycle and record the event.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        action: A key of :data:`app.agreement_model.TRANSITIONS` (``submit``, ``activate``, ``terminate``).
        actor: Who moves it.
        reason: Why, kept on the event.

    Returns:
        The agreement after the move.

    Raises:
        ValueError: An unknown action (a programming error).
        AgreementNotFoundError: No such agreement.
        AgreementConflictError: The agreement is not in the status the action starts from
            (``invalid_transition``), or — for ``activate`` — a required party has not approved the
            current version (``approvals_incomplete``, with ``details["missing"]``) or has not
            signed it (``signatures_incomplete``, CAG-1.5).
    """
    if action not in TRANSITIONS:
        raise ValueError(f"unknown agreement transition {action!r}")
    allowed = starts_from(action)

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        if locked["status"] not in allowed:
            raise AgreementConflictError(
                f"Cannot {action} an agreement that is {locked['status']}; it must be {' or '.join(allowed)}.",
                code=CODE_INVALID_TRANSITION,
                status=locked["status"],
            )
        version = int(locked["current_version"])
        if action == "activate":
            missing = _missing_approvals(cursor, tenant_id, agreement_id, version)
            if missing:
                raise AgreementConflictError(
                    f"Version {version} is not approved by every required party; "
                    f"waiting for {', '.join(missing)}.",
                    code=CODE_APPROVALS_INCOMPLETE,
                    status=locked["status"],
                    details={"missing": missing, "version": version},
                )
            unsigned = _missing_signatures(cursor, tenant_id, agreement_id, version)
            if unsigned:
                raise AgreementConflictError(
                    f"Version {version} is not signed by every required party; "
                    f"waiting for {', '.join(unsigned)}. The last signature activates the agreement.",
                    code=CODE_SIGNATURES_INCOMPLETE,
                    status=locked["status"],
                    details={"missing": unsigned, "version": version},
                )
        _set_status(cursor, tenant_id, agreement_id, action, version, actor, reason, from_status=locked["status"])
        agreement = read_agreement(_cursor_query(cursor), tenant_id, agreement_id)
        agreement["from_status"] = locked["status"]
        return agreement

    return db._guarded_tx(work)


def delete_agreement(db: Any, tenant_id: str, agreement_id: str) -> Dict[str, Any]:
    """Delete a draft with its versions and events.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.

    Returns:
        ``{"id", "version"}`` of the deleted agreement.

    Raises:
        AgreementNotFoundError: No such agreement.
        AgreementConflictError: It is not a draft (``agreement_not_a_draft``).
    """

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        _require_draft(locked, "deleted")
        cursor.execute(
            "DELETE FROM apiome.agreement WHERE tenant_id = %s::uuid AND id = %s::uuid",
            (tenant_id, agreement_id),
        )
        return {"id": str(agreement_id), "version": int(locked["current_version"])}

    return db._guarded_tx(work)
