"""The consent revocation and data recall store — CAG-2.5 (#6985).

Reads and writes ``apiome.agreement_recall_notice`` (V490) and runs the revocation cascade
(:mod:`app.agreement_recall_model`):

* **Revoking** (:func:`revoke_with_recall`) — in one transaction, with the agreement row locked:
  the ``revoked`` entry of the consent log (CAG-2.2), the data recall notice with its compliance
  deadline, and the agreement's status move (:func:`app.agreement_lifecycle_store.reconcile_compliance`:
  ``partially_active`` while a shared class is suspended, ``terminated`` when nothing valid remains).
* **The consumer's steps** — :func:`acknowledge_recall` and :func:`confirm_recall_deletion` fill the
  notice's acknowledgement and deletion confirmation, once each, for a named consumer party of the
  agreement. Confirming the deletion also acknowledges a notice nobody acknowledged yet.
* **Reading** — :func:`list_recall_notices` (newest first) and :func:`read_recall_notice`.
* **The engine's step** — :func:`escalate_overdue_recalls` escalates each notice whose deadline has
  passed without a deletion confirmation: it opens a breach (``term_id consent-recall/<id>``) and
  moves the agreement, for every workspace, in bounded batches that skip rows another replica holds.

Every write locks the agreement row before the notice, so the steps never deadlock each other.
Reads take ``execute_query`` (``db.execute_query`` or a transaction twin); writes take ``db``.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional, Tuple

from .agreement_consent_model import ConsentRevokeBody
from .agreement_consent_store import (
    _END_GRANT,
    CODE_CONSENT_NOT_ACTIVE,
    read_consent_grant,
)
from .agreement_lifecycle_store import ENGINE_ACTOR, reconcile_compliance
from .agreement_recall_model import (
    RecallAcknowledgeBody,
    RecallDeletionBody,
    consumer_parties,
    match_consumer_party,
    recall_status,
    recall_term_id,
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
    "CODE_RECALL_ALREADY_ACKNOWLEDGED",
    "CODE_RECALL_ALREADY_COMPLETED",
    "CODE_RECALL_NOT_FOUND",
    "CODE_UNKNOWN_CONSUMER_PARTY",
    "AgreementRecallError",
    "RecallNotFoundError",
    "acknowledge_recall",
    "confirm_recall_deletion",
    "escalate_overdue_recalls",
    "list_recall_notices",
    "read_recall_notice",
    "revoke_with_recall",
]

CODE_RECALL_NOT_FOUND = "agreement_recall_notice_not_found"
CODE_RECALL_ALREADY_ACKNOWLEDGED = "recall_already_acknowledged"
CODE_RECALL_ALREADY_COMPLETED = "recall_already_completed"
CODE_UNKNOWN_CONSUMER_PARTY = "unknown_consumer_party"

#: The ``state`` filters of :func:`list_recall_notices`: ``open`` keeps notices not completed yet.
RecallState = Literal["open", "overdue", "completed", "all"]


class AgreementRecallError(ValueError):
    """A step that cannot be recorded as sent (answered as ``422``).

    Attributes:
        code: ``unknown_consumer_party``.
        details: More for the caller, e.g. ``{"consumer_parties": [...]}``.
    """

    def __init__(self, message: str, *, code: str, details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


class RecallNotFoundError(AgreementNotFoundError):
    """No such recall notice on this agreement (answered as ``404``)."""

    def __init__(self) -> None:
        super().__init__("Recall notice not found.", code=CODE_RECALL_NOT_FOUND)


def _now() -> datetime:
    """The current time in UTC."""
    return datetime.now(timezone.utc)


# ----------------------------------------------------------------------------------------- reads

_NOTICE_COLUMNS = """
    n.id::text AS id, n.grant_id::text AS grant_id, n.revocation_id::text AS revocation_id,
    n.class_schema_id::text AS class_schema_id, n.project_slug, n.version_label, n.class_name,
    n.granting_party, n.consumer_parties, n.reason, n.deadline_days, n.deadline_at,
    n.created_by_label AS sent_by, n.created_at AS sent_at,
    n.acknowledged_at, n.acknowledged_party, n.acknowledged_by_label AS acknowledged_by, n.acknowledged_note,
    n.deletion_confirmed_at, n.deletion_party, n.deletion_confirmed_by_label AS deletion_confirmed_by,
    n.deletion_note, n.deletion_evidence_url, n.escalated_at, n.breach_id::text AS breach_id
