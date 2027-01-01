"""The alert rules of the Operations dashboard, minute by minute (OPS-1.17, #8190).

Ten rules, the ones of the design (``docs/mockups/ops-dashboard/index.html``, *Alerts firing*). Each
says for one minute whether its line was crossed: yes, no, or nobody can tell (nothing was read).
:func:`evaluate_rules` asks the metrics database for a stretch of minutes, and :func:`advance` turns
the answers into periods:

* **off target** from the first minute the line was crossed;
* **firing** once that lasted the rule's ``hold_minutes``; until then it is a warning. A shorter
  blip never fires;
* **not read** while nothing was collected that the rule needs. That is not the same as quiet.

**From the history, not from now.** A rule is worked out from what the metrics database kept, so
the minutes PostgreSQL or the worker was down are filled in afterwards, by whoever asks next.
:mod:`app.ops_incidents` records the periods each minute; the monitor API works out the last minutes
itself, so a rule that fires shows while PostgreSQL is down.

**It shows; it tells nobody** (#8108). Nothing here sends anything.

The lines are the ones the charts draw: the job rules' are this installation's
``APIOME_JOB_ALERT_*`` settings, where ``0`` turns the rule off.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .job_metrics import AlertThresholds
from .monitor_metrics import SeriesData

__all__ = [
    "FIRING",
    "MINUTE",
    "NOT_READ",
    "OFF_TARGET",
    "QUIET",
    "RULES",
    "RULES_BY_ID",
    "Period",
    "Rule",
    "WARNING",
    "advance",
    "evaluate_rules",
    "levels",
    "rule_name",
]

MINUTE = 60

#: The states a :class:`Period` has. A rule without a period at a time is quiet.
OFF_TARGET = "off_target"
NOT_READ = "not_read"

#: What a rule's strip draws.
QUIET, WARNING, FIRING = 0.0, 1.0, 2.0

#: A disk over this is nearly full, in percent; a certificate under this many days should have been renewed.
DISK_MAX_PERCENT = 90.0
CERTIFICATE_MIN_DAYS = 30.0

#: Whether the line was crossed at each minute; ``None`` when it was not read.
Flags = List[Optional[bool]]
Values = List[Optional[float]]

# Every window is the minute that ends at the reading. ``up`` is joined to a metric only a worker (or a
# scheduler) publishes, by its readings of the last 30 days: that is how one that stopped is still known.
Q_RULE_QUEUE_READ = "min(last_over_time(apiome_job_queue_read_ok[60s]))"
Q_RULE_OLDEST_WAITING = "max by (kind) (max_over_time(apiome_jobs_oldest_waiting_seconds[60s]))"
Q_RULE_LEASES = "max(max_over_time(apiome_jobs_lease_expiries_in_window[60s]))"
Q_RULE_SCHEDULER_LAG = "max(max_over_time(apiome_schedule_lag_seconds[60s]))"
Q_RULE_SCHEDULER_UP = "max(last_over_time(up[60s]) and on (job, instance) last_over_time(apiome_scheduler_leader[30d]))"
Q_RULE_WORKER_UP = "max(last_over_time(up[60s]) and on (job, instance) last_over_time(apiome_job_pool_slots[30d]))"
Q_RULE_REST_UP = 'max(last_over_time(up{job="rest"}[60s]))'
Q_RULE_P99 = (
    'histogram_quantile(0.99, sum by (le) (increase(apiome_http_request_duration_seconds_bucket{job="rest"}[60s])))'
)
Q_RULE_REQUESTS = 'sum by (status_class) (increase(apiome_http_request_duration_seconds_count{job="rest"}[60s]))'
Q_RULE_DISK = (
    "max(100 * (1 - max by (mountpoint) (last_over_time(node_filesystem_avail_bytes[60s])) "
    "/ max by (mountpoint) (last_over_time(node_filesystem_size_bytes[60s]))))"
)


class _Readings:
    """What the rules read for one stretch of minutes.

    Args:
        query: ``(expr) -> series``: the query at every minute of the stretch.
        times: Those minutes, in epoch seconds.
        backups: The backup history, as :func:`app.backup_status.collect_backup_history` returns it,
            reaching back at least a day before the first minute.
        thresholds: The job rules' lines.
    """

    def __init__(
        self,
        query: Callable[[str], List[SeriesData]],
        times: Sequence[int],
        backups: Mapping[str, Any],
        thresholds: AlertThresholds,
    ) -> None:
        self._query = query
        self.times = times
        self.backups = backups
        self.thresholds = thresholds
        self._asked: Dict[str, List[SeriesData]] = {}

    def _series(self, expr: str) -> List[SeriesData]:
        """The series of a query; two rules that read the same one ask once."""
        if expr not in self._asked:
            self._asked[expr] = self._query(expr)
        return self._asked[expr]

    def line(self, expr: str) -> Values:
        """The one series of a query, a value per minute; ``None`` where it has no reading."""
        series = self._series(expr)
        return [series[0].points.get(t) if series else None for t in self.times]

    def by(self, expr: str, label: str) -> Dict[str, Values]:
        """The series of a query by the value of ``label``."""
        return {s.labels.get(label, ""): [s.points.get(t) for t in self.times] for s in self._series(expr)}

    def where(self, read: Values, crossed: Callable[[int], bool]) -> Flags:
        """``crossed(i)`` at the minutes ``read`` is 1, and not read at the others."""
        return [crossed(i) if value is not None and value >= 1 else None for i, value in enumerate(read)]


def _above(value: Optional[float], limit: float) -> bool:
    return value is not None and value > limit


def _off(readings: _Readings) -> Flags:
    """A rule whose setting is 0: it is never worked out."""
    return [None] * len(readings.times)


def _database(readings: _Readings) -> Flags:
    from .monitor_panels import Q_POSTGRES_UP

    return [None if value is None else value <= 0 for value in readings.line(Q_POSTGRES_UP)]


def _job_waiting(readings: _Readings) -> Flags:
    waits = readings.by(Q_RULE_OLDEST_WAITING, "kind")
    limits = {kind: readings.thresholds.queue_age_for(kind) for kind in waits}
    return readings.where(
        readings.line(Q_RULE_QUEUE_READ),
        lambda i: any(limits[kind] > 0 and _above(values[i], limits[kind]) for kind, values in waits.items()),
    )


def _leases(readings: _Readings) -> Flags:
    limit = readings.thresholds.lease_expiries
    if limit <= 0:
        return _off(readings)
    lost = readings.line(Q_RULE_LEASES)
    return readings.where(readings.line(Q_RULE_QUEUE_READ), lambda i: (lost[i] or 0) >= limit)


def _scheduler_lag(readings: _Readings) -> Flags:
    """Schedules are due and not queued: by the lag it publishes, or because no scheduler answers."""
    limit = readings.thresholds.scheduler_lag_seconds
    if limit <= 0:
        return _off(readings)
    answers, lags = readings.line(Q_RULE_SCHEDULER_UP), readings.line(Q_RULE_SCHEDULER_LAG)
    return [True if answers[i] == 0 else None if lag is None else lag > limit for i, lag in enumerate(lags)]


def _no_worker(readings: _Readings) -> Flags:
    return [None if value is None else value < 1 for value in readings.line(Q_RULE_WORKER_UP)]


def _p99(readings: _Readings) -> Flags:
    from .monitor_panels import HEALTH_MAX_P99_SECONDS

    p99 = readings.line(Q_RULE_P99)
    return readings.where(readings.line(Q_RULE_REST_UP), lambda i: _above(p99[i], HEALTH_MAX_P99_SECONDS))


def _errors(readings: _Readings) -> Flags:
    from .monitor_panels import HEALTH_MAX_ERROR_SHARE

    by_class = readings.by(Q_RULE_REQUESTS, "status_class")

    def crossed(i: int) -> bool:
        total = sum(values[i] or 0.0 for values in by_class.values())
        failed = by_class["5xx"][i] if "5xx" in by_class else None
        return total > 0 and (failed or 0.0) / total > HEALTH_MAX_ERROR_SHARE

    return readings.where(readings.line(Q_RULE_REST_UP), crossed)


def _disk(readings: _Readings) -> Flags:
    return [None if value is None else value > DISK_MAX_PERCENT for value in readings.line(Q_RULE_DISK)]


def _certificate(readings: _Readings) -> Flags:
    from .monitor_panels import Q_CERTIFICATE_DAYS

    days = readings.by(Q_CERTIFICATE_DAYS, "hostname").values()
    flags: Flags = []
    for i in range(len(readings.times)):
        left = [values[i] for values in days if values[i] is not None]
        flags.append(min(left) < CERTIFICATE_MIN_DAYS if left else None)  # type: ignore[type-var]
    return flags


def _backup(readings: _Readings) -> Flags:
    """The night before was missed, until the next full backup is taken. A night is a UTC day."""
    history = readings.backups
    if history.get("status") != "ok" or not history.get("backups"):
        return [None] * len(readings.times)
    missed = set(history["missed_nights"])
    first_taken: Dict[str, float] = {}  # the day's first full backup, in epoch seconds
    for backup in history["backups"]:  # newest first
        if backup.get("kind") == "full":
            first_taken[str(backup["created_at"])[:10]] = datetime.fromisoformat(backup["created_at"]).timestamp()
    flags: Flags = []
    for t in readings.times:
        day = datetime.fromtimestamp(t, tz=timezone.utc).date()
        taken = first_taken.get(day.isoformat())
        flags.append((day - timedelta(days=1)).isoformat() in missed and (taken is None or t < taken))
    return flags


@dataclass(frozen=True)
class Rule:
    """An alert rule.

    Attributes:
        id: Its name in the database and the API; stable across releases.
        read: Whether its line was crossed, for each minute of a stretch.
        hold_minutes: How long that must last before the rule fires.
        incident: People are, or soon will be, badly served while it fires: it makes an incident. The
            others warn of something that fails later.
        fires: ``False`` for a rule that only ever warns.
    """

    id: str
    read: Callable[[_Readings], Flags]
    hold_minutes: int = 0
    incident: bool = True
    fires: bool = True


#: The rules, in the design's order.
RULES: Tuple[Rule, ...] = (
    Rule("database_unreachable", _database, hold_minutes=1),
    Rule("job_waiting", _job_waiting, hold_minutes=1),
    Rule("job_leases_expiring", _leases, hold_minutes=1),
    Rule("scheduler_lag", _scheduler_lag, hold_minutes=1),
    Rule("no_worker", _no_worker, hold_minutes=2),
    Rule("slow_requests", _p99, hold_minutes=5),
    Rule("failed_requests", _errors, hold_minutes=5),
    Rule("disk_full", _disk, hold_minutes=5, incident=False),
    Rule("certificate_ending", _certificate, incident=False, fires=False),
    Rule("backup_missed", _backup, incident=False),
)

RULES_BY_ID: Mapping[str, Rule] = {rule.id: rule for rule in RULES}


def _span(seconds: int) -> str:
    """A limit in words: ``10 min``, ``45 s``."""
    return f"{seconds // 60} min" if seconds >= 120 and seconds % 60 == 0 else f"{seconds} s"


def rule_name(rule_id: str, thresholds: Optional[AlertThresholds] = None) -> str:
    """What a rule is called, with this installation's line in it: ``Job waiting over 10 min``.

    Args:
        rule_id: The rule; one this release does not know keeps its id.
        thresholds: The job rules' lines; from the settings when omitted.
    """
    limits = thresholds or AlertThresholds.from_settings()
    return {
        "database_unreachable": "Database unreachable",
        "job_waiting": f"Job waiting over {_span(limits.queue_age_seconds)}"
        if limits.queue_age_seconds > 0
        else "Job waiting",
        "job_leases_expiring": "Job leases expiring",
        "scheduler_lag": f"Scheduler lag over {_span(limits.scheduler_lag_seconds)}"
        if limits.scheduler_lag_seconds > 0
        else "Scheduler lag",
        "no_worker": "No worker answering",
        "slow_requests": "p99 over 1 s",
        "failed_requests": "5xx over 1%",
        "disk_full": "Disk over 90%",
        "certificate_ending": "Certificate under 30 days",
        "backup_missed": "Backup missed",
    }.get(rule_id, rule_id)


@dataclass(frozen=True)
class Period:
    """A time a rule was off target, or could not be read. Times are epoch seconds, whole minutes.

    Attributes:
        rule: The rule's id.
        state: :data:`OFF_TARGET` or :data:`NOT_READ`.
        started: The first such minute.
        fired: The minute the rule fired; ``None`` when it did not (yet).
        ended: The first minute after; ``None`` while it goes on.
    """

    rule: str
    state: str
    started: int
    fired: Optional[int] = None
    ended: Optional[int] = None


def evaluate_rules(
    query: Callable[[str], List[SeriesData]],
    times: Sequence[int],
    backups: Mapping[str, Any],
    thresholds: Optional[AlertThresholds] = None,
) -> Dict[str, Flags]:
    """Whether each rule's line was crossed at each minute of ``times``.

    Args:
        query: ``(expr) -> series``, evaluated at every one of ``times``.
        times: Consecutive minutes, in epoch seconds.
        backups: The backup history, reaching back a day before the first minute.
        thresholds: The job rules' lines; from the settings when omitted.

    Returns:
        By rule id, a flag per minute: ``True``, ``False`` or ``None`` (not read).

    Raises:
        MetricsUnavailableError: From ``query``: the metrics database did not answer. Nothing is
            concluded from half an answer.
    """
    readings = _Readings(query, times, backups, thresholds or AlertThresholds.from_settings())
    return {rule.id: rule.read(readings) for rule in RULES}


def advance(rule: Rule, flags: Flags, times: Sequence[int], open_period: Optional[Period] = None) -> List[Period]:
    """Carry a rule's periods on over the next minutes.

    Args:
        rule: The rule.
        flags: Its flag at each of ``times``.
        times: Consecutive minutes, right after the ones ``open_period`` was worked out for.
        open_period: The period that was going on; ``None`` when the rule was quiet.

    Returns:
        ``open_period`` as it is now (first, when there was one) and the periods that began since.
        Only the last can still be open.
    """
    periods: List[Period] = []
    current = open_period
    for t, flag in zip(times, flags):
        state = NOT_READ if flag is None else OFF_TARGET if flag else None
        if current is not None and current.state != state:
            periods.append(replace(current, ended=t))
            current = None
        if current is None and state is not None:
            current = Period(rule.id, state, t)
        if (
            current is not None
            and current.state == OFF_TARGET
            and current.fired is None
            and rule.fires
            and t - current.started >= rule.hold_minutes * MINUTE
        ):
            current = replace(current, fired=t)
    return periods + [current] if current is not None else periods


def levels(periods: Sequence[Period], start: int, step: int, count: int, read_from: int, read_until: int) -> Values:
    """A rule's strip: for each time of a grid, the worst level in the step that ends there.

    Args:
        periods: The rule's periods.
        start: The grid's first time, in epoch seconds.
        step: Seconds between two times.
        count: How many times there are.
        read_from: The first minute the rule was worked out for. Before it there is no level.
        read_until: The last one. After it there is no level.

    Returns:
        :data:`QUIET`, :data:`WARNING`, :data:`FIRING`, or ``None`` when the rule was not read at all
        in the step.
    """
    # A grid finer than a minute shows at each time the minute it falls in.
    width = max(step, MINUTE)
    out: Values = []
    for i in range(count):
        last = start + i * step
        last -= last % MINUTE if step < MINUTE else 0
        first = last - width + MINUTE  # the step's first whole minute, its last included
        if first > read_until or last < read_from:
            out.append(None)
            continue
        level: Optional[float] = QUIET
        for period in periods:
            if period.started > last or (period.ended is not None and period.ended <= first):
                continue
            if period.state == NOT_READ:
                whole = period.started <= first and (period.ended is None or period.ended > last)
                level = None if whole else level
            elif period.fired is not None and period.fired <= last:
                level = FIRING
                break
            else:
                level = WARNING
        out.append(level)
    return out
