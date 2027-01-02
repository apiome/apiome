"""Metrics in the Prometheus format for REST, the worker and the scheduler (OPS-1.2, #8173).

The metrics database (``deploy/metrics/scrape.yml``, OPS-1.1) reads them every 15 seconds:

* **REST** serves them on ``GET /v1/internal/metrics`` (:mod:`app.internal_metrics_routes`), a
  private path the public proxy answers 404 for.
* **The worker and the scheduler** serve them on ``GET /metrics`` of their private health port
  (:mod:`app.role_runner`).

What each process publishes:

* **Requests** (REST only, :class:`HttpMetrics`): request time as a histogram by route template,
  method and status class, so the replicas' buckets add up to one correct percentile; requests in
  flight; 5xx answers; SQL statements per request, and their sum by route; requests by client; and
  request threads busy, of the most there can be (OPS-1.12, #8185).
* **Browser timings** (REST only, :mod:`app.browser_timings`): page load and the delay after a click, as
  visitors' browsers measured them (OPS-1.15, #8188).
* **Version** (every process): the release it runs, as ``apiome_build_info`` (OPS-1.13, #8186).
* **Database pool** (every process): connections in use, the most allowed, and connections refused
  because the most were in use.
* **Import and export** (every process that runs them): jobs, stage runs and failures by format,
  stage and outcome, from :mod:`app.import_export_metrics`; imports by outcome, from
  :mod:`app.outcome_metrics`.
* **Webhooks** (every process that delivers them): attempts by outcome.
* **Leases** (a process that runs jobs or the scheduler): jobs whose lease ran out, by kind.
* **Job runner** (a process that runs jobs): jobs finished by outcome, and slots by pool.
* **Scheduler** (a process that runs the scheduler): whether it is the active one, its passes.
* **Job queue** (the active scheduler only, so one process publishes it): waiting, oldest waiting,
  running, run time, and succeeded, retried and failed by kind; lag by schedule. Read from the
  shared job table with :mod:`app.job_metrics` at each scrape.

**Labels are bounded.** A route is the template the request matched (``/v1/projects/{tenant_slug}``)
or ``unmatched``; a method is one of :data:`KNOWN_METHODS` or ``other``; a job kind is a registered
kind or ``other``; a schedule is one this release runs; a client is one of
:data:`app.outcome_metrics.CLIENTS`. No label ever holds a workspace, a user, a
URL, an id or an error text, so an unknown path adds no series.

Recording a request costs a few microseconds and never fails the request (:func:`observe_request`).
"""

from __future__ import annotations

import time
import tomllib
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Tuple

from prometheus_client import CollectorRegistry, Counter, Histogram, disable_created_metrics
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, Metric
from prometheus_client.exposition import CONTENT_TYPE_LATEST, generate_latest

from .browser_timings import BrowserMetrics, browser_metrics
from .logging_config import get_logger
from .outcome_metrics import CLIENTS, client_label, imports, job_leases_expired, webhook_deliveries

# No ``*_created`` series beside each counter and histogram: they would double the series kept and
# no graph reads them.
disable_created_metrics()

#: The project file beside ``src/``: ``/app/pyproject.toml`` in the image.
_MANIFEST = Path(__file__).resolve().parents[2] / "pyproject.toml"

__all__ = [
    "CONTENT_TYPE",
    "KNOWN_METHODS",
    "OTHER",
    "REQUEST_DURATION_BUCKETS",
    "SQL_STATEMENT_BUCKETS",
    "UNMATCHED_ROUTE",
    "HttpMetrics",
    "ServiceCollector",
    "build_info_family",
    "build_registry",
    "http_metrics",
    "method_label",
    "observe_request",
    "render",
    "rest_registry",
    "role_registry",
    "route_label",
    "status_class",
]

_log = get_logger("app.prometheus_metrics")

#: The ``Content-Type`` of the text format the metrics database reads.
CONTENT_TYPE = CONTENT_TYPE_LATEST

#: Request-time bucket bounds in seconds: 5 ms doubling twelve times to 10.24 s, the twelve rows of
#: the operations dashboard's heatmap. ``+Inf`` follows.
REQUEST_DURATION_BUCKETS: Tuple[float, ...] = tuple(round(0.005 * 2**i, 3) for i in range(12))

