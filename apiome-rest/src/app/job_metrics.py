"""Queue metrics and alerts for the shared job table (JOB-1.9, #7907).

Moving work out of the request makes failures quieter, so operators read the queue itself. This
module reads ``apiome.job`` and ``apiome.job_schedule`` — the same rows every API replica, worker
and scheduler shares — and reports, cluster-wide (not per replica):

* **per kind**, and **per kind and tenant**: jobs queued, due, running; how long the oldest due
  queued job has waited; and, over the last ``APIOME_JOB_ALERT_WINDOW_SECONDS``, jobs succeeded,
  failed and cancelled, the attempts they used, how many needed a retry, run-time percentiles
  (p50, p95, p99, max) and lease expiries;
* **per schedule**: whether it is enabled, when it is next due, when it last ran and its lag (how
  long it has been due without the scheduler enqueueing it);
* **alerts** (:func:`evaluate_alerts`), each with a state of ``ok``, ``firing`` or ``off``:

  - ``queue_age`` (per kind): the oldest due queued job has waited longer than the kind's
    threshold (``APIOME_JOB_ALERT_QUEUE_AGE_SECONDS``, or the kind's own entry in
    ``APIOME_JOB_ALERT_QUEUE_AGE_BY_KIND``);
  - ``lease_expiries`` (per kind): at least ``APIOME_JOB_ALERT_LEASE_EXPIRIES`` of the kind's jobs
    lost their lease in the window (a worker died or stalled);
  - ``no_worker`` (per kind): due jobs have waited longer than ``APIOME_JOB_ALERT_NO_WORKER_SECONDS``
    and none of the kind is running — no live worker takes the kind;
  - ``scheduler_lag`` (per schedule): an enabled interval schedule this release runs has been due
    longer than ``APIOME_JOB_ALERT_SCHEDULER_LAG_SECONDS`` — the scheduler is not ticking.

  A threshold of ``0`` turns its alert off. Every alert that starts or stops firing writes one
  ``job.queue_alert`` log line (a warning when it fires), like ``export.failure_rate_alert``, so a
  log-based rule can page on it.

How each number is read from the rows:

* *Waiting* is measured from ``retry_at`` — when the job became due — so a job sleeping out its
  retry back-off is not counted as late.
* *Run time* is ``finished_at - started_at`` of jobs that succeeded or failed in the window;
  ``started_at`` is the first claim, so a retried job's time includes its retries.
* *Lease expiries* counts jobs whose last error is ``lease expired`` (the stuck-job rule) and that
  were recovered in the window: requeued (``retry_at``) or failed (``finished_at``) then. A job is
  counted once, and a later error replaces the record.

Nothing here writes. Reads are aggregates that the partial indexes of JOB-1.2 serve (queued and
running rows, finished rows by ``finished_at``); the result names kinds, tenant ids and schedule
names only — never a payload, a result or an error text.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .config import settings
from .logging_config import get_logger

__all__ = [
    "ALERT_FIRING",
    "ALERT_LEASE_EXPIRIES",
    "ALERT_NO_WORKER",
    "ALERT_OFF",
    "ALERT_OK",
    "ALERT_QUEUE_AGE",
    "ALERT_SCHEDULER_LAG",
    "AlertLog",
    "AlertThresholds",
    "DEFAULT_TENANT_LIMIT",
    "MAX_TENANT_LIMIT",
    "alert_log",
    "build_snapshot",
    "evaluate_alerts",
    "job_queue_snapshot",
    "parse_kind_thresholds",
    "read_queue_rows",
    "registered_kind_names",
    "scheduled_names",
]

_log = get_logger("app.job_metrics")

#: Alert states.
ALERT_OK = "ok"
ALERT_FIRING = "firing"
ALERT_OFF = "off"

#: Alert names.
ALERT_QUEUE_AGE = "queue_age"
ALERT_LEASE_EXPIRIES = "lease_expiries"
ALERT_NO_WORKER = "no_worker"
ALERT_SCHEDULER_LAG = "scheduler_lag"

#: Per-kind alerts, in the order they are reported.
KIND_ALERTS: Tuple[str, ...] = (ALERT_QUEUE_AGE, ALERT_LEASE_EXPIRIES, ALERT_NO_WORKER)

#: How many ``(kind, tenant)`` rows a snapshot returns by default, and at most.
DEFAULT_TENANT_LIMIT = 50
MAX_TENANT_LIMIT = 500

#: The last error the stuck-job rule writes (``app.job_queue_pg._LEASE_EXPIRED``).
LEASE_EXPIRED_ERROR = "lease expired"

#: Queued and running jobs, per kind and tenant and per kind (``all_tenants = 1``).
_LIVE_SQL = """
SELECT kind,
       tenant_id::text AS tenant_id,
       GROUPING(tenant_id) AS all_tenants,
       count(*) FILTER (WHERE state = 'queued') AS queued,
       count(*) FILTER (WHERE state = 'queued' AND retry_at <= now()) AS queued_due,
       count(*) FILTER (WHERE state = 'running') AS running,
       EXTRACT(EPOCH FROM now() - min(retry_at) FILTER (WHERE state = 'queued' AND retry_at <= now()))::float8
           AS oldest_queued_seconds
