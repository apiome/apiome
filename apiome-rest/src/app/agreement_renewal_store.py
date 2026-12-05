"""The agreement renewal store — CAG-2.3 (#6983).

Reads and writes ``apiome.agreement_renewal_config`` and ``agreement_renewal`` (V488). The rules are
:mod:`app.agreement_renewal_model`.

* **Settings** — :func:`read_renewal` answers an agreement's renewal state (its settings or the
  defaults, its dates and decision deadline, the renewal in progress, what can be done now);
  :func:`set_renewal_config` saves the settings. Turning an agreement back to ``manual`` cancels a
  scheduled auto-renewal.
* **Manual renewal** — :func:`request_renewal` copies an agreement in effect (or expired) into a
  *successor draft* for the next period — title, description, parties, terms, legal text and data
  sharing — and records a ``pending`` renewal. The successor is negotiated and signed like any draft;
  its activation marks the renewal ``renewed`` (:func:`app.agreement_store._set_status`). Deleting the
  draft deletes the pending renewal with it.
* **Opting out** — :func:`opt_out_renewal` records a provider's or consumer's opt-out of an
  auto-renewal: of the scheduled one while its window is open, or ahead of time for the current end
  date, which stops the engine from scheduling it. The agreement then ends on its end date.
* **The engine's steps** — :func:`schedule_auto_renewals` schedules the auto-renewals whose decision
  deadline has come (window: 14 days), :func:`apply_due_renewals` applies those whose window has
  closed: the agreement's next version, with identical terms and the next period's dates, and a
  ``renew`` event. A scheduled renewal of an agreement no longer in effect is ``cancelled``. Both
  cross tenants and skip rows another replica holds. :mod:`app.agreement_lifecycle` runs them.
* **History** — :func:`list_renewals` lists the renewals of an agreement, including the one it is the
  successor of.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from .agreement_lifecycle_model import IN_EFFECT_STATUSES, utc_today
from .agreement_lifecycle_store import ENGINE_ACTOR
from .agreement_model import AgreementContent
from .agreement_renewal_model import (
    DEFAULT_DECISION_DAYS,
    DEFAULT_NOTICE_DAYS,
    OPT_OUT_WINDOW_DAYS,
    RENEWABLE_STATUSES,
    RenewalConfigBody,
    RenewalOptOutBody,
    RenewalRequestBody,
    decision_deadline,
    next_period,
    opt_out_until,
)
from .agreement_store import (
    AgreementConflictError,
    ExecuteQuery,
    _cursor_query,
    _insert_agreement_row,
    _insert_event,
    _insert_version,
    _label,
    _lock,
    _user_id,
    _write_content,
    read_agreement,
)
from .consumer_contract_store import ConsumerActor

__all__ = [
    "CODE_AGREEMENT_ENDED",
    "CODE_ALREADY_OPTED_OUT",
    "CODE_NOT_AUTO_RENEWING",
    "CODE_NOT_RENEWABLE",
    "CODE_OPT_OUT_WINDOW_CLOSED",
    "CODE_PARTY_CANNOT_OPT_OUT",
    "CODE_RENEWAL_IN_PROGRESS",
    "CODE_RENEWAL_NEEDS_DATES",
    "CODE_WINDOW_TOO_SHORT",
    "AgreementRenewalError",
    "apply_due_renewals",
    "list_renewals",
    "opt_out_renewal",
    "read_renewal",
    "request_renewal",
    "schedule_auto_renewals",
    "set_renewal_config",
]

CODE_AGREEMENT_ENDED = "agreement_ended"
CODE_NOT_RENEWABLE = "agreement_not_renewable"
CODE_RENEWAL_IN_PROGRESS = "renewal_in_progress"
CODE_RENEWAL_NEEDS_DATES = "renewal_needs_dates"
CODE_WINDOW_TOO_SHORT = "opt_out_window_too_short"
CODE_NOT_AUTO_RENEWING = "not_auto_renewing"
CODE_ALREADY_OPTED_OUT = "already_opted_out"
CODE_OPT_OUT_WINDOW_CLOSED = "opt_out_window_closed"
CODE_PARTY_CANNOT_OPT_OUT = "party_cannot_opt_out"

#: The statuses whose renewal settings can still change: everything but an ended agreement.
_CONFIGURABLE_STATUSES = ("draft", "in_review", "active", "violated", "partially_active")


class AgreementRenewalError(ValueError):
    """A renewal request that cannot be carried out as sent (``422``).

    Attributes:
        code: ``party_cannot_opt_out`` (not a provider or consumer of the agreement).
        details: More for the caller, e.g. ``{"parties": [names that can opt out]}``.
    """

    def __init__(self, message: str, *, code: str, details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


# ----------------------------------------------------------------------------------------- reads

_RENEWAL_COLUMNS = """
    r.id::text AS id, r.agreement_id::text AS agreement_id, old.title AS agreement_title,
    r.new_agreement_id::text AS new_agreement_id, new.title AS new_agreement_title,
    new.status AS new_agreement_status, r.renewal_type, r.status, r.previous_end, r.old_version,
    r.new_effective_start, r.new_effective_end, r.new_version, r.opt_out_until,
    r.requested_by_label AS requested_by, r.created_at, r.renewed_at, r.ended_at,
    r.decided_by_label AS decided_by, r.opted_out_party, r.reason
