"""The consent store — CAG-2.2 (#6982).

Reads and writes ``apiome.agreement_consent`` and ``agreement_consent_notice`` (V487): the
append-only log of consent grants for an agreement's data sharing
(:mod:`app.agreement_consent_model`).

* **Recording** (:func:`record_consent`) — an agreement under negotiation or in effect
  (``in_review``, ``active``, ``violated``, ``partially_active``; ``agreement_not_open_for_consent``
  otherwise) takes a grant for a class its data sharing names (``unknown_shared_class`` otherwise).
  The grant entry is the only row written; consent for a suspended class lifts the suspension, so a
  partially active agreement can become active again in the same transaction (CAG-2.5).
* **Revoking** — :func:`app.agreement_recall_store.revoke_with_recall` (CAG-2.5, #6985) appends a
  ``revoked`` entry (:data:`_END_GRANT`) to an active grant, with the reason, and runs the revocation
  cascade in the same transaction; a grant that has already ended answers ``consent_not_active``.
  :data:`CLASS_SUSPENDED` and :data:`STANDING_COLUMNS` say which shared classes a revocation suspended
  and what the agreement's status depends on.
* **Reading** — :func:`list_consent_grants` (each grant with its read status), :func:`read_consent_grant`
  (one grant with every entry of its log), :func:`consent_status` (per shared class and for the
  agreement) and :func:`list_consent_log` (every entry, oldest first, for the audit-trail export).
* **The engine's steps** — :func:`expire_due_consent` appends an ``expired`` entry to each grant whose
  ``expires_at`` has passed, and :func:`claim_consent_expiry_notices` claims the 30-day notice of a
  grant once. Both cross tenants on purpose (the engine works for every workspace), take a bounded
  batch and let the database's unique keys settle races between replicas.

Reads take ``execute_query`` (``db.execute_query`` or a transaction twin); writes take ``db``.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .agreement_consent_model import (
    CONSENT_OPEN_STATUSES,
    EXPIRY_NOTICE_DAYS,
    ConsentGrantBody,
    aggregate_status,
    expiring_soon,
    grant_status,
)
from .agreement_store import (
    AgreementConflictError,
    AgreementNotFoundError,
    ExecuteQuery,
    _cursor_query,
    _label,
    _lock,
    _user_id,
    read_agreement,
)
from .consumer_contract_store import ConsumerActor
from .revision_deprecation import is_uuid_string

__all__ = [
    "CODE_CONSENT_NOT_ACTIVE",
    "CODE_CONSENT_NOT_FOUND",
    "CODE_NOT_OPEN_FOR_CONSENT",
    "CODE_UNKNOWN_SHARED_CLASS",
    "CLASS_SUSPENDED",
    "MAX_EXPORT_ENTRIES",
    "STANDING_COLUMNS",
    "STATUS_UNSETTLED",
    "AgreementConsentError",
    "ConsentNotFoundError",
    "claim_consent_expiry_notices",
    "consent_status",
    "end_agreement_consent",
    "expire_due_consent",
    "list_consent_grants",
    "list_consent_log",
    "read_consent_grant",
    "record_consent",
]

CODE_NOT_OPEN_FOR_CONSENT = "agreement_not_open_for_consent"
CODE_CONSENT_NOT_ACTIVE = "consent_not_active"
CODE_CONSENT_NOT_FOUND = "agreement_consent_not_found"
CODE_UNKNOWN_SHARED_CLASS = "unknown_shared_class"

#: The most log entries one audit-trail export carries; a longer log is cut and says so.
MAX_EXPORT_ENTRIES = 50_000

# ------------------------------------------------------------------- suspension (CAG-2.5, #6985)

#: "The shared class ``ds`` (an ``agreement_data_sharing`` row) is suspended": a grant for it was
#: revoked no earlier than its newest grant was recorded, and no grant for it is active now. A class
#: that never had consent is not suspended; recording new consent lifts a suspension; a grant recorded
#: after the revocation that then expires does not bring the suspension back.
CLASS_SUSPENDED = """
    (ds.class_schema_id IS NOT NULL
     AND EXISTS (
         SELECT 1 FROM apiome.agreement_consent r
          WHERE r.agreement_id = ds.agreement_id AND r.class_schema_id = ds.class_schema_id
            AND r.status = 'revoked'
            AND r.recorded_at >= (SELECT max(n.recorded_at) FROM apiome.agreement_consent n
                                   WHERE n.agreement_id = ds.agreement_id
                                     AND n.class_schema_id = ds.class_schema_id AND n.status = 'active'))
     AND NOT EXISTS (
         SELECT 1 FROM apiome.agreement_consent g
          WHERE g.agreement_id = ds.agreement_id AND g.class_schema_id = ds.class_schema_id
            AND g.status = 'active' AND (g.expires_at IS NULL OR g.expires_at > CURRENT_TIMESTAMP)
            AND NOT EXISTS (SELECT 1 FROM apiome.agreement_consent e
                             WHERE e.grant_id = g.id AND e.status <> 'active')))
