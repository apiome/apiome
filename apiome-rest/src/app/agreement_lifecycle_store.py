"""The agreement lifecycle store — CAG-1.6 (#6980).

Reads and writes ``apiome.agreement_breach`` and ``agreement_renewal_notice`` (V485), and makes the
status moves an agreement goes through after activation.

* **Breaches** — :func:`report_breach` records a breach of one clause of an agreement in effect
  (``active`` or ``violated``); :func:`resolve_breach` closes it, once. Both run
  :func:`reconcile_compliance` in the same transaction, so the agreement's status follows at once:
  an ``active`` agreement with an open breach becomes ``violated`` (a ``violate`` event), and a
  ``violated`` agreement with none left becomes ``active`` again (``restore``).
* **The dashboard** — :func:`dashboard_summary` counts a workspace's agreements: active, ending
  this month, expiring soon and in violation. The list itself is
  :func:`app.agreement_store.list_agreements` with a ``view``.
* **The engine's steps** — :func:`expire_due`, :func:`reconcile_due` and
  :func:`claim_renewal_notices` each work on a bounded batch in one transaction and skip rows another
  replica holds (``FOR UPDATE SKIP LOCKED``), so several instances can run them at once. They cross
  tenants on purpose: the engine works for every workspace. :mod:`app.agreement_lifecycle` runs them.

Every status move appends one ``agreement_event`` row (from → to, who, why). The engine acts as
:data:`ENGINE_ACTOR`.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from .agreement_consent_store import STANDING_COLUMNS, STATUS_UNSETTLED, end_agreement_consent
from .agreement_lifecycle_model import (
    EXPIRING_WINDOW_DAYS,
    IN_EFFECT_STATUSES,
    RENEWAL_THRESHOLDS,
    AgreementBreachBody,
    month_end,
    utc_today,
)
from .agreement_negotiation_store import CODE_UNKNOWN_TERM, AgreementNegotiationError
from .agreement_recall_model import move_action, move_reason, settled_status
from .agreement_renewal_model import MAX_LEAD_DAYS
from .agreement_store import (
    OPEN_BREACH_EXISTS,
    AgreementConflictError,
    AgreementNotFoundError,
    ExecuteQuery,
    _cursor_query,
    _insert_event,
    _label,
    _lock,
    _user_id,
    read_agreement,
)
from .consumer_contract_store import ConsumerActor
from .revision_deprecation import is_uuid_string

__all__ = [
    "CODE_BREACH_ALREADY_RESOLVED",
    "CODE_BREACH_NOT_FOUND",
    "CODE_NOT_IN_EFFECT",
    "CODE_OCCURRED_IN_FUTURE",
    "ENGINE_ACTOR",
    "claim_renewal_notices",
    "dashboard_summary",
    "expire_due",
    "list_breaches",
    "reconcile_compliance",
    "reconcile_due",
    "report_breach",
    "resolve_breach",
]

CODE_NOT_IN_EFFECT = "agreement_not_in_effect"
CODE_BREACH_NOT_FOUND = "agreement_breach_not_found"
CODE_BREACH_ALREADY_RESOLVED = "breach_already_resolved"
CODE_OCCURRED_IN_FUTURE = "occurred_in_future"

#: Who the lifecycle engine's status moves are recorded as (no user; the label is what history shows).
ENGINE_ACTOR = ConsumerActor(user_id=None, label="Lifecycle engine", kind="system")

_BREACH_COLUMNS = """
    b.id::text AS id, b.term_id, b.observed, b.note, b.occurred_at,
    b.reported_by_label AS reported_by, b.reported_at,
    b.resolved_at, b.resolved_by_label AS resolved_by, b.resolution