#: SQL statements per request: bucket bounds. ``+Inf`` follows.
SQL_STATEMENT_BUCKETS: Tuple[float, ...] = (0, 1, 2, 5, 10, 25, 50, 100, 250, 500, 1000)

#: The route of a request no route answered: an unknown path, or one refused before routing.
UNMATCHED_ROUTE = "unmatched"

#: Any label value outside its closed set.
OTHER = "other"

#: The HTTP methods that keep their name as a label; any other is ``other``.
KNOWN_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})

#: Run-time quantiles the job queue read gives, by label value.
_RUN_TIME_QUANTILES = (("0.5", "p50"), ("0.95", "p95"), ("0.99", "p99"), ("1", "max"))


# -------------------------------------------------------------------------------------------------
# Labels
# -------------------------------------------------------------------------------------------------


def route_label(scope: Mapping[str, Any]) -> str:
    """The route template a request matched, for the ``route`` label.

    Args:
        scope: The request's ASGI scope, after the router has run. The router stores the matched
            route under ``"route"``.

    Returns:
        The route's path template (``/v1/projects/{tenant_slug}``, never the path asked for), or
        :data:`UNMATCHED_ROUTE` when no route matched.
    """
    path = getattr(scope.get("route"), "path", None)
    return path if isinstance(path, str) and path else UNMATCHED_ROUTE


def method_label(method: Any) -> str:
    """The ``method`` label: the method's name when it is a known one, else :data:`OTHER`."""
    name = str(method or "").upper()
    return name if name in KNOWN_METHODS else OTHER


def status_class(status_code: int) -> str:
    """The ``status_class`` label: ``"2xx"``, ``"4xx"``, ``"5xx"`` …; :data:`OTHER` out of range."""
    code = int(status_code)
    return f"{code // 100}xx" if 100 <= code <= 599 else OTHER


# -------------------------------------------------------------------------------------------------
# Requests (REST)
# -------------------------------------------------------------------------------------------------


class HttpMetrics:
    """REST's request metrics: a histogram of request time, 5xx answers and SQL statements.

    The metric objects belong to no registry until :func:`build_registry` adds them, so a test can
    build two of them and read them as two replicas.
    """

    def __init__(self) -> None:
        self.duration = Histogram(
            "apiome_http_request_duration_seconds",
            "Time to answer a request, by route template, method and status class.",
            ("route", "method", "status_class"),
            buckets=REQUEST_DURATION_BUCKETS,
            registry=None,
        )
        self.server_errors = Counter(
            "apiome_http_server_errors",
            "Requests answered with a 5xx status, by route template and method.",
            ("route", "method"),
            registry=None,
        )
        # Statements per request: the spread as one histogram for the process, and the sum by route
        # (one series per route, not one per bucket), so a route's average is sum / requests.
        self.sql_statements = Histogram(
            "apiome_http_request_sql_statements",
            "SQL statements a request sent to PostgreSQL.",
            buckets=SQL_STATEMENT_BUCKETS,
            registry=None,
        )
        self.sql_statements_by_route = Counter(
            "apiome_http_sql_statements",
            "SQL statements requests sent to PostgreSQL, by route template and method.",
            ("route", "method"),
            registry=None,
        )
        self.client_requests = Counter(
            "apiome_http_client_requests",
            "Requests answered, by the kind of client that sent them.",
            ("client",),
            registry=None,
        )
        # Every client has a series from the start, at 0. Kept, so a request looks none up.
        self._by_client = {client: self.client_requests.labels(client) for client in CLIENTS}

    def collectors(self) -> List[Any]:
        """The metric objects, to register in a registry."""
        return [
            self.duration,
            self.server_errors,
            self.sql_statements,
            self.sql_statements_by_route,
            self.client_requests,
            _InFlightCollector(),
            _RequestThreadsCollector(),
        ]

    def observe(
        self,
        *,
        route: str,
        method: str,
        status_code: int,
        seconds: float,
        sql_statements: int,
        client: str = OTHER,
    ) -> None:
        """Record one answered request.

        Args:
            route: The route template, or :data:`UNMATCHED_ROUTE` (see :func:`route_label`).
            method: The request's method (folded by :func:`method_label`).
            status_code: The status answered.
            seconds: Time to answer, in seconds.
            sql_statements: SQL statements the request ran.
            client: The client that sent it (:func:`app.outcome_metrics.client_label`).
        """
        method_name = method_label(method)
        status = status_class(status_code)
        self.duration.labels(route, method_name, status).observe(max(0.0, float(seconds)))
        statements = max(0, int(sql_statements))
        self.sql_statements.observe(statements)
        if statements:
            self.sql_statements_by_route.labels(route, method_name).inc(statements)
        if status == "5xx":
            self.server_errors.labels(route, method_name).inc()
        self._by_client.get(client, self._by_client[OTHER]).inc()