"""

_OPEN_BREACHES = (
    "(SELECT count(*) FROM apiome.agreement_breach b WHERE b.agreement_id = a.id AND b.resolved_at IS NULL)"
)
_SHARED = "(SELECT count(*) FROM apiome.agreement_data_sharing ds WHERE ds.agreement_id = a.id)"
_SUSPENDED = (
    f"(SELECT count(*) FROM apiome.agreement_data_sharing ds WHERE ds.agreement_id = a.id AND {CLASS_SUSPENDED})"
)
_TERMS = "jsonb_array_length(a.terms)"

#: What an agreement ``a``'s status depends on: ``open_breaches``, ``suspended``, ``shared``, ``terms``
#: (:func:`app.agreement_recall_model.settled_status`).
STANDING_COLUMNS = (
    f"{_OPEN_BREACHES} AS open_breaches, {_SUSPENDED} AS suspended, {_SHARED} AS shared, {_TERMS} AS terms"
)

#: "Agreement ``a`` (in effect) is not in the status it should be in" — the engine's compliance scan.
#: The same rule as :func:`app.agreement_recall_model.settled_status`.
STATUS_UNSETTLED = f"""
    (CASE WHEN {_SHARED} > 0 AND {_SUSPENDED} >= {_SHARED} AND {_TERMS} = 0 THEN 'terminated'
          WHEN {_OPEN_BREACHES} > 0 THEN 'violated'
          WHEN {_SUSPENDED} > 0 THEN 'partially_active'
          ELSE 'active' END) <> a.status
"""


class AgreementConsentError(ValueError):
    """A grant that cannot be recorded as sent (answered as ``422``).

    Attributes:
        code: ``unknown_shared_class``, ``granted_in_future`` or ``expiry_before_grant``.
        details: More for the caller, e.g. ``{"class_schema_id": ...}``.
    """

    def __init__(self, message: str, *, code: str, details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


class ConsentNotFoundError(AgreementNotFoundError):
    """No such consent grant on this agreement (answered as ``404``)."""

    def __init__(self) -> None:
        super().__init__("Consent grant not found.", code=CODE_CONSENT_NOT_FOUND)


def _now() -> datetime:
    """The current time in UTC."""
    return datetime.now(timezone.utc)


# ----------------------------------------------------------------------------------------- reads

#: A grant entry with the entry that ended it, if any (``g`` the grant, ``e`` the ending).
_GRANT_FROM = """
      FROM apiome.agreement_consent g
      LEFT JOIN apiome.agreement_consent e ON e.grant_id = g.id AND e.status <> 'active'
