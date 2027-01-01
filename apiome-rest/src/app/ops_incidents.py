"""The alert rules recorded over time, the incidents they show, and the track record (OPS-1.17, #8190).

:func:`process_alert_rules` runs every minute as the scheduled job ``alert_rules``. It works the
rules of :mod:`app.ops_rules` out for the minutes since its last run and keeps their periods in
``apiome.ops_rule_period``. The first run goes back over the history the metrics database has, up to
90 days; a run after PostgreSQL or the worker was down fills in the minutes missed.

**An incident is a period off target in which a rule fired** (:func:`group_incidents`):

* it *started* at the first minute a rule's line was crossed;
* it was *noticed* when the first rule fired;
* it *ended* when the last rule was back. Rules that overlap, or follow each other within
  :data:`MERGE_MINUTES`, are one incident.

Only rules with ``Rule.incident`` count: a missed backup, a disk filling up and a certificate about
to end warn of trouble, and nobody is badly served yet.

**Three short lines** are written on an incident by a platform administrator, in the admin console
(:func:`set_lines`, behind ``PUT /v1/admin/incidents/{id}/lines``). The monitor site only reads them.

Every time is a whole minute. A period counts the minutes from its start to its end, the end not
included, so the minutes off target are the sum of the incidents' lengths.
"""

from __future__ import annotations

import statistics
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .backup_status import MAX_HISTORY_DAYS, collect_backup_history
from .config import settings
from .logging_config import get_logger
from .monitor_metrics import MetricsStore, MetricsUnavailableError, metrics_store
from .ops_rules import MINUTE, NOT_READ, OFF_TARGET, RULES, RULES_BY_ID, Period, advance, evaluate_rules, rule_name

__all__ = [
    "LINE_FIELDS",
    "MAX_LINE_LENGTH",
    "RECORD_DAYS",
    "RECORD_WEEKS",
    "Incident",
    "deploys_from_events",
    "group_incidents",
    "list_incidents",
    "process_alert_rules",
    "read_record",
    "read_rule_periods",
    "set_lines",
    "track_record",
    "unread_spans",
]

_log = get_logger("app.ops_incidents")

DAY = 86400

#: The track record covers today and the 89 days before it, and as many whole weeks.
RECORD_DAYS = 90
RECORD_WEEKS = 13

#: Minutes evaluated in one query and one transaction, and how long a run goes on with the next ones,
#: in seconds. A catch-up that takes longer is finished by the next runs.
CHUNK_MINUTES = 1440
RUN_SECONDS = 30.0

#: The newest minute worked out is at least this old: every service has been collected for it.
SETTLE_SECONDS = 60

#: Two times off target this close are one incident.
MERGE_MINUTES = 5

#: Days a rule's periods are kept. Incidents are kept for good.
PERIOD_RETENTION_DAYS = 100

#: An incident needs a deploy's fix when it began within this long after the deploy.
DEPLOY_BLAME_SECONDS = 3600

#: The three lines, and how long one may be (the table's ``ops_incident_lines_ck``).
LINE_FIELDS = ("saw", "cause", "changed")
MAX_LINE_LENGTH = 200

_INCIDENT_COLUMNS = "id, started_at, noticed_at, ended_at, rules, saw, cause, changed, lines_updated_at"


def _time(epoch: int) -> datetime:
    return datetime.fromtimestamp(epoch, tz=timezone.utc)


def _epoch(moment: Optional[datetime]) -> Optional[int]:
    return None if moment is None else int(moment.timestamp())


# --------------------------------------------------------------------------------------------
# Incidents from periods
# --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Incident:
    """A period off target. Times are epoch seconds; ``ended`` is ``None`` while it goes on."""

    started: int
    noticed: int
    ended: Optional[int]
    rules: Tuple[str, ...]


def _near(a_started: int, a_ended: Optional[int], b_started: int, b_ended: Optional[int]) -> bool:
    """Whether two periods overlap or are at most :data:`MERGE_MINUTES` apart."""
    gap = MERGE_MINUTES * MINUTE
    return (a_ended is None or b_started <= a_ended + gap) and (b_ended is None or a_started <= b_ended + gap)


