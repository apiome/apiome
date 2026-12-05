"""The data usage store — CAG-2.4 (#6984).

Reads and writes ``apiome.agreement_usage_event``, ``agreement_usage_alert`` and
``agreement_usage_config`` (V489): an agreement's reported access log, the levels each day's use
reached and how long the log is kept (:mod:`app.agreement_usage_model`).

* **Reporting** (:func:`report_usage`) — an agreement in effect (``active`` / ``violated``;
  ``agreement_not_in_effect`` otherwise) takes a batch of access events for classes its data sharing
  names (``unknown_shared_class`` otherwise). In the same transaction each touched day, class and
  access type is evaluated: the first time a day's use reaches yellow or red an alert is claimed,
  and reaching red opens a breach of the data-sharing clause unless one is already open for that
  class — which moves an active agreement to ``violated`` (:func:`app.agreement_lifecycle_store.reconcile_compliance`).
  The agreement row is locked for the batch, so concurrent reports of one agreement claim each alert
  once.
* **Reading** — :func:`usage_summary` (daily totals per class and type against the limits),
  :func:`usage_compliance` (the overall level and each deviation), :func:`list_usage_events` (the
  access log, filtered and paged) and :func:`read_usage_settings`.
* **Retention** — :func:`save_usage_settings` sets ``archive_days``; the lifecycle engine's
  :func:`purge_expired_usage` deletes the log and alerts of agreements that ended more than
  ``archive_days`` ago. It crosses tenants on purpose and takes a bounded batch.

Reads take ``execute_query`` (``db.execute_query`` or a transaction twin); writes take ``db``.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from .agreement_data_sharing_model import usage_limits_of
from .agreement_lifecycle_store import CODE_NOT_IN_EFFECT, CODE_OCCURRED_IN_FUTURE, reconcile_compliance
from .agreement_store import (
    AgreementConflictError,
    ExecuteQuery,
    _cursor_query,
    _label,
    _lock,
    _user_id,
    read_agreement,
)
from .agreement_usage_model import (
    ACCESS_TYPES,
    ALERT_LEVELS,
    DEFAULT_ARCHIVE_DAYS,
    EXCEEDED_PERCENT,
    USAGE_OPEN_STATUSES,
    WARNING_PERCENT,
    AgreementUsageEventsBody,
    AgreementUsageSettingsBody,
    breach_term_id,
    daily_series,
    effective_limit,
    permitted_types,
    retained_until,
    usage_level,
    usage_percent,
    worst_level,
)
from .consumer_contract_store import ConsumerActor
from .revision_deprecation import is_uuid_string

__all__ = [
    "CODE_UNKNOWN_SHARED_CLASS",
    "MAX_DEVIATIONS",
    "AgreementUsageError",
    "list_usage_events",
    "purge_expired_usage",
    "read_usage_settings",
    "report_usage",
    "save_usage_settings",
    "usage_compliance",
    "usage_summary",
]

CODE_UNKNOWN_SHARED_CLASS = "unknown_shared_class"

#: The most deviations one compliance read lists (the newest first).
MAX_DEVIATIONS = 500

#: How far ahead of the server clock an ``occurred_at`` may be (clock skew).
_FUTURE_SLACK = timedelta(minutes=5)


class AgreementUsageError(ValueError):
    """A usage report that cannot be recorded as sent (answered as ``422``).

    Attributes:
        code: ``unknown_shared_class`` or ``occurred_in_future``.
        details: More for the caller, e.g. ``{"ids": [...]}``.
    """

    def __init__(self, message: str, *, code: str, details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


def _now() -> datetime:
    """The current time in UTC."""
    return datetime.now(timezone.utc)


def _utc(value: Optional[datetime]) -> Optional[datetime]:
    """A time with its zone (a naive time is taken as UTC)."""
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------------------------- elements


def _shared_classes(execute_query: ExecuteQuery, tenant_id: str, agreement_id: str) -> List[Dict[str, Any]]:
    """The classes an agreement's data sharing names, in order, with what each permits and its limits.

    Returns:
        ``{class_schema_id, project_slug, version_label, class_name, access_level, permitted_types,
        usage_limits, limits}`` per element with a class schema id; ``limits`` is
        :func:`~app.agreement_usage_model.effective_limit` per access type.
    """
    rows = execute_query(
        """
        SELECT class_schema_id::text AS class_schema_id, project_slug, version_label, class_name,
               access_level, handling_requirements, usage_limits
          FROM apiome.agreement_data_sharing
         WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid AND class_schema_id IS NOT NULL
         ORDER BY position
        """,
        (tenant_id, agreement_id),
    )
    classes = []
    for row in rows:
        handling = dict(row.get("handling_requirements") or {})
        limits = usage_limits_of(row.get("usage_limits"))
        classes.append(
            {
                "class_schema_id": str(row["class_schema_id"]).lower(),
                "project_slug": row["project_slug"],
                "version_label": row["version_label"],
                "class_name": row["class_name"],
                "access_level": row["access_level"],
                "permitted_types": list(permitted_types(row["access_level"], handling)),
                "usage_limits": limits,
                "limits": {kind: effective_limit(kind, row["access_level"], handling, limits) for kind in ACCESS_TYPES},
            }
        )
    return classes


def _day_totals(
    execute_query: ExecuteQuery,
    tenant_id: str,
    agreement_id: str,
    since: date,
    until: date,
    *,
    class_schema_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """``{class_schema_id, access_type, day, used}`` per UTC day of the range with any use."""
    clauses = "tenant_id = %s::uuid AND agreement_id = %s::uuid AND occurred_at >= %s AND occurred_at < %s"
    params: List[Any] = [tenant_id, agreement_id, _day_start(since), _day_start(until + timedelta(days=1))]
    if class_schema_id:
        clauses += " AND class_schema_id = %s::uuid"
        params.append(class_schema_id)
    rows = execute_query(
        f"""
        SELECT class_schema_id::text AS class_schema_id, access_type,
               (occurred_at AT TIME ZONE 'UTC')::date AS day, sum(quantity)::bigint AS used
          FROM apiome.agreement_usage_event
         WHERE {clauses}
         GROUP BY 1, 2, 3
        """,
        tuple(params),
    )
    return [dict(row, class_schema_id=str(row["class_schema_id"]).lower()) for row in rows]


def _day_start(day: date) -> datetime:
    """Midnight UTC at the start of a day."""
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


# ----------------------------------------------------------------------------------------- reads


def _evaluate(classes: List[Dict[str, Any]], totals: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every (day, class, access type) with use, with its limit, percent and level, newest day first."""
    by_id = {item["class_schema_id"]: item for item in classes}
    out = []
    for row in totals:
        shared = by_id.get(row["class_schema_id"])
        if shared is None:
            continue
        limit = shared["limits"][row["access_type"]]
        used = int(row["used"] or 0)
        out.append(
            {
                "day": row["day"],
                "class_schema_id": shared["class_schema_id"],
                "class_name": shared["class_name"],
                "access_type": row["access_type"],
                "used": used,
                "limit": limit,
                "percent": usage_percent(used, limit),
                "permitted": row["access_type"] in shared["permitted_types"],
                "level": usage_level(used, limit),
            }
        )
    out.sort(key=lambda item: (item["day"], item["class_name"], ACCESS_TYPES.index(item["access_type"])))
    out.reverse()
    return out