"""


def _breach_out(row: Dict[str, Any]) -> Dict[str, Any]:
    """A breach row as the API answers it: the columns plus ``open``."""
    out = dict(row)
    out["open"] = row.get("resolved_at") is None
    return out


# ----------------------------------------------------------------------------------------- reads


def list_breaches(
    execute_query: ExecuteQuery,
    tenant_id: str,
    agreement_id: str,
    *,
    state: Optional[str] = None,
    limit: int,
    after: Optional[Tuple[Any, str]] = None,
) -> List[Dict[str, Any]]:
    """One page of an agreement's breaches, newest report first.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        state: ``"open"`` or ``"resolved"`` to keep only those; ``None`` for both.
        limit: How many rows to read.
        after: ``(reported_at, id)`` of the previous page's last breach.

    Returns:
        ``{id, term_id, observed, note, occurred_at, reported_by, reported_at, resolved_at,
        resolved_by, resolution, open}`` rows.

    Raises:
        AgreementNotFoundError: No such agreement.
    """
    read_agreement(execute_query, tenant_id, agreement_id)
    clauses = "b.tenant_id = %s::uuid AND b.agreement_id = %s::uuid"
    params: List[Any] = [tenant_id, agreement_id]
    if state == "open":
        clauses += " AND b.resolved_at IS NULL"
    elif state == "resolved":
        clauses += " AND b.resolved_at IS NOT NULL"
    if after is not None:
        clauses += " AND (b.reported_at, b.id) < (%s, %s::uuid)"
        params.extend(after)
    params.append(limit)
    rows = execute_query(
        f"SELECT {_BREACH_COLUMNS} FROM apiome.agreement_breach b WHERE {clauses} "
        "ORDER BY b.reported_at DESC, b.id DESC LIMIT %s",
        tuple(params),
    )
    return [_breach_out(dict(row)) for row in rows]


def dashboard_summary(execute_query: ExecuteQuery, tenant_id: str, *, today: Optional[date] = None) -> Dict[str, Any]:
    """The counts of the agreements dashboard's summary bar and tabs.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        today: The day the counts are taken on; the current UTC day when left out.

    Returns:
        ``{total, active, expiring_this_month, expiring_soon, violations, as_of}``: every agreement;
        those whose status is ``active``; agreements in effect ending between today and the end of this
        calendar month; those ending within the next 90 days (the Expiring soon view); those that are
        violated or have an open breach (the Violations view); and the day counted from.
    """
    today = today or utc_today()
    in_effect = list(IN_EFFECT_STATUSES)
    rows = execute_query(
        f"""
        SELECT count(*) AS total,
               count(*) FILTER (WHERE a.status = 'active') AS active,
               count(*) FILTER (WHERE a.status = ANY(%s::text[])
                                  AND a.effective_end BETWEEN %s AND %s) AS expiring_this_month,
               count(*) FILTER (WHERE a.status = ANY(%s::text[])
                                  AND a.effective_end BETWEEN %s AND %s) AS expiring_soon,
               count(*) FILTER (WHERE a.status = 'violated' OR {OPEN_BREACH_EXISTS}) AS violations
          FROM apiome.agreement a
         WHERE a.tenant_id = %s::uuid
        """,
        (
            in_effect,
            today,
            month_end(today),
            in_effect,
            today,
            today + timedelta(days=EXPIRING_WINDOW_DAYS),
            tenant_id,
        ),
    )
    row = dict(rows[0]) if rows else {}
    return {
        "total": int(row.get("total") or 0),
        "active": int(row.get("active") or 0),
        "expiring_this_month": int(row.get("expiring_this_month") or 0),
        "expiring_soon": int(row.get("expiring_soon") or 0),
        "violations": int(row.get("violations") or 0),
        "as_of": today,
    }


# ---------------------------------------------------------------------------------------- writes


def _move(
    cursor: Any,
    tenant_id: str,
    agreement_id: str,
    action: str,
    from_status: str,
    to_status: str,
    version: int,
    actor: ConsumerActor,
    reason: Optional[str],
) -> None:
    """Set a locked agreement's status and append the move's event."""
    cursor.execute(
        """
        UPDATE apiome.agreement
           SET status = %s, updated_by = %s::uuid, updated_by_label = %s, updated_at = CURRENT_TIMESTAMP
         WHERE tenant_id = %s::uuid AND id = %s::uuid
        """,
        (to_status, _user_id(actor), _label(actor), tenant_id, agreement_id),
    )
    _insert_event(cursor, tenant_id, agreement_id, action, from_status, to_status, version, actor, reason)


def reconcile_compliance(
    cursor: Any,
    tenant_id: str,
    agreement_id: str,
    locked: Dict[str, Any],
    *,
    actor: ConsumerActor,
    reason: Optional[str] = None,
) -> Optional[str]:
    """Make a locked agreement's status agree with its open breaches and suspended classes.

    The status an agreement in effect should be in is :func:`app.agreement_recall_model.settled_status`
    (CAG-2.5, #6985): ``terminated`` when nothing valid is left (every shared class suspended by a
    revocation and no SLA clause), ``violated`` with an open breach, ``partially_active`` with a
    suspended class, ``active`` otherwise.

    Args:
        cursor: The transaction's cursor.
        tenant_id: The agreement's tenant.
        agreement_id: The agreement's id.
        locked: ``{status, current_version}`` of the row, which the caller has locked.
        actor: Who the move is recorded as.
        reason: Why, kept on the event; a default sentence when left out.

    Returns:
        The move made — ``"violate"``, ``"restore"`` (out of ``violated``), ``"suspend"`` (active →
        partially active), ``"reinstate"`` (partially active → active) or ``"terminate"`` — or ``None``
        when nothing changed.
    """
    status = locked["status"]
    if status not in IN_EFFECT_STATUSES:
        return None
    cursor.execute(
        f"SELECT {STANDING_COLUMNS} FROM apiome.agreement a WHERE a.tenant_id = %s::uuid AND a.id = %s::uuid",
        (tenant_id, agreement_id),
    )
    standing = {key: int(value or 0) for key, value in dict(cursor.fetchone()).items()}
    target = settled_status(status, **standing)
    if target == status:
        return None
    action = move_action(status, target)
    why = reason or move_reason(action, standing)
    _move(cursor, tenant_id, agreement_id, action, status, target, int(locked["current_version"]), actor, why)
    return action


def _clause_name(terms: List[Dict[str, Any]], term_id: str) -> Optional[str]:
    """The heading of the clause ``term_id`` names, or ``None`` when the agreement has no such clause."""
    for term in terms:
        if term.get("id") == term_id:
            return str(term.get("title") or "").strip() or str(term.get("type") or term_id).replace("_", " ")
    return None


def report_breach(
    db: Any, tenant_id: str, agreement_id: str, body: AgreementBreachBody, *, actor: ConsumerActor
) -> Dict[str, Any]:
    """Record a breach of one clause; an active agreement becomes violated in the same transaction.

    Args:
        db: The database (``_guarded_tx``).
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        body: The breached clause, what was observed and when.
        actor: Who reports it.

    Returns:
        ``{"breach": the breach, "agreement": the agreement after it, "moved": "violate" or None,
        "from_status": the status it was in before}``.

    Raises:
        AgreementNotFoundError: No such agreement.
        AgreementConflictError: The agreement is not in effect (``agreement_not_in_effect``).
        AgreementNegotiationError: The agreement has no clause with that id (``unknown_term``), or
            ``occurred_at`` is in the future (``occurred_in_future``).
    """
    occurred_at = body.occurred_at
    if occurred_at is not None:
        if occurred_at.tzinfo is None:
            occurred_at = occurred_at.replace(tzinfo=timezone.utc)
        if occurred_at > datetime.now(timezone.utc) + timedelta(minutes=5):
            raise AgreementNegotiationError("occurred_at must not be in the future.", code=CODE_OCCURRED_IN_FUTURE)

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        if locked["status"] not in IN_EFFECT_STATUSES:
            raise AgreementConflictError(
                f"A breach is reported against an agreement in effect; this one is {locked['status']}.",
                code=CODE_NOT_IN_EFFECT,
                status=locked["status"],
            )
        query = _cursor_query(cursor)
        clause = _clause_name(read_agreement(query, tenant_id, agreement_id)["terms"], body.term_id)
        if clause is None:
            raise AgreementNegotiationError(
                f"The agreement has no clause with the id {body.term_id!r}.", code=CODE_UNKNOWN_TERM
            )
        cursor.execute(
            """
            INSERT INTO apiome.agreement_breach
              (tenant_id, agreement_id, term_id, observed, note, occurred_at, reported_by, reported_by_label)
            VALUES (%s::uuid, %s::uuid, %s, %s, %s, COALESCE(%s, CURRENT_TIMESTAMP), %s::uuid, %s)
            RETURNING id::text AS id
            """,
            (
                tenant_id,
                agreement_id,
                body.term_id,
                body.observed,
                body.note,
                occurred_at,
                _user_id(actor),
                _label(actor),
            ),
        )
        breach_id = dict(cursor.fetchone())["id"]
        moved = reconcile_compliance(
            cursor, tenant_id, agreement_id, locked, actor=actor, reason=f"Breach of {clause} reported."
        )
        breach = query(f"SELECT {_BREACH_COLUMNS} FROM apiome.agreement_breach b WHERE b.id = %s::uuid", (breach_id,))[
            0
        ]
        return {
            "breach": _breach_out(breach),
            "agreement": read_agreement(query, tenant_id, agreement_id),
            "moved": moved,
            "from_status": locked["status"],
        }

    return db._guarded_tx(work)


def resolve_breach(
    db: Any,
    tenant_id: str,
    agreement_id: str,
    breach_id: str,
    *,
    actor: ConsumerActor,
    note: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolve an open breach; a violated agreement with none left becomes active again.

    A breach of an agreement that has since expired or been terminated can still be resolved; its
    status then stays as it is.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        breach_id: The breach's id.
        actor: Who resolves it.
        note: What resolved it, in words.

    Returns:
        ``{"breach": the breach, "agreement": the agreement after it, "moved": "restore" or None,
        "from_status": the status it was in before}``.

    Raises:
        AgreementNotFoundError: No such agreement, or no such breach of it
            (``agreement_breach_not_found``).
        AgreementConflictError: The breach is already resolved (``breach_already_resolved``).
    """

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        if not is_uuid_string(str(breach_id)):
            raise AgreementNotFoundError("Breach not found.", code=CODE_BREACH_NOT_FOUND)
        query = _cursor_query(cursor)
        where = "b.tenant_id = %s::uuid AND b.agreement_id = %s::uuid AND b.id = %s::uuid"
        key = (tenant_id, agreement_id, breach_id)
        found = query(f"SELECT b.resolved_at FROM apiome.agreement_breach b WHERE {where} FOR UPDATE", key)
        if not found:
            raise AgreementNotFoundError("Breach not found.", code=CODE_BREACH_NOT_FOUND)
        if found[0]["resolved_at"] is not None:
            raise AgreementConflictError(
                "The breach is already resolved.", code=CODE_BREACH_ALREADY_RESOLVED, status=locked["status"]
            )
        cursor.execute(
            f"""
            UPDATE apiome.agreement_breach b
               SET resolved_at = CURRENT_TIMESTAMP, resolved_by = %s::uuid, resolved_by_label = %s, resolution = %s
             WHERE {where}
            """,
            (_user_id(actor), _label(actor), note) + key,
        )
        moved = reconcile_compliance(cursor, tenant_id, agreement_id, locked, actor=actor)
        breach = query(f"SELECT {_BREACH_COLUMNS} FROM apiome.agreement_breach b WHERE {where}", key)[0]
        return {
            "breach": _breach_out(breach),
            "agreement": read_agreement(query, tenant_id, agreement_id),
            "moved": moved,
            "from_status": locked["status"],
        }

    return db._guarded_tx(work)