class _InFlightCollector:
    """``apiome_http_requests_in_flight``, read from the request middleware's own count at scrape.

    Reading the existing count costs a request nothing; a gauge of its own would take a lock twice
    per request.
    """

    def collect(self) -> Iterator[Metric]:
        from .observability import metrics  # observability imports this module

        family = GaugeMetricFamily("apiome_http_requests_in_flight", "Requests being answered now.")
        family.add_metric([], float(metrics.in_flight))
        yield family


class _RequestThreadsCollector:
    """Request threads busy and the most there can be (:func:`app.request_threads.request_threads_in_use`)."""

    def collect(self) -> Iterator[Metric]:
        from .request_threads import request_threads_in_use

        threads = request_threads_in_use()
        if threads is None:
            return
        busy, most = threads
        family = GaugeMetricFamily("apiome_request_threads_busy", "Request worker threads busy now.")
        # Less the one this collection is answered on (app.internal_metrics_routes is a plain function).
        family.add_metric([], float(max(0, busy - 1)))
        yield family
        limit = GaugeMetricFamily("apiome_request_threads_max", "The most request worker threads there can be.")
        limit.add_metric([], float(most))
        yield limit


# -------------------------------------------------------------------------------------------------
# Every process: database pool, import and export, job runner, scheduler, job queue
# -------------------------------------------------------------------------------------------------


QueueReader = Callable[[int], Tuple[List[Mapping[str, Any]], List[Mapping[str, Any]], List[Mapping[str, Any]]]]


def _read_queue(window_seconds: int) -> Tuple[List[Mapping[str, Any]], ...]:
    """The job queue's three aggregate reads (:func:`app.job_metrics.read_queue_rows`) on ``db``."""
    from .database import db
    from .job_metrics import read_queue_rows

    return read_queue_rows(db, window_seconds)


def _started_tasks() -> List[str]:
    """The background tasks this process started (:func:`app.process_role.started_tasks`)."""
    from .process_role import started_tasks

    return list(started_tasks())


class ServiceCollector:
    """Collects the metrics every process publishes, read fresh at each scrape.

    Args:
        tasks: Returns the background tasks this process started; decides whether the runner,
            scheduler and job queue metrics are published.
        queue_reader: Runs the job queue reads for a window in seconds.
    """

    def __init__(
        self,
        *,
        tasks: Callable[[], Iterable[str]] = _started_tasks,
        queue_reader: QueueReader = _read_queue,
    ) -> None:
        self._tasks = tasks
        self._queue_reader = queue_reader

    def collect(self) -> Iterator[Metric]:
        """Every family; one that cannot be read is left out and logged, never raised."""
        tasks = set(self._tasks())
        parts: List[Callable[[], Iterable[Metric]]] = [
            _build_families,
            _db_pool_families,
            _import_export_families,
            _outcome_families,
        ]
        if "job_runner" in tasks:
            parts.append(_runner_families)
        if "job_scheduler" in tasks:
            parts.append(_scheduler_families)
            parts.append(self._queue_families)
        if tasks & {"job_runner", "job_scheduler"}:
            parts.append(_lease_families)
        for part in parts:
            try:
                yield from list(part())
            except Exception as exc:  # noqa: BLE001 - a metric must never fail the scrape
                _log.warning("metrics.collect_failed", part=part.__name__, error=type(exc).__name__)

    def _queue_families(self) -> Iterable[Metric]:
        """The job queue, published by the active scheduler only (one process per installation)."""
        from .job_scheduler import scheduler_status

        if not scheduler_status().get("leader"):
            return []
        return queue_families(self._queue_reader)