"""

_RENEWAL_FROM = """
      FROM apiome.agreement_renewal r
      JOIN apiome.agreement old ON old.id = r.agreement_id AND old.tenant_id = r.tenant_id
      LEFT JOIN apiome.agreement new ON new.id = r.new_agreement_id AND new.tenant_id = r.tenant_id
"""


def _config(execute_query: ExecuteQuery, tenant_id: str, agreement_id: str) -> Dict[str, Any]:
    """The agreement's renewal settings, or the defaults (``custom: False``) when it has none."""
    rows = execute_query(
        "SELECT mode, notice_days, decision_days, updated_by_label, updated_at "
        "FROM apiome.agreement_renewal_config WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid",
        (tenant_id, agreement_id),
    )
    if not rows:
        return {
            "mode": "manual",
            "notice_days": list(DEFAULT_NOTICE_DAYS),
            "decision_days": DEFAULT_DECISION_DAYS,
            "custom": False,
            "updated_by": None,
            "updated_at": None,
        }
    row = dict(rows[0])
    return {
        "mode": row["mode"],
        "notice_days": sorted((int(day) for day in row["notice_days"] or []), reverse=True),
        "decision_days": int(row["decision_days"]),
        "custom": True,
        "updated_by": row.get("updated_by_label"),
        "updated_at": row.get("updated_at"),
    }


def _open_renewal(execute_query: ExecuteQuery, tenant_id: str, agreement_id: str) -> Optional[Dict[str, Any]]:
    """The agreement's renewal in progress (``scheduled`` or ``pending``), if any."""
    rows = execute_query(
        f"SELECT {_RENEWAL_COLUMNS} {_RENEWAL_FROM} "
        "WHERE r.tenant_id = %s::uuid AND r.agreement_id = %s::uuid AND r.status IN ('scheduled', 'pending')",
        (tenant_id, agreement_id),
    )
    return dict(rows[0]) if rows else None


def _decision_for_end(
    execute_query: ExecuteQuery, tenant_id: str, agreement_id: str, end: Optional[date]
) -> Optional[Dict[str, Any]]:
    """The renewal that already decided the current end date: a renewal done or an opt-out, if any."""
    if end is None:
        return None
    rows = execute_query(
        f"SELECT {_RENEWAL_COLUMNS} {_RENEWAL_FROM} "
        "WHERE r.tenant_id = %s::uuid AND r.agreement_id = %s::uuid AND r.previous_end = %s "
        "AND r.status IN ('renewed', 'opted_out') ORDER BY r.created_at DESC, r.id DESC LIMIT 1",
        (tenant_id, agreement_id, end),
    )
    return dict(rows[0]) if rows else None


def _predecessor(execute_query: ExecuteQuery, tenant_id: str, agreement_id: str) -> Optional[Dict[str, Any]]:
    """The renewal this agreement is the successor of, if it was drafted by one."""
    rows = execute_query(
        f"SELECT {_RENEWAL_COLUMNS} {_RENEWAL_FROM} WHERE r.tenant_id = %s::uuid AND r.new_agreement_id = %s::uuid",
        (tenant_id, agreement_id),
    )
    return dict(rows[0]) if rows else None