"""


def _parties(value: Any) -> List[str]:
    """The ``consumer_parties`` column as a list of names (the driver may answer JSON text)."""
    if isinstance(value, str):
        value = json.loads(value)
    return [str(item) for item in value] if isinstance(value, list) else []


def _notice_out(row: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    """A notice row as the API answers it: the columns, its read ``status`` and ``late``."""
    confirmed = row.get("deletion_confirmed_at")
    return {
        **row,
        "consumer_parties": _parties(row.get("consumer_parties")),
        "status": recall_status(row.get("acknowledged_at"), confirmed, row["deadline_at"], now),
        "late": confirmed is not None and confirmed > row["deadline_at"],
    }


def _state_clause(state: str, now: datetime) -> Tuple[str, List[Any]]:
    """The SQL (and its parameters) that keeps notices of one ``state``."""
    if state == "open":
        return " AND n.deletion_confirmed_at IS NULL", []
    if state == "overdue":
        return " AND n.deletion_confirmed_at IS NULL AND n.deadline_at <= %s", [now]
    if state == "completed":
        return " AND n.deletion_confirmed_at IS NOT NULL", []
    return "", []


def list_recall_notices(
    execute_query: ExecuteQuery,
    tenant_id: str,
    agreement_id: str,
    *,
    state: str = "open",
    limit: int,
    after: Optional[Tuple[Any, str]] = None,
    now: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """One page of an agreement's recall notices, newest first.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        state: ``open`` (deletion not confirmed yet), ``overdue`` (open and past the deadline),
            ``completed`` or ``all``.
        limit: How many rows to read.
        after: ``(sent_at, id)`` of the previous page's last notice.
        now: The current time (tests).

    Returns:
        Notices as :func:`read_recall_notice` answers them.

    Raises:
        AgreementNotFoundError: No such agreement.
    """
    read_agreement(execute_query, tenant_id, agreement_id)
    now = now or _now()
    clause, params = _state_clause(state, now)
    where = "n.tenant_id = %s::uuid AND n.agreement_id = %s::uuid" + clause
    values: List[Any] = [tenant_id, agreement_id, *params]
    if after is not None:
        where += " AND (n.created_at, n.id) < (%s, %s::uuid)"
        values.extend(after)
    values.append(limit)
    rows = execute_query(
        f"SELECT {_NOTICE_COLUMNS} FROM apiome.agreement_recall_notice n WHERE {where} "
        "ORDER BY n.created_at DESC, n.id DESC LIMIT %s",
        tuple(values),
    )
    return [_notice_out(dict(row), now) for row in rows]


def read_recall_notice(
    execute_query: ExecuteQuery, tenant_id: str, agreement_id: str, notice_id: str, *, now: Optional[datetime] = None
) -> Dict[str, Any]:
    """One recall notice.

    Returns:
        ``{id, grant_id, revocation_id, class_schema_id, project_slug, version_label, class_name,
        granting_party, consumer_parties, reason, deadline_days, deadline_at, sent_by, sent_at,
        acknowledged_at, acknowledged_party, acknowledged_by, acknowledged_note, deletion_confirmed_at,
        deletion_party, deletion_confirmed_by, deletion_note, deletion_evidence_url, escalated_at,
        breach_id, status, late}``.

    Raises:
        AgreementNotFoundError: No such agreement.
        RecallNotFoundError: No such notice on it.
    """
    read_agreement(execute_query, tenant_id, agreement_id)
    if not is_uuid_string(str(notice_id)):
        raise RecallNotFoundError()
    rows = execute_query(
        f"SELECT {_NOTICE_COLUMNS} FROM apiome.agreement_recall_notice n "
        "WHERE n.tenant_id = %s::uuid AND n.agreement_id = %s::uuid AND n.id = %s::uuid",
        (tenant_id, agreement_id, notice_id),
    )
    if not rows:
        raise RecallNotFoundError()
    return _notice_out(dict(rows[0]), now or _now())


# ---------------------------------------------------------------------------------------- writes


def revoke_with_recall(
    db: Any,
    tenant_id: str,
    agreement_id: str,
    grant_id: str,
    body: ConsentRevokeBody,
    *,
    actor: ConsumerActor,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Revoke an active grant and run the cascade, in one transaction.

    Revoking is allowed whatever the agreement's status, so consent can always be withdrawn.

    Args:
        db: The database (``_guarded_tx``).
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        grant_id: The grant to revoke.
        body: The mandatory reason and the recall's deadline in days.
        actor: Who revokes it (kept on the log entry and the notice).
        now: The current time (tests).

    Returns:
        The grant with its log (now ``revoked``), plus ``recall_notice`` (the notice sent),
        ``agreement_status`` (after the move), ``from_status`` (before it) and ``moved``
        (``suspend``, ``terminate`` … or ``None``; :func:`app.agreement_lifecycle_store.reconcile_compliance`).

    Raises:
        AgreementNotFoundError: No such agreement.
        ConsentNotFoundError: No such grant on it.
        AgreementConflictError: The grant has already ended (``consent_not_active``, with its status).
    """
    now = now or _now()

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        query = _cursor_query(cursor)
        grant = read_consent_grant(query, tenant_id, agreement_id, grant_id, now=now)
        if grant["status"] != "active":
            raise AgreementConflictError(
                f"This consent grant is already {grant['status']}.",
                code=CODE_CONSENT_NOT_ACTIVE,
                status=grant["status"],
            )
        cursor.execute(_END_GRANT, ("revoked", body.reason, _user_id(actor), _label(actor), grant["id"]))
        ended = cursor.fetchone()
        if ended is None:
            raise AgreementConflictError(
                "This consent grant has already ended.", code=CODE_CONSENT_NOT_ACTIVE, status="ended"
            )
        agreement = read_agreement(query, tenant_id, agreement_id)
        cursor.execute(
            """
            INSERT INTO apiome.agreement_recall_notice
              (tenant_id, agreement_id, grant_id, revocation_id, class_schema_id, project_slug, version_label,
               class_name, granting_party, consumer_parties, reason, deadline_days, deadline_at,
               created_by, created_by_label)
            VALUES (%s::uuid, %s::uuid, %s::uuid, %s::uuid, %s::uuid, %s, %s, %s, %s, %s::jsonb, %s, %s,
                    CURRENT_TIMESTAMP + make_interval(days => %s), %s::uuid, %s)
            RETURNING id::text AS id
            """,
            (
                tenant_id,
                agreement_id,
                grant["id"],
                dict(ended)["id"],
                grant["class_schema_id"],
                grant["project_slug"],
                grant["version_label"],
                grant["class_name"],
                grant["granting_party"],
                json.dumps(consumer_parties(agreement.get("parties") or [])),
                body.reason,
                body.recall_deadline_days,
                body.recall_deadline_days,
                _user_id(actor),
                _label(actor),
            ),
        )
        notice_id = dict(cursor.fetchone())["id"]
        moved = reconcile_compliance(
            cursor, tenant_id, agreement_id, locked, actor=actor, reason=_revocation_reason(grant, locked["status"])
        )
        after = read_agreement(query, tenant_id, agreement_id)
        result = read_consent_grant(query, tenant_id, agreement_id, grant["id"], now=now)
        result.update(
            {
                "recall_notice": read_recall_notice(query, tenant_id, agreement_id, notice_id, now=now),
                "agreement_status": after["status"],
                "from_status": locked["status"],
                "moved": moved,
                "agreement_title": after["title"],
                "agreement_version": after["version"],
            }
        )
        return result

    return db._guarded_tx(work)