FROM apiome.job
WHERE state IN ('queued', 'running')
GROUP BY GROUPING SETS ((kind, tenant_id), (kind))
"""

#: Jobs finished, or recovered from an expired lease, in the window.
_WINDOW_SQL = """
SELECT kind,
       tenant_id::text AS tenant_id,
       GROUPING(tenant_id) AS all_tenants,
       count(*) FILTER (WHERE finished_at >= now() - make_interval(secs => %(window)s)
                          AND state = 'succeeded') AS succeeded,
       count(*) FILTER (WHERE finished_at >= now() - make_interval(secs => %(window)s)
                          AND state = 'failed') AS failed,
       count(*) FILTER (WHERE finished_at >= now() - make_interval(secs => %(window)s)
                          AND state = 'cancelled') AS cancelled,
       COALESCE(sum(attempts) FILTER (WHERE finished_at >= now() - make_interval(secs => %(window)s)), 0)
           AS attempts,
       count(*) FILTER (WHERE finished_at >= now() - make_interval(secs => %(window)s)
                          AND attempts > 1) AS retried,
       count(*) FILTER (WHERE last_error = %(lease_expired)s
                          AND CASE WHEN state = 'failed' THEN finished_at ELSE retry_at END
                              >= now() - make_interval(secs => %(window)s)) AS lease_expiries,
       percentile_cont(ARRAY[0.5, 0.95, 0.99]) WITHIN GROUP (
           ORDER BY EXTRACT(EPOCH FROM finished_at - started_at)::float8
       ) FILTER (WHERE finished_at >= now() - make_interval(secs => %(window)s)
                   AND state IN ('succeeded', 'failed') AND started_at IS NOT NULL) AS duration_percentiles,
       max(EXTRACT(EPOCH FROM finished_at - started_at)::float8)
           FILTER (WHERE finished_at >= now() - make_interval(secs => %(window)s)
                     AND state IN ('succeeded', 'failed') AND started_at IS NOT NULL) AS duration_max
FROM apiome.job
-- One branch per partial index of JOB-1.2 (finished, queued, running), so each can serve its
-- branch. A job failed by the stuck-job rule is in the first branch; one it put back is queued, or
-- running again; one that finished since then before the window opened cannot have expired in it.
WHERE (state IN ('succeeded', 'failed', 'cancelled')
       AND finished_at >= now() - make_interval(secs => %(window)s))
   OR (state = 'queued' AND last_error = %(lease_expired)s
       AND retry_at >= now() - make_interval(secs => %(window)s))
   OR (state = 'running' AND last_error = %(lease_expired)s
       AND retry_at >= now() - make_interval(secs => %(window)s))
GROUP BY GROUPING SETS ((kind, tenant_id), (kind))
"""

#: Every schedule row, with its lag.
_SCHEDULE_SQL = """
SELECT name,
       enabled,
       EXTRACT(EPOCH FROM run_interval)::float8 AS interval_seconds,
       cron_expression IS NOT NULL AS cron,
       next_run_at,
       last_run_at,
       GREATEST(0, EXTRACT(EPOCH FROM now() - next_run_at))::float8 AS lag_seconds