def build_info_family(running: str) -> Metric:
    """``apiome_build_info``: always 1, with the release a process runs as its ``version`` label.

    Args:
        running: The version, as the service's package has it. MCP and the mock pass theirs.
    """
    family = GaugeMetricFamily("apiome_build_info", "The release this process runs, always 1.", labels=("version",))
    family.add_metric([running], 1.0)
    return family


@lru_cache(maxsize=1)
def _running_release() -> Optional[str]:
    """The apiome-rest version: the installed package's, else the one in ``pyproject.toml`` beside ``src/``.

    The image does not install the project (``uv sync --no-install-project``), so it has only the file.
    """
    try:
        return version("apiome-rest")
    except PackageNotFoundError:
        pass
    try:
        return str(tomllib.loads(_MANIFEST.read_text(encoding="utf-8"))["project"]["version"])
    except (OSError, KeyError, ValueError):
        return None


def _build_families() -> Iterable[Metric]:
    """The apiome-rest version; nothing when neither the package nor its ``pyproject.toml`` is there."""
    running = _running_release()
    return [build_info_family(running)] if running else []


def _db_pool_families() -> Iterable[Metric]:
    """Database connections in use, the most allowed, and connections refused at the most."""
    from .config import settings
    from .database import connections_in_use, connections_refused

    in_use = GaugeMetricFamily("apiome_db_pool_connections_in_use", "Database connections in use now.")
    in_use.add_metric([], float(connections_in_use()))
    limit = GaugeMetricFamily(
        "apiome_db_pool_connections_max", "The most database connections in use at once (0: no limit)."
    )
    limit.add_metric([], float(int(settings.db_pool_max_in_use)))
    refused = CounterMetricFamily(
        "apiome_db_pool_exhausted", "Connections refused because the most were already in use."
    )
    refused.add_metric([], float(connections_refused()))
    return [in_use, limit, refused]


def _import_export_families() -> Iterable[Metric]:
    """Import and export jobs, stage runs and failures (:mod:`app.import_export_metrics`)."""
    from .import_export_metrics import import_export_metrics

    snapshot = import_export_metrics.snapshot()
    jobs = CounterMetricFamily(
        "apiome_import_export_jobs",
        "Import and export jobs finished, by kind, adapter or target, format and outcome.",
        labels=("kind", "adapter", "format", "outcome"),
    )
    for kind, adapters in sorted(snapshot["jobs"].items()):
        for adapter, formats in sorted(adapters.items()):
            for fmt, outcomes in sorted(formats.items()):
                for outcome, cell in sorted(outcomes.items()):
                    jobs.add_metric([kind, adapter, fmt, outcome], float(cell["count"]))
    stages = CounterMetricFamily(
        "apiome_import_export_stage_runs",
        "Import and export stages run, by kind, stage and outcome.",
        labels=("kind", "stage", "outcome"),
    )
    for kind, by_stage in sorted(snapshot["stages"].items()):
        for stage, outcomes in sorted(by_stage.items()):
            for outcome, cell in sorted(outcomes.items()):
                stages.add_metric([kind, stage, outcome], float(cell["count"]))
    failures = CounterMetricFamily(
        "apiome_import_export_failures",
        "Import and export failures, by kind, error code and adapter or target.",
        labels=("kind", "code", "adapter"),
    )
    for kind, codes in sorted(snapshot["failures"].items()):
        for code, adapters in sorted(codes.items()):
            for adapter, count in sorted(adapters.items()):
                failures.add_metric([kind, code, adapter], float(count))
    stage_failures = CounterMetricFamily(
        "apiome_import_export_stage_failures",
        "Import and export failures, by kind, format and the stage that failed.",
        labels=("kind", "format", "stage"),
    )
    for labels, count in sorted(import_export_metrics.failures_by_stage().items()):
        stage_failures.add_metric(list(labels), float(count))
    return [jobs, stages, failures, stage_failures]