def _revocation_reason(grant: Dict[str, Any], status: str) -> Optional[str]:
    """The sentence a move made by a revocation is recorded with; ``None`` keeps the default."""
    if status != "active":
        return None  # a move out of violated or partially active reads best with its own default
    return f"Consent for {grant['class_name']} revoked ({grant['granting_party']})."


def _lock_notice(
    cursor: Any, tenant_id: str, agreement_id: str, *, notice_id: Optional[str] = None, grant_id: Optional[str] = None
) -> Dict[str, Any]:
    """Lock one notice of an agreement, by its id or its grant's, and return it.

    Raises:
        RecallNotFoundError: No such notice (or the grant has none — it was not revoked, or was
            revoked before CAG-2.5).
    """
    key = notice_id if notice_id is not None else grant_id
    if not is_uuid_string(str(key)):
        raise RecallNotFoundError()
    column = "n.id" if notice_id is not None else "n.grant_id"
    cursor.execute(
        f"SELECT {_NOTICE_COLUMNS} FROM apiome.agreement_recall_notice n "
        f"WHERE n.tenant_id = %s::uuid AND n.agreement_id = %s::uuid AND {column} = %s::uuid FOR UPDATE",
        (tenant_id, agreement_id, key),
    )
    row = cursor.fetchone()
    if row is None:
        raise RecallNotFoundError()
    return dict(row)