def group_incidents(periods: Iterable[Period]) -> List[Incident]:
    """The incidents a set of rule periods makes, oldest first.

    Args:
        periods: Periods of any rules. Those that never fired, and those of rules that only warn of
            later trouble, make no incident and do not lengthen one.
    """
    fired = [
        p
        for p in periods
        if p.state == OFF_TARGET and p.fired is not None and p.rule in RULES_BY_ID and RULES_BY_ID[p.rule].incident
    ]
    groups: List[List[Period]] = []
    ends: List[Optional[int]] = []
    for period in sorted(fired, key=lambda p: (p.started, p.rule)):
        if groups and _near(groups[-1][0].started, ends[-1], period.started, period.ended):
            groups[-1].append(period)
            if ends[-1] is not None:
                ends[-1] = None if period.ended is None else max(ends[-1], period.ended)
        else:
            groups.append([period])
            ends.append(period.ended)
    order = [rule.id for rule in RULES]
    return [
        Incident(
            started=group[0].started,
            noticed=min(p.fired for p in group if p.fired is not None),
            ended=end,
            rules=tuple(sorted({p.rule for p in group}, key=order.index)),
        )
        for group, end in zip(groups, ends)
    ]


# --------------------------------------------------------------------------------------------
# The scheduled job
# --------------------------------------------------------------------------------------------


def process_alert_rules(
    db: Any, store: Optional[MetricsStore] = None, now: Optional[datetime] = None
) -> Dict[str, Any]:
    """Work the rules out for the minutes since the last run, and record periods and incidents.

    Args:
        db: The database handle.
        store: The metrics database's client; the process's own when omitted.
        now: The current time (tests).

    Returns:
        ``{"minutes": n}``, the minutes worked out; or ``{"skipped": why}`` when no metrics database
        is set, it holds nothing yet, or it did not answer. The minutes are then worked out by a
        later run.
    """
    store = store or metrics_store()
    if not store.configured:
        return {"skipped": "APIOME_METRICS_URL is not set"}
    now = now or datetime.now(timezone.utc)
    newest = _minute(int(now.timestamp()) - SETTLE_SECONDS)
    minutes = 0
    try:
        rows = db.execute_query("SELECT evaluated_until FROM apiome.ops_rule_evaluation")
        done = _epoch(rows[0]["evaluated_until"]) if rows else None
        start = done + MINUTE if done is not None else _first_minute(store, newest)
        if start is None:
            return {"skipped": "the metrics database holds no reading yet"}
        give_up = time.monotonic() + RUN_SECONDS
        while start <= newest and (not minutes or time.monotonic() < give_up):
            end = min(start + (CHUNK_MINUTES - 1) * MINUTE, newest)
            if not _work_out(db, store, now, done, start, end):
                break  # another run did these minutes
            minutes += (end - start) // MINUTE + 1
            start, done = end + MINUTE, end
    except MetricsUnavailableError as exc:
        _log.warning("alert_rules.metrics_unavailable", error=str(exc))
        return {"skipped": "the metrics database did not answer", "minutes": minutes}
    if minutes:
        db.execute_query(
            "DELETE FROM apiome.ops_rule_period WHERE ended_at < %s RETURNING id",
            (_time(newest - PERIOD_RETENTION_DAYS * DAY),),
        )
    return {"minutes": minutes}


def _minute(epoch: int) -> int:
    return epoch - epoch % MINUTE


def _first_minute(store: MetricsStore, newest: int) -> Optional[int]:
    """Where the record starts: the metrics database's first reading, at most 90 days back."""
    found = store.query(f"min(tfirst_over_time(up[{RECORD_DAYS}d]))", newest)
    if not found:
        return None
    return min(newest, max(_minute(int(found[0].value)) + MINUTE, newest - RECORD_DAYS * DAY))