"""

_GRANT_COLUMNS = """
    g.id::text AS id, g.class_schema_id::text AS class_schema_id, g.project_slug, g.version_label, g.class_name,
    g.granting_party, g.granting_party_kind, g.granting_party_reference, g.collection_method,
    g.granted_at, g.expires_at, g.evidence_urls, g.note, g.actor_label AS recorded_by, g.recorded_at,
    e.status AS ended_status, e.recorded_at AS ended_at, e.actor_label AS ended_by, e.note AS ended_note
"""

_ENTRY_COLUMNS = """
    c.id::text AS entry_id, c.grant_id::text AS grant_id, c.status, c.recorded_at, c.actor_label AS recorded_by,
    c.project_slug, c.version_label, c.class_name, c.class_schema_id::text AS class_schema_id,
    c.granting_party, c.granting_party_kind, c.granting_party_reference, c.collection_method,
    c.granted_at, c.expires_at, c.evidence_urls, c.note
"""


def _evidence(value: Any) -> List[str]:
    """The evidence column as a list of URLs (the driver may answer JSON text)."""
    if isinstance(value, str):
        value = json.loads(value)
    return [str(item) for item in value] if isinstance(value, list) else []


def _grant_out(row: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    """A grant row as the API answers it, with its read status."""
    status = grant_status(row.get("ended_status"), row.get("expires_at"), now)
    return {
        "id": row["id"],
        "class_schema_id": row["class_schema_id"],
        "project_slug": row["project_slug"],
        "version_label": row["version_label"],
        "class_name": row["class_name"],
        "granting_party": row["granting_party"],
        "granting_party_kind": row["granting_party_kind"],
        "granting_party_reference": row.get("granting_party_reference"),
        "collection_method": row["collection_method"],
        "granted_at": row["granted_at"],
        "expires_at": row.get("expires_at"),
        "evidence_urls": _evidence(row.get("evidence_urls")),
        "note": row.get("note"),
        "recorded_by": row.get("recorded_by"),
        "recorded_at": row["recorded_at"],
        "status": status,
        "expiring_soon": expiring_soon(status, row.get("expires_at"), now),
        "ended_at": row.get("ended_at"),
        "ended_by": row.get("ended_by"),
        "ended_reason": row.get("ended_note"),
    }


def _entry_out(row: Dict[str, Any]) -> Dict[str, Any]:
    """A log entry as the API and the export answer it."""
    return {**row, "evidence_urls": _evidence(row.get("evidence_urls"))}


def _status_clause(status: str, now: datetime) -> Tuple[str, List[Any]]:
    """The SQL (and its parameters) that keeps grants of one read status."""
    if status == "active":
        return "e.id IS NULL AND (g.expires_at IS NULL OR g.expires_at > %s)", [now]
    if status == "expired":
        return "(e.status = 'expired' OR (e.id IS NULL AND g.expires_at <= %s))", [now]
    return "e.status = 'revoked'", []


def list_consent_grants(
    execute_query: ExecuteQuery,
    tenant_id: str,
    agreement_id: str,
    *,
    status: Optional[str] = None,
    class_schema_id: Optional[str] = None,
    limit: int,
    after: Optional[Sequence[Any]] = None,
    now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """One page of an agreement's consent grants, newest first.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        status: Keep grants of this read status (``active``, ``revoked``, ``expired``).
        class_schema_id: Keep grants for this shared class.
        limit: How many rows to read (the route asks for one more than the page).
        after: ``(recorded_at, id)`` of the previous page's last grant.
        now: The current time (tests); now when left out.

    Returns:
        Grants as :func:`_grant_out` answers them.

    Raises:
        AgreementNotFoundError: No such agreement in this workspace.
    """
    read_agreement(execute_query, tenant_id, agreement_id)
    now = now or _now()
    clauses = ["g.tenant_id = %s::uuid", "g.agreement_id = %s::uuid", "g.status = 'active'"]
    params: List[Any] = [tenant_id, agreement_id]
    if status:
        clause, extra = _status_clause(status, now)
        clauses.append(clause)
        params.extend(extra)
    if class_schema_id:
        if not is_uuid_string(class_schema_id):
            return []
        clauses.append("g.class_schema_id = %s::uuid")
        params.append(class_schema_id)
    if after is not None:
        clauses.append("(g.recorded_at, g.id) < (%s::timestamptz, %s::uuid)")
        params.extend(after)
    params.append(limit)
    rows = execute_query(
        f"SELECT {_GRANT_COLUMNS} {_GRANT_FROM} WHERE {' AND '.join(clauses)} "
        "ORDER BY g.recorded_at DESC, g.id DESC LIMIT %s",
        tuple(params),
    )
    return [_grant_out(dict(row), now) for row in rows]


def read_consent_grant(
    execute_query: ExecuteQuery, tenant_id: str, agreement_id: str, grant_id: str, *, now: Optional[datetime] = None
) -> Dict[str, Any]:
    """One grant with every entry of its log, oldest first.

    Returns:
        ``{**grant, "entries": [entry, ...]}`` — the grant entry and, once it has ended, the entry
        that ended it.

    Raises:
        AgreementNotFoundError: No such agreement.
        ConsentNotFoundError: No such grant on it.
    """
    read_agreement(execute_query, tenant_id, agreement_id)
    if not is_uuid_string(str(grant_id)):
        raise ConsentNotFoundError()
    rows = execute_query(
        f"SELECT {_GRANT_COLUMNS} {_GRANT_FROM} "
        "WHERE g.tenant_id = %s::uuid AND g.agreement_id = %s::uuid AND g.id = %s::uuid AND g.status = 'active'",
        (tenant_id, agreement_id, grant_id),
    )
    if not rows:
        raise ConsentNotFoundError()
    entries = execute_query(
        f"SELECT {_ENTRY_COLUMNS} FROM apiome.agreement_consent c "
        "WHERE c.tenant_id = %s::uuid AND c.grant_id = %s::uuid ORDER BY c.recorded_at, (c.id <> c.grant_id), c.id",
        (tenant_id, grant_id),
    )
    return {**_grant_out(dict(rows[0]), now or _now()), "entries": [_entry_out(dict(row)) for row in entries]}


def consent_status(
    execute_query: ExecuteQuery, tenant_id: str, agreement_id: str, *, now: Optional[datetime] = None
) -> Dict[str, Any]:
    """How consent stands for each class the agreement shares, and for the agreement.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        now: The current time (tests).

    Returns:
        ``{agreement_id, agreement_status, accepts_consent, status, classes_total, classes_consented,
        active_grants, expiring_soon, classes}`` — ``status`` from
        :func:`~app.agreement_consent_model.aggregate_status`; each class
        ``{class_schema_id, project_slug, version_label, class_name, consented, active_grants,
        expiring_soon, next_expiry, suspended}``, in the data-sharing definition's order.
        ``next_expiry`` is the soonest an active grant ends, ``None`` when none is active or one never
        expires; ``suspended`` says a revocation took the class's last consent (CAG-2.5), and
        ``classes_suspended`` counts those classes.

    Raises:
        AgreementNotFoundError: No such agreement in this workspace.
    """
    agreement = read_agreement(execute_query, tenant_id, agreement_id)
    now = now or _now()
    soon = now + timedelta(days=EXPIRY_NOTICE_DAYS)
    rows = execute_query(
        f"""
        SELECT ds.class_schema_id::text AS class_schema_id, ds.project_slug, ds.version_label, ds.class_name,
               COUNT(g.id) AS active_grants,
               COUNT(g.id) FILTER (WHERE g.expires_at <= %s) AS expiring_soon,
               BOOL_OR(g.id IS NOT NULL AND g.expires_at IS NULL) AS never_expires,
               MIN(g.expires_at) AS next_expiry,
               BOOL_OR({CLASS_SUSPENDED}) AS suspended
          FROM apiome.agreement_data_sharing ds
          LEFT JOIN apiome.agreement_consent g
            ON g.tenant_id = ds.tenant_id AND g.agreement_id = ds.agreement_id
           AND g.class_schema_id = ds.class_schema_id AND g.status = 'active'
           AND (g.expires_at IS NULL OR g.expires_at > %s)
           AND NOT EXISTS (SELECT 1 FROM apiome.agreement_consent e
                            WHERE e.grant_id = g.id AND e.status <> 'active')
         WHERE ds.tenant_id = %s::uuid AND ds.agreement_id = %s::uuid
         GROUP BY ds.position, ds.class_schema_id, ds.project_slug, ds.version_label, ds.class_name
         ORDER BY ds.position
        """,
        (soon, now, tenant_id, agreement_id),
    )
    classes = [
        {
            "class_schema_id": row["class_schema_id"],
            "project_slug": row["project_slug"],
            "version_label": row["version_label"],
            "class_name": row["class_name"],
            "consented": int(row["active_grants"] or 0) > 0,
            "active_grants": int(row["active_grants"] or 0),
            "expiring_soon": int(row["expiring_soon"] or 0),
            "next_expiry": None if row.get("never_expires") else row.get("next_expiry"),
            "suspended": bool(row.get("suspended")),
        }
        for row in (dict(found) for found in rows)
    ]
    consented = sum(1 for item in classes if item["consented"])
    return {
        "agreement_id": agreement["id"],
        "agreement_status": agreement["status"],
        "accepts_consent": agreement["status"] in CONSENT_OPEN_STATUSES,
        "status": aggregate_status(len(classes), consented),
        "classes_total": len(classes),
        "classes_consented": consented,
        "active_grants": sum(item["active_grants"] for item in classes),
        "expiring_soon": sum(item["expiring_soon"] for item in classes),
        "classes_suspended": sum(1 for item in classes if item["suspended"]),
        "classes": classes,
    }


def list_consent_log(
    execute_query: ExecuteQuery, tenant_id: str, agreement_id: str, *, limit: int = MAX_EXPORT_ENTRIES
) -> Dict[str, Any]:
    """Every entry of an agreement's consent log, oldest first — the audit trail.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        limit: The most entries to answer.

    Returns:
        ``{"agreement": the agreement, "entries": [...], "truncated": bool}`` — ``truncated`` when the
        log holds more than ``limit`` entries (the newest are left out).

    Raises:
        AgreementNotFoundError: No such agreement in this workspace.
    """
    agreement = read_agreement(execute_query, tenant_id, agreement_id)
    rows = execute_query(
        f"SELECT {_ENTRY_COLUMNS} FROM apiome.agreement_consent c "
        "WHERE c.tenant_id = %s::uuid AND c.agreement_id = %s::uuid "
        "ORDER BY c.recorded_at, (c.id <> c.grant_id), c.id LIMIT %s",
        (tenant_id, agreement_id, limit + 1),
    )
    entries = [_entry_out(dict(row)) for row in rows[:limit]]
    return {"agreement": agreement, "entries": entries, "truncated": len(rows) > limit}


# ---------------------------------------------------------------------------------------- writes


def _shared_class(cursor: Any, tenant_id: str, agreement_id: str, class_schema_id: str) -> Optional[Dict[str, Any]]:
    """The agreement's data-sharing element for a class, or ``None`` when it shares no such class."""
    if not is_uuid_string(class_schema_id):
        return None
    cursor.execute(
        "SELECT class_schema_id::text AS class_schema_id, project_slug, version_label, class_name "
        "FROM apiome.agreement_data_sharing "
        "WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid AND class_schema_id = %s::uuid",
        (tenant_id, agreement_id, class_schema_id),
    )
    row = cursor.fetchone()
    return dict(row) if row else None