def _consumer(cursor: Any, tenant_id: str, agreement_id: str, name: str) -> str:
    """The agreement's consumer party ``name`` names, as the agreement spells it.

    Raises:
        AgreementRecallError: The agreement has no consumer party of that name (``unknown_consumer_party``).
    """
    agreement = read_agreement(_cursor_query(cursor), tenant_id, agreement_id)
    parties = agreement.get("parties") or []
    party = match_consumer_party(parties, name)
    if party is None:
        raise AgreementRecallError(
            f"{name!r} is not a consumer party of this agreement.",
            code=CODE_UNKNOWN_CONSUMER_PARTY,
            details={"consumer_parties": consumer_parties(parties)},
        )
    return party


_ACKNOWLEDGE = """
    UPDATE apiome.agreement_recall_notice
       SET acknowledged_at = CURRENT_TIMESTAMP, acknowledged_party = %s, acknowledged_by = %s::uuid,
           acknowledged_by_label = %s, acknowledged_note = %s
     WHERE id = %s::uuid AND acknowledged_at IS NULL
"""


def acknowledge_recall(
    db: Any,
    tenant_id: str,
    agreement_id: str,
    notice_id: str,
    body: RecallAcknowledgeBody,
    *,
    actor: ConsumerActor,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Record that a consumer party acknowledged a recall notice (once).

    An acknowledgement after the deadline is still recorded; it does not stop the escalation — only
    the deletion confirmation does.

    Returns:
        The notice after the acknowledgement.

    Raises:
        AgreementNotFoundError: No such agreement.
        RecallNotFoundError: No such notice on it.
        AgreementConflictError: The notice is already acknowledged (``recall_already_acknowledged``).
        AgreementRecallError: ``party`` is not a consumer party of the agreement.
    """
    now = now or _now()

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        notice = _lock_notice(cursor, tenant_id, agreement_id, notice_id=notice_id)
        if notice["acknowledged_at"] is not None:
            raise AgreementConflictError(
                f"{notice['acknowledged_party']} already acknowledged this recall.",
                code=CODE_RECALL_ALREADY_ACKNOWLEDGED,
                status=locked["status"],
            )
        party = _consumer(cursor, tenant_id, agreement_id, body.party)
        cursor.execute(_ACKNOWLEDGE, (party, _user_id(actor), _label(actor), body.note, notice["id"]))
        return read_recall_notice(_cursor_query(cursor), tenant_id, agreement_id, notice["id"], now=now)

    return db._guarded_tx(work)


def confirm_recall_deletion(
    db: Any,
    tenant_id: str,
    agreement_id: str,
    grant_id: str,
    body: RecallDeletionBody,
    *,
    actor: ConsumerActor,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Record that a consumer party deleted or returned the data a revoked grant covered (once).

    A notice nobody acknowledged yet is acknowledged by the same party at the same time. A
    confirmation after the deadline is recorded as ``late``; a breach the escalation opened stays
    open until somebody resolves it.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        grant_id: The revoked grant (the notice is found by it).
        body: The consumer party, a note and a link to the evidence.
        actor: Who records it.
        now: The current time (tests).

    Returns:
        The notice after the confirmation.

    Raises:
        AgreementNotFoundError: No such agreement.
        RecallNotFoundError: The grant has no recall notice.
        AgreementConflictError: The deletion is already confirmed (``recall_already_completed``).
        AgreementRecallError: ``party`` is not a consumer party of the agreement.
    """
    now = now or _now()

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        notice = _lock_notice(cursor, tenant_id, agreement_id, grant_id=grant_id)
        if notice["deletion_confirmed_at"] is not None:
            raise AgreementConflictError(
                f"{notice['deletion_party']} already confirmed the deletion.",
                code=CODE_RECALL_ALREADY_COMPLETED,
                status=locked["status"],
            )
        party = _consumer(cursor, tenant_id, agreement_id, body.party)
        user_id, label = _user_id(actor), _label(actor)
        if notice["acknowledged_at"] is None:
            cursor.execute(_ACKNOWLEDGE, (party, user_id, label, None, notice["id"]))
        cursor.execute(
            """
            UPDATE apiome.agreement_recall_notice
               SET deletion_confirmed_at = CURRENT_TIMESTAMP, deletion_party = %s, deletion_confirmed_by = %s::uuid,
                   deletion_confirmed_by_label = %s, deletion_note = %s, deletion_evidence_url = %s
             WHERE id = %s::uuid AND deletion_confirmed_at IS NULL
            """,
            (party, user_id, label, body.note, body.evidence_url, notice["id"]),
        )
        return read_recall_notice(_cursor_query(cursor), tenant_id, agreement_id, notice["id"], now=now)

    return db._guarded_tx(work)


# ------------------------------------------------------------------------------ the engine's step


def _escalation_note(notice: Dict[str, Any]) -> str:
    """The sentence the breach of an escalated notice is recorded with."""
    deadline = notice["deadline_at"].astimezone(timezone.utc).date().isoformat()
    return (
        f"Data recall for {notice['class_name']} ({notice['granting_party']} revoked consent) "
        f"was not confirmed by {deadline}."
    )[:1000]


def escalate_overdue_recalls(db: Any, *, now: datetime, limit: int) -> List[Dict[str, Any]]:
    """Escalate every recall notice whose deadline passed without a deletion confirmation.

    For each: the notice is stamped ``escalated_at``, a breach is opened against the agreement
    (``term_id`` :func:`app.agreement_recall_model.recall_term_id`, ``occurred_at`` the deadline) and
    the agreement's status follows (an agreement in effect becomes ``violated``). It crosses tenants on
    purpose (the engine works for every workspace); an agreement another transaction holds is skipped
    and picked up by the next pass.

    Args:
        db: The database.
        now: The current time.
        limit: The most notices to escalate in this call.

    Returns:
        ``{notice_id, tenant_id, agreement_id, title, class_name, project_slug, version_label,
        granting_party, deadline_at, acknowledged, breach_id, moved}`` of each notice escalated.
    """

    def work(cursor: Any) -> List[Dict[str, Any]]:
        cursor.execute(
            """
            SELECT n.id::text AS id, n.tenant_id::text AS tenant_id, n.agreement_id::text AS agreement_id
              FROM apiome.agreement_recall_notice n
             WHERE n.deletion_confirmed_at IS NULL AND n.escalated_at IS NULL AND n.deadline_at <= %s
             ORDER BY n.deadline_at, n.id
             LIMIT %s
            """,
            (now, limit),
        )
        due = [dict(row) for row in cursor.fetchall()]
        escalated: List[Dict[str, Any]] = []
        for row in due:
            cursor.execute(
                "SELECT status, current_version, title FROM apiome.agreement "
                "WHERE tenant_id = %s::uuid AND id = %s::uuid FOR UPDATE SKIP LOCKED",
                (row["tenant_id"], row["agreement_id"]),
            )
            agreement = cursor.fetchone()
            if agreement is None:
                continue  # another transaction holds it; the next pass picks the notice up
            agreement = dict(agreement)
            notice = _lock_notice(cursor, row["tenant_id"], row["agreement_id"], notice_id=row["id"])
            if notice["deletion_confirmed_at"] is not None or notice["escalated_at"] is not None:
                continue  # confirmed or escalated since the scan
            cursor.execute(
                """
                INSERT INTO apiome.agreement_breach
                  (tenant_id, agreement_id, term_id, note, occurred_at, reported_by, reported_by_label)
                VALUES (%s::uuid, %s::uuid, %s, %s, %s, NULL, %s)
                RETURNING id::text AS id
                """,
                (
                    row["tenant_id"],
                    row["agreement_id"],
                    recall_term_id(notice["id"]),
                    _escalation_note(notice),
                    notice["deadline_at"],
                    ENGINE_ACTOR.label,
                ),
            )
            breach_id = dict(cursor.fetchone())["id"]
            cursor.execute(
                "UPDATE apiome.agreement_recall_notice SET escalated_at = %s, breach_id = %s::uuid "
                "WHERE id = %s::uuid AND escalated_at IS NULL",
                (now, breach_id, notice["id"]),
            )
            moved = reconcile_compliance(
                cursor,
                row["tenant_id"],
                row["agreement_id"],
                agreement,
                actor=ENGINE_ACTOR,
                reason=f"Data recall overdue: {_escalation_note(notice)}"[:1000],
            )
            escalated.append(
                {
                    "notice_id": notice["id"],
                    "tenant_id": row["tenant_id"],
                    "agreement_id": row["agreement_id"],
                    "title": agreement["title"],
                    "class_name": notice["class_name"],
                    "project_slug": notice["project_slug"],
                    "version_label": notice["version_label"],
                    "granting_party": notice["granting_party"],
                    "consumer_parties": _parties(notice.get("consumer_parties")),
                    "deadline_at": notice["deadline_at"],
                    "acknowledged": notice["acknowledged_at"] is not None,
                    "breach_id": breach_id,
                    "moved": moved,
                    "from_status": agreement["status"],
                }
            )
        return escalated

    return db._guarded_tx(work)