def _outcome_families() -> Iterable[Metric]:
    """Imports and webhook deliveries by outcome (:mod:`app.outcome_metrics`), every outcome listed."""
    ended = CounterMetricFamily("apiome_imports", "Imports that ended, by outcome.", labels=("outcome",))
    for outcome, count in imports.counts().items():
        ended.add_metric([outcome], float(count))
    attempts = CounterMetricFamily(
        "apiome_webhook_deliveries", "Attempts at a webhook delivery, by outcome.", labels=("outcome",)
    )
    for outcome, count in webhook_deliveries.counts().items():
        attempts.add_metric([outcome], float(count))
    return [ended, attempts]


def _lease_families() -> Iterable[Metric]:
    """Jobs this process took back because their lease ran out, every registered kind listed."""
    from .job_metrics import registered_kind_names

    registered = frozenset(registered_kind_names())
    by_kind = dict.fromkeys((*sorted(registered), OTHER), 0)
    for kind, count in job_leases_expired.counts().items():
        by_kind[_kind_label(kind, registered)] += count
    family = CounterMetricFamily(
        "apiome_job_leases_expired", "Jobs taken back because their lease ran out, by kind.", labels=("kind",)
    )
    for kind, count in by_kind.items():
        family.add_metric([kind], float(count))
    return [family]


#: Job runner counters (:func:`app.job_runner.runner_status`) and their ``outcome`` label.
_RUNNER_OUTCOMES = (
    ("succeeded_total", "succeeded"),
    ("failed_total", "failed"),
    ("cancelled_total", "cancelled"),
    ("timed_out_total", "timed_out"),
    ("memory_killed_total", "memory_killed"),
    ("released_total", "released"),
)


def _runner_families() -> Iterable[Metric]:
    """This worker's jobs by outcome, its slots by pool, and whether it hears new jobs."""
    from .job_runner import runner_status

    status = runner_status()
    finished = CounterMetricFamily(
        "apiome_job_runner_jobs", "Jobs this process finished, by outcome.", labels=("outcome",)
    )
    for key, outcome in _RUNNER_OUTCOMES:
        finished.add_metric([outcome], float(status.get(key) or 0))
    slots = GaugeMetricFamily("apiome_job_pool_slots", "Job slots of this process, by pool.", labels=("pool",))
    busy = GaugeMetricFamily(
        "apiome_job_pool_slots_busy", "Job slots of this process running a job now, by pool.", labels=("pool",)
    )
    for pool, cell in sorted((status.get("pools") or {}).items()):
        slots.add_metric([pool], float(cell.get("size") or 0))
        busy.add_metric([pool], float(cell.get("running") or 0))
    listening = GaugeMetricFamily(
        "apiome_job_runner_listening", "1 when this process hears new jobs at once, 0 when it polls only."
    )
    listening.add_metric([], 1.0 if status.get("listening") else 0.0)
    return [finished, slots, busy, listening]


def _scheduler_families() -> Iterable[Metric]:
    """Whether this scheduler is the active one, its last pass and what it enqueued."""
    from .job_scheduler import scheduler_status

    status = scheduler_status()
    leader = GaugeMetricFamily("apiome_scheduler_leader", "1 when this process is the active scheduler.")
    leader.add_metric([], 1.0 if status.get("leader") else 0.0)
    families: List[Metric] = [leader]
    last_tick = status.get("last_tick_at")
    if last_tick is not None:
        age = GaugeMetricFamily(
            "apiome_scheduler_last_pass_age_seconds", "Seconds since this scheduler last looked for due work."
        )
        age.add_metric([], max(0.0, time.time() - float(last_tick)))
        families.append(age)
    enqueued = CounterMetricFamily("apiome_scheduler_enqueued", "Scheduled jobs this process enqueued.")
    enqueued.add_metric([], float(status.get("enqueued_total") or 0))
    skipped = CounterMetricFamily(
        "apiome_scheduler_skipped", "Scheduled runs this process skipped because one was still queued."
    )
    skipped.add_metric([], float(status.get("skipped_total") or 0))
    return families + [enqueued, skipped]