# ------------------------------------------------------------------------------ the engine's steps

_DUE_COLUMNS = "a.id::text AS id, a.tenant_id::text AS tenant_id, a.status, a.current_version, a.title"


def expire_due(db: Any, *, today: date, limit: int) -> List[Dict[str, Any]]:
    """Expire agreements in effect whose end date has passed, for every workspace.

    Args:
        db: The database.
        today: The current day (UTC). An agreement is in effect through ``effective_end``, so it
            expires when that day is before ``today``.
        limit: The most agreements to expire in this call.

    Returns:
        ``{id, tenant_id, from_status, title, consent_ended}`` of each agreement expired — each has an
        ``expire`` event. Its data sharing is disabled from then on (CAG-2.3,
        :func:`app.agreement_data_sharing_model.sharing_state`), and every active consent grant for it
        gets an ``expired`` entry (``consent_ended`` counts them).
    """

    def work(cursor: Any) -> List[Dict[str, Any]]:
        cursor.execute(
            f"""
            SELECT {_DUE_COLUMNS}, a.effective_end
              FROM apiome.agreement a
             WHERE a.status = ANY(%s::text[]) AND a.effective_end IS NOT NULL AND a.effective_end < %s
             ORDER BY a.effective_end, a.id
             LIMIT %s
               FOR UPDATE SKIP LOCKED
            """,
            (list(IN_EFFECT_STATUSES), today, limit),
        )
        due = [dict(row) for row in cursor.fetchall()]
        expired: List[Dict[str, Any]] = []
        for row in due:
            ended_on = row["effective_end"].isoformat()
            _move(
                cursor,
                row["tenant_id"],
                row["id"],
                "expire",
                row["status"],
                "expired",
                int(row["current_version"]),
                ENGINE_ACTOR,
                f"The agreement ended on {ended_on}.",
            )
            consent_ended = end_agreement_consent(
                cursor,
                row["tenant_id"],
                row["id"],
                note=f"The agreement expired on {ended_on}; its data sharing ended.",
            )
            expired.append(
                {
                    "id": row["id"],
                    "tenant_id": row["tenant_id"],
                    "from_status": row["status"],
                    "title": row["title"],
                    "consent_ended": consent_ended,
                }
            )
        return expired

    return db._guarded_tx(work)