def _period(agreement: Dict[str, Any]) -> Optional[Tuple[date, date]]:
    """The period after the agreement's current one, or ``None`` when it lacks a start or an end."""
    start, end = agreement.get("effective_start"), agreement.get("effective_end")
    if start is None or end is None:
        return None
    return next_period(start, end)


def _party_names(agreement: Dict[str, Any]) -> List[str]:
    """The providers and consumers of an agreement — the parties that can opt out of its renewal."""
    return [
        str(party.get("name"))
        for party in agreement.get("parties") or []
        if party.get("role") in ("provider", "consumer") and party.get("name")
    ]


def read_renewal(
    execute_query: ExecuteQuery, tenant_id: str, agreement_id: str, *, today: Optional[date] = None
) -> Dict[str, Any]:
    """An agreement's renewal state: settings, dates, the renewal in progress and what can be done.

    Args:
        execute_query: ``db.execute_query`` or a transaction twin.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        today: The day the state is judged on; the current UTC day when left out.

    Returns:
        ``{agreement_id, title, status, version, mode, notice_days, decision_days, custom, updated_by,
        updated_at, effective_start, effective_end, days_left, decision_deadline, next_period,
        opt_out_window_days, current, decided, renewed_from, opt_out_parties, can_configure,
        can_renew, can_opt_out}`` — ``current`` is the renewal in progress, ``decided`` the renewal
        done or opt-out of the current end date, ``renewed_from`` the renewal this agreement is the
        successor of; ``can_*`` say which actions the agreement's state allows now.

    Raises:
        AgreementNotFoundError: No such agreement in this workspace.
    """
    today = today or utc_today()
    agreement = read_agreement(execute_query, tenant_id, agreement_id)
    config = _config(execute_query, tenant_id, agreement_id)
    current = _open_renewal(execute_query, tenant_id, agreement_id)
    end = agreement.get("effective_end")
    decided = _decision_for_end(execute_query, tenant_id, agreement_id, end)
    period = _period(agreement)
    status = agreement["status"]
    in_effect = status in IN_EFFECT_STATUSES
    scheduled_open = bool(
        current
        and current["status"] == "scheduled"
        and current["opt_out_until"] is not None
        and today <= current["opt_out_until"]
    )
    can_opt_out = scheduled_open or (
        in_effect
        and config["mode"] == "auto"
        and end is not None
        and today <= end
        and current is None
        and decided is None
    )
    return {
        "agreement_id": agreement["id"],
        "title": agreement["title"],
        "status": status,
        "version": agreement["version"],
        **config,
        "effective_start": agreement.get("effective_start"),
        "effective_end": end,
        "days_left": (end - today).days if end is not None else None,
        "decision_deadline": decision_deadline(end, config["decision_days"]),
        "next_period": {"start": period[0], "end": period[1]} if period else None,
        "opt_out_window_days": OPT_OUT_WINDOW_DAYS,
        "current": current,
        "decided": decided,
        "renewed_from": _predecessor(execute_query, tenant_id, agreement_id),
        "opt_out_parties": _party_names(agreement),
        "can_configure": status in _CONFIGURABLE_STATUSES,
        "can_renew": status in RENEWABLE_STATUSES and current is None,
        "can_opt_out": bool(can_opt_out),
    }


def list_renewals(
    execute_query: ExecuteQuery,
    tenant_id: str,
    agreement_id: str,
    *,
    limit: int,
    after: Optional[Tuple[Any, str]] = None,
) -> List[Dict[str, Any]]:
    """One page of an agreement's renewal history, newest first.

    The history holds the agreement's own renewals and the renewal it is the successor of, so a
    chain of renewals can be followed both ways.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        limit: How many rows to read.
        after: ``(created_at, id)`` of the previous page's last renewal.

    Returns:
        Renewal rows (see :data:`_RENEWAL_COLUMNS`).

    Raises:
        AgreementNotFoundError: No such agreement.
    """
    read_agreement(execute_query, tenant_id, agreement_id)
    clauses = "r.tenant_id = %s::uuid AND (r.agreement_id = %s::uuid OR r.new_agreement_id = %s::uuid)"
    params: List[Any] = [tenant_id, agreement_id, agreement_id]
    if after is not None:
        clauses += " AND (r.created_at, r.id) < (%s, %s::uuid)"
        params.extend(after)
    params.append(limit)
    rows = execute_query(
        f"SELECT {_RENEWAL_COLUMNS} {_RENEWAL_FROM} WHERE {clauses} ORDER BY r.created_at DESC, r.id DESC LIMIT %s",
        tuple(params),
    )
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------------------- writes