def _kind_label(kind: str, registered: frozenset) -> str:
    """A job kind's label: its name when this release registers it, else :data:`OTHER`."""
    return kind if kind in registered else OTHER


def _fold_kinds(rows: Iterable[Mapping[str, Any]], registered: frozenset) -> Dict[str, Dict[str, Any]]:
    """The per-kind rows of the queue reads (not the per-tenant ones), by kind label.

    Rows of kinds this release does not register are summed into :data:`OTHER`; their run-time
    quantiles cannot be summed and are left out.
    """
    by_kind: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        if not int(row.get("all_tenants") or 0):
            continue  # a (kind, tenant) row: tenants are never a label
        label = _kind_label(str(row["kind"]), registered)
        entry = by_kind.setdefault(label, {})
        for key, value in row.items():
            if key in ("kind", "tenant_id", "all_tenants") or value is None:
                continue
            if key == "oldest_queued_seconds":
                entry[key] = max(float(value), float(entry.get(key) or 0.0))
            elif key in ("duration_percentiles", "duration_max"):
                if label != OTHER:
                    entry[key] = value
            else:
                entry[key] = float(entry.get(key) or 0.0) + float(value)
    return by_kind


def queue_families(reader: QueueReader) -> List[Metric]:
    """The shared job queue's metrics, read now.

    Args:
        reader: Runs :func:`app.job_metrics.read_queue_rows` for a window in seconds.

    Returns:
        The families; ``apiome_job_queue_read_ok`` is 0 and nothing else is returned when the read
        fails (the error is logged).
    """
    from .job_metrics import AlertThresholds, registered_kind_names, scheduled_names

    read_ok = GaugeMetricFamily("apiome_job_queue_read_ok", "1 when the last read of the job table worked.")
    thresholds = AlertThresholds.from_settings()
    try:
        live, window, schedules = reader(thresholds.window_seconds)
    except Exception as exc:  # noqa: BLE001 - the queue being unreadable is itself the reading
        _log.warning("metrics.job_queue_read_failed", error=type(exc).__name__)
        read_ok.add_metric([], 0.0)
        return [read_ok]
    read_ok.add_metric([], 1.0)

    registered = frozenset(registered_kind_names())
    live_by_kind = _fold_kinds(live, registered)
    window_by_kind = _fold_kinds(window, registered)
    kinds = sorted(set(registered) | set(live_by_kind) | set(window_by_kind))

    queued = GaugeMetricFamily("apiome_jobs_queued", "Jobs queued, due or not, by kind.", labels=("kind",))
    waiting = GaugeMetricFamily("apiome_jobs_waiting", "Jobs due and waiting for a worker, by kind.", labels=("kind",))
    oldest = GaugeMetricFamily(
        "apiome_jobs_oldest_waiting_seconds", "How long the oldest due job has waited, by kind.", labels=("kind",)
    )
    running = GaugeMetricFamily("apiome_jobs_running", "Jobs running now, by kind.", labels=("kind",))
    for kind in kinds:
        entry = live_by_kind.get(kind, {})
        queued.add_metric([kind], float(entry.get("queued") or 0))
        waiting.add_metric([kind], float(entry.get("queued_due") or 0))
        oldest.add_metric([kind], float(entry.get("oldest_queued_seconds") or 0))
        running.add_metric([kind], float(entry.get("running") or 0))

    window_seconds = GaugeMetricFamily(
        "apiome_jobs_window_seconds", "The window the finished-job figures cover, in seconds."
    )
    window_seconds.add_metric([], float(thresholds.window_seconds))
    finished = GaugeMetricFamily(
        "apiome_jobs_finished_in_window",
        "Jobs finished in the window, by kind and outcome (succeeded, failed, cancelled).",
        labels=("kind", "outcome"),
    )
    retried = GaugeMetricFamily(
        "apiome_jobs_retried_in_window", "Jobs finished in the window that needed a retry, by kind.", labels=("kind",)
    )
    lease_expiries = GaugeMetricFamily(
        "apiome_jobs_lease_expiries_in_window", "Jobs that lost their lease in the window, by kind.", labels=("kind",)
    )
    run_time = GaugeMetricFamily(
        "apiome_jobs_run_time_seconds",
        "Run time of the jobs finished in the window, by kind and quantile (1 is the longest).",
        labels=("kind", "quantile"),
    )
    for kind in kinds:
        entry = window_by_kind.get(kind, {})
        for outcome in ("succeeded", "failed", "cancelled"):
            finished.add_metric([kind, outcome], float(entry.get(outcome) or 0))
        retried.add_metric([kind], float(entry.get("retried") or 0))
        lease_expiries.add_metric([kind], float(entry.get("lease_expiries") or 0))
        values = _run_time_values(entry)
        for quantile, key in _RUN_TIME_QUANTILES:
            if values.get(key) is not None:
                run_time.add_metric([kind, quantile], float(values[key]))

    known_schedules = frozenset(scheduled_names())
    lag = GaugeMetricFamily(
        "apiome_schedule_lag_seconds",
        "How long a schedule has been due without being enqueued, by schedule.",
        labels=("schedule",),
    )
    for row in schedules:
        name = str(row.get("name") or "")
        if name in known_schedules:
            lag.add_metric([name], float(row.get("lag_seconds") or 0))
    return [read_ok, queued, waiting, oldest, running, window_seconds, finished, retried, lease_expiries, run_time, lag]