def reconcile_due(db: Any, *, limit: int) -> List[Dict[str, Any]]:
    """Flag and clear violations and suspensions for every workspace: the engine's compliance check.

    Reporting and resolving a breach, revoking and recording consent already move the agreement; this
    catches whatever changed without doing so — a breach written by another step, or the last grant of
    a class that had a revocation expiring (CAG-2.5, #6985).

    Args:
        db: The database.
        limit: The most agreements to move in this call.

    Returns:
        ``{id, tenant_id, moved, title}`` of each agreement moved (``moved`` is ``violate``, ``restore``,
        ``suspend``, ``reinstate`` or ``terminate``; :func:`reconcile_compliance`).
    """

    def work(cursor: Any) -> List[Dict[str, Any]]:
        cursor.execute(
            f"""
            SELECT {_DUE_COLUMNS}
              FROM apiome.agreement a
             WHERE a.status = ANY(%s::text[]) AND {STATUS_UNSETTLED}
             ORDER BY a.id
             LIMIT %s
               FOR UPDATE SKIP LOCKED
            """,
            (list(IN_EFFECT_STATUSES), limit),
        )
        moved: List[Dict[str, Any]] = []
        for row in [dict(found) for found in cursor.fetchall()]:
            move = reconcile_compliance(cursor, row["tenant_id"], row["id"], row, actor=ENGINE_ACTOR)
            if move:
                moved.append({"id": row["id"], "tenant_id": row["tenant_id"], "moved": move, "title": row["title"]})
        return moved

    return db._guarded_tx(work)