def _end_renewal(
    cursor: Any, renewal_id: str, status: str, actor: ConsumerActor, reason: Optional[str], party: Optional[str] = None
) -> None:
    """Close a renewal in progress as ``opted_out`` or ``cancelled``."""
    cursor.execute(
        """
        UPDATE apiome.agreement_renewal
           SET status = %s, ended_at = CURRENT_TIMESTAMP, decided_by = %s::uuid, decided_by_label = %s,
               opted_out_party = %s, reason = COALESCE(%s, reason)
         WHERE id = %s::uuid
        """,
        (status, _user_id(actor), _label(actor), party, reason, renewal_id),
    )


def set_renewal_config(
    db: Any,
    tenant_id: str,
    agreement_id: str,
    body: RenewalConfigBody,
    *,
    actor: ConsumerActor,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """Save how an agreement renews.

    ``auto`` needs both dates (the next period is the same length) and, for an agreement in effect
    whose renewal is not scheduled yet, at least :data:`OPT_OUT_WINDOW_DAYS` days left so the parties
    get their whole opt-out window. Switching to ``manual`` cancels a scheduled auto-renewal.

    Args:
        db: The database (``_guarded_tx``).
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        body: The settings.
        actor: Who saves them.
        today: The current day; the UTC day when left out.

    Returns:
        The renewal state after the change (:func:`read_renewal`).

    Raises:
        AgreementNotFoundError: No such agreement.
        AgreementConflictError: The agreement has ended (``agreement_ended``), ``auto`` without both
            dates (``renewal_needs_dates``) or with fewer than 14 days left (``opt_out_window_too_short``).
    """
    today = today or utc_today()

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        status = locked["status"]
        if status not in _CONFIGURABLE_STATUSES:
            raise AgreementConflictError(
                f"The renewal of an agreement that is {status} cannot be changed.",
                code=CODE_AGREEMENT_ENDED,
                status=status,
            )
        query = _cursor_query(cursor)
        agreement = read_agreement(query, tenant_id, agreement_id)
        current = _open_renewal(query, tenant_id, agreement_id)
        end = agreement.get("effective_end")
        if body.mode == "auto":
            if agreement.get("effective_start") is None or end is None:
                raise AgreementConflictError(
                    "Auto-renewal needs a start and an end date: the next period is as long as this one.",
                    code=CODE_RENEWAL_NEEDS_DATES,
                    status=status,
                )
            scheduled = current is not None and current["status"] == "scheduled"
            if status in IN_EFFECT_STATUSES and not scheduled and (end - today).days < OPT_OUT_WINDOW_DAYS:
                raise AgreementConflictError(
                    f"The agreement ends in fewer than {OPT_OUT_WINDOW_DAYS} days: there is no time left for the "
                    "parties' opt-out window. Renew it manually instead.",
                    code=CODE_WINDOW_TOO_SHORT,
                    status=status,
                )
        elif current is not None and current["status"] == "scheduled":
            _end_renewal(cursor, current["id"], "cancelled", actor, "Renewal was set to manual.")
        cursor.execute(
            """
            INSERT INTO apiome.agreement_renewal_config
              (agreement_id, tenant_id, mode, notice_days, decision_days, updated_by, updated_by_label, updated_at)
            VALUES (%s::uuid, %s::uuid, %s, %s::int[], %s, %s::uuid, %s, CURRENT_TIMESTAMP)
            ON CONFLICT (agreement_id) DO UPDATE
               SET mode = EXCLUDED.mode, notice_days = EXCLUDED.notice_days,
                   decision_days = EXCLUDED.decision_days, updated_by = EXCLUDED.updated_by,
                   updated_by_label = EXCLUDED.updated_by_label, updated_at = CURRENT_TIMESTAMP
            """,
            (
                agreement_id,
                tenant_id,
                body.mode,
                list(body.notice_days),
                body.decision_days,
                _user_id(actor),
                _label(actor),
            ),
        )
        return read_renewal(query, tenant_id, agreement_id, today=today)

    return db._guarded_tx(work)


def _successor_content(agreement: Dict[str, Any]) -> AgreementContent:
    """The content of a manual renewal's successor draft: the agreement, moved to the next period.

    Terms keep their ids, so comments and breaches of the successor name the same clauses. The
    renewal date, if the agreement had one, moves by as many days as the end date does.
    """
    period = _period(agreement)
    renewal_date = agreement.get("renewal_date")
    if period and renewal_date is not None:
        renewal_date = renewal_date + (period[1] - agreement["effective_end"])
    return AgreementContent.model_validate(
        {
            "title": agreement["title"],
            "description": agreement.get("description"),
            "parties": agreement.get("parties") or [],
            "terms": agreement.get("terms") or [],
            "effective_start": period[0] if period else None,
            "effective_end": period[1] if period else None,
            "renewal_date": renewal_date if period else None,
            "legal_text": agreement.get("legal_text"),
        }
    )


def _copy_data_sharing(cursor: Any, tenant_id: str, source_id: str, target_id: str) -> None:
    """Copy an agreement's data-sharing elements onto another (a renewal's successor draft)."""
    cursor.execute(
        """
        INSERT INTO apiome.agreement_data_sharing
          (tenant_id, agreement_id, position, class_schema_id, project_slug, version_label, class_name,
           included_properties, access_level, handling_requirements, usage_limits)
        SELECT tenant_id, %s::uuid, position, class_schema_id, project_slug, version_label, class_name,
               included_properties, access_level, handling_requirements, usage_limits
          FROM apiome.agreement_data_sharing
         WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid
         ORDER BY position
        """,
        (target_id, tenant_id, source_id),
    )


def request_renewal(
    db: Any,
    tenant_id: str,
    agreement_id: str,
    body: RenewalRequestBody,
    *,
    actor: ConsumerActor,
) -> Dict[str, Any]:
    """Renew an agreement manually: a successor draft for the next period, and a ``pending`` renewal.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        agreement_id: The agreement to renew (in effect or expired).
        body: Why, kept on the renewal and the successor's ``create`` event.
        actor: Who renews it.

    Returns:
        ``{"renewal": the renewal row, "agreement": the successor draft}``.

    Raises:
        AgreementNotFoundError: No such agreement.
        AgreementConflictError: It is not in effect or expired (``agreement_not_renewable``), or a
            renewal is already in progress (``renewal_in_progress``, with ``renewal_id``).
    """

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        status = locked["status"]
        if status not in RENEWABLE_STATUSES:
            raise AgreementConflictError(
                f"Only an agreement in effect or expired can be renewed; this one is {status}.",
                code=CODE_NOT_RENEWABLE,
                status=status,
            )
        query = _cursor_query(cursor)
        current = _open_renewal(query, tenant_id, agreement_id)
        if current is not None:
            raise AgreementConflictError(
                f"A renewal of this agreement is already {current['status']}.",
                code=CODE_RENEWAL_IN_PROGRESS,
                status=status,
                details={"renewal_id": current["id"], "renewal_status": current["status"]},
            )
        agreement = read_agreement(query, tenant_id, agreement_id)
        content = _successor_content(agreement)
        successor_id = _insert_agreement_row(cursor, tenant_id, content, actor)
        _copy_data_sharing(cursor, tenant_id, agreement_id, successor_id)
        _insert_version(cursor, tenant_id, successor_id, 1, content, actor)
        why = f"Renewal of {agreement['title']} (version {agreement['version']})."
        if body.reason:
            why = f"{why} {body.reason}"
        _insert_event(cursor, tenant_id, successor_id, "create", None, "draft", 1, actor, why[:1000])
        cursor.execute(
            """
            INSERT INTO apiome.agreement_renewal
              (tenant_id, agreement_id, new_agreement_id, renewal_type, status, previous_end, old_version,
               new_effective_start, new_effective_end, requested_by, requested_by_label, reason)
            VALUES (%s::uuid, %s::uuid, %s::uuid, 'manual', 'pending', %s, %s, %s, %s, %s::uuid, %s, %s)
            RETURNING id::text AS id
            """,
            (
                tenant_id,
                agreement_id,
                successor_id,
                agreement.get("effective_end"),
                int(agreement["version"]),
                content.effective_start,
                content.effective_end,
                _user_id(actor),
                _label(actor),
                body.reason,
            ),
        )
        renewal_id = dict(cursor.fetchone())["id"]
        renewal = query(f"SELECT {_RENEWAL_COLUMNS} {_RENEWAL_FROM} WHERE r.id = %s::uuid", (renewal_id,))[0]
        return {"renewal": dict(renewal), "agreement": read_agreement(query, tenant_id, successor_id)}

    return db._guarded_tx(work)


def opt_out_renewal(
    db: Any,
    tenant_id: str,
    agreement_id: str,
    body: RenewalOptOutBody,
    *,
    actor: ConsumerActor,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """Record a party's opt-out of an agreement's auto-renewal; the agreement then ends on its end date.

    While a renewal is scheduled the opt-out closes it (``opted_out``) — up to and including its
    ``opt_out_until``. Before one is scheduled, an agreement set to ``auto`` takes the opt-out for its
    current end date, so the engine never schedules it.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        body: The party opting out and why.
        actor: Who records it.
        today: The current day; the UTC day when left out.

    Returns:
        ``{"state": the renewal state after it, "renewal": the opted-out renewal}``.

    Raises:
        AgreementNotFoundError: No such agreement.
        AgreementRenewalError: The party is not a provider or consumer of the agreement
            (``party_cannot_opt_out``).
        AgreementConflictError: The agreement does not renew on its own (``not_auto_renewing``), the
            window has closed (``opt_out_window_closed``) or the end date was already opted out of
            (``already_opted_out``).
    """
    today = today or utc_today()

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        status = locked["status"]
        query = _cursor_query(cursor)
        agreement = read_agreement(query, tenant_id, agreement_id)
        names = _party_names(agreement)
        party = next((name for name in names if name.casefold() == body.party.casefold()), None)
        if party is None:
            raise AgreementRenewalError(
                f"{body.party} is not a provider or consumer of this agreement.",
                code=CODE_PARTY_CANNOT_OPT_OUT,
                details={"parties": names},
            )
        current = _open_renewal(query, tenant_id, agreement_id)
        reason = body.reason or f"{party} opted out of the renewal."
        if current is not None and current["status"] == "scheduled":
            if today > current["opt_out_until"]:
                raise AgreementConflictError(
                    f"The opt-out window closed on {current['opt_out_until'].isoformat()}.",
                    code=CODE_OPT_OUT_WINDOW_CLOSED,
                    status=status,
                )
            renewal_id = current["id"]
            _end_renewal(cursor, renewal_id, "opted_out", actor, reason, party)
        else:
            end = agreement.get("effective_end")
            config = _config(query, tenant_id, agreement_id)
            if status not in IN_EFFECT_STATUSES or config["mode"] != "auto" or end is None or today > end:
                raise AgreementConflictError(
                    "This agreement does not renew on its own: there is no auto-renewal to opt out of.",
                    code=CODE_NOT_AUTO_RENEWING,
                    status=status,
                )
            cursor.execute(
                """
                INSERT INTO apiome.agreement_renewal
                  (tenant_id, agreement_id, renewal_type, status, previous_end, old_version, opt_out_until,
                   requested_by, requested_by_label, ended_at, decided_by, decided_by_label, opted_out_party, reason)
                VALUES (%s::uuid, %s::uuid, 'auto', 'opted_out', %s, %s, %s, %s::uuid, %s, CURRENT_TIMESTAMP,
                        %s::uuid, %s, %s, %s)
                ON CONFLICT (agreement_id, previous_end) WHERE renewal_type = 'auto' DO NOTHING
                RETURNING id::text AS id
                """,
                (
                    tenant_id,
                    agreement_id,
                    end,
                    int(agreement["version"]),
                    today,
                    _user_id(actor),
                    _label(actor),
                    _user_id(actor),
                    _label(actor),
                    party,
                    reason,
                ),
            )
            inserted = cursor.fetchone()
            if inserted is None:
                raise AgreementConflictError(
                    f"The renewal for the end date {end.isoformat()} was already decided.",
                    code=CODE_ALREADY_OPTED_OUT,
                    status=status,
                )
            renewal_id = dict(inserted)["id"]
        _insert_event(
            cursor, tenant_id, agreement_id, "opt_out", status, status, int(agreement["version"]), actor, reason, party
        )
        renewal = query(f"SELECT {_RENEWAL_COLUMNS} {_RENEWAL_FROM} WHERE r.id = %s::uuid", (renewal_id,))[0]
        return {"state": read_renewal(query, tenant_id, agreement_id, today=today), "renewal": dict(renewal)}

    return db._guarded_tx(work)


# ------------------------------------------------------------------------------ the engine's steps


def schedule_auto_renewals(db: Any, *, today: date, limit: int) -> List[Dict[str, Any]]:
    """Schedule the auto-renewals whose decision deadline has come, for every workspace.

    An agreement in effect set to ``auto``, with both dates, whose ``effective_end - decision_days``
    is today or earlier and whose end has not passed, gets a ``scheduled`` renewal for its current end
    date — once (V488 rule 3; an opt-out ahead of time counts) — with the next period and an opt-out
    window of 14 days (never past the end date). A manual renewal in progress, or one already done for
    this end date, stops it.

    Args:
        db: The database.
        today: The current day (UTC).
        limit: The most renewals to schedule in this call.

    Returns:
        ``{id, renewal_id, tenant_id, title, effective_end, new_effective_start, new_effective_end,
        opt_out_until}`` per renewal scheduled — the participants are emailed about each.
    """

    def work(cursor: Any) -> List[Dict[str, Any]]:
        cursor.execute(
            """
            SELECT a.id::text AS id, a.tenant_id::text AS tenant_id, a.title, a.current_version,
                   a.effective_start, a.effective_end
              FROM apiome.agreement a
              JOIN apiome.agreement_renewal_config c ON c.agreement_id = a.id AND c.mode = 'auto'
             WHERE a.status = ANY(%s::text[])
               AND a.effective_start IS NOT NULL AND a.effective_end IS NOT NULL
               AND a.effective_end >= %s::date
               AND a.effective_end - c.decision_days <= %s::date
               AND NOT EXISTS (SELECT 1 FROM apiome.agreement_renewal r
                                WHERE r.agreement_id = a.id
                                  AND (r.status IN ('scheduled', 'pending')
                                       OR (r.previous_end = a.effective_end
                                           AND (r.renewal_type = 'auto' OR r.status = 'renewed'))))
             ORDER BY a.effective_end, a.id
             LIMIT %s
               FOR UPDATE OF a SKIP LOCKED
            """,
            (list(IN_EFFECT_STATUSES), today, today, limit),
        )
        scheduled: List[Dict[str, Any]] = []
        for row in [dict(found) for found in cursor.fetchall()]:
            new_start, new_end = next_period(row["effective_start"], row["effective_end"])
            until = opt_out_until(today, row["effective_end"])
            cursor.execute(
                """
                INSERT INTO apiome.agreement_renewal
                  (tenant_id, agreement_id, renewal_type, status, previous_end, old_version,
                   new_effective_start, new_effective_end, opt_out_until, requested_by_label)
                VALUES (%s::uuid, %s::uuid, 'auto', 'scheduled', %s, %s, %s, %s, %s, %s)
                ON CONFLICT DO NOTHING
                RETURNING id::text AS id
                """,
                (
                    row["tenant_id"],
                    row["id"],
                    row["effective_end"],
                    int(row["current_version"]),
                    new_start,
                    new_end,
                    until,
                    ENGINE_ACTOR.label,
                ),
            )
            inserted = cursor.fetchone()
            if inserted is None:
                continue
            scheduled.append(
                {
                    "id": row["id"],
                    "renewal_id": dict(inserted)["id"],
                    "tenant_id": row["tenant_id"],
                    "title": row["title"],
                    "effective_end": row["effective_end"],
                    "new_effective_start": new_start,
                    "new_effective_end": new_end,
                    "opt_out_until": until,
                }
            )
        return scheduled

    return db._guarded_tx(work)


def apply_due_renewals(db: Any, *, today: date, limit: int) -> List[Dict[str, Any]]:
    """Apply the scheduled auto-renewals whose opt-out window has closed, for every workspace.

    The agreement gets its next version: identical title, description, parties, terms, legal text and
    data sharing, with the next period's dates (and its renewal date, if any, moved by as many days
    as the end); a ``renew`` event records it, and the renewal becomes ``renewed``. A scheduled
    renewal whose agreement is no longer in effect, or whose end date was changed, is ``cancelled``.

    Args:
        db: The database.
        today: The current day (UTC); a window closes after its ``opt_out_until`` day.
        limit: The most renewals to handle in this call.

    Returns:
        ``{id, renewal_id, tenant_id, title, outcome, effective_end, new_effective_start,
        new_effective_end, version}`` per renewal handled — ``outcome`` is ``renewed`` or ``cancelled``.
    """

    def work(cursor: Any) -> List[Dict[str, Any]]:
        cursor.execute(
            """
            SELECT r.id::text AS renewal_id, r.agreement_id::text AS id, r.tenant_id::text AS tenant_id,
                   r.previous_end, r.new_effective_start, r.new_effective_end, r.opt_out_until
              FROM apiome.agreement_renewal r
              JOIN apiome.agreement a ON a.id = r.agreement_id AND a.tenant_id = r.tenant_id
             WHERE r.status = 'scheduled'
               AND (r.opt_out_until < %s::date OR a.status <> ALL(%s::text[]))
             ORDER BY r.opt_out_until, r.id
             LIMIT %s
               FOR UPDATE OF r, a SKIP LOCKED
            """,
            (today, list(IN_EFFECT_STATUSES), limit),
        )
        handled: List[Dict[str, Any]] = []
        for row in [dict(found) for found in cursor.fetchall()]:
            query = _cursor_query(cursor)
            agreement = read_agreement(query, row["tenant_id"], row["id"])
            status = agreement["status"]
            outcome = {
                "id": row["id"],
                "renewal_id": row["renewal_id"],
                "tenant_id": row["tenant_id"],
                "title": agreement["title"],
                "effective_end": row["previous_end"],
                "new_effective_start": row["new_effective_start"],
                "new_effective_end": row["new_effective_end"],
            }
            if status not in IN_EFFECT_STATUSES or agreement.get("effective_end") != row["previous_end"]:
                why = (
                    f"The agreement is {status}."
                    if status not in IN_EFFECT_STATUSES
                    else "The agreement's end date changed."
                )
                _end_renewal(cursor, row["renewal_id"], "cancelled", ENGINE_ACTOR, why)
                handled.append({**outcome, "outcome": "cancelled", "version": int(agreement["version"])})
                continue
            renewal_date = agreement.get("renewal_date")
            if renewal_date is not None:
                renewal_date = renewal_date + (row["new_effective_end"] - row["previous_end"])
            content = AgreementContent.model_validate(
                {
                    "title": agreement["title"],
                    "description": agreement.get("description"),
                    "parties": agreement.get("parties") or [],
                    "terms": agreement.get("terms") or [],
                    "effective_start": row["new_effective_start"],
                    "effective_end": row["new_effective_end"],
                    "renewal_date": renewal_date,
                    "legal_text": agreement.get("legal_text"),
                }
            )
            number = int(agreement["version"]) + 1
            _write_content(cursor, row["tenant_id"], row["id"], number, content, ENGINE_ACTOR)
            period = f"{row['new_effective_start'].isoformat()} – {row['new_effective_end'].isoformat()}"
            _insert_event(
                cursor,
                row["tenant_id"],
                row["id"],
                "renew",
                status,
                status,
                number,
                ENGINE_ACTOR,
                f"Renewed automatically with identical terms for {period}.",
            )
            cursor.execute(
                """
                UPDATE apiome.agreement_renewal
                   SET status = 'renewed', renewed_at = CURRENT_TIMESTAMP, new_version = %s, decided_by_label = %s
                 WHERE id = %s::uuid
                """,
                (number, ENGINE_ACTOR.label, row["renewal_id"]),
            )
            handled.append({**outcome, "outcome": "renewed", "version": number})
        return handled

    return db._guarded_tx(work)