def _run_time_values(entry: Mapping[str, Any]) -> Dict[str, Optional[float]]:
    """``p50``, ``p95``, ``p99`` and ``max`` of a kind's window row; ``None`` where there is none."""
    percentiles = entry.get("duration_percentiles") or []
    values: Dict[str, Optional[float]] = {"p50": None, "p95": None, "p99": None, "max": None}
    for key, value in zip(("p50", "p95", "p99"), percentiles):
        values[key] = None if value is None else float(value)
    if entry.get("duration_max") is not None:
        values["max"] = float(entry["duration_max"])
    return values


# -------------------------------------------------------------------------------------------------
# Registries
# -------------------------------------------------------------------------------------------------


def build_registry(
    *,
    http: Optional[HttpMetrics] = None,
    service: Optional[ServiceCollector] = None,
    browser: Optional[BrowserMetrics] = None,
) -> CollectorRegistry:
    """A registry with the request metrics (when given) and the every-process metrics.

    Args:
        http: The request metrics; REST passes them, the worker and scheduler do not.
        service: The every-process collector; a default :class:`ServiceCollector` when ``None``.
        browser: The browsers' timings; REST passes them, the worker and scheduler do not.

    Returns:
        A registry for :func:`render`.
    """
    registry = CollectorRegistry(auto_describe=False)
    for metrics in (http, browser):
        for collector in metrics.collectors() if metrics is not None else ():
            registry.register(collector)
    registry.register(service or ServiceCollector())
    return registry


def render(registry: CollectorRegistry) -> bytes:
    """The registry in the Prometheus text format (:data:`CONTENT_TYPE`)."""
    return generate_latest(registry)


#: This process's request metrics, recorded by :class:`app.observability.ObservabilityMiddleware`.
http_metrics = HttpMetrics()

#: What REST serves on ``/v1/internal/metrics``.
rest_registry = build_registry(http=http_metrics, browser=browser_metrics)

#: What the worker and the scheduler serve on ``/metrics`` of their health port.
role_registry = build_registry()


def observe_request(
    scope: Mapping[str, Any], *, method: str, status_code: int, seconds: float, sql_statements: int
) -> None:
    """Record one answered request in :data:`http_metrics`; never raises.

    Args:
        scope: The request's ASGI scope, after routing (gives the route template and the client).
        method: The request's method.
        status_code: The status answered.
        seconds: Time to answer, in seconds.
        sql_statements: SQL statements the request ran.
    """
    try:
        http_metrics.observe(
            route=route_label(scope),
            method=method,
            status_code=status_code,
            seconds=seconds,
            sql_statements=sql_statements,
            client=client_label(scope),
        )
    except Exception as exc:  # noqa: BLE001 - a metric must never fail the request it measures
        _log.warning("metrics.observe_failed", error=type(exc).__name__)