def claim_renewal_notices(db: Any, *, today: date, limit: int) -> List[Dict[str, Any]]:
    """Claim the renewal notices that are due, for every workspace: at most one per agreement.

    An agreement in effect is due the notice of the nearest lead time it has reached — its renewal
    settings' ``notice_days``, or :data:`app.agreement_lifecycle_model.RENEWAL_THRESHOLDS` (90, 60, 30
    and 7) without settings (:func:`app.agreement_renewal_model.notice_due`) — unless that notice was
    already sent for its end date. An agreement whose auto-renewal is scheduled, or whose renewal is
    already done for this end date (CAG-2.3), gets no notice: the renewal emails tell its story. The
    insert is the claim — a notice another replica inserted first is not returned — so each notice is
    sent once.

    Args:
        db: The database.
        today: The current day (UTC).
        limit: The most notices to claim in this call.

    Returns:
        ``{id, tenant_id, title, effective_end, days_before, days_left, mode}`` of each notice claimed;
        ``mode`` is the agreement's renewal mode (``manual`` without settings).
    """

    def work(cursor: Any) -> List[Dict[str, Any]]:
        cursor.execute(
            """
            WITH reached AS (
                SELECT a.id, a.tenant_id, a.title, a.effective_end,
                       (a.effective_end - %s::date) AS days_left,
                       COALESCE(c.mode, 'manual') AS mode,
                       (SELECT min(t) FROM unnest(COALESCE(c.notice_days, %s::int[])) AS t
                         WHERE t >= a.effective_end - %s::date) AS days_before
                  FROM apiome.agreement a
                  LEFT JOIN apiome.agreement_renewal_config c ON c.agreement_id = a.id
                 WHERE a.status = ANY(%s::text[])
                   AND a.effective_end BETWEEN %s::date AND %s::date
                   AND NOT EXISTS (
                           SELECT 1 FROM apiome.agreement_renewal r
                            WHERE r.agreement_id = a.id AND r.previous_end = a.effective_end
                              AND r.status IN ('scheduled', 'renewed'))
            ), due AS (
                SELECT * FROM reached WHERE days_before IS NOT NULL
            ), claimed AS (
                INSERT INTO apiome.agreement_renewal_notice (agreement_id, tenant_id, effective_end, days_before)
                SELECT d.id, d.tenant_id, d.effective_end, d.days_before
                  FROM due d
                 WHERE NOT EXISTS (
                           SELECT 1 FROM apiome.agreement_renewal_notice n
                            WHERE n.agreement_id = d.id AND n.effective_end = d.effective_end
                              AND n.days_before = d.days_before)
                 ORDER BY d.effective_end, d.id
                 LIMIT %s
                ON CONFLICT DO NOTHING
                RETURNING agreement_id, days_before
            )
            SELECT d.id::text AS id, d.tenant_id::text AS tenant_id, d.title, d.effective_end,
                   d.days_before, d.days_left, d.mode
              FROM claimed c JOIN due d ON d.id = c.agreement_id
             ORDER BY d.effective_end, d.id
            """,
            (
                today,
                list(RENEWAL_THRESHOLDS),
                today,
                list(IN_EFFECT_STATUSES),
                today,
                today + timedelta(days=MAX_LEAD_DAYS),
                limit,
            ),
        )
        return [dict(row) for row in cursor.fetchall()]

    return db._guarded_tx(work)