def _work_out(db: Any, store: MetricsStore, now: datetime, done: Optional[int], start: int, end: int) -> bool:
    """Work out and record the minutes from ``start`` to ``end``, both included.

    Args:
        done: The last minute already recorded; ``None`` on the first run.

    Returns:
        ``False`` when another run recorded minutes meanwhile: nothing was written.
    """
    times = range(start, end + 1, MINUTE)
    days = min(MAX_HISTORY_DAYS, int(now.timestamp() - start) // DAY + 3)
    flags = evaluate_rules(
        lambda expr: store.query_range(expr, start, end, MINUTE),
        times,
        collect_backup_history(settings.backup_dir, days=days, now=now),
    )

    def write(cursor: Any) -> Optional[bool]:
        if done is None:
            cursor.execute(
                "INSERT INTO apiome.ops_rule_evaluation (evaluated_from, evaluated_until) VALUES (%s, %s) "
                "ON CONFLICT DO NOTHING",
                (_time(start), _time(end)),
            )
        else:
            cursor.execute(
                "UPDATE apiome.ops_rule_evaluation SET evaluated_until = %s WHERE evaluated_until = %s",
                (_time(end), _time(done)),
            )
        if cursor.rowcount != 1:
            return None
        cursor.execute(f"SELECT {_PERIOD_COLUMNS} FROM apiome.ops_rule_period WHERE ended_at IS NULL FOR UPDATE")
        still_open = {row["rule"]: _period(row) for row in cursor.fetchall()}
        for rule in RULES:
            _write_periods(
                cursor, still_open.get(rule.id), advance(rule, flags[rule.id], times, still_open.get(rule.id))
            )
        for gone in set(still_open) - set(RULES_BY_ID):  # a rule this release no longer has
            cursor.execute(
                "UPDATE apiome.ops_rule_period SET ended_at = %s WHERE rule = %s AND ended_at IS NULL",
                (_time(start), gone),
            )
        _write_incidents(cursor, start)
        return True

    return bool(db._guarded_tx(write))


_PERIOD_COLUMNS = "rule, state, started_at, fired_at, ended_at"


def _period(row: Mapping[str, Any]) -> Period:
    return Period(
        row["rule"],
        row["state"],
        _epoch(row["started_at"]) or 0,
        _epoch(row["fired_at"]),
        _epoch(row["ended_at"]),
    )


def _write_periods(cursor: Any, carried: Optional[Period], periods: Sequence[Period]) -> None:
    """Save a rule's periods: the first updates the one that was open, the others are new."""
    for n, period in enumerate(periods):
        fired = None if period.fired is None else _time(period.fired)
        ended = None if period.ended is None else _time(period.ended)
        if n == 0 and carried is not None:
            if period != carried:
                cursor.execute(
                    "UPDATE apiome.ops_rule_period SET fired_at = %s, ended_at = %s "
                    "WHERE rule = %s AND ended_at IS NULL",
                    (fired, ended, period.rule),
                )
            continue
        cursor.execute(
            f"INSERT INTO apiome.ops_rule_period ({_PERIOD_COLUMNS}) VALUES (%s, %s, %s, %s, %s)",
            (period.rule, period.state, _time(period.started), fired, ended),
        )


def _write_incidents(cursor: Any, since: int) -> None:
    """Bring the incidents that reach past ``since`` in line with the periods recorded.

    An incident keeps its id and its lines while it grows, and when it starts again within
    :data:`MERGE_MINUTES`. When two turn out to be one, the earlier one stays; a line it does not
    have is taken from the later one.
    """
    cutoff = _time(since - 2 * MERGE_MINUTES * MINUTE)
    cursor.execute(
        f"SELECT {_INCIDENT_COLUMNS} FROM apiome.ops_incident "
        "WHERE ended_at IS NULL OR ended_at >= %s ORDER BY started_at FOR UPDATE",
        (cutoff,),
    )
    recorded = [dict(row) for row in cursor.fetchall()]
    reach = min([row["started_at"] for row in recorded] + [cutoff])
    cursor.execute(
        f"SELECT {_PERIOD_COLUMNS} FROM apiome.ops_rule_period "
        "WHERE state = 'off_target' AND fired_at IS NOT NULL AND (ended_at IS NULL OR ended_at >= %s)",
        (reach,),
    )
    for found in group_incidents(_period(row) for row in cursor.fetchall()):
        same = [
            row
            for row in recorded
            if _near(_epoch(row["started_at"]) or 0, _epoch(row["ended_at"]), found.started, found.ended)
        ]
        ended = None if found.ended is None else _time(found.ended)
        values = (_time(found.started), _time(found.noticed), ended, list(found.rules))
        if not same:
            cursor.execute(
                "INSERT INTO apiome.ops_incident (started_at, noticed_at, ended_at, rules) VALUES (%s, %s, %s, %s)",
                values,
            )
            continue
        kept, *others = same
        for other in others:
            cursor.execute("DELETE FROM apiome.ops_incident WHERE id = %s", (other["id"],))
            for name in (*LINE_FIELDS, "lines_updated_at"):
                kept[name] = kept[name] or other[name]
        recorded = [row for row in recorded if row not in others]
        cursor.execute(
            "UPDATE apiome.ops_incident SET started_at = %s, noticed_at = %s, ended_at = %s, rules = %s, "
            "saw = %s, cause = %s, changed = %s, lines_updated_at = %s WHERE id = %s",
            (*values, kept["saw"], kept["cause"], kept["changed"], kept["lines_updated_at"], kept["id"]),
        )


# --------------------------------------------------------------------------------------------
# Reading the periods, and the incidents in the admin console
# --------------------------------------------------------------------------------------------


def read_rule_periods(db: Any, since: datetime) -> Optional[Dict[str, Any]]:
    """The rules' periods that reach past ``since``.

    Returns:
        ``{"from", "until", "periods"}``: the first and the last minute worked out, in epoch seconds,
        and the periods. ``None`` when nothing was worked out yet.
    """
    rows = db.execute_query("SELECT evaluated_from, evaluated_until FROM apiome.ops_rule_evaluation")
    if not rows:
        return None
    periods = db.execute_query(
        f"SELECT {_PERIOD_COLUMNS} FROM apiome.ops_rule_period "
        "WHERE ended_at IS NULL OR ended_at > %s ORDER BY started_at",
        (since,),
    )
    return {
        "from": _epoch(rows[0]["evaluated_from"]),
        "until": _epoch(rows[0]["evaluated_until"]),
        "periods": [_period(row) for row in periods],
    }


def _present(row: Mapping[str, Any]) -> Dict[str, Any]:
    """An incident as the admin API returns it."""
    out = {name: row[name] for name in LINE_FIELDS}
    for name in ("started_at", "noticed_at", "ended_at", "lines_updated_at"):
        out[name] = None if row[name] is None else row[name].astimezone(timezone.utc).isoformat()
    return {"id": str(row["id"]), **out, "rules": [{"id": r, "name": rule_name(r)} for r in row["rules"]]}


def list_incidents(db: Any, limit: int = 100) -> List[Dict[str, Any]]:
    """The latest incidents, newest first."""
    rows = db.execute_query(
        f"SELECT {_INCIDENT_COLUMNS} FROM apiome.ops_incident ORDER BY started_at DESC, id LIMIT %s",
        (max(1, int(limit)),),
    )
    return [_present(row) for row in rows]


def set_lines(db: Any, incident_id: str, lines: Mapping[str, Optional[str]]) -> Optional[Dict[str, Any]]:
    """Write an incident's lines, and when.

    Args:
        db: The database handle.
        incident_id: The incident.
        lines: The lines to change, by name (:data:`LINE_FIELDS`). An empty one is cleared; one that
            is not in it stays as it is. Line breaks become spaces.

    Returns:
        The incident as it is now, or ``None`` when there is none with this id.

    Raises:
        ValueError: No line was given, one has another name, or one is too long.
    """
    if not lines or set(lines) - set(LINE_FIELDS):
        raise ValueError(f"give at least one of: {', '.join(LINE_FIELDS)}")
    texts = {name: " ".join((lines[name] or "").split()) or None for name in LINE_FIELDS if name in lines}
    if any(len(text or "") > MAX_LINE_LENGTH for text in texts.values()):
        raise ValueError(f"a line is at most {MAX_LINE_LENGTH} characters")
    assignments = ", ".join(f"{name} = %s" for name in texts)  # names from LINE_FIELDS only
    rows = db.execute_query(
        f"UPDATE apiome.ops_incident SET {assignments}, lines_updated_at = now() "
        f"WHERE id = %s RETURNING {_INCIDENT_COLUMNS}",
        (*texts.values(), incident_id),
    )
    return _present(rows[0]) if rows else None


# --------------------------------------------------------------------------------------------
# The track record: the last 90 days
# --------------------------------------------------------------------------------------------


def deploys_from_events(events: Iterable[Mapping[str, Any]], incidents: Sequence[Incident]) -> List[Dict[str, Any]]:
    """The deploys in a list of deploy events, and whether each needed a fix.

    A release starts several services on one version, each with an event of its own: events of one
    version are one deploy while they come within an hour of its first and no other version came
    between.

    A deploy **needed a fix** when an incident began in the hour after it (the latest deploy before
    the incident is the one), or when the next deploy went back to a version that had run before.

    Args:
        events: ``occurred_at`` and ``version`` of each event, oldest first.
        incidents: The incidents to look for.

    Returns:
        ``{"at": epoch seconds, "version", "needed_fix"}`` for each deploy, oldest first.
    """
    deploys: List[Dict[str, Any]] = []
    for event in events:
        at = _epoch(event["occurred_at"]) or 0
        last = deploys[-1] if deploys else None
        if last and last["version"] == event["version"] and at - last["at"] <= DEPLOY_BLAME_SECONDS:
            continue
        ran_before = {deploy["version"] for deploy in deploys}
        if last and last["version"] != event["version"] and event["version"] in ran_before:
            last["needed_fix"] = True
        deploys.append({"at": at, "version": event["version"], "needed_fix": False})
    for incident in incidents:
        before = [d for d in deploys if 0 <= incident.started - d["at"] <= DEPLOY_BLAME_SECONDS]
        if before:
            before[-1]["needed_fix"] = True
    return deploys


def unread_spans(periods: Iterable[Period], until: int) -> List[Tuple[int, int]]:
    """The times no rule that makes an incident could be read, as ``(start, end)``, oldest first.

    While one of them was read, somebody was watching: that time is not in it.

    Args:
        periods: Periods of any rules, each rule's own not overlapping.
        until: The end of the last minute worked out, where a period that is still open ends.
    """
    wanted = {rule.id for rule in RULES if rule.incident}
    edges: List[Tuple[int, int]] = []
    for p in periods:
        if p.state == NOT_READ and p.rule in wanted:
            edges += [(p.started, 1), (until if p.ended is None else p.ended, -1)]
    spans: List[Tuple[int, int]] = []
    unread, began = 0, 0
    for at, change in sorted(edges):  # at one time, the ends before the starts
        if unread == len(wanted) and at > began:
            spans.append((began, at))
        unread += change
        began = at
    return spans


def track_record(
    incidents: Sequence[Incident],
    deploys: Sequence[Mapping[str, Any]],
    watched_from: Optional[int],
    watched_until: int,
    unread: Sequence[Tuple[int, int]] = (),
) -> Dict[str, Any]:
    """The figures, days and weeks of the track record.

    Args:
        incidents: Every incident that reaches into the 90 days.
        deploys: :func:`deploys_from_events`.
        watched_from: The first minute the rules were worked out for; ``None`` when they never were.
        watched_until: The end of the last minute they were, in epoch seconds.
        unread: :func:`unread_spans`. They count neither as on target nor as off, except the minutes
            inside an incident (a gap between two of its rules' periods), which are off target.

    Returns:
        ``figures``, ``days`` (today and the 89 UTC days before it, oldest first) and ``weeks`` (this
        week and the 12 before it, from Monday, oldest first).
    """
    today = _time(watched_until - 1).date()
    first_day = today - timedelta(days=RECORD_DAYS - 1)
    since = _midnight(first_day)
    spans = [(i.started, watched_until if i.ended is None else i.ended) for i in incidents]

    def minutes_off(start: int, end: int) -> int:
        return sum(max(0, min(b, end) - max(a, start)) for a, b in spans) // MINUTE

    def watched_seconds(start: int, end: int) -> int:
        if watched_from is None:
            return 0
        start, end = max(start, watched_from), min(end, watched_until)
        seconds = max(0, end - start)
        for a, b in unread:
            a, b = max(a, start), min(b, end)
            if a < b:
                seconds -= b - a - sum(max(0, min(d, b) - max(c, a)) for c, d in spans)
        return seconds

    days = []
    for n in range(RECORD_DAYS):
        day = first_day + timedelta(days=n)
        start, end = _midnight(day), _midnight(day) + DAY
        on_it = [b - a for a, b in spans if a < end and b > start]
        watched = watched_seconds(start, end) > 0
        days.append(
            {
                "day": day.isoformat(),
                "state": "off_target" if on_it else "on_target" if watched else "none",
                "minutes_off": minutes_off(start, end) if on_it or watched else None,
                "incidents": len(on_it),
                "longest": max(on_it, default=0) // MINUTE,
            }
        )

    monday = today - timedelta(days=today.weekday())
    weeks = []
    for n in range(RECORD_WEEKS - 1, -1, -1):
        week = monday - timedelta(weeks=n)
        start = _midnight(week)
        of_week = [d for d in deploys if start <= d["at"] < start + 7 * DAY]
        fixed = sum(1 for d in of_week if d["needed_fix"])
        weeks.append({"week": week.isoformat(), "deploys": len(of_week), "needed_fix": fixed})

    in_range = [i for i, (_, b) in zip(incidents, spans) if b > since]
    watched = watched_seconds(since, watched_until)
    off = minutes_off(since, watched_until)
    deployed, fixed = sum(w["deploys"] for w in weeks), sum(w["needed_fix"] for w in weeks)
    return {
        "figures": {
            "time_on_target": 100.0 * (1 - off * MINUTE / watched) if watched > 0 else None,
            "minutes_off": off,
            "incidents": len(in_range) if watched > 0 else None,
            "noticed_after": _median([i.noticed - i.started for i in in_range]),
            "back_after": _median([i.ended - i.started for i in in_range if i.ended is not None]),
            "deploys": deployed,
            "deploys_a_week": deployed / RECORD_WEEKS,
            "deploys_needing_fix": fixed,
            "needing_fix_share": 100.0 * fixed / deployed if deployed else None,
        },
        "days": days,
        "weeks": weeks,
    }


def _midnight(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())


def _median(values: Sequence[int]) -> Optional[float]:
    return float(statistics.median(values)) if values else None


def read_record(db: Any, now: Optional[datetime] = None) -> Dict[str, Any]:
    """The track record of the last 90 days, from PostgreSQL.

    Returns:
        :func:`track_record`, with ``incidents``: the ones in the 90 days as :func:`list_incidents`
        has them, newest first.
    """
    now = now or datetime.now(timezone.utc)
    evaluated = db.execute_query("SELECT evaluated_from, evaluated_until FROM apiome.ops_rule_evaluation")
    # Up to the last minute worked out: after it nobody knows, so it counts as neither.
    until = (_epoch(evaluated[0]["evaluated_until"]) or 0) + MINUTE if evaluated else _minute(int(now.timestamp()))
    since = _time(_midnight(_time(until - 1).date() - timedelta(days=RECORD_DAYS - 1)))
    rows = db.execute_query(
        f"SELECT {_INCIDENT_COLUMNS} FROM apiome.ops_incident "
        "WHERE ended_at IS NULL OR ended_at > %s ORDER BY started_at DESC, id",
        (since,),
    )
    incidents = [
        Incident(_epoch(r["started_at"]) or 0, _epoch(r["noticed_at"]) or 0, _epoch(r["ended_at"]), tuple(r["rules"]))
        for r in reversed(rows)
    ]
    # As far back again: a rollback is told by the versions that ran before it.
    events = db.execute_query(
        "SELECT occurred_at, version FROM apiome.ops_event "
        "WHERE kind = 'deploy' AND version IS NOT NULL AND occurred_at >= %s ORDER BY occurred_at, id",
        (since - timedelta(days=RECORD_DAYS),),
    )
    starts = [
        e for e in (_epoch(evaluated[0]["evaluated_from"]) if evaluated else None, *(i.started for i in incidents)) if e
    ]
    periods = db.execute_query(
        f"SELECT {_PERIOD_COLUMNS} FROM apiome.ops_rule_period "
        "WHERE state = 'not_read' AND (ended_at IS NULL OR ended_at > %s)",
        (since,),
    )
    unread = unread_spans((_period(row) for row in periods), until)
    record = track_record(incidents, deploys_from_events(events, incidents), min(starts, default=None), until, unread)
    return {**record, "incidents": [_present(row) for row in rows]}