FROM apiome.job_schedule
ORDER BY name
"""

#: Counts a kind or a ``(kind, tenant)`` row carries, all zero when nothing matched.
_COUNT_KEYS: Tuple[str, ...] = (
    "queued",
    "queued_due",
    "running",
    "succeeded",
    "failed",
    "cancelled",
    "attempts",
    "retried",
    "lease_expiries",
)


# -------------------------------------------------------------------------------------------------
# Thresholds
# -------------------------------------------------------------------------------------------------


def parse_kind_thresholds(raw: Any) -> Dict[str, int]:
    """Parse ``APIOME_JOB_ALERT_QUEUE_AGE_BY_KIND``.

    Args:
        raw: A JSON object of kind name to whole seconds (``{"export.run": 1800}``), an already
            parsed mapping, or empty.

    Returns:
        ``{kind: seconds}``. Entries that are not a non-negative number are dropped; text that is
        not a JSON object gives ``{}`` and one warning, so a typo never stops the API.
    """
    if raw is None or raw == "":
        return {}
    value: Any = raw
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except ValueError:
            _log.warning("job.queue_alert_config", setting="APIOME_JOB_ALERT_QUEUE_AGE_BY_KIND", error="not JSON")
            return {}
    if not isinstance(value, Mapping):
        _log.warning("job.queue_alert_config", setting="APIOME_JOB_ALERT_QUEUE_AGE_BY_KIND", error="not an object")
        return {}
    parsed: Dict[str, int] = {}
    for kind, seconds in value.items():
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or seconds < 0:
            continue
        parsed[str(kind)] = int(seconds)
    return parsed


@dataclass(frozen=True)
class AlertThresholds:
    """The alert thresholds; ``0`` turns an alert off.

    Attributes:
        window_seconds: How far back finished-job counts, percentiles and lease expiries look.
        queue_age_seconds: Default queue-age threshold of every kind.
        queue_age_by_kind: A kind's own queue-age threshold, by kind name.
        lease_expiries: Lease expiries of one kind in the window that fire the alert.
        scheduler_lag_seconds: How long an interval schedule may stay due.
        no_worker_seconds: How long due jobs of a kind may wait with none of the kind running.
    """

    window_seconds: int = 900
    queue_age_seconds: int = 600
    queue_age_by_kind: Mapping[str, int] = field(default_factory=dict)
    lease_expiries: int = 3
    scheduler_lag_seconds: int = 300
    no_worker_seconds: int = 300

    @classmethod
    def from_settings(cls, source: Any = None) -> "AlertThresholds":
        """Read the thresholds from settings.

        Args:
            source: The settings object; :data:`app.config.settings` when ``None``.

        Returns:
            The thresholds, negative values read as ``0`` (off).
        """
        src = settings if source is None else source
        return cls(
            window_seconds=max(60, int(src.job_alert_window_seconds)),
            queue_age_seconds=max(0, int(src.job_alert_queue_age_seconds)),
            queue_age_by_kind=parse_kind_thresholds(src.job_alert_queue_age_by_kind),
            lease_expiries=max(0, int(src.job_alert_lease_expiries)),
            scheduler_lag_seconds=max(0, int(src.job_alert_scheduler_lag_seconds)),
            no_worker_seconds=max(0, int(src.job_alert_no_worker_seconds)),
        )

    def queue_age_for(self, kind: str) -> int:
        """The queue-age threshold of ``kind``: its own entry, else the default."""
        return int(self.queue_age_by_kind.get(kind, self.queue_age_seconds))

    def describe(self) -> Dict[str, Any]:
        """The thresholds as a plain dict, for the response."""
        return {
            "window_seconds": self.window_seconds,
            "queue_age_seconds": self.queue_age_seconds,
            "queue_age_by_kind": dict(sorted(self.queue_age_by_kind.items())),
            "lease_expiries": self.lease_expiries,
            "scheduler_lag_seconds": self.scheduler_lag_seconds,
            "no_worker_seconds": self.no_worker_seconds,
        }


# -------------------------------------------------------------------------------------------------
# Known kinds and schedules
# -------------------------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def registered_kind_names() -> Tuple[str, ...]:
    """Every job kind this release has a handler for, sorted.

    Returns:
        The kind names of :func:`app.job_handlers.default_registry`; empty when the registry cannot
        be built (the snapshot then lists only the kinds that have rows).
    """
    try:
        from .job_handlers import default_registry

        return tuple(sorted(kind.name for kind in default_registry().kinds()))
    except Exception:  # noqa: BLE001 - metrics must never fail for want of the registry
        _log.warning("job.metrics_registry_unavailable")
        return ()


def scheduled_names() -> Tuple[str, ...]:
    """Names of the schedules this server's scheduler runs (:func:`app.scheduled_jobs.scheduled_jobs_in_service`).

    A schedule a server switch turns off (the agreement lifecycle while ``FEATURE_AGREEMENTS`` is off,
    SCP-6 #8041) is left out, so its row is not watched for ``scheduler_lag``.
    """
    try:
        from .scheduled_jobs import scheduled_jobs_in_service

        return tuple(sorted(job.name for job in scheduled_jobs_in_service()))
    except Exception:  # noqa: BLE001 - see registered_kind_names
        return ()


# -------------------------------------------------------------------------------------------------
# Reading and shaping
# -------------------------------------------------------------------------------------------------


_Rows = List[Dict[str, Any]]


def read_queue_rows(database: Any, window_seconds: int) -> Tuple[_Rows, _Rows, _Rows]:
    """Run the three aggregate reads.

    Args:
        database: Anything with ``execute_query(sql, params)`` returning rows as dicts.
        window_seconds: The window of the finished-job counts.

    Returns:
        ``(live_rows, window_rows, schedule_rows)``.
    """
    params = {"window": int(window_seconds), "lease_expired": LEASE_EXPIRED_ERROR}
    live = database.execute_query(_LIVE_SQL, None) or []
    window = database.execute_query(_WINDOW_SQL, params) or []
    schedules = database.execute_query(_SCHEDULE_SQL, None) or []
    return list(live), list(window), list(schedules)


def _empty_entry(kind: str) -> Dict[str, Any]:
    """A kind's counts before any row is folded in."""
    entry: Dict[str, Any] = {"kind": kind, **{key: 0 for key in _COUNT_KEYS}}
    entry["oldest_queued_seconds"] = None
    entry["duration_seconds"] = {"p50": None, "p95": None, "p99": None, "max": None}
    return entry


def _seconds(value: Any) -> Optional[float]:
    """A row's seconds as a float rounded to milliseconds, or ``None``."""
    if value is None:
        return None
    return round(max(0.0, float(value)), 3)


def _iso(value: Any) -> Optional[str]:
    """A timestamp as ISO 8601, or ``None``."""
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _fold(entry: Dict[str, Any], row: Mapping[str, Any]) -> None:
    """Copy one aggregate row's numbers onto a kind or ``(kind, tenant)`` entry."""
    for key in _COUNT_KEYS:
        if key in row and row[key] is not None:
            entry[key] = int(row[key])
    if "oldest_queued_seconds" in row:
        entry["oldest_queued_seconds"] = _seconds(row["oldest_queued_seconds"])
    if "duration_percentiles" in row or "duration_max" in row:
        percentiles = list(row.get("duration_percentiles") or [])
        percentiles += [None] * (3 - len(percentiles))
        entry["duration_seconds"] = {
            "p50": _seconds(percentiles[0]),
            "p95": _seconds(percentiles[1]),
            "p99": _seconds(percentiles[2]),
            "max": _seconds(row.get("duration_max")),
        }


def _is_kind_total(row: Mapping[str, Any]) -> bool:
    """Whether an aggregate row is a kind's total over every tenant (``GROUPING(tenant_id) = 1``)."""
    return bool(int(row.get("all_tenants") or 0))


def _tenant_sort_key(entry: Mapping[str, Any]) -> Tuple[Any, ...]:
    """Busiest and most troubled ``(kind, tenant)`` rows first."""
    return (
        -(entry.get("queued") or 0),
        -(entry.get("oldest_queued_seconds") or 0),
        -(entry.get("running") or 0),
        -(entry.get("failed") or 0),
        -(entry.get("lease_expiries") or 0),
        entry["kind"],
        entry.get("tenant_id") or "",
    )


def _state(enabled: bool, firing: bool) -> str:
    """An alert's state from whether it is on and whether its condition holds."""
    if not enabled:
        return ALERT_OFF
    return ALERT_FIRING if firing else ALERT_OK


def evaluate_alerts(
    kinds: Sequence[Dict[str, Any]],
    schedules: Sequence[Dict[str, Any]],
    thresholds: AlertThresholds,
) -> List[Dict[str, Any]]:
    """Set each kind's and each schedule's ``alerts`` and list the alerts that fire.

    Args:
        kinds: Kind entries of :func:`build_snapshot` (changed in place: ``alerts`` is set).
        schedules: Schedule entries (changed in place: ``alert`` is set).
        thresholds: The thresholds.

    Returns:
        One entry per firing alert: ``alert``, ``kind`` or ``schedule``, ``value``, ``threshold``
        and a one-line ``message``.
    """
    firing: List[Dict[str, Any]] = []
    for entry in kinds:
        kind = entry["kind"]
        oldest = entry.get("oldest_queued_seconds") or 0.0
        age_limit = thresholds.queue_age_for(kind)
        checks = {
            ALERT_QUEUE_AGE: (age_limit, oldest, oldest > age_limit,
                              f"{kind}: oldest due job has waited {round(oldest)} s (limit {age_limit} s)"),
            ALERT_LEASE_EXPIRIES: (
                thresholds.lease_expiries,
                entry.get("lease_expiries") or 0,
                (entry.get("lease_expiries") or 0) >= thresholds.lease_expiries,
                f"{kind}: {entry.get('lease_expiries') or 0} job(s) lost their lease in the last "
                f"{thresholds.window_seconds} s (limit {thresholds.lease_expiries})",
            ),
            ALERT_NO_WORKER: (
                thresholds.no_worker_seconds,
                oldest,
                (entry.get("running") or 0) == 0 and oldest > thresholds.no_worker_seconds,
                f"{kind}: due jobs have waited {round(oldest)} s and none is running: no worker takes this kind",
            ),
        }
        alerts: Dict[str, str] = {}
        for name in KIND_ALERTS:
            limit, value, condition, message = checks[name]
            state = _state(limit > 0, condition)
            alerts[name] = state
            if state == ALERT_FIRING:
                firing.append({"alert": name, "kind": kind, "value": value, "threshold": limit, "message": message})
        entry["alerts"] = alerts
    lag_limit = thresholds.scheduler_lag_seconds
    for schedule in schedules:
        lag = schedule.get("lag_seconds") or 0.0
        # Only enabled interval schedules this release runs can lag: the scheduler never enqueues
        # a cron row or a row it does not know, so their lag says nothing about it.
        watched = bool(schedule.get("enabled")) and not schedule.get("cron") and bool(schedule.get("known"))
        state = _state(lag_limit > 0 and watched, lag > lag_limit)
        schedule["alert"] = state
        if state == ALERT_FIRING:
            firing.append(
                {
                    "alert": ALERT_SCHEDULER_LAG,
                    "schedule": schedule["name"],
                    "value": lag,
                    "threshold": lag_limit,
                    "message": f"schedule {schedule['name']} has been due for {round(lag)} s "
                    f"(limit {lag_limit} s): the scheduler is not ticking",
                }
            )
    return firing


def build_snapshot(
    live_rows: Iterable[Mapping[str, Any]],
    window_rows: Iterable[Mapping[str, Any]],
    schedule_rows: Iterable[Mapping[str, Any]],
    *,
    thresholds: AlertThresholds,
    kinds: Iterable[str] = (),
    scheduled: Iterable[str] = (),
    tenant_limit: int = DEFAULT_TENANT_LIMIT,
    generated_at: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Shape the aggregate rows into the queue snapshot and evaluate the alerts.

    Args:
        live_rows: Rows of the queued-and-running read.
        window_rows: Rows of the finished-in-window read.
        schedule_rows: Rows of the schedule read.
        thresholds: The alert thresholds.
        kinds: Kinds to list even with no rows (every registered kind).
        scheduled: Schedule names this release's scheduler runs.
        tenant_limit: Most ``(kind, tenant)`` rows to return; ``0`` returns none.
        generated_at: The snapshot's time; now when ``None``.

    Returns:
        ``status`` (``ok`` or ``firing``), ``generated_at``, ``window_seconds``, ``totals``,
        ``kinds`` (every kind, sorted by name, each with its ``alerts``), ``tenants`` (the busiest
        ``(kind, tenant)`` rows), ``tenants_total``, ``tenants_truncated``, ``schedules`` (each with
        ``lag_seconds`` and ``alert``), ``alerts`` (the firing ones) and ``thresholds``.
    """
    registered = set(kinds)
    by_kind: Dict[str, Dict[str, Any]] = {name: _empty_entry(name) for name in registered}
    by_tenant: Dict[Tuple[str, Optional[str]], Dict[str, Any]] = {}
    for rows in (live_rows, window_rows):
        for row in rows:
            kind = str(row["kind"])
            if _is_kind_total(row):
                _fold(by_kind.setdefault(kind, _empty_entry(kind)), row)
                continue
            key = (kind, row.get("tenant_id"))
            entry = by_tenant.get(key)
            if entry is None:
                entry = {**_empty_entry(kind), "tenant_id": key[1]}
                by_tenant[key] = entry
            _fold(entry, row)
    for kind, entry in by_kind.items():
        entry["registered"] = kind in registered

    known = set(scheduled)
    schedules = [
        {
            "name": str(row["name"]),
            "enabled": bool(row.get("enabled")),
            "interval_seconds": _seconds(row.get("interval_seconds")),
            "cron": bool(row.get("cron")),
            "next_run_at": _iso(row.get("next_run_at")),
            "last_run_at": _iso(row.get("last_run_at")),
            "lag_seconds": _seconds(row.get("lag_seconds")) or 0.0,
            "known": str(row["name"]) in known,
        }
        for row in schedule_rows
    ]

    kind_list = [by_kind[name] for name in sorted(by_kind)]
    firing = evaluate_alerts(kind_list, schedules, thresholds)

    tenant_list = sorted(by_tenant.values(), key=_tenant_sort_key)
    limit = max(0, int(tenant_limit))
    totals = {key: sum(int(entry.get(key) or 0) for entry in kind_list) for key in _COUNT_KEYS}
    ages = [entry["oldest_queued_seconds"] for entry in kind_list if entry["oldest_queued_seconds"] is not None]
    totals["oldest_queued_seconds"] = max(ages) if ages else None
    when = generated_at or datetime.now(timezone.utc)
    return {
        "status": ALERT_FIRING if firing else ALERT_OK,
        "generated_at": when.isoformat(),
        "window_seconds": thresholds.window_seconds,
        "totals": totals,
        "kinds": kind_list,
        "tenants": tenant_list[:limit],
        "tenants_total": len(tenant_list),
        "tenants_truncated": len(tenant_list) > limit,
        "schedules": schedules,
        "alerts": firing,
        "thresholds": thresholds.describe(),
    }


# -------------------------------------------------------------------------------------------------
# Alert transitions
# -------------------------------------------------------------------------------------------------


def _alert_key(alert: Mapping[str, Any]) -> Tuple[str, str]:
    """``(alert name, kind or schedule)``: what identifies one alert across snapshots."""
    return str(alert["alert"]), str(alert.get("kind") or alert.get("schedule") or "")


class AlertLog:
    """Remembers which alerts fire and logs each change, once per process.

    Every API replica that reads the queue logs the same change, which is harmless for a log-based
    rule: it pages on the first line.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._firing: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def record(self, firing: Sequence[Mapping[str, Any]]) -> List[Tuple[str, Dict[str, Any]]]:
        """Compare a snapshot's firing alerts with the last ones and log what changed.

        Args:
            firing: The ``alerts`` of a snapshot.

        Returns:
            ``(state, alert)`` per change, ``state`` being ``firing`` or ``ok`` (cleared).
        """
        current = {_alert_key(alert): dict(alert) for alert in firing}
        with self._lock:
            started = [current[key] for key in current if key not in self._firing]
            cleared = [self._firing[key] for key in self._firing if key not in current]
            self._firing = current
        changes: List[Tuple[str, Dict[str, Any]]] = []
        for alert in started:
            _log.warning("job.queue_alert", state=ALERT_FIRING, **alert)
            changes.append((ALERT_FIRING, alert))
        for alert in cleared:
            fields = {key: alert[key] for key in ("alert", "kind", "schedule", "threshold") if key in alert}
            _log.info("job.queue_alert", state=ALERT_OK, **fields)
            changes.append((ALERT_OK, alert))
        return changes

    def reset(self) -> None:
        """Forget every alert (unit tests)."""
        with self._lock:
            self._firing.clear()


#: This process's alert log.
alert_log = AlertLog()


def job_queue_snapshot(
    database: Any,
    *,
    tenant_limit: int = DEFAULT_TENANT_LIMIT,
    source: Any = None,
    log: Optional[AlertLog] = None,
) -> Dict[str, Any]:
    """Read the queue, evaluate the alerts and log their changes.

    Args:
        database: The database handle (``execute_query``).
        tenant_limit: Most ``(kind, tenant)`` rows to return.
        source: Settings object for the thresholds; :data:`app.config.settings` when ``None``.
        log: Where alert changes are recorded; :data:`alert_log` when ``None``.

    Returns:
        The snapshot of :func:`build_snapshot`.
    """
    thresholds = AlertThresholds.from_settings(source)
    live, window, schedules = read_queue_rows(database, thresholds.window_seconds)
    snapshot = build_snapshot(
        live,
        window,
        schedules,
        thresholds=thresholds,
        kinds=registered_kind_names(),
        scheduled=scheduled_names(),
        tenant_limit=min(MAX_TENANT_LIMIT, max(0, int(tenant_limit))),
    )
    (log or alert_log).record(snapshot["alerts"])
    return snapshot