def _thresholds() -> Dict[str, int]:
    """The percentages the levels start at."""
    return {"warning_percent": WARNING_PERCENT, "exceeded_percent": EXCEEDED_PERCENT}


def usage_summary(
    execute_query: ExecuteQuery,
    tenant_id: str,
    agreement_id: str,
    *,
    since: date,
    until: date,
    class_schema_id: Optional[str] = None,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """An agreement's usage against its limits, per shared class and day.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        since: The first day of the range (inclusive).
        until: The last day of the range (inclusive).
        class_schema_id: Keep only this shared class.
        today: The current UTC day (tests).

    Returns:
        ``{agreement_id, agreement_status, from, to, status, thresholds, totals, classes, parties}``:
        ``status`` is the worst level of any day in the range; per class its address, access level,
        ``permitted_types``, ``usage_limits``, the effective ``limits`` per type, a ``series`` of
        ``{day, read, write, export}`` for every day of the range, ``totals`` and ``peaks`` per type,
        ``levels`` per type (the worst day) and its ``status``; ``parties`` names everyone in the log.

    Raises:
        AgreementNotFoundError: No such agreement.
    """
    agreement = read_agreement(execute_query, tenant_id, agreement_id)
    wanted = class_schema_id.strip().lower() if class_schema_id else None
    classes = [
        item
        for item in _shared_classes(execute_query, tenant_id, agreement_id)
        if wanted is None or item["class_schema_id"] == wanted
    ]
    totals = (
        _day_totals(execute_query, tenant_id, agreement_id, since, until, class_schema_id=wanted)
        if wanted is None or is_uuid_string(wanted)
        else []
    )
    evaluated = _evaluate(classes, totals)
    out_classes = []
    for item in classes:
        rows = [row for row in totals if row["class_schema_id"] == item["class_schema_id"]]
        series = daily_series(rows, since, until)
        mine = [row for row in evaluated if row["class_schema_id"] == item["class_schema_id"]]
        levels = {
            kind: worst_level(row["level"] for row in mine if row["access_type"] == kind) for kind in ACCESS_TYPES
        }
        out_classes.append(
            {
                **{key: item[key] for key in ("class_schema_id", "project_slug", "version_label", "class_name")},
                "access_level": item["access_level"],
                "permitted_types": item["permitted_types"],
                "usage_limits": item["usage_limits"],
                "limits": item["limits"],
                "series": series,
                "totals": {kind: sum(point[kind] for point in series) for kind in ACCESS_TYPES},
                "peaks": {kind: max((point[kind] for point in series), default=0) for kind in ACCESS_TYPES},
                "levels": levels,
                "status": worst_level(levels.values()),
            }
        )
    parties = execute_query(
        "SELECT DISTINCT party FROM apiome.agreement_usage_event "
        "WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid ORDER BY party LIMIT 200",
        (tenant_id, agreement_id),
    )
    return {
        "agreement_id": agreement["id"],
        "agreement_status": agreement["status"],
        "accepts_usage": agreement["status"] in USAGE_OPEN_STATUSES,
        "from": since,
        "to": until,
        "as_of": today or _now().date(),
        "status": worst_level(item["status"] for item in out_classes),
        "thresholds": _thresholds(),
        "totals": {kind: sum(item["totals"][kind] for item in out_classes) for kind in ACCESS_TYPES},
        "classes": out_classes,
        "parties": [row["party"] for row in parties],
    }


def usage_compliance(
    execute_query: ExecuteQuery,
    tenant_id: str,
    agreement_id: str,
    *,
    since: date,
    until: date,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """An agreement's usage compliance: its level and every deviation in a range.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        since: The first day of the range (inclusive).
        until: The last day of the range (inclusive).
        today: The current UTC day (tests).

    Returns:
        ``{agreement_id, agreement_status, from, to, as_of, status, today_status, thresholds, counts,
        open_usage_breaches, deviations, truncated}``: ``status`` is the worst level in the range,
        ``today_status`` today's; each deviation is one day, class and access type at yellow or red
        (``{day, class_schema_id, class_name, access_type, used, limit, percent, permitted, level}``),
        newest first, at most :data:`MAX_DEVIATIONS`.

    Raises:
        AgreementNotFoundError: No such agreement.
    """
    agreement = read_agreement(execute_query, tenant_id, agreement_id)
    today = today or _now().date()
    classes = _shared_classes(execute_query, tenant_id, agreement_id)
    evaluated = _evaluate(classes, _day_totals(execute_query, tenant_id, agreement_id, since, until))
    deviations = [row for row in evaluated if row["level"] != "green"]
    open_rows = execute_query(
        "SELECT count(*) AS open FROM apiome.agreement_breach "
        "WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid AND resolved_at IS NULL AND term_id LIKE %s",
        (tenant_id, agreement_id, "data-sharing/%"),
    )
    return {
        "agreement_id": agreement["id"],
        "agreement_status": agreement["status"],
        "from": since,
        "to": until,
        "as_of": today,
        "status": worst_level(row["level"] for row in deviations),
        "today_status": worst_level(row["level"] for row in deviations if row["day"] == today),
        "thresholds": _thresholds(),
        "counts": {
            "yellow": sum(1 for row in deviations if row["level"] == "yellow"),
            "red": sum(1 for row in deviations if row["level"] == "red"),
        },
        "open_usage_breaches": int(open_rows[0]["open"]) if open_rows else 0,
        "deviations": deviations[:MAX_DEVIATIONS],
        "truncated": len(deviations) > MAX_DEVIATIONS,
    }


_EVENT_COLUMNS = """
    e.id::text AS id, e.class_schema_id::text AS class_schema_id, e.class_name, e.access_type, e.party,
    e.quantity, e.detail, e.external_id, e.occurred_at, e.reported_by_label AS reported_by, e.reported_at
"""


def list_usage_events(
    execute_query: ExecuteQuery,
    tenant_id: str,
    agreement_id: str,
    *,
    since: Optional[date] = None,
    until: Optional[date] = None,
    access_type: Optional[str] = None,
    party: Optional[str] = None,
    class_schema_id: Optional[str] = None,
    limit: int,
    after: Optional[Tuple[Any, str]] = None,
) -> List[Dict[str, Any]]:
    """One page of an agreement's access log, newest first.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        since: Keep events on or after this UTC day.
        until: Keep events on or before this UTC day.
        access_type: Keep only ``read``, ``write`` or ``export`` events.
        party: Keep only this accessing party (exact, any case).
        class_schema_id: Keep only this class.
        limit: How many rows to read (the route asks for one more than the page).
        after: ``(occurred_at, id)`` of the previous page's last event.

    Returns:
        ``{id, class_schema_id, class_name, access_type, party, quantity, detail, external_id,
        occurred_at, reported_by, reported_at}`` rows.

    Raises:
        AgreementNotFoundError: No such agreement.
    """
    read_agreement(execute_query, tenant_id, agreement_id)
    clauses = ["e.tenant_id = %s::uuid", "e.agreement_id = %s::uuid"]
    params: List[Any] = [tenant_id, agreement_id]
    if since is not None:
        clauses.append("e.occurred_at >= %s")
        params.append(_day_start(since))
    if until is not None:
        clauses.append("e.occurred_at < %s")
        params.append(_day_start(until + timedelta(days=1)))
    if access_type:
        clauses.append("e.access_type = %s")
        params.append(access_type)
    if party and party.strip():
        clauses.append("lower(e.party) = lower(%s)")
        params.append(party.strip())
    if class_schema_id:
        if not is_uuid_string(class_schema_id.strip()):
            return []
        clauses.append("e.class_schema_id = %s::uuid")
        params.append(class_schema_id.strip())
    if after is not None:
        clauses.append("(e.occurred_at, e.id) < (%s, %s::uuid)")
        params.extend(after)
    params.append(limit)
    rows = execute_query(
        f"SELECT {_EVENT_COLUMNS} FROM apiome.agreement_usage_event e WHERE {' AND '.join(clauses)} "
        "ORDER BY e.occurred_at DESC, e.id DESC LIMIT %s",
        tuple(params),
    )
    return [dict(row) for row in rows]


def _ended_on(execute_query: ExecuteQuery, tenant_id: str, agreement: Dict[str, Any]) -> Optional[date]:
    """The day an expired or terminated agreement ended; ``None`` while it has not."""
    if agreement["status"] not in ("expired", "terminated"):
        return None
    rows = execute_query(
        "SELECT max(at) AS ended_at FROM apiome.agreement_event "
        "WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid AND action IN ('expire', 'terminate')",
        (tenant_id, agreement["id"]),
    )
    ended_at = rows[0]["ended_at"] if rows else None
    if isinstance(ended_at, datetime):
        return ended_at.astimezone(timezone.utc).date()
    end = agreement.get("effective_end")
    return end if isinstance(end, date) else None


def read_usage_settings(execute_query: ExecuteQuery, tenant_id: str, agreement_id: str) -> Dict[str, Any]:
    """How long an agreement's access log is kept.

    Returns:
        ``{agreement_id, archive_days, is_default, ended_on, retained_until, updated_by, updated_at}``:
        ``retained_until`` is the last day the log is kept (``null`` while the agreement has not ended).

    Raises:
        AgreementNotFoundError: No such agreement.
    """
    agreement = read_agreement(execute_query, tenant_id, agreement_id)
    rows = execute_query(
        "SELECT archive_days, updated_by_label, updated_at FROM apiome.agreement_usage_config "
        "WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid",
        (tenant_id, agreement_id),
    )
    row = dict(rows[0]) if rows else None
    archive_days = int(row["archive_days"]) if row else DEFAULT_ARCHIVE_DAYS
    ended_on = _ended_on(execute_query, tenant_id, agreement)
    return {
        "agreement_id": agreement["id"],
        "archive_days": archive_days,
        "is_default": row is None,
        "ended_on": ended_on,
        "retained_until": retained_until(ended_on, archive_days),
        "updated_by": row["updated_by_label"] if row else None,
        "updated_at": row["updated_at"] if row else None,
    }


# ---------------------------------------------------------------------------------------- writes


def save_usage_settings(
    db: Any, tenant_id: str, agreement_id: str, body: AgreementUsageSettingsBody, *, actor: ConsumerActor
) -> Dict[str, Any]:
    """Set how long an agreement's access log is kept after it ends (any status).

    Returns:
        :func:`read_usage_settings` after the change.

    Raises:
        AgreementNotFoundError: No such agreement.
    """

    def work(cursor: Any) -> Dict[str, Any]:
        _lock(cursor, tenant_id, agreement_id)
        cursor.execute(
            """
            INSERT INTO apiome.agreement_usage_config
              (agreement_id, tenant_id, archive_days, updated_by, updated_by_label)
            VALUES (%s::uuid, %s::uuid, %s, %s::uuid, %s)
            ON CONFLICT (agreement_id) DO UPDATE
               SET archive_days = EXCLUDED.archive_days, updated_by = EXCLUDED.updated_by,
                   updated_by_label = EXCLUDED.updated_by_label, updated_at = CURRENT_TIMESTAMP
            """,
            (agreement_id, tenant_id, body.archive_days, _user_id(actor), _label(actor)),
        )
        return read_usage_settings(_cursor_query(cursor), tenant_id, agreement_id)

    return db._guarded_tx(work)


def _alert_note(alert: Dict[str, Any]) -> str:
    """The sentence a usage breach is recorded with."""
    kind = {"read": "Reads", "write": "Writes", "export": "Exports"}[alert["access_type"]]
    if alert["limit"] == 0:
        return (
            f"{kind} of {alert['class_name']} are not permitted by the data sharing; "
            f"{alert['used']:,} on {alert['day'].isoformat()}."
        )
    return (
        f"{kind} of {alert['class_name']} reached {alert['used']:,} of {alert['limit']:,} a day "
        f"on {alert['day'].isoformat()}."
    )


def _claim_alerts(
    cursor: Any,
    tenant_id: str,
    agreement_id: str,
    evaluated: List[Dict[str, Any]],
    *,
    actor: ConsumerActor,
) -> List[Dict[str, Any]]:
    """Claim the alerts the evaluated days reached for the first time; open a breach for each red one.

    The caller holds the agreement's row lock, so checking for an existing claim and inserting it is
    race-free between reports of the same agreement.

    Returns:
        The new alerts: ``{day, class_schema_id, class_name, access_type, used, limit, percent, level,
        alert_level, breach_id}``.
    """
    claimed = []
    for row in evaluated:
        alert_level = ALERT_LEVELS.get(row["level"])
        if alert_level is None:
            continue
        cursor.execute(
            "SELECT 1 FROM apiome.agreement_usage_alert WHERE agreement_id = %s::uuid AND class_schema_id = %s::uuid "
            "AND access_type = %s AND day = %s AND level = %s",
            (agreement_id, row["class_schema_id"], row["access_type"], row["day"], alert_level),
        )
        if cursor.fetchone() is not None:
            continue
        breach_id = None
        if alert_level == "exceeded":
            term_id = breach_term_id(row["class_schema_id"])
            cursor.execute(
                "SELECT 1 FROM apiome.agreement_breach WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid "
                "AND term_id = %s AND resolved_at IS NULL LIMIT 1",
                (tenant_id, agreement_id, term_id),
            )
            if cursor.fetchone() is None:
                cursor.execute(
                    """
                    INSERT INTO apiome.agreement_breach
                      (tenant_id, agreement_id, term_id, observed, note, occurred_at, reported_by, reported_by_label)
                    VALUES (%s::uuid, %s::uuid, %s, %s, %s, CURRENT_TIMESTAMP, %s::uuid, %s)
                    RETURNING id::text AS id
                    """,
                    (
                        tenant_id,
                        agreement_id,
                        term_id,
                        float(row["used"]),
                        _alert_note(row),
                        _user_id(actor),
                        _label(actor),
                    ),
                )
                breach_id = dict(cursor.fetchone())["id"]
        cursor.execute(
            """
            INSERT INTO apiome.agreement_usage_alert
              (agreement_id, tenant_id, class_schema_id, access_type, day, level, used, usage_limit, breach_id)
            VALUES (%s::uuid, %s::uuid, %s::uuid, %s, %s, %s, %s, %s, %s::uuid)
            """,
            (
                agreement_id,
                tenant_id,
                row["class_schema_id"],
                row["access_type"],
                row["day"],
                alert_level,
                row["used"],
                row["limit"] or 0,
                breach_id,
            ),
        )
        claimed.append({**row, "alert_level": alert_level, "breach_id": breach_id})
    return claimed


def report_usage(
    db: Any,
    tenant_id: str,
    agreement_id: str,
    body: AgreementUsageEventsBody,
    *,
    actor: ConsumerActor,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Record a batch of access events and evaluate the days they touch, in one transaction.

    Args:
        db: The database (``_guarded_tx``).
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        body: The events.
        actor: Who reports them (a gateway's API key or a person).
        now: The current time (tests).

    Returns:
        ``{accepted, duplicates, alerts, breaches, moved, agreement}``: how many events were recorded,
        how many were skipped as already reported (same ``external_id``), the alerts claimed for the
        first time (each with ``agreement_id``, ``tenant_id`` and ``title`` for the email), the ids of
        the breaches opened, ``"violate"`` when the agreement became violated, and the agreement after
        the report.

    Raises:
        AgreementNotFoundError: No such agreement.
        AgreementConflictError: The agreement is not in effect (``agreement_not_in_effect``).
        AgreementUsageError: An event names a class the agreement does not share
            (``unknown_shared_class`` with ``ids``) or happened in the future (``occurred_in_future``).
    """
    now = now or _now()
    times = []
    for event in body.events:
        occurred_at = _utc(event.occurred_at) or now
        if occurred_at > now + _FUTURE_SLACK:
            raise AgreementUsageError("occurred_at must not be in the future.", code=CODE_OCCURRED_IN_FUTURE)
        times.append(occurred_at)

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        if locked["status"] not in USAGE_OPEN_STATUSES:
            raise AgreementConflictError(
                f"Usage is reported against an agreement in effect; this one is {locked['status']}.",
                code=CODE_NOT_IN_EFFECT,
                status=locked["status"],
            )
        query = _cursor_query(cursor)
        classes = {item["class_schema_id"]: item for item in _shared_classes(query, tenant_id, agreement_id)}
        unknown = sorted({event.class_schema_id.strip().lower() for event in body.events} - set(classes))
        if unknown:
            raise AgreementUsageError(
                "These classes are not shared by the agreement: " + ", ".join(unknown) + ".",
                code=CODE_UNKNOWN_SHARED_CLASS,
                details={"ids": unknown},
            )
        accepted = 0
        touched = set()
        for event, occurred_at in zip(body.events, times):
            shared = classes[event.class_schema_id.strip().lower()]
            cursor.execute(
                """
                INSERT INTO apiome.agreement_usage_event
                  (tenant_id, agreement_id, class_schema_id, class_name, access_type, party, quantity, detail,
                   external_id, occurred_at, reported_by, reported_by_label)
                VALUES (%s::uuid, %s::uuid, %s::uuid, %s, %s, %s, %s, %s, %s, %s, %s::uuid, %s)
                ON CONFLICT (agreement_id, external_id) WHERE external_id IS NOT NULL DO NOTHING
                RETURNING id
                """,
                (
                    tenant_id,
                    agreement_id,
                    shared["class_schema_id"],
                    shared["class_name"],
                    event.access_type,
                    event.party,
                    event.quantity,
                    event.detail,
                    event.external_id,
                    occurred_at,
                    _user_id(actor),
                    _label(actor),
                ),
            )
            if cursor.fetchone() is None:
                continue
            accepted += 1
            touched.add((shared["class_schema_id"], event.access_type, occurred_at.astimezone(timezone.utc).date()))
        alerts: List[Dict[str, Any]] = []
        moved = None
        if touched:
            days = sorted({day for _, _, day in touched})
            totals = [
                row
                for row in _day_totals(query, tenant_id, agreement_id, days[0], days[-1])
                if (row["class_schema_id"], row["access_type"], row["day"]) in touched
            ]
            evaluated = _evaluate(list(classes.values()), totals)
            evaluated.reverse()  # oldest day first, so breaches open in the order they happened
            alerts = _claim_alerts(cursor, tenant_id, agreement_id, evaluated, actor=actor)
            if any(alert["breach_id"] for alert in alerts):
                first = next(alert for alert in alerts if alert["breach_id"])
                moved = reconcile_compliance(
                    cursor,
                    tenant_id,
                    agreement_id,
                    locked,
                    actor=actor,
                    reason=f"Data usage limit exceeded: {_alert_note(first)}",
                )
        agreement = read_agreement(query, tenant_id, agreement_id)
        for alert in alerts:
            alert.update({"tenant_id": tenant_id, "agreement_id": agreement_id, "title": agreement["title"]})
        return {
            "accepted": accepted,
            "duplicates": len(body.events) - accepted,
            "alerts": alerts,
            "breaches": [alert["breach_id"] for alert in alerts if alert["breach_id"]],
            "moved": moved,
            "from_status": locked["status"],
            "agreement": agreement,
        }

    return db._guarded_tx(work)


def purge_expired_usage(db: Any, *, today: date, limit: int) -> List[Dict[str, Any]]:
    """Delete the access log and alerts of agreements that ended more than ``archive_days`` ago.

    An agreement has ended when it is ``expired`` or ``terminated``; it ended on the day of its
    ``expire`` / ``terminate`` event (its ``effective_end`` when it has none). The log of an agreement
    in effect is always kept. Crosses tenants (the lifecycle engine's step).

    Args:
        db: The database (``_guarded_tx``).
        today: The current UTC day.
        limit: The most agreements purged in one pass.

    Returns:
        ``{tenant_id, agreement_id, events, alerts}`` per agreement purged.
    """

    def work(cursor: Any) -> List[Dict[str, Any]]:
        cursor.execute(
            """
            SELECT a.tenant_id::text AS tenant_id, a.id::text AS agreement_id
              FROM apiome.agreement a
              LEFT JOIN apiome.agreement_usage_config c ON c.agreement_id = a.id
             WHERE a.status IN ('expired', 'terminated')
               AND (EXISTS (SELECT 1 FROM apiome.agreement_usage_event e WHERE e.agreement_id = a.id)
                    OR EXISTS (SELECT 1 FROM apiome.agreement_usage_alert l WHERE l.agreement_id = a.id))
               AND COALESCE(
                     (SELECT max(ev.at AT TIME ZONE 'UTC')::date FROM apiome.agreement_event ev
                       WHERE ev.agreement_id = a.id AND ev.action IN ('expire', 'terminate')),
                     a.effective_end
                   ) + COALESCE(c.archive_days, %s) < %s
             ORDER BY a.id
             LIMIT %s
             FOR UPDATE OF a SKIP LOCKED
            """,
            (DEFAULT_ARCHIVE_DAYS, today, limit),
        )
        purged = []
        for row in [dict(item) for item in cursor.fetchall()]:
            cursor.execute(
                "DELETE FROM apiome.agreement_usage_event WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid",
                (row["tenant_id"], row["agreement_id"]),
            )
            events = cursor.rowcount
            cursor.execute(
                "DELETE FROM apiome.agreement_usage_alert WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid",
                (row["tenant_id"], row["agreement_id"]),
            )
            purged.append({**row, "events": int(events or 0), "alerts": int(cursor.rowcount or 0)})
        return purged

    return db._guarded_tx(work)