def record_consent(
    db: Any,
    tenant_id: str,
    agreement_id: str,
    body: ConsentGrantBody,
    *,
    actor: ConsumerActor,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Record one consent grant for a class the agreement shares.

    Args:
        db: The database (``_guarded_tx``).
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        body: The grant.
        actor: Who records it.
        now: The current time (tests).

    Returns:
        The new grant with its log (:func:`read_consent_grant`), plus ``moved`` — ``reinstate`` when the
        grant gave the last suspended class its consent back and a partially active agreement became
        active (:func:`app.agreement_lifecycle_store.reconcile_compliance`), else ``None`` — with
        ``from_status`` and ``to_status`` (``None`` when nothing moved).

    Raises:
        AgreementNotFoundError: No such agreement.
        AgreementConflictError: The agreement is not under negotiation or in effect
            (``agreement_not_open_for_consent``).
        AgreementConsentError: ``granted_in_future``, ``expiry_before_grant`` or ``unknown_shared_class``.
    """
    now = now or _now()
    problem = body.check_times(now)
    if problem == "granted_in_future":
        raise AgreementConsentError("granted_at must not be in the future.", code=problem)
    if problem == "expiry_before_grant":
        raise AgreementConsentError("expires_at must be after granted_at.", code=problem)
    grant_id = str(uuid.uuid4())

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        if locked["status"] not in CONSENT_OPEN_STATUSES:
            raise AgreementConflictError(
                "Consent is recorded for an agreement in review or in effect; " f"this one is {locked['status']}.",
                code=CODE_NOT_OPEN_FOR_CONSENT,
                status=locked["status"],
            )
        element = _shared_class(cursor, tenant_id, agreement_id, body.class_schema_id.lower())
        if element is None:
            raise AgreementConsentError(
                "The agreement's data sharing names no class with that class_schema_id.",
                code=CODE_UNKNOWN_SHARED_CLASS,
                details={"class_schema_id": body.class_schema_id},
            )
        cursor.execute(
            """
            INSERT INTO apiome.agreement_consent
              (id, tenant_id, agreement_id, grant_id, status, class_schema_id, project_slug, version_label,
               class_name, granting_party, granting_party_kind, granting_party_reference, collection_method,
               granted_at, expires_at, evidence_urls, note, actor_id, actor_label)
            VALUES (%s::uuid, %s::uuid, %s::uuid, %s::uuid, 'active', %s::uuid, %s, %s, %s, %s, %s, %s, %s,
                    COALESCE(%s, CURRENT_TIMESTAMP), %s, %s::jsonb, %s, %s::uuid, %s)
            """,
            (
                grant_id,
                tenant_id,
                agreement_id,
                grant_id,
                element["class_schema_id"],
                element["project_slug"],
                element["version_label"],
                element["class_name"],
                body.granting_party,
                body.granting_party_kind,
                body.granting_party_reference,
                body.collection_method,
                body.granted_at,
                body.expires_at,
                json.dumps(body.evidence_urls),
                body.note,
                _user_id(actor),
                _label(actor),
            ),
        )
        # CAG-2.5 (#6985): consent for a suspended class lifts the suspension. Imported here: the
        # lifecycle store imports this module.
        from .agreement_lifecycle_store import reconcile_compliance

        moved = reconcile_compliance(cursor, tenant_id, agreement_id, locked, actor=actor)
        query = _cursor_query(cursor)
        grant = read_consent_grant(query, tenant_id, agreement_id, grant_id, now=now)
        to_status = read_agreement(query, tenant_id, agreement_id)["status"] if moved else None
        return {**grant, "moved": moved, "from_status": locked["status"], "to_status": to_status}

    return db._guarded_tx(work)


#: Appends the entry that ends a grant, copying what the grant covered. The partial unique index
#: (one ending per grant) turns a second ending into no row.
_END_GRANT = """
    INSERT INTO apiome.agreement_consent
      (tenant_id, agreement_id, grant_id, status, class_schema_id, project_slug, version_label, class_name,
       granting_party, granting_party_kind, granting_party_reference, collection_method, granted_at, expires_at,
       evidence_urls, note, actor_id, actor_label)
    SELECT g.tenant_id, g.agreement_id, g.id, %s, g.class_schema_id, g.project_slug, g.version_label, g.class_name,
           g.granting_party, g.granting_party_kind, g.granting_party_reference, g.collection_method, g.granted_at,
           g.expires_at, g.evidence_urls, %s, %s::uuid, %s
      FROM apiome.agreement_consent g
     WHERE g.id = %s::uuid AND g.status = 'active'
    ON CONFLICT (grant_id) WHERE status <> 'active' DO NOTHING
    RETURNING id::text AS id
"""


def end_agreement_consent(cursor: Any, tenant_id: str, agreement_id: str, *, note: str) -> int:
    """Append an ``expired`` entry to every active grant of an agreement — CAG-2.3 (#6983).

    The lifecycle engine calls it in the transaction that expires the agreement: an expired agreement's
    data sharing is disabled, so the consent recorded for it ends too. The log stays append-only, and
    the partial unique index makes a grant another transaction ended first a no-op.

    Args:
        cursor: The transaction's cursor (the agreement row is locked).
        tenant_id: The agreement's tenant.
        agreement_id: The agreement's id.
        note: The engine's word on the entry, e.g. ``The agreement expired on 2027-06-30.``

    Returns:
        How many grants were ended.
    """
    cursor.execute(
        """
        SELECT g.id::text AS id
          FROM apiome.agreement_consent g
         WHERE g.tenant_id = %s::uuid AND g.agreement_id = %s::uuid AND g.status = 'active'
           AND NOT EXISTS (SELECT 1 FROM apiome.agreement_consent e WHERE e.grant_id = g.id AND e.status <> 'active')
         ORDER BY g.recorded_at, g.id
        """,
        (tenant_id, agreement_id),
    )
    ended = 0
    for grant_id in [dict(row)["id"] for row in cursor.fetchall()]:
        cursor.execute(_END_GRANT, ("expired", note, None, CONSENT_ENGINE_LABEL, grant_id))
        if cursor.fetchone() is not None:
            ended += 1
    return ended


# ------------------------------------------------------------------------------ the engine's steps

#: Who the engine's expiry entries are recorded as.
CONSENT_ENGINE_LABEL = "Lifecycle engine"

#: "Another active grant from the same party for the same class runs longer": the grant was renewed,
#: so its expiry needs no notice. ``g`` is the grant, ``%s`` the current time.
_RENEWED = """
    EXISTS (SELECT 1 FROM apiome.agreement_consent n
             WHERE n.agreement_id = g.agreement_id AND n.status = 'active' AND n.id <> g.id
               AND n.class_schema_id = g.class_schema_id AND lower(n.granting_party) = lower(g.granting_party)
               AND (n.expires_at IS NULL OR (n.expires_at > g.expires_at AND n.expires_at > %s))
               AND NOT EXISTS (SELECT 1 FROM apiome.agreement_consent x
                                WHERE x.grant_id = n.id AND x.status <> 'active'))
"""

_NOTICE_COLUMNS = """
    g.id::text AS grant_id, g.tenant_id::text AS tenant_id, g.agreement_id::text AS agreement_id,
    a.title, a.status AS agreement_status, g.class_name, g.project_slug, g.version_label,
    g.granting_party, g.expires_at
"""


def expire_due_consent(db: Any, *, now: datetime, limit: int) -> List[Dict[str, Any]]:
    """Append an ``expired`` entry to every active grant whose expiry has passed, for every workspace.

    Args:
        db: The database.
        now: The current time.
        limit: The most grants to expire in this call.

    Returns:
        ``{grant_id, tenant_id, agreement_id, title, agreement_status, class_name, project_slug,
        version_label, granting_party, expires_at, notify}`` of each grant expired by this call —
        ``notify`` is ``False`` when the party has a longer grant for the class already or the
        agreement is no longer open for consent.
    """

    def work(cursor: Any) -> List[Dict[str, Any]]:
        cursor.execute(
            f"""
            SELECT {_NOTICE_COLUMNS}, {_RENEWED} AS renewed
              FROM apiome.agreement_consent g
              JOIN apiome.agreement a ON a.id = g.agreement_id AND a.tenant_id = g.tenant_id
             WHERE g.status = 'active' AND g.expires_at IS NOT NULL AND g.expires_at <= %s
               AND NOT EXISTS (SELECT 1 FROM apiome.agreement_consent e
                                WHERE e.grant_id = g.id AND e.status <> 'active')
             ORDER BY g.expires_at, g.id
             LIMIT %s
            """,
            (now, now, limit),
        )
        due = [dict(row) for row in cursor.fetchall()]
        expired: List[Dict[str, Any]] = []
        for row in due:
            note = f"Consent expired on {row['expires_at'].astimezone(timezone.utc).date().isoformat()}."
            cursor.execute(_END_GRANT, ("expired", note, None, CONSENT_ENGINE_LABEL, row["grant_id"]))
            if cursor.fetchone() is None:
                continue  # another replica or a revocation ended it first
            renewed = bool(row.pop("renewed"))
            expired.append({**row, "notify": not renewed and row["agreement_status"] in CONSENT_OPEN_STATUSES})
        return expired

    return db._guarded_tx(work)


def claim_consent_expiry_notices(db: Any, *, now: datetime, limit: int) -> List[Dict[str, Any]]:
    """Claim the 30-day expiry notice of each grant that has reached it, once, for every workspace.

    A grant is due when it is active, expires within :data:`EXPIRY_NOTICE_DAYS` days, its agreement is
    open for consent and the party has no longer grant for the class. The insert is the claim — a notice
    another replica inserted first is not returned — so each notice is sent once.

    Args:
        db: The database.
        now: The current time.
        limit: The most notices to claim in this call.

    Returns:
        ``{grant_id, tenant_id, agreement_id, title, agreement_status, class_name, project_slug,
        version_label, granting_party, expires_at}`` of each notice claimed.
    """

    def work(cursor: Any) -> List[Dict[str, Any]]:
        cursor.execute(
            f"""
            WITH due AS (
                SELECT {_NOTICE_COLUMNS}
                  FROM apiome.agreement_consent g
                  JOIN apiome.agreement a ON a.id = g.agreement_id AND a.tenant_id = g.tenant_id
                 WHERE g.status = 'active' AND g.expires_at > %s AND g.expires_at <= %s
                   AND a.status = ANY(%s::text[])
                   AND NOT EXISTS (SELECT 1 FROM apiome.agreement_consent e
                                    WHERE e.grant_id = g.id AND e.status <> 'active')
                   AND NOT EXISTS (SELECT 1 FROM apiome.agreement_consent_notice cn WHERE cn.grant_id = g.id)
                   AND NOT {_RENEWED}
                 ORDER BY g.expires_at, g.id
                 LIMIT %s
            ), claimed AS (
                INSERT INTO apiome.agreement_consent_notice (grant_id, tenant_id, agreement_id)
                SELECT grant_id::uuid, tenant_id::uuid, agreement_id::uuid FROM due
                ON CONFLICT DO NOTHING
                RETURNING grant_id
            )
            SELECT d.* FROM claimed c JOIN due d ON d.grant_id = c.grant_id::text
             ORDER BY d.expires_at, d.grant_id
            """,
            (now, now + timedelta(days=EXPIRY_NOTICE_DAYS), list(CONSENT_OPEN_STATUSES), now, limit),
        )
        return [dict(row) for row in cursor.fetchall()]

    return db._guarded_tx(work)
