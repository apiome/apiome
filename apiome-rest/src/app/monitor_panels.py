"""The dashboard's named panels, and the queries the server holds for them (OPS-1.6, #8177).

The monitor site (``/monitor``, OPS-1.26) draws the Operations dashboard of
``docs/mockups/ops-dashboard/index.html``. Its browser must not reach the metrics database, and
must not be able to send it a query of its own. So a caller of the monitor API names a **panel**
and a **time range**; the query is here, in :data:`PANELS`, and no route accepts one.

A panel is one of four kinds, each shaped for the chart kit of #8178
(``apiome-ui/src/app/components/ui/opsCharts``):

* ``series``: lines, a stack or a health strip. ``times`` in epoch milliseconds, shared by every
  series; each series has one value per time.
* ``heatmap``: counts per time column and bucket.
* ``table``: rows of cells, for a range as a whole.
* ``events``: the operations timeline (OPS-1.5), from PostgreSQL.

**The step is chosen from the range** (:func:`choose_step`): the smallest of :data:`STEPS` that
gives at most :data:`MAX_POINTS` points, so a 30-day view is 240 points and never 172,800. Start
and end are put on that step's grid, which is what the metrics database does itself; the last
point is the step in progress.

**A gap is a gap.** A time without a reading is ``null``. No query here ends in ``or vector(0)``;
the one place a zero is filled in (:func:`_zero_where_read`) is a counter that has not counted yet,
or a job type or statement that was not there yet, at a time its neighbours were read. A stack needs it: a band
with a gap is a gap in the whole stack.

**Each panel answers on its own** (:func:`evaluate`): ``ok``, ``no_data`` or ``unavailable``.

**PostgreSQL's own state comes from here too** (:func:`postgres_state`). Whether it can be reached, and
since when it cannot, is read from the metrics database, never from PostgreSQL. While it cannot, a
panel PostgreSQL feeds (``Panel.from_postgres``) stops at the last reading and says so
(``stopped_at``), and the timeline is not read at all.

**A short cache** (:class:`QueryCache`) holds each query's answer for 15 seconds to 5 minutes,
by its step, and lets panels that read the same series (the request histogram feeds four) share one
query, also when they are asked for at the same moment.

Adding a panel: add a :class:`Panel` to :data:`PANELS` and a row to the table in
``apiome-docs/docs/admin/operating-apiome.mdx``. ``tests/test_monitor_panels.py`` checks every
query against the metric names the services publish.
"""

from __future__ import annotations

import math
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from . import adoption
from .browser_timings import APPS as BROWSER_APPS
from .config import settings
from .logging_config import get_logger
from .monitor_metrics import MetricsStore, MetricsUnavailableError, Sample, SeriesData
from .ops_rules import MINUTE, NOT_READ, RULES, Period, advance, evaluate_rules, levels, rule_name
from .probe_readings import ADDRESSES as PROBE_ADDRESSES
from .probe_readings import STEPS as PROBE_STEPS
from .product_use import ACTIVE_WITHIN, FORMAT_NONE, FORMAT_OTHER, IMPORT_ORDER, SIGN_UP_STEPS
from .product_use import INTERVAL_SECONDS as COUNT_INTERVAL_SECONDS

__all__ = [
    "MAX_POINTS",
    "MAX_SPAN_SECONDS",
    "MIN_SPAN_SECONDS",
    "PANELS",
    "RANGES",
    "STATUS_NO_DATA",
    "STATUS_OK",
    "STATUS_UNAVAILABLE",
    "STEPS",
    "Panel",
    "PanelContext",
    "PostgresState",
    "QueryCache",
    "RangeError",
    "TimeWindow",
    "cache_seconds",
    "catalogue",
    "choose_step",
    "evaluate",
    "histogram_quantile",
    "parse_retention",
    "postgres_state",
    "query_cache",
    "resolve_window",
    "unknown_panel",
]

_log = get_logger("app.monitor_panels")

# --------------------------------------------------------------------------------------------
# Time: ranges, steps and the grid
# --------------------------------------------------------------------------------------------

#: The ranges the dashboard's buttons ask for, in seconds.
RANGES: Mapping[str, int] = {
    "1h": 3600,
    "6h": 6 * 3600,
    "24h": 24 * 3600,
    "7d": 7 * 86400,
    "30d": 30 * 86400,
}

#: The range of a request that names none.
DEFAULT_RANGE = "6h"

#: The shortest and the longest range (a zoom may be shorter than an hour).
MIN_SPAN_SECONDS = 60
MAX_SPAN_SECONDS = 30 * 86400

#: The most points one series has, about (the grid adds one or two at its ends).
MAX_POINTS = 300

#: How often the metrics database reads each service (``deploy/metrics/scrape.yml``).
SCRAPE_INTERVAL_SECONDS = 15

#: The steps a range may be drawn at, in seconds.
STEPS: Tuple[int, ...] = (15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400)

#: How long the answer to "does PostgreSQL answer" is reused, in seconds.
STATE_CACHE_SECONDS = 5

#: How long a count of what the metrics database keeps is held: counting must not cost more than it tells.
KEPT_CACHE_SECONDS = 60

STATUS_OK = "ok"
STATUS_NO_DATA = "no_data"
STATUS_UNAVAILABLE = "unavailable"


class RangeError(ValueError):
    """The time range asked for cannot be answered; the text says why, for the caller."""


@dataclass(frozen=True)
class TimeWindow:
    """A time range on its step's grid, in epoch seconds. ``end - start`` is a multiple of ``step``."""

    start: int
    end: int
    step: int

    @property
    def span(self) -> int:
        """Seconds from the first point to the last."""
        return self.end - self.start

    @property
    def count(self) -> int:
        """How many points the grid has."""
        return self.span // self.step + 1

    @property
    def rate_window(self) -> int:
        """The window a rate is taken over: the step, and never fewer than four readings."""
        return max(self.step, 4 * SCRAPE_INTERVAL_SECONDS)

    @property
    def hour_window(self) -> int:
        """The window of a count "per hour": an hour, and never less than the step, so none is missed."""
        return max(self.step, 3600)

    @property
    def quarter_window(self) -> int:
        """The window of a percentile of few readings: 15 minutes, and never less than the step."""
        return max(self.step, 900)

    @property
    def count_window(self) -> int:
        """The window of a number counted once an hour: two of its runs, and never less than the step."""
        return max(self.step, 2 * COUNT_INTERVAL_SECONDS)

    def times_ms(self) -> List[int]:
        """The grid's times, in epoch milliseconds."""
        return [(self.start + i * self.step) * 1000 for i in range(self.count)]

    def previous(self) -> "TimeWindow":
        """The period of the same length that ends where this one starts."""
        return TimeWindow(self.start - self.span, self.start, self.step)


def choose_step(span_seconds: float, max_points: int = MAX_POINTS) -> int:
    """The smallest step of :data:`STEPS` that draws ``span_seconds`` in at most ``max_points``."""
    for step in STEPS:
        if span_seconds / step <= max_points:
            return step
    return STEPS[-1]


def cache_seconds(step: int) -> int:
    """How long a query's answer is reused: an eighth of its step, 15 seconds to 5 minutes."""
    return min(300, max(SCRAPE_INTERVAL_SECONDS, step // 8 // 15 * 15))


_RETENTION = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([hdwMy]?)\s*$")
_RETENTION_UNIT = {"h": 3600, "d": 86400, "w": 7 * 86400, "M": 31 * 86400, "y": 365 * 86400, "": 31 * 86400}


def parse_retention(text: Optional[str]) -> int:
    """Seconds of history kept, from the metrics database's own setting (``60d``, ``8w``, ``1y``).

    A bare number is months, as VictoriaMetrics reads it. Anything else is 60 days.
    """
    match = _RETENTION.match(text or "")
    if not match:
        return 60 * 86400
    return max(86400, int(float(match.group(1)) * _RETENTION_UNIT[match.group(2)]))


def _epoch(moment: datetime) -> float:
    """A datetime as epoch seconds; one without a zone is UTC."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def resolve_window(
    *,
    range_name: Optional[str] = None,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    now: Optional[float] = None,
    retention_seconds: int = 60 * 86400,
    max_points: int = MAX_POINTS,
) -> TimeWindow:
    """Turn what a caller asked for into a window on a step's grid.

    Args:
        range_name: One of :data:`RANGES`, ending now. :data:`DEFAULT_RANGE` when nothing is given.
        start: Start of a zoomed range; needs ``end``.
        end: End of a zoomed range; a time after now is now.
        now: The current time in epoch seconds (tests).
        retention_seconds: How much history the metrics database keeps.
        max_points: The most points a series may have.

    Returns:
        The window: the start moved back and the end moved forward to the step's grid.

    Raises:
        RangeError: An unknown range name; a range and a start or end together; a start without
            an end; a range shorter than a minute, longer than 30 days, or starting before the
            history that is kept.
    """
    current = time.time() if now is None else float(now)
    if start is not None or end is not None:
        if range_name is not None:
            raise RangeError("Give a range, or a start and an end, not both.")
        if start is None or end is None:
            raise RangeError("A zoomed range needs both a start and an end.")
        first, last = _epoch(start), min(_epoch(end), current)
    else:
        name = range_name or DEFAULT_RANGE
        if name not in RANGES:
            raise RangeError(f"range must be one of: {', '.join(RANGES)}.")
        first, last = current - RANGES[name], current
    span = last - first
    if span < MIN_SPAN_SECONDS:
        raise RangeError("The range must be at least a minute long and start before now.")
    if span > MAX_SPAN_SECONDS + 1:
        raise RangeError("The range must be 30 days at most.")
    if first < current - retention_seconds:
        days = retention_seconds // 86400
        raise RangeError(f"The range starts before the history that is kept ({days} days).")
    step = choose_step(span, max_points)
    return TimeWindow(
        start=int(math.floor(first / step)) * step,
        end=int(math.ceil(last / step)) * step,
        step=step,
    )


# --------------------------------------------------------------------------------------------
# The short cache
# --------------------------------------------------------------------------------------------


class _Flight:
    """One query being asked: the callers that want the same answer wait for it."""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.value: Any = None
        self.error: Optional[BaseException] = None


class QueryCache:
    """Answers of queries, kept for a short time, with one asker per query at a time.

    A failure is never kept: the next caller asks again.

    Args:
        max_entries: The most answers held; the least recently used goes first.
    """

    def __init__(self, max_entries: int = 256) -> None:
        self._max = max_entries
        self._entries: "OrderedDict[Any, Tuple[float, Any]]" = OrderedDict()
        self._flights: Dict[Any, _Flight] = {}
        self._lock = threading.Lock()

    def clear(self) -> None:
        """Forget every answer."""
        with self._lock:
            self._entries.clear()

    def get(self, key: Any, ttl: float, load: Callable[[], Any], wait_seconds: float) -> Any:
        """The answer for ``key``: a kept one, the one another caller is asking for, or ``load()``.

        Args:
            key: What identifies the query: its text and its window.
            ttl: Seconds the answer is kept.
            load: Asks the question.
            wait_seconds: The longest to wait for another caller's answer.

        Raises:
            MetricsUnavailableError: ``load`` raised it, here or for the caller waited on, or the
                wait ran out.
        """
        with self._lock:
            kept = self._entries.get(key)
            if kept is not None and kept[0] > time.monotonic():
                self._entries.move_to_end(key)
                return kept[1]
            flight = self._flights.get(key)
            leads = flight is None
            if flight is None:
                flight = self._flights[key] = _Flight()
        if not leads:
            if not flight.done.wait(wait_seconds):
                raise MetricsUnavailableError("waited too long for the same query")
            if flight.error is not None:
                raise MetricsUnavailableError(str(flight.error)) from flight.error
            return flight.value
        try:
            value = load()
        except BaseException as exc:
            flight.error = exc
            raise
        else:
            flight.value = value
            with self._lock:
                self._entries[key] = (time.monotonic() + ttl, value)
                self._entries.move_to_end(key)
                while len(self._entries) > self._max:
                    self._entries.popitem(last=False)
            return value
        finally:
            with self._lock:
                self._flights.pop(key, None)
            flight.done.set()


_cache = QueryCache()


def query_cache() -> QueryCache:
    """The process's cache of answers from the metrics database."""
    return _cache


class PanelContext:
    """What a panel needs to answer: the metrics database, the cache and the events reader.

    Args:
        store: The client of the metrics database.
        cache: The short cache.
        read_events: ``(since, until) -> events``, newest first (PostgreSQL); raises when it
            cannot be read.
        read_backups: ``() -> {"age_seconds", "missed_nights", "days"}``, from the backup
            manifests on disk.
        read_backup_history: ``(now) -> history``, the backups of the last 30 days as
            :func:`app.backup_status.collect_backup_history` returns them.
        read_rules: ``(since) -> periods``, the alert rules' recorded periods as
            :func:`app.ops_incidents.read_rule_periods` returns them (PostgreSQL); raises when they
            cannot be read.
        read_record: ``() -> record``, :func:`app.ops_incidents.read_record` (PostgreSQL); raises when it
            cannot be read.
    """

    def __init__(
        self,
        store: MetricsStore,
        cache: Optional[QueryCache] = None,
        read_events: Optional[Callable[[datetime, datetime], List[Dict[str, Any]]]] = None,
        read_backups: Optional[Callable[[], Dict[str, Any]]] = None,
        read_backup_history: Optional[Callable[[datetime], Dict[str, Any]]] = None,
        read_rules: Optional[Callable[[datetime], Optional[Dict[str, Any]]]] = None,
        read_record: Optional[Callable[[], Dict[str, Any]]] = None,
    ) -> None:
        self.store = store
        self.cache = cache if cache is not None else _cache
        self.read_events = read_events
        self.read_backups = read_backups
        self.read_backup_history = read_backup_history
        self.read_rules = read_rules
        self.read_record = read_record

    @staticmethod
    def _render(expr: str, window: TimeWindow) -> str:
        """Put the window into a query: ``$window`` for a rate, ``$hour`` for a count per hour,
        ``$quarter`` for a percentile of few readings, ``$count`` for a number counted once an hour and
        ``$range`` for the whole range."""
        return (
            expr.replace("$window", f"{window.rate_window}s")
            .replace("$hour", f"{window.hour_window}s")
            .replace("$quarter", f"{window.quarter_window}s")
            .replace("$count", f"{window.count_window}s")
            .replace("$range", f"{window.span}s")
        )

    def range(self, expr: str, window: TimeWindow) -> List[SeriesData]:
        """``expr`` at every step of ``window``, from the cache when it has it."""
        query = self._render(expr, window)
        return self.cache.get(
            ("range", query, window.start, window.end, window.step),
            cache_seconds(window.step),
            lambda: self.store.query_range(query, window.start, window.end, window.step),
            self.store.timeout_seconds + 1,
        )

    def instant(self, expr: str, window: TimeWindow) -> List[Sample]:
        """``expr`` once, at the end of ``window``, from the cache when it has it."""
        query = self._render(expr, window)
        return self.cache.get(
            ("instant", query, window.end),
            cache_seconds(window.step),
            lambda: self.store.query(query, window.end),
            self.store.timeout_seconds + 1,
        )

    def latest(self, expr: str) -> List[Sample]:
        """``expr`` once, now, whatever range is on screen; kept for :data:`STATE_CACHE_SECONDS`."""
        return self.cache.get(
            ("latest", expr),
            STATE_CACHE_SECONDS,
            lambda: self.store.query(expr, int(time.time()), fresh=True),
            self.store.timeout_seconds + 1,
        )

    def kept(self, expr: str) -> List[Sample]:
        """``expr`` once, now, for what the metrics database keeps and uses (:data:`KEPT_CACHE_SECONDS`)."""
        return self.cache.get(
            ("kept", expr),
            KEPT_CACHE_SECONDS,
            lambda: self.store.query(expr, int(time.time()), fresh=True),
            self.store.timeout_seconds + 1,
        )

    def written_at(self, expr: str, moment: int) -> List[Sample]:
        """``expr`` once, at ``moment`` (epoch seconds), when what it reads was written."""
        return self.cache.get(
            ("written", expr, moment),
            cache_seconds(COUNT_INTERVAL_SECONDS),
            lambda: self.store.query(expr, moment, fresh=True),
            self.store.timeout_seconds + 1,
        )


# --------------------------------------------------------------------------------------------
# Arithmetic on what the metrics database returned
# --------------------------------------------------------------------------------------------

Values = List[Optional[float]]
#: One series of a ``series`` panel: id, name, one value per time.
Line = Tuple[str, str, Values]


def _grid(window: TimeWindow, points: Mapping[int, float]) -> Values:
    """Readings by epoch second as one value per point of the grid; a time without one is ``None``."""
    values: Values = [None] * window.count
    for moment, value in points.items():
        offset = moment - window.start
        if offset % window.step == 0 and 0 <= offset // window.step < window.count:
            values[offset // window.step] = value
    return values


def _by_label(series: Sequence[SeriesData], window: TimeWindow, label: str) -> Dict[str, Values]:
    """Range results as grids, by the value of ``label``."""
    return {s.labels[label]: _grid(window, s.points) for s in series if s.labels.get(label)}


def _upper(le: str) -> Optional[float]:
    """A histogram bucket's upper bound from its ``le`` label (``+Inf`` is infinity)."""
    try:
        return float(le)
    except (TypeError, ValueError):
        return None


def histogram_quantile(q: float, buckets: Sequence[Tuple[float, float]]) -> Optional[float]:
    """The ``q`` quantile of a cumulative histogram, as Prometheus computes it.

    Args:
        q: The quantile, between 0 and 1.
        buckets: ``(upper bound, count at or under it)``, the last bound being infinity.

    Returns:
        The value, found by a straight line inside the bucket it falls in; the largest finite
        bound when it falls in the last bucket; ``None`` when nothing was counted.
    """
    ordered = sorted(buckets)
    if not ordered or not math.isinf(ordered[-1][0]):
        return None
    total = ordered[-1][1]
    if total <= 0:
        return None
    rank = q * total
    lower, below = 0.0, 0.0
    for upper, count in ordered:
        if count >= rank:
            if math.isinf(upper):
                return lower
            if count <= below:
                return upper
            return lower + (upper - lower) * (rank - below) / (count - below)
        lower, below = upper, count
    return lower


def _quantiles(by_upper: Mapping[float, Values], count: int, qs: Sequence[float]) -> List[Values]:
    """For each quantile, one value per time from cumulative bucket counts by upper bound."""
    out: List[Values] = [[None] * count for _ in qs]
    for i in range(count):
        column = [(upper, values[i]) for upper, values in by_upper.items() if values[i] is not None]
        for n, q in enumerate(qs):
            out[n][i] = histogram_quantile(q, column)  # type: ignore[arg-type]
    return out


def _zero_where_read(lines: List[Line]) -> List[Line]:
    """Give a series 0 at the times it has no reading and another series of the panel has one.

    A counter with a label appears only once it has counted (no request was ever answered 5xx, so
    there is no ``5xx`` series). At a time its neighbours were read, that is a zero. At a time
    nothing was read, it stays a gap. The same holds for a job type a newer version added: before
    it, none was waiting.
    """
    if not lines:
        return lines
    count = len(lines[0][2])
    read = [any(line[2][i] is not None for line in lines) for i in range(count)]
    return [
        (key, name, [0.0 if value is None and read[i] else value for i, value in enumerate(values)])
        for key, name, values in lines
    ]


def _tidy(value: Optional[float]) -> Optional[float]:
    """A reading as it is sent: six significant digits, which is finer than any chart draws."""
    return None if value is None else float(f"{value:.6g}")


def _finite(values: Sequence[Optional[float]]) -> List[float]:
    """The readings of a series, without its gaps."""
    return [value for value in values if value is not None]


# --------------------------------------------------------------------------------------------
# The queries. Every metric is one a service publishes (operating-apiome.mdx › Metrics history).
# --------------------------------------------------------------------------------------------

#: Requests by response time bucket, for every service: the percentiles, the heatmap and the
#: health strip all read this one.
Q_BUCKETS = "sum by (job, le) (increase(apiome_http_request_duration_seconds_bucket[$window]))"
#: Requests a second by status class, for every service.
Q_REQUESTS = "sum by (job, status_class) (rate(apiome_http_request_duration_seconds_count[$window]))"
#: The share of readings each service answered.
Q_UP = "avg by (job) (avg_over_time(up[$window]))"
#: How long the oldest due job has waited, by kind.
Q_OLDEST_WAITING = "max by (kind) (max_over_time(apiome_jobs_oldest_waiting_seconds[$window]))"
#: Requests by route and response time bucket over the whole range (REST).
Q_ROUTE_BUCKETS = 'sum by (route, le) (increase(apiome_http_request_duration_seconds_bucket{job="rest"}[$range]))'
#: 5xx answers by route over the whole range (REST).
Q_ROUTE_ERRORS = (
    'sum by (route) (increase(apiome_http_request_duration_seconds_count{job="rest",status_class="5xx"}[$range]))'
)
#: Requests by route and response time bucket at each step of a coarse grid (REST): the trend
#: column of the slowest routes.
Q_ROUTE_TREND = 'sum by (route, le) (increase(apiome_http_request_duration_seconds_bucket{job="rest"}[$window]))'
#: SQL statements by route over the whole range (REST).
Q_ROUTE_STATEMENTS = 'sum by (route) (increase(apiome_http_sql_statements_total{job="rest"}[$range]))'
#: Database connections the services hold, and the most they may hold.
Q_CONNECTIONS = "sum(max_over_time(apiome_db_pool_connections_in_use[$window]))"
Q_CONNECTIONS_MAX = "sum(max_over_time(apiome_db_pool_connections_max[$window]))"
#: REST's requests by status class over the 30 days, the hour and the 6 hours that end at each
#: time: the error budget and how fast it burns. The windows are fixed, whatever the range.
Q_BUDGET_REQUESTS = (
    'sum by (status_class) (increase(apiome_http_request_duration_seconds_count{job="rest"}[2592000s]))'
)
Q_BURN_HOUR = 'sum by (status_class) (increase(apiome_http_request_duration_seconds_count{job="rest"}[3600s]))'
Q_BURN_SIX_HOURS = (
    'sum by (status_class) (increase(apiome_http_request_duration_seconds_count{job="rest"}[21600s]))'
)
#: Requests a second by the kind of client that sent them. REST counts its own, and MCP its agents'.
Q_CLIENTS = "sum by (client) (rate(apiome_http_client_requests_total[$window]))"
#: Events too rare for a rate over a minute: each time shows the hour before it.
Q_IMPORTS = "3600 * sum by (outcome) (rate(apiome_imports_total[$hour]))"
Q_LEASES_EXPIRED = "3600 * sum(rate(apiome_job_leases_expired_total[$hour]))"
#: How late a timer runs on a service's event loop, in milliseconds.
Q_EVENT_LOOP_DELAY = (
    "1000 * histogram_quantile(0.99, sum by (job, le) (rate(apiome_event_loop_delay_seconds_bucket[$window])))"
)
#: The share of REST's request threads that are busy, over every replica: the most in each step.
Q_REQUEST_THREADS = (
    "100 * sum(max_over_time(apiome_request_threads_busy[$window])) "
    "/ sum(max_over_time(apiome_request_threads_max[$window]))"
)
#: The share of each pool's slots that run a job. A worker whose last collection in a step failed is
#: left out of that step, so a stopped worker is a gap at once, not a minute or a step later.
Q_WORKER_SLOTS = (
    "100 * sum by (pool) (avg_over_time(apiome_job_pool_slots_busy[$window]) "
    "and on (job, instance) (last_over_time(up[$window]) == 1)) "
    "/ sum by (pool) (avg_over_time(apiome_job_pool_slots[$window]) "
    "and on (job, instance) (last_over_time(up[$window]) == 1))"
)
#: Import and export failures by format and the stage that failed, over the whole range, and the
#: collections that would have read one: none failed is not the same as nobody was asked.
Q_STAGE_FAILURES = "sum by (format, stage) (increase(apiome_import_export_stage_failures_total[$range])) > 0"
Q_FAILURES_READ = 'max(max_over_time(up{job=~"rest|apiome-worker"}[$range]))'
#: Import and export failures over the whole range.
Q_IMPORT_EXPORT_FAILURES = "sum by (kind, code, adapter) (increase(apiome_import_export_failures_total[$range])) > 0"

# What the collectors of OPS-1.4 (#8175) read: PostgreSQL's statistics, the containers, the disks, the proxy.
#: PostgreSQL connections by the name each service gives its own, and the most the server accepts.
Q_PG_CONNECTIONS = "sum by (application_name) (max_over_time(apiome_pg_connections_open[$window]))"
Q_PG_CONNECTIONS_MAX = "max(max_over_time(apiome_pg_settings_max_connections[$window]))"
#: Milliseconds of PostgreSQL's time a second, by statement.
Q_PG_STATEMENT_TIME = "1000 * sum by (queryid, name) (rate(apiome_pg_statements_seconds_total[$window]))"
#: Rows deleted or replaced and not vacuumed, in percent of the rows in use, for tables of 1,000 rows or
#: more (two dead rows of four say nothing), and the percentage at which PostgreSQL vacuums a table.
Q_PG_DEAD_ROWS = (
    '100 * max by (table_name) (avg_over_time(apiome_pg_table_dead_rows{table_name!="other"}[$window])) '
    '/ (max by (table_name) (avg_over_time(apiome_pg_table_live_rows{table_name!="other"}[$window])) >= 1000)'
)
Q_PG_VACUUM_AT = "100 * max(max_over_time(apiome_pg_settings_vacuum_scale_factor[$window]))"
#: Transactions a second, by how they ended.
Q_PG_COMMITTED = "sum(rate(apiome_pg_transactions_committed_total[$window]))"
Q_PG_ROLLED_BACK = "sum(rate(apiome_pg_transactions_rolled_back_total[$window]))"
#: Checkpoints in the hour before each time: begun on schedule, and begun early.
Q_PG_CHECKPOINTS_SCHEDULED = "3600 * sum(rate(apiome_pg_checkpoints_scheduled_total[$hour]))"
Q_PG_CHECKPOINTS_FORCED = "3600 * sum(rate(apiome_pg_checkpoints_forced_total[$hour]))"
#: Megabytes a second written to temporary files.
Q_PG_TEMP_FILES = "sum(rate(apiome_pg_temp_files_written_bytes_total[$window])) / 1048576"
#: Rows of the tables read a second, by how they were found.
Q_PG_ROWS_BY_INDEX = "sum(rate(apiome_pg_rows_read_by_index_total[$window]))"
Q_PG_ROWS_BY_SCAN = "sum(rate(apiome_pg_rows_read_by_scan_total[$window]))"
#: Each statement's time and calls over the whole range, and the seconds of the range PostgreSQL was read in:
#: an installation a day old has a day of a 30-day range.
Q_PG_STATEMENT_SECONDS = "sum by (queryid, name) (increase(apiome_pg_statements_seconds_total[$range]))"
Q_PG_STATEMENT_CALLS = "sum by (queryid, name) (increase(apiome_pg_statements_calls_total[$range]))"
Q_PG_READ_SECONDS = (
    "max(tlast_over_time(apiome_pg_settings_max_connections[$range]) "
    "- tfirst_over_time(apiome_pg_settings_max_connections[$range]))"
)
#: Gigabytes on disk, by table.
Q_PG_TABLE_SIZES = "max by (table_name) (max_over_time(apiome_pg_table_size_bytes[$window])) / 1073741824"
#: Each container's processor time in cores and its limit, and the cores of the machine. No limit, no series.
Q_CONTAINER_CPU = "sum by (project, service) (rate(container_cpu_usage_seconds_total[$window]))"
Q_CONTAINER_CPU_LIMIT = (
    "sum by (project, service) (max_over_time(container_spec_cpu_quota[$window]) "
    "/ max_over_time(container_spec_cpu_period[$window]))"
)
Q_MACHINE_CORES = "max(max_over_time(machine_cpu_cores[$window]))"
#: Each container's memory in bytes and its limit (0: none), and the memory of the machine.
Q_CONTAINER_MEMORY = "sum by (project, service) (max_over_time(container_memory_working_set_bytes[$window]))"
Q_CONTAINER_MEMORY_LIMIT = "sum by (project, service) (max_over_time(container_spec_memory_limit_bytes[$window]))"
Q_MACHINE_MEMORY = "max(max_over_time(machine_memory_bytes[$window]))"
#: The share of its processor periods in which a container reached its limit and was held back, in percent. Only
#: a container with a limit has periods; one that is idle has none for a while, and was not held back.
Q_CONTAINER_HELD_BACK = (
    "100 * sum by (project, service) (rate(container_cpu_cfs_throttled_periods_total[$window])) "
    "/ clamp_min(sum by (project, service) (rate(container_cpu_cfs_periods_total[$window])), 0.001)"
)
#: When each container was started, and when it was last read, in epoch seconds, by the version of its image.
#: By the last reading of a day, as the certificates: a collector that restarts must not empty the table.
Q_CONTAINER_STARTED = "max by (project, service, version) (last_over_time(container_start_time_seconds[1d]))"
Q_CONTAINER_LAST_READ = "max by (project, service, version) (tlast_over_time(container_start_time_seconds[1d]))"
#: Restarts in 7 days. A restart gives the same container a new start; a deploy makes a new container, whose
#: creation is new too.
Q_CONTAINER_RESTARTS = (
    "clamp_min(sum by (project, service) (changes_prometheus(container_start_time_seconds[7d])) "
    "- sum by (project, service) (changes_prometheus(container_creation_time_seconds[7d])), 0)"
)
#: Processes of each container the kernel killed for memory in 7 days.
Q_CONTAINER_OOM_KILLS = "sum by (project, service) (increase(container_oom_events_total[7d]))"
#: The release each service of Apiome runs, as it says itself, with the time of its last reading.
Q_SERVICE_VERSIONS = "max by (job, version) (tlast_over_time(apiome_build_info[1d]))"
#: The share of time some work stood waiting, on the whole machine, in percent (the kernel's "some" pressure).
Q_WAITING_PROCESSOR = "100 * max(rate(node_pressure_cpu_waiting_seconds_total[$window]))"
Q_WAITING_MEMORY = "100 * max(rate(node_pressure_memory_waiting_seconds_total[$window]))"
Q_WAITING_DISK = "100 * max(rate(node_pressure_io_waiting_seconds_total[$window]))"
#: Milliseconds the machine's disks took to answer a read, and a write. Without one in a step there is no answer.
Q_DISK_READ = (
    "1000 * sum(rate(node_disk_read_time_seconds_total[$window])) "
    "/ sum(rate(node_disk_reads_completed_total[$window]))"
)
Q_DISK_WRITE = (
    "1000 * sum(rate(node_disk_write_time_seconds_total[$window])) "
    "/ sum(rate(node_disk_writes_completed_total[$window]))"
)
#: Requests a minute at the proxy by status: every one, and the ones a service answered. Caddy counts a
#: request it refused itself in the first only.
Q_PROXY_REQUESTS = "60 * sum by (code) (rate(caddy_http_request_duration_seconds_count[$window]))"
Q_PROXY_ANSWERED = "60 * sum by (code) (rate(caddy_http_response_duration_seconds_count[$window]))"
#: Days until each hostname's certificate ends, by its last reading in the day before the end of the range,
#: whatever the range: the date moves once in two months, and a collector that restarts must not empty the table.
Q_CERTIFICATE_DAYS = (
    "(max by (hostname) (last_over_time(apiome_certificate_expiry_timestamp_seconds[1d])) - time()) / 86400"
)

#: What the outside probe reported (OPS-1.14, #8187): the worst level of each address in the window (0 in
#: time, 1 slowly, 2 failed), and the average time of each step, in milliseconds, over the addresses that
#: answered. ``$probe`` is the probe's window (:data:`PROBE_WINDOW_SECONDS`), not the collectors'.
Q_PROBE_LEVEL = "max by (address) (max_over_time(apiome_outside_probe_level[$probe]))"
Q_PROBE_STEPS = "1000 * avg by (step) (avg_over_time(apiome_outside_probe_step_seconds[$probe]))"

#: What visitors' browsers measured (OPS-1.15, #8188): the 75th percentile by app, in milliseconds. One page
#: view in ten reports, so each time shows the quarter of an hour before it; without a report it is a gap.
Q_BROWSER_PAGE_LOAD = (
    "1000 * histogram_quantile(0.75, sum by (app, le) (rate(apiome_browser_page_load_seconds_bucket[$quarter])))"
)
Q_BROWSER_CLICK_DELAY = (
    "1000 * histogram_quantile(0.75, sum by (app, le) (rate(apiome_browser_click_delay_seconds_bucket[$quarter])))"
)

#: What the hourly job counted (OPS-1.16, #8189), by the last count in ``$count``: a time shows the count that
#: was good then, and one missed run is no gap. The job writes each run's numbers at one moment.
Q_USE_PROJECTS = "max by (format) (last_over_time(apiome_product_use_projects[$count]))"
Q_USE_ACTIVE = "max by (within) (last_over_time(apiome_product_use_workspaces_active[$count]))"
Q_USE_QUALITY = "max by (part) (last_over_time(apiome_product_use_quality_score[$count]))"
Q_USE_IMPORTED = "max by (order) (last_over_time(apiome_product_use_versions_imported[$count]))"
#: When the job last counted, and when it last failed to, in epoch seconds.
Q_USE_COUNTED_AT = "max(tlast_over_time(apiome_product_use_counted[30d]))"
Q_USE_FAILED_AT = "max(tlast_over_time(apiome_product_use_failed[30d]))"
#: The numbers of one run, asked for at the moment it wrote them: a second, so that no run before it is read.
Q_USE_LAST_TOO_FEW = "max by (count, of) (last_over_time(apiome_product_use_too_few[1s]))"
Q_USE_LAST_SIGN_UPS = "max by (step) (last_over_time(apiome_product_use_sign_ups[1s]))"
Q_USE_LAST_FREE = "max by (projects) (last_over_time(apiome_product_use_free_workspaces[1s]))"
Q_USE_LAST_FREE_LIMIT = "max(last_over_time(apiome_product_use_free_project_limit[1s]))"
Q_USE_LAST_WORKSPACES = "max by (plan) (last_over_time(apiome_product_use_workspaces[1s]))"
Q_USE_LAST_PROJECT_COUNT = "max(last_over_time(apiome_product_use_all_projects[1s]))"
Q_USE_LAST_VERSION_COUNT = "max(last_over_time(apiome_product_use_all_versions[1s]))"
Q_USE_LAST_LEFT_OUT = "max(last_over_time(apiome_product_use_workspaces_left_out[1s]))"
Q_USE_AGENTS = "sum(last_over_time(apiome_mcp_sessions_open[1m]))"

#: The Adoption counts of the same job (OPS-1.24, #8199). A share is two counts: how many, and out of how many.
Q_ADOPT_LAST_ACTIVE = "max by (when) (last_over_time(apiome_product_use_adoption_workspaces_last_active[$count]))"
Q_ADOPT_CHANGED = "max by (how) (last_over_time(apiome_product_use_adoption_workspaces_changed[$count]))"
Q_ADOPT_IMPORTED = "max by (order) (last_over_time(apiome_product_use_adoption_versions_imported[$count]))"
Q_ADOPT_PER_PROJECT = "max by (part) (last_over_time(apiome_product_use_adoption_versions_per_project[$count]))"
Q_ADOPT_QUESTIONS = "max by (part) (last_over_time(apiome_product_use_adoption_mcp_questions[$count]))"
Q_ADOPT_ASKERS = "max(last_over_time(apiome_product_use_adoption_mcp_askers[$count]))"
Q_ADOPT_SIGN_UPS = "max(last_over_time(apiome_product_use_adoption_sign_ups[$count]))"
Q_ADOPT_SECONDS_TO = "max by (step) (last_over_time(apiome_product_use_adoption_seconds_to[$count]))"
Q_ADOPT_COHORT = "max by (cohort) (last_over_time(apiome_product_use_adoption_cohort[$count]))"
Q_ADOPT_COHORT_ACTIVE = (
    "max by (cohort, week) (last_over_time(apiome_product_use_adoption_cohort_active[$count]))"
)
Q_ADOPT_DID = "max by (action) (last_over_time(apiome_product_use_adoption_did[$count]))"
#: How many workspaces there were 30 days before the moment asked for.
#: Whether the job already counted four weeks ago: before that, retention after four weeks is not shown.
Q_USE_COUNTED_FOUR_WEEKS_AGO = "max(last_over_time(apiome_product_use_counted[7d] offset 28d))"
Q_USE_WORKSPACES_MONTH_AGO = 'max(last_over_time(apiome_product_use_workspaces{plan="all"}[1d] offset 30d))'

#: Whether PostgreSQL answers, as the two that read it on a schedule last found it: the scheduler
#: (``apiome_job_queue_read_ok``) and PostgreSQL's collector (``pg_up``). 1 when one of them reached it. A
#: collector that never had a reading (it has no password yet) is not believed when it says 0.
#: Readings of the last minute only: asked for an instant, the metrics database would go back five, and a
#: scheduler that was replaced would say for that long that PostgreSQL answers.
Q_POSTGRES_UP = (
    "max(last_over_time(apiome_job_queue_read_ok[1m]) "
    "or (last_over_time(pg_up[1m]) and on () last_over_time(apiome_pg_settings_max_connections[30d])))"
)
#: When PostgreSQL last gave a reading, in epoch seconds: a metric of each of the two that they publish
#: only when it answered.
Q_POSTGRES_LAST_READING = (
    "max(tlast_over_time(apiome_pg_settings_max_connections[30d]) "
    "or tlast_over_time(apiome_jobs_window_seconds[30d]))"
)

#: The services that connect to PostgreSQL, by the start of the name they give their connections.
CONNECTION_SERVICES: Tuple[Tuple[str, str, str], ...] = (
    ("apiome-rest", "rest", "REST"),
    ("apiome-worker", "worker", "Worker"),
    ("apiome-scheduler", "scheduler", "Scheduler"),
    ("apiome-mcp", "mcp", "MCP"),
    ("apiome-mock", "mock", "Mock"),
    ("apiome-ui", "ui", "UI"),
    ("apiome-browse", "browse", "Browse"),
)

#: The services, by their job in ``deploy/metrics/scrape.yml``, in the design's order.
SERVICES: Tuple[Tuple[str, str], ...] = (
    ("studio", "UI"),
    ("browse", "Browse"),
    ("rest", "REST"),
    ("mcp", "MCP"),
    ("mock", "Mock"),
    ("apiome-worker", "Worker"),
    ("apiome-scheduler", "Scheduler"),
)

# ----- cost of watching (OPS-1.22, #8195) ----------------------------------------------------
# The metrics database reads itself every 15 seconds (``-selfScrapeInterval``), as job
# ``victoria-metrics``: its processor time, its memory and the size of its files are its own readings.

#: The metrics database's job, in what it reads of itself.
METRICS_JOB = "victoria-metrics"

#: Its processor use, in percent of one core.
Q_WATCH_PROCESSOR = 'sum(rate(process_cpu_seconds_total{job="victoria-metrics"}[$window])) * 100'
#: Its memory, in MB.
Q_WATCH_MEMORY = 'sum(avg_over_time(process_resident_memory_bytes{job="victoria-metrics"}[$window])) / 1048576'
#: The history on disk, in MB: every part of its data and its index.
Q_WATCH_DISK = 'sum(max_over_time(vm_data_size_bytes{job="victoria-metrics"}[$window])) / 1048576'
#: The same three now, and the readings it writes a minute (over the last five).
Q_WATCH_PROCESSOR_NOW = 'sum(rate(process_cpu_seconds_total{job="victoria-metrics"}[5m])) * 100'
Q_WATCH_MEMORY_NOW = 'sum(process_resident_memory_bytes{job="victoria-metrics"}) / 1048576'
Q_WATCH_DISK_NOW = 'sum(vm_data_size_bytes{job="victoria-metrics"}) / 1048576'
Q_WATCH_READINGS = 'sum(rate(vm_rows_added_to_storage_total{job="victoria-metrics"}[5m])) * 60'

# How many numbers the metrics database keeps over time now, in all and for each source. A source is told
# by the job that collects it (``deploy/metrics/scrape.yml``), or by the names of what REST and the worker
# write themselves. What is left over is the services' own counters. A number counts when it was read in
# the last five minutes; the hourly counts are written once an hour, so they count for two hours
# (``Q_NUMBERS_COUNTS``), and ``Q_NUMBERS_COUNTS_NOW`` is how many of them the count of all already holds.
Q_NUMBERS_ALL = 'count({__name__!=""})'
Q_NUMBERS_POSTGRES = 'count({job="postgres",__name__!~"apiome_pg_statements_.+"})'
Q_NUMBERS_STATEMENTS = 'count({job="postgres",__name__=~"apiome_pg_statements_.+"})'
Q_NUMBERS_CONTAINERS = 'count({job="cadvisor"})'
Q_NUMBERS_MACHINE = 'count({job="node"})'
Q_NUMBERS_PROXY = 'count({job=~"caddy|certificates"})'
Q_NUMBERS_PROBE = 'count({__name__=~"apiome_outside_probe_.+"})'
Q_NUMBERS_COUNTS = 'count(last_over_time({__name__=~"apiome_product_use_.+"}[2h]))'
Q_NUMBERS_COUNTS_NOW = 'count({__name__=~"apiome_product_use_.+"})'
Q_NUMBERS_BROWSER = 'count({__name__=~"apiome_browser_.+"})'
Q_NUMBERS_SELF = 'count({job="victoria-metrics"})'

#: Each source of the dashboard's numbers, as the page names it: its id, the query that counts what is
#: kept of it, and the seconds between two reads (``None``: it is not read on a clock). ``services`` has no
#: query: it is what the others leave of the total.
NUMBER_SOURCES: Tuple[Tuple[str, Optional[str], Optional[int]], ...] = (
    ("services", None, SCRAPE_INTERVAL_SECONDS),
    ("postgres", Q_NUMBERS_POSTGRES, 30),
    ("statements", Q_NUMBERS_STATEMENTS, 30),
    ("containers", Q_NUMBERS_CONTAINERS, SCRAPE_INTERVAL_SECONDS),
    ("machine", Q_NUMBERS_MACHINE, SCRAPE_INTERVAL_SECONDS),
    ("proxy", Q_NUMBERS_PROXY, SCRAPE_INTERVAL_SECONDS),
    ("probe", Q_NUMBERS_PROBE, 60),
    ("counts", Q_NUMBERS_COUNTS, COUNT_INTERVAL_SECONDS),
    ("browser", Q_NUMBERS_BROWSER, None),
    ("self", Q_NUMBERS_SELF, SCRAPE_INTERVAL_SECONDS),
)

#: The job whose requests the Traffic panels draw.
REST_JOB = "rest"

#: A service is *failing* under this share of answered readings, or over this share of 5xx; it is
#: *slow* over this p99, in seconds. The same lines the charts draw (1%, 1 s).
HEALTH_MIN_UP = 0.9
HEALTH_MAX_ERROR_SHARE = 0.01
HEALTH_MAX_P99_SECONDS = 1.0

#: The share of REST's requests that must not answer 5xx, over 30 days: the target the error
#: budget is measured against. 99.9% allows 1 request in 1,000 to fail.
SLO_TARGET = 0.999

#: About how many points the trend of a route has.
TREND_POINTS = 24

#: The most series a panel with no fixed legend returns (the ones with the highest peaks).
MAX_DYNAMIC_SERIES = 8


@dataclass(frozen=True)
class SeriesQuery:
    """One query of a plain ``series`` panel.

    Attributes:
        expr: The query; ``$window`` is the rate window.
        by: The label whose value identifies each series it returns.
        named_by: The label that holds each series' name; without it, the value of ``by``.
        id: The series' id when the query returns one series (no ``by``).
        name: That series' name.
    """

    expr: str
    by: Optional[str] = None
    named_by: Optional[str] = None
    id: str = ""
    name: str = ""


@dataclass(frozen=True)
class Panel:
    """A named panel of the dashboard.

    Attributes:
        id: The name a caller asks for.
        kind: ``series``, ``heatmap``, ``table`` or ``events``.
        title: The panel's title in the design.
        section: The dashboard section it belongs to.
        unit: The unit of its values, one the chart kit formats (``n``, ``ms``, ``s``, ``pct``,
            ``perSec``, ``x``, ``mbs``, ``mb``, ``gb``), ``usd`` (US dollars) or ``level`` (0 healthy, 1 slow,
            2 failing).
        chart: How a ``series`` panel is drawn: ``line``, ``stack`` or ``strip``.
        source: ``metrics`` (the metrics database), ``postgres`` or ``backups`` (the backup directory).
        limit: A line to draw: its value and its label.
        limit_query: A line at a value the installation configures: the query that reads it, and its
            label. The last reading in the range is the line; without one there is no line.
        limit_setting: A line at a value this service is configured with: the attribute of
            :data:`app.config.settings` that holds it, and its label. At ``0`` (off) there is no line.
        legend: The series, in order, when they are fixed: ``(id, name)``.
        queries: The queries of a plain ``series`` panel.
        from_postgres: Its numbers are PostgreSQL's own, or counted from its tables: while PostgreSQL cannot
            be reached there is nothing to draw after its last reading.
        zero_where_read: Apply :func:`_zero_where_read` (counters by a label, and a stack's other bands).
        lines: For a ``series`` panel that is worked out here: the series for a window.
        build: For the other kinds: the panel's data for a window, and whether it has any.
    """

    id: str
    kind: str
    title: str
    section: str
    unit: str = "n"
    chart: str = "line"
    source: str = "metrics"
    limit: Optional[Tuple[float, str]] = None
    limit_query: Optional[Tuple[str, str]] = None
    limit_setting: Optional[Tuple[str, str]] = None
    legend: Tuple[Tuple[str, str], ...] = ()
    queries: Tuple[SeriesQuery, ...] = ()
    zero_where_read: bool = False
    from_postgres: bool = False
    lines: Optional[Callable[["PanelContext", "Panel", TimeWindow], List[Line]]] = None
    build: Optional[Callable[["PanelContext", "Panel", TimeWindow, bool], Tuple[Dict[str, Any], bool]]] = None
    columns: Tuple[Tuple[str, str, str], ...] = field(default=())

    def line(self) -> Optional[Dict[str, Any]]:
        """The panel's limit line that is known without a query: ``value`` and ``label``, or ``None``."""
        value, label = self.limit or (0.0, "")
        if self.limit_setting:
            attribute, label = self.limit_setting
            value = float(getattr(settings, attribute))
        return {"value": value, "label": label} if value > 0 else None


@dataclass(frozen=True)
class PostgresState:
    """Whether PostgreSQL can be reached, as the metrics database has it.

    Attributes:
        answers: ``True`` or ``False``; ``None`` when nothing that reads PostgreSQL is collected.
        last_reading: With ``answers`` ``False``: when it last answered, in epoch seconds; ``None`` when
            that is longer ago than 30 days, or never was.
    """

    answers: Optional[bool]
    last_reading: Optional[float] = None


def postgres_state(ctx: PanelContext) -> PostgresState:
    """Ask the metrics database whether PostgreSQL can be reached. Nothing here touches PostgreSQL.

    Raises:
        MetricsUnavailableError: The metrics database did not answer.
    """
    found = ctx.latest(Q_POSTGRES_UP)
    if not found:
        return PostgresState(None)
    if found[0].value > 0:
        return PostgresState(True)
    last = ctx.latest(Q_POSTGRES_LAST_READING)
    return PostgresState(False, last[0].value if last else None)


def _postgres_down(ctx: PanelContext) -> Optional[PostgresState]:
    """The state while PostgreSQL cannot be reached; ``None`` when it answers or nobody can say."""
    try:
        state = postgres_state(ctx)
    except MetricsUnavailableError:
        return None
    return state if state.answers is False else None


# ----- series panels ------------------------------------------------------------------------


def _plain_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """The series of a panel whose queries each return them ready."""
    found: Dict[str, Values] = {}
    names: Dict[str, str] = {query.id: query.name for query in panel.queries if query.id}
    names.update(panel.legend)
    for query in panel.queries:
        result = ctx.range(query.expr, window)
        if query.by:
            found.update(_by_label(result, window, query.by))
            if query.named_by:
                names.update({s.labels.get(query.by, ""): s.labels.get(query.named_by, "") for s in result})
        elif result:
            found[query.id] = _grid(window, result[0].points)
    if panel.legend or all(not query.by for query in panel.queries):
        order = [key for key, _ in panel.legend] or [query.id for query in panel.queries]
        lines = [(key, names.get(key, key), found.get(key, [None] * window.count)) for key in order]
    else:
        ranked = sorted(found, key=lambda key: (-max(_finite(found[key]), default=-1.0), key))
        lines = [(key, names.get(key, key), found[key]) for key in ranked[:MAX_DYNAMIC_SERIES]]
    return _zero_where_read(lines) if panel.zero_where_read else lines


def _job_buckets(ctx: PanelContext, window: TimeWindow, job: str) -> Dict[float, Values]:
    """Cumulative request counts of one service, by bucket upper bound."""
    out: Dict[float, Values] = {}
    for series in ctx.range(Q_BUCKETS, window):
        upper = _upper(series.labels.get("le", ""))
        if series.labels.get("job") == job and upper is not None:
            out[upper] = _grid(window, series.points)
    return out


def _job_requests(ctx: PanelContext, window: TimeWindow, job: str) -> Dict[str, Values]:
    """Requests a second of one service, by status class."""
    return {
        series.labels["status_class"]: _grid(window, series.points)
        for series in ctx.range(Q_REQUESTS, window)
        if series.labels.get("job") == job and series.labels.get("status_class")
    }


def _total(by_class: Mapping[str, Values], count: int, classes: Optional[Sequence[str]] = None) -> Values:
    """The sum of the status classes at each time; a time none of them was read is a gap."""
    out: Values = [None] * count
    for name, values in by_class.items():
        if classes is not None and name not in classes:
            continue
        for i, value in enumerate(values):
            if value is not None:
                out[i] = (out[i] or 0.0) + value
    return out


def _error_share(by_class: Mapping[str, Values], count: int) -> Values:
    """The share of requests answered 5xx at each time; a time without requests is a gap."""
    total = _total(by_class, count)
    errors = by_class.get("5xx", [None] * count)
    return [None if not all_ else (errors[i] or 0.0) / all_ for i, all_ in enumerate(total)]


def _latency_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """REST's p50, p95 and p99, in milliseconds."""
    quantiles = _quantiles(_job_buckets(ctx, window, REST_JOB), window.count, (0.5, 0.95, 0.99))
    return [
        (key, name, [None if value is None else value * 1000 for value in values])
        for (key, name), values in zip(panel.legend, quantiles)
    ]


def _requests_by_result_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """REST's requests a second: answered well, refused (4xx) and failed (5xx)."""
    by_class = _job_requests(ctx, window, REST_JOB)
    empty: Values = [None] * window.count
    return _zero_where_read(
        [
            ("ok", "2xx and 3xx", _total(by_class, window.count, ("1xx", "2xx", "3xx"))),
            ("4xx", "4xx", by_class.get("4xx", empty)),
            ("5xx", "5xx", by_class.get("5xx", empty)),
        ]
    )


def _error_rate_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """REST's share of requests answered 5xx, in percent."""
    share = _error_share(_job_requests(ctx, window, REST_JOB), window.count)
    return [("5xx", "5xx", [None if value is None else value * 100 for value in share])]


def _budget_share(ctx: PanelContext, window: TimeWindow, expr: str) -> Values:
    """The share of REST's requests answered 5xx in the fixed window of ``expr``, at each time."""
    return _error_share(_by_label(ctx.range(expr, window), window, "status_class"), window.count)


def _error_budget_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """The error budget left, in percent: 100 with no 5xx in 30 days, 0 once the target is missed."""
    allowed = 1.0 - SLO_TARGET
    share = _budget_share(ctx, window, Q_BUDGET_REQUESTS)
    return [("budget", "Budget", [None if v is None else max(0.0, 100.0 * (1.0 - v / allowed)) for v in share])]


def _error_budget_burn_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """How many times faster than allowed the budget burns: 1 is exactly the target's pace."""
    allowed = 1.0 - SLO_TARGET
    return [
        (key, name, [None if v is None else v / allowed for v in _budget_share(ctx, window, expr)])
        for (key, name), expr in zip(panel.legend, (Q_BURN_HOUR, Q_BURN_SIX_HOURS))
    ]


def _collector_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """The share of collections each service answered, in percent; a gap when it was not collected."""
    up = _by_label(ctx.range(Q_UP, window), window, "job")
    return [
        (job, name, [None if v is None else 100.0 * v for v in up.get(job, [None] * window.count)])
        for job, name in SERVICES
    ]


def _add(total: Values, values: Values) -> Values:
    """Two series added up; a time only one of them was read at has that one's value."""
    return [b if a is None else a if b is None else a + b for a, b in zip(total, values)]


def _connection_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """PostgreSQL connections by service; a name no service uses counts as ``Other``."""
    found: Dict[str, Values] = {key: [None] * window.count for key, _ in panel.legend}
    for application, values in _by_label(ctx.range(Q_PG_CONNECTIONS, window), window, "application_name").items():
        service = next(
            (key for name, key, _ in CONNECTION_SERVICES if application == name or application.startswith(f"{name}-")),
            "other",
        )
        found[service] = _add(found[service], values)
    return _zero_where_read([(key, name, found[key]) for key, name in panel.legend])


def _table_size_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """The largest tables in gigabytes, and every other table together as ``Other``."""
    sizes = _by_label(ctx.range(Q_PG_TABLE_SIZES, window), window, "table_name")
    other = sizes.pop("other", [None] * window.count)
    ranked = sorted(sizes, key=lambda table: (-max(_finite(sizes[table]), default=0.0), table))
    for table in ranked[MAX_DYNAMIC_SERIES - 1 :]:
        other = _add(other, sizes[table])
    lines = [(table, table, sizes[table]) for table in ranked[: MAX_DYNAMIC_SERIES - 1]]
    return _zero_where_read(lines + [("other", "Other", other)]) if lines or _finite(other) else []


#: A container: its Compose project and service.
Container = Tuple[str, str]


def _container_of(labels: Mapping[str, str]) -> Optional[Container]:
    """The container a reading is of; ``None`` without a Compose service."""
    return (labels.get("project", ""), labels["service"]) if labels.get("service") else None


def _by_container(ctx: PanelContext, window: TimeWindow, query: str) -> Dict[Container, Values]:
    """A range query's readings, by container."""
    found = ((_container_of(s.labels), s) for s in ctx.range(query, window))
    return {container: _grid(window, s.points) for container, s in found if container}


def _container_keys(ctx: PanelContext, window: TimeWindow) -> Dict[Container, str]:
    """What each container that used the processor is called, the same on every panel.

    Its Compose service. Two projects on the machine with a service of the same name are told by
    ``project/service``.
    """
    containers = list(_by_container(ctx, window, Q_CONTAINER_CPU))
    services = [service for _, service in containers]
    return {
        (project, service): service if services.count(service) == 1 else f"{project}/{service}"
        for project, service in containers
    }


def _container_lines(
    ctx: PanelContext, window: TimeWindow, used_query: str, limit_query: str, machine_query: str
) -> List[Line]:
    """Each container's use in percent of its limit; without a limit, of the machine, and named so.

    They are called what :func:`_container_keys` says.
    """
    empty: Values = [None] * window.count
    used, limits = _by_container(ctx, window, used_query), _by_container(ctx, window, limit_query)
    keys = _container_keys(ctx, window)
    machine = next((_grid(window, s.points) for s in ctx.range(machine_query, window)), empty)
    lines: List[Line] = []
    for project, service in sorted(used, key=lambda container: (container[1], container[0])):
        limit = limits.get((project, service), empty)
        values = [
            None if value is None or not (limit[i] or machine[i]) else 100.0 * value / (limit[i] or machine[i])
            for i, value in enumerate(used[(project, service)])
        ]
        key = keys.get((project, service), service)
        # Named by what it has now: the last reading, and a limit at that time or not.
        last = max((i for i, value in enumerate(values) if value is not None), default=0)
        lines.append((key, key if limit[last] else f"{key} (of the machine)", values))
    return lines


def _container_cpu_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """Each container's processor time, in percent of its limit or of the machine."""
    return _container_lines(ctx, window, Q_CONTAINER_CPU, Q_CONTAINER_CPU_LIMIT, Q_MACHINE_CORES)


def _container_memory_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """Each container's memory, in percent of its limit or of the machine."""
    return _container_lines(ctx, window, Q_CONTAINER_MEMORY, Q_CONTAINER_MEMORY_LIMIT, Q_MACHINE_MEMORY)


def _held_back_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """The share of time each container with a processor limit was held back at it, in percent."""
    held, keys = _by_container(ctx, window, Q_CONTAINER_HELD_BACK), _container_keys(ctx, window)
    named = sorted((keys.get(container, container[1]), values) for container, values in held.items())
    return [(key, key, values) for key, values in named]


def _proxy_refusal_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """Requests refused at the proxy per minute, by status; zero at a time it answered others only.

    ``404`` is the proxy's own, for an internal path: the 404s the services answered are taken off.
    ``413`` and ``429`` are all of them: a body over the limit, and the services' rate limits.
    """
    empty: Values = [None] * window.count
    every = _by_label(ctx.range(Q_PROXY_REQUESTS, window), window, "code")
    answered = _by_label(ctx.range(Q_PROXY_ANSWERED, window), window, "code").get("404", empty)
    read = [any(values[i] is not None for values in every.values()) for i in range(window.count)]
    lines: List[Line] = []
    for key, name in panel.legend:
        values = [0.0 if value is None and read[i] else value for i, value in enumerate(every.get(key, empty))]
        if key == "404":
            values = [None if value is None else max(0.0, value - (answered[i] or 0.0)) for i, value in enumerate(values)]
        lines.append((key, name, values))
    return lines


#: The window the probe's readings are read over: two of its minutes, so one late report is no gap, and a
#: probe that stopped is "no reading" two minutes after its last one.
PROBE_WINDOW_SECONDS = 120


def _probe_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """The outside probe's panels: the series of the legend, by the label the panel's query groups by.

    A time without a reading of the probe is a gap: an address is never drawn as reachable because
    nothing said otherwise. A step the others have and one has not (no secure handshake over plain HTTP)
    is zero, so the stack has no hole.
    """
    (query,) = panel.queries
    expr = query.expr.replace("$probe", f"{max(window.step, PROBE_WINDOW_SECONDS)}s")
    found = _by_label(ctx.range(expr, window), window, query.by or "")
    lines = [(key, name, found.get(key, [None] * window.count)) for key, name in panel.legend]
    return _zero_where_read(lines) if panel.zero_where_read else lines


def _service_health_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """Each service's level at each time: 0 healthy, 1 slow, 2 failing its target.

    Failing: fewer than 9 in 10 readings answered, or more than 1% of requests answered 5xx.
    Slow: a p99 over a second. A time the service was not read at all is a gap.
    """
    up = _by_label(ctx.range(Q_UP, window), window, "job")
    lines: List[Line] = []
    for job, name in SERVICES:
        answered = up.get(job, [None] * window.count)
        share = _error_share(_job_requests(ctx, window, job), window.count)
        (p99,) = _quantiles(_job_buckets(ctx, window, job), window.count, (0.99,))
        levels: Values = []
        for i, reading in enumerate(answered):
            if reading is None:
                levels.append(None)
            elif reading < HEALTH_MIN_UP or (share[i] is not None and share[i] > HEALTH_MAX_ERROR_SHARE):
                levels.append(2.0)
            elif p99[i] is not None and p99[i] > HEALTH_MAX_P99_SECONDS:
                levels.append(1.0)
            else:
                levels.append(0.0)
        lines.append((job, name, levels))
    return lines


#: The most minutes of the alert rules worked out for a request: the ones not recorded yet. They are
#: recorded every minute, so there are more only after the worker or PostgreSQL was down.
MAX_LIVE_RULE_SECONDS = 86400

#: How far before its first minute a rule is worked out, so that one already firing is known to.
RULE_LEAD_SECONDS = 10 * MINUTE


def _alert_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """Each alert rule's level at each time: 0 quiet, 1 warning, 2 firing; a gap when it was not read.

    What was recorded comes from PostgreSQL, and the minutes since are worked out from the metrics
    database, at most the last day of them: a longer stretch nobody recorded is a gap in between. While
    PostgreSQL does not answer, only the last day of the range is worked out.
    """
    recorded = None
    if ctx.read_rules is not None and _postgres_down(ctx) is None:
        try:
            recorded = ctx.read_rules(datetime.fromtimestamp(window.start, tz=timezone.utc))
        except Exception as exc:  # noqa: BLE001 - the metrics database still has the last day
            _log.warning("monitor.rules_not_read", error=type(exc).__name__)
    newest = min(window.end, int(time.time()) - MINUTE) // MINUTE * MINUTE
    periods: List[Period] = list(recorded["periods"]) if recorded else []
    read_from = recorded["from"] if recorded else newest
    read_until = recorded["until"] if recorded else newest - MINUTE
    if newest > read_until:
        oldest = max(newest - MAX_LIVE_RULE_SECONDS, window.start // MINUTE * MINUTE - RULE_LEAD_SECONDS)
        gap = read_until + MINUTE  # the first minute not recorded
        start = max(gap, oldest) if recorded else oldest
        flags, times = _rules_now(ctx, start, newest), range(start, newest + 1, MINUTE)
        still_open = {p.rule: p for p in periods if p.ended is None}
        periods = [p for p in periods if p.ended is not None]
        if not recorded:
            read_from = start
        elif start > gap:
            # What was off target is not known to have gone on: from the gap on, nothing was read.
            periods += [replace(p, ended=gap) for p in still_open.values() if p.state != NOT_READ]
            unread = {rule.id: Period(rule.id, NOT_READ, gap) for rule in RULES}
            still_open = {**unread, **{p.rule: p for p in still_open.values() if p.state == NOT_READ}}
        for rule in RULES:
            periods += advance(rule, flags[rule.id], times, still_open.get(rule.id))
        read_until = newest

    def strip(rule_id: str) -> Values:
        own = [p for p in periods if p.rule == rule_id]
        return levels(own, window.start, window.step, window.count, read_from, read_until)

    return [(rule.id, rule_name(rule.id), strip(rule.id)) for rule in RULES]


def _rules_now(ctx: PanelContext, start: int, end: int) -> Dict[str, List[Optional[bool]]]:
    """Each rule's flag at every minute from ``start`` to ``end``, from the metrics database."""
    minutes = TimeWindow(start, end, MINUTE)
    backups: Dict[str, Any] = {}
    if ctx.read_backup_history is not None:
        backups = ctx.read_backup_history(datetime.now(timezone.utc))
    return evaluate_rules(lambda expr: ctx.range(expr, minutes), range(start, end + 1, MINUTE), backups)


def _build_series(ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool) -> Tuple[Dict[str, Any], bool]:
    """A ``series`` panel's data: its times and its series, with the period before when asked."""
    lines_of = panel.lines or _plain_lines
    lines = lines_of(ctx, panel, window)
    stopped = _postgres_down(ctx) if panel.from_postgres else None
    if stopped is not None and stopped.last_reading is not None:
        # A rate or a maximum over a window outlives the last reading by that window: cut it there.
        kept = sum(1 for i in range(window.count) if window.start + i * window.step <= stopped.last_reading)
        lines = [(key, name, values[:kept] + [None] * (window.count - kept)) for key, name, values in lines]
    before: Dict[str, Values] = {}
    if compare:
        before = {key: values for key, _, values in lines_of(ctx, panel, window.previous())}
    series = []
    for key, name, values in lines:
        entry: Dict[str, Any] = {"id": key, "name": name, "values": [_tidy(value) for value in values]}
        if compare:
            entry["previous"] = [_tidy(value) for value in before.get(key, [None] * window.count)]
        series.append(entry)
    data: Dict[str, Any] = {"times": window.times_ms(), "series": series}
    if stopped is not None and stopped.last_reading is not None:
        data["stopped_at"] = int(stopped.last_reading * 1000)
    if panel.limit_query:
        expr, label = panel.limit_query
        readings = [v for found in ctx.range(expr, window) for v in _finite(_grid(window, found.points))]
        if readings:
            data["limit"] = {"value": _tidy(readings[-1]), "label": label}
    return data, any(value is not None for _, _, values in lines for value in values)


# ----- product use: what the hourly job counted ------------------------------------------------

#: A count older than this is old: a run and half of the next one's time.
COUNT_OLD_AFTER_SECONDS = COUNT_INTERVAL_SECONDS * 3 // 2

#: How a family is called on the dashboard, where the adapter's own label holds two names.
_FORMAT_NAMES: Mapping[str, str] = {
    "openapi": "OpenAPI",
    "protobuf": "Protobuf",
    FORMAT_NONE: "No source format",
    FORMAT_OTHER: "Other",
}

#: The most free-plan rows a panel fills in; with a higher limit it lists only the numbers in use.
MAX_FREE_PROJECT_ROWS = 20


def _format_name(family: str) -> str:
    """A format family's name on the dashboard."""
    from .browse_facets import format_label

    return _FORMAT_NAMES.get(family) or format_label(family)


@dataclass(frozen=True)
class _LastCount:
    """The last run that counted: when, whether it is old, and what it said only that it was too few of."""

    at: int
    old: bool
    too_few: frozenset

    def head(self) -> Dict[str, Any]:
        """What each product-use answer says about its count."""
        return {"counted_at": self.at * 1000, "old": self.old}


def _last_count(ctx: PanelContext) -> Optional[_LastCount]:
    """The last good count, whatever range is on screen; ``None`` when there is none in 30 days.

    It is old when a run has failed since, or when the next one is overdue: the worker, the scheduler or
    PostgreSQL is down.
    """
    counted = ctx.latest(Q_USE_COUNTED_AT)
    if not counted:
        return None
    at = int(counted[0].value)
    failed = ctx.latest(Q_USE_FAILED_AT)
    old = bool(failed and failed[0].value > at) or time.time() - at > COUNT_OLD_AFTER_SECONDS
    held = ctx.written_at(Q_USE_LAST_TOO_FEW, at)
    return _LastCount(at, old, frozenset((s.labels.get("count", ""), s.labels.get("of", "")) for s in held))


def _last_numbers(ctx: PanelContext, last: _LastCount, expr: str, label: str = "") -> Dict[str, float]:
    """The numbers ``expr`` had at the last good count, by the value of ``label``."""
    return {s.labels.get(label, ""): s.value for s in ctx.written_at(expr, last.at)}


def _build_counted_series(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """A ``series`` panel of hourly counts: its lines, and the last good count of each.

    Each series has ``latest``, whatever range is asked for; ``too_few`` instead when the last run said
    only that. So a run that failed leaves the number there, with ``counted_at`` and ``old``, and never a
    zero. A format that is too few to tell has no series of its own: it is in ``Other``.
    """
    (query,) = panel.queries
    data, has_data = _build_series(ctx, panel, window, compare)
    last = _last_count(ctx)
    if last is None:
        return data, has_data
    metric = re.search(r"apiome_product_use_(\w+)\[", query.expr)
    numbers = _last_numbers(ctx, last, query.expr.replace("$count", "1s"), query.by or "")
    if not query.by:
        # One series, without a label: the run's number is its own.
        numbers = {query.id: numbers[""]} if "" in numbers else {}
    shown = {entry["id"] for entry in data["series"]}
    if query.expr == Q_USE_PROJECTS and FORMAT_OTHER in shown:
        # Formats past the most a stack draws are in `Other`, here as in the lines.
        numbers[FORMAT_OTHER] = sum(number for key, number in numbers.items() if key not in shown - {FORMAT_OTHER})
    for entry in data["series"]:
        if metric and (metric.group(1), entry["id"] if query.by else "") in last.too_few:
            entry["too_few"] = True
        else:
            entry["latest"] = _tidy(numbers.get(entry["id"]))
    return {**data, **last.head()}, True


def _format_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """Projects by format: the seven with the most, and every other together as ``Other``.

    They are ranked by the last good count, so a format keeps its place whatever range is drawn.
    A format a run did not tell is a gap there, never a zero: too few may use it now, and it is in ``Other``.
    """
    (query,) = panel.queries
    found = _by_label(ctx.range(query.expr, window), window, "format")
    last = _last_count(ctx)
    now = _last_numbers(ctx, last, query.expr.replace("$count", "1s"), "format") if last else {}
    empty: Values = [None] * window.count
    families = (set(found) | set(now)) - {FORMAT_OTHER}
    ranked = sorted(
        families, key=lambda key: (-now.get(key, 0.0), -max(_finite(found.get(key, empty)), default=0.0), key)
    )
    told, rest = ranked[: MAX_DYNAMIC_SERIES - 1], ranked[MAX_DYNAMIC_SERIES - 1 :]
    lines = [(key, _format_name(key), found.get(key, empty)) for key in told]
    other = found.get(FORMAT_OTHER, empty)
    for key in rest:
        other = _add(other, found.get(key, empty))
    held = last is not None and ("projects", FORMAT_OTHER) in last.too_few
    if rest or held or FORMAT_OTHER in now or _finite(other):
        lines.append((FORMAT_OTHER, _format_name(FORMAT_OTHER), other))
    return lines


def _count_row(key: str, cells: Dict[str, Any], field_name: str, value: Optional[float], held: bool) -> Dict[str, Any]:
    """A row with one counted number; marked when it covers too few to be told."""
    row: Dict[str, Any] = {"id": key, "cells": {**cells, field_name: None if held else _tidy(value)}}
    if held:
        row["too_few"] = True
    return row


def _build_sign_up_steps(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """The accounts of the 30 days before the last good count, by how far each came."""
    last = _last_count(ctx)
    if last is None:
        return {"columns": _columns(panel, compare), "rows": []}, False
    people = _last_numbers(ctx, last, Q_USE_LAST_SIGN_UPS, "step")
    rows = [
        _count_row(step, {"step": name}, "people", people.get(step), ("sign_ups", step) in last.too_few)
        for step, name in SIGN_UP_STEPS
    ]
    return {"columns": _columns(panel, compare), "rows": rows, **last.head()}, True


def _build_free_plan_use(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """Free workspaces by projects used. Without a project limit, no rows and no ``limit``: not to be drawn."""
    last = _last_count(ctx)
    if last is None:
        return {"columns": _columns(panel, compare), "rows": []}, False
    data: Dict[str, Any] = {"columns": _columns(panel, compare), "rows": [], **last.head()}
    found = ctx.written_at(Q_USE_LAST_FREE_LIMIT, last.at)
    limit = int(found[0].value) if found else 0
    if limit <= 0:
        return data, True
    workspaces = _last_numbers(ctx, last, Q_USE_LAST_FREE, "projects")
    held = {of for metric, of in last.too_few if metric == "free_workspaces"}
    filled = range(limit + 1) if limit <= MAX_FREE_PROJECT_ROWS else map(int, set(workspaces) | held | {str(limit)})
    for used in sorted(filled):
        name = f"{used} of {limit}{', the limit' if used == limit else ''}"
        row = _count_row(
            str(used), {"used": name}, "workspaces", workspaces.get(str(used), 0.0), str(used) in held
        )
        data["rows"].append(row)
    data["limit"] = {"value": limit, "label": "Free plan"}
    return data, True


def _build_product_figures(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """The five figures above the product-use charts, by the last good count; agents connected, by now."""
    last = _last_count(ctx)
    rows: List[Dict[str, Any]] = []

    def add(key: str, name: str, value: Optional[float], held: bool = False, note: Optional[str] = None) -> None:
        rows.append(_count_row(key, {"figure": name, "note": note}, "value", value, held))

    if last is not None:
        plans = _last_numbers(ctx, last, Q_USE_LAST_WORKSPACES, "plan")
        paid = plans.get("paid")
        add(
            "workspaces",
            "Workspaces",
            plans.get("all"),
            ("workspaces", "all") in last.too_few,
            None if paid is None else f"{paid:,.0f} on a paid plan",
        )
        for key, name, metric, expr in (
            ("projects", "Projects in the library", "all_projects", Q_USE_LAST_PROJECT_COUNT),
            ("versions", "Versions on record", "all_versions", Q_USE_LAST_VERSION_COUNT),
        ):
            add(key, name, _last_numbers(ctx, last, expr).get(""), (metric, "") in last.too_few)
        scores = _last_numbers(ctx, last, Q_USE_QUALITY.replace("$count", "1s"), "part")
        add("quality_score", "Median quality score", scores.get("median"), ("quality_score", "median") in last.too_few)
        left_out = _last_numbers(ctx, last, Q_USE_LAST_LEFT_OUT).get("")
        add("left_out", "Workspaces left out", left_out, note="the owner's own, in no count")
    agents = ctx.latest(Q_USE_AGENTS)
    if agents:
        add("agents", "Agents connected now", agents[0].value, note="over MCP")
    return {"columns": _columns(panel, compare), "rows": rows, **(last.head() if last else {})}, bool(rows)


# ----- adoption: who comes back, and how deeply they use Apiome (OPS-1.24, #8199) ----------------

#: How many weeks of first imports the retention table shows: weeks 0 to 7, each with every week after it.
COHORT_ROWS = 8


def _share(count: Optional[float], of: Optional[float]) -> Optional[float]:
    """``count`` out of ``of`` in percent; ``None`` without both, or of nobody."""
    if count is None or not of:
        return None
    return 100.0 * count / of


def _cohort_numbers(ctx: PanelContext, last: _LastCount) -> Tuple[Dict[str, float], Dict[Tuple[str, str], float]]:
    """The last good count's groups by week of first import, and how many of each were active in each week after."""
    groups = _last_numbers(ctx, last, Q_ADOPT_COHORT.replace("$count", "1s"), "cohort")
    found = ctx.written_at(Q_ADOPT_COHORT_ACTIVE.replace("$count", "1s"), last.at)
    return groups, {(s.labels.get("cohort", ""), s.labels.get("week", "")): s.value for s in found}


def _retention_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """The share still active 1, 4 and 8 weeks after a first import, at every time of the window.

    At each time it is of the workspaces that first imported that many weeks before. A time without both
    counts, or with a group of nobody, is a gap.
    """
    groups = _by_label(ctx.range(Q_ADOPT_COHORT, window), window, "cohort")
    active = {
        s.labels.get("cohort"): _grid(window, s.points)
        for s in ctx.range(Q_ADOPT_COHORT_ACTIVE, window)
        if s.labels.get("cohort") == s.labels.get("week")
    }
    empty: Values = [None] * window.count
    lines = []
    for key, name in panel.legend:
        pairs = zip(active.get(key, empty), groups.get(key, empty))
        lines.append((key, name, [_share(count, of) for count, of in pairs]))
    return lines


def _build_retention(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """The retention lines, and for each the last good count: the share with both its counts, or ``too_few``."""
    data, has_data = _build_series(ctx, panel, window, compare)
    last = _last_count(ctx)
    if last is None:
        return data, has_data
    groups, active = _cohort_numbers(ctx, last)
    for entry in data["series"]:
        key = entry["id"]
        if ("adoption_cohort", key) in last.too_few:
            entry["too_few"] = True
            continue
        entry["latest"] = _tidy(_share(active.get((key, key)), groups.get(key)))
        entry["count"] = _tidy(active.get((key, key)))
        entry["of"] = _tidy(groups.get(key))
    return {**data, **last.head()}, True


def _build_cohorts(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """Still active, by weeks since a first import: the oldest week first, as the design reads it.

    Each row is the workspaces that first imported in one week. ``cells`` has the share still active in each
    week after, in percent, and ``counts`` how many that is of ``workspaces``. A week that has not come yet
    has no cell. A group too small to tell says ``too_few`` and has no number at all.
    """
    last = _last_count(ctx)
    if last is None:
        return {"columns": _columns(panel, compare), "rows": []}, False
    groups, active = _cohort_numbers(ctx, last)
    # Week 0 ended at the last midnight before the count.
    midnight = last.at - last.at % 86400
    rows = []
    for cohort in reversed(range(COHORT_ROWS)):
        key = str(cohort)
        cells: Dict[str, Any] = {"week_of": (midnight - 7 * 86400 * (cohort + 1)) * 1000}
        held = ("adoption_cohort", key) in last.too_few
        row: Dict[str, Any] = {"id": key, "cells": cells}
        if held:
            row["too_few"] = True
            cells["workspaces"] = None
        else:
            cells["workspaces"] = _tidy(groups.get(key))
            counts = {}
            for after in range(cohort + 1):
                count = active.get((key, str(after)))
                counts[f"week_{after}"] = _tidy(count)
                cells[f"week_{after}"] = _tidy(_share(count, groups.get(key)))
            row["counts"] = counts
        rows.append(row)
    return {"columns": _columns(panel, compare), "rows": rows, **last.head()}, True


def _build_active_did(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """What the workspaces active this week did in it: for each thing, how many did it and their share."""
    last = _last_count(ctx)
    if last is None:
        return {"columns": _columns(panel, compare), "rows": []}, False
    did = _last_numbers(ctx, last, Q_ADOPT_DID.replace("$count", "1s"), "action")
    active = _last_numbers(ctx, last, Q_ADOPT_LAST_ACTIVE.replace("$count", "1s"), "when").get("week")
    rows = []
    for action, name in adoption.ACTIONS:
        held = ("adoption_did", action) in last.too_few
        row = _count_row(action, {"action": name}, "workspaces", did.get(action), held)
        row["cells"]["share"] = None if held else _tidy(_share(did.get(action), active))
        rows.append(row)
    held = ("adoption_workspaces_last_active", "week") in last.too_few
    data = {"columns": _columns(panel, compare), "rows": rows, "of": None if held else _tidy(active)}
    return {**data, **last.head()}, True


def _build_adoption_figures(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """The figures above the Adoption dashboard, by the last good count. Each row has its ``unit``."""
    last = _last_count(ctx)
    if last is None:
        return {"columns": _columns(panel, compare), "rows": []}, False
    rows: List[Dict[str, Any]] = []

    def add(
        key: str, name: str, value: Optional[float], held: bool = False, note: Optional[str] = None, unit: str = "n"
    ) -> None:
        row = _count_row(key, {"figure": name, "note": None if held else note}, "value", value, held)
        rows.append({**row, "unit": unit})

    def held(metric: str, of: str = "") -> bool:
        return (metric, of) in last.too_few

    plans = _last_numbers(ctx, last, Q_USE_LAST_WORKSPACES, "plan")
    everyone = plans.get("all")
    before = ctx.written_at(Q_USE_WORKSPACES_MONTH_AGO, last.at)
    note = None
    if everyone is not None and before:
        change = everyone - before[0].value
        note = f"{abs(change):,.0f} {'more' if change > 0 else 'fewer'} than 30 days ago"
        if not change:
            note = "as many as 30 days ago"
    add("workspaces", "Workspaces", everyone, held("workspaces", "all"), note)

    active = _last_numbers(ctx, last, Q_ADOPT_LAST_ACTIVE.replace("$count", "1s"), "when").get("week")
    share = _share(active, everyone)
    add(
        "active",
        "Active this week",
        active,
        held("adoption_workspaces_last_active", "week"),
        None if share is None else f"{share:.0f}% of all workspaces",
    )

    groups, still = _cohort_numbers(ctx, last)
    group, stayed = groups.get("4"), still.get(("4", "4"))
    # What a workspace did is on record by day only since the counts began (V526): with under four weeks
    # of them the share would be of activity nobody recorded. No number then, and the row says why.
    young = not ctx.written_at(Q_USE_COUNTED_FOUR_WEEKS_AGO, last.at)
    without = "history" if young else None if group or held("adoption_cohort", "4") else "group"
    add(
        "retained_4_weeks",
        "Still active after 4 weeks",
        None if without else _share(stayed, group),
        held("adoption_cohort", "4") and not young,
        {
            "history": "under four weeks of counts so far",
            "group": "no workspace first imported 4 weeks ago",
        }.get(without or "", f"{stayed or 0:,.0f} of the {group or 0:,.0f} workspaces that first imported 4 weeks ago"),
        unit="pct",
    )
    if without:
        rows[-1]["cells"]["without"] = without

    per_project = _last_numbers(ctx, last, Q_ADOPT_PER_PROJECT.replace("$count", "1s"), "part")
    median = per_project.get("median")
    add(
        "versions_per_project",
        "Versions per project",
        per_project.get("mean"),
        held("adoption_versions_per_project", "mean"),
        None if median is None else f"half have {median:,.0f} or more",
    )

    questions = _last_numbers(ctx, last, Q_ADOPT_QUESTIONS.replace("$count", "1s"), "part")
    askers = _last_numbers(ctx, last, Q_ADOPT_ASKERS.replace("$count", "1s")).get("")
    add(
        "mcp_questions",
        "Questions over MCP",
        questions.get("median"),
        held("adoption_mcp_questions", "median"),
        "a week, per workspace that asks"
        if not askers
        else f"a week, in each of the {askers:,.0f} workspaces that ask",
    )

    paid = plans.get("paid")
    share = _share(paid, everyone)
    note = None if share is None else f"{share:.0f}% of workspaces"
    add("paid", "On a paid plan", paid, held("workspaces", "paid"), note)

    left_out = _last_numbers(ctx, last, Q_USE_LAST_LEFT_OUT).get("")
    add("left_out", "Workspaces left out", left_out, note="the owner's own, in no count")
    return {"columns": _columns(panel, compare), "rows": rows, **last.head()}, True


#: The one series of the cost panel.
COST_SERIES = ("per_workspace", "Hosting bill ÷ workspaces active in the last 4 weeks")


def _active_in_four_weeks(this_week: Optional[float], before: Optional[float]) -> Optional[float]:
    """Workspaces active in the last four weeks: this week's and those of the three before. ``None`` without both."""
    return None if this_week is None or before is None else this_week + before


def _cost(bill: float, workspaces: Optional[float]) -> Optional[float]:
    """The bill for each of ``workspaces``; ``None`` without them, or with none."""
    return bill / workspaces if workspaces else None


def _cost_lines(ctx: PanelContext, panel: Panel, window: TimeWindow) -> List[Line]:
    """The monthly hosting bill for each workspace active in the four weeks before each time.

    A time at which either count was not told (too few, or no count) is a gap: the bill is known, so the
    cost would give the count away.
    """
    bill = settings.hosting_bill_monthly_usd
    if not bill:
        return []
    found = _by_label(ctx.range(Q_ADOPT_LAST_ACTIVE, window), window, "when")
    empty: Values = [None] * window.count
    pairs = zip(found.get("week", empty), found.get("four_weeks", empty))
    return [(*COST_SERIES, [_cost(bill, _active_in_four_weeks(week, before)) for week, before in pairs])]


def _build_cost(ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool) -> Tuple[Dict[str, Any], bool]:
    """Cost to run for each active workspace. Without a hosting bill set, no series: not to be drawn."""
    data, has_data = _build_series(ctx, panel, window, compare)
    bill = settings.hosting_bill_monthly_usd
    last = _last_count(ctx)
    if last is None:
        return data, has_data
    if not bill:
        return {**data, **last.head()}, True
    (entry,) = data["series"]
    if any(("adoption_workspaces_last_active", when) in last.too_few for when in ("week", "four_weeks")):
        entry["too_few"] = True
    else:
        active = _last_numbers(ctx, last, Q_ADOPT_LAST_ACTIVE.replace("$count", "1s"), "when")
        workspaces = _active_in_four_weeks(active.get("week"), active.get("four_weeks"))
        entry["latest"] = _tidy(_cost(bill, workspaces))
        entry["of"] = _tidy(workspaces)
    return {**data, **last.head()}, True


# ----- heatmap ------------------------------------------------------------------------------


def _build_heatmap(ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool) -> Tuple[Dict[str, Any], bool]:
    """REST's requests per time column and response time bucket.

    ``uppers`` are the buckets' upper bounds in milliseconds; ``counts[column][bucket]`` the
    requests answered within the bucket in that step; ``over`` those slower than the last bound.
    A column nothing was read for is ``null``.
    """
    cumulative = _job_buckets(ctx, window, REST_JOB)
    finite = sorted(upper for upper in cumulative if not math.isinf(upper))
    top = cumulative.get(math.inf)
    counts: List[Optional[List[float]]] = []
    over: Values = []
    for i in range(window.count):
        column = [cumulative[upper][i] for upper in finite]
        if all(value is None for value in column):
            counts.append(None)
            over.append(None)
            continue
        cells, below = [], 0.0
        for value in column:
            reading = below if value is None else value
            cells.append(round(max(0.0, reading - below), 3))
            below = max(below, reading)
        counts.append(cells)
        over.append(None if top is None or top[i] is None else round(max(0.0, top[i] - below), 3))
    data = {
        "times": window.times_ms(),
        "uppers": [round(upper * 1000, 3) for upper in finite],
        "counts": counts,
        "over": over,
    }
    return data, any(column is not None for column in counts)


# ----- tables -------------------------------------------------------------------------------


def _columns(panel: Panel, compare: bool) -> List[Dict[str, str]]:
    """A table's columns; the ones that hold the period before only when it was asked for."""
    return [
        {"id": key, "name": name, "unit": unit}
        for key, name, unit in panel.columns
        if compare or not key.endswith("previous")
    ]


def _figures(ctx: PanelContext, window: TimeWindow) -> Dict[str, Optional[float]]:
    """The key figures of one window."""
    by_class = _job_requests(ctx, window, REST_JOB)
    total = _total(by_class, window.count)
    errors = by_class.get("5xx", [None] * window.count)
    answered = sum(_finite(total))
    failed = sum((errors[i] or 0.0) for i, value in enumerate(total) if value is not None)
    (p99,) = _quantiles(_job_buckets(ctx, window, REST_JOB), window.count, (0.99,))
    waits = [
        value
        for values in _by_label(ctx.range(Q_OLDEST_WAITING, window), window, "kind").values()
        for value in _finite(values)
    ]
    read = _finite(total)
    held = [v for series in ctx.range(Q_CONNECTIONS, window) for v in _grid(window, series.points) if v is not None]
    return {
        "availability": None if answered <= 0 else 100.0 * (1.0 - failed / answered),
        "requests_per_second": None if not read else sum(read) / len(read),
        "worst_p99": None if not _finite(p99) else max(_finite(p99)) * 1000,
        "longest_wait": None if not waits else max(waits),
        "peak_connections": None if not held else max(held),
    }


def _connections_allowed(ctx: PanelContext, window: TimeWindow) -> Optional[float]:
    """The most connections the services may hold, or ``None`` when one of them has no limit set."""
    limits = [v for series in ctx.range(Q_CONNECTIONS_MAX, window) for v in _grid(window, series.points) if v]
    return max(limits) if limits else None


def _last_backup(ctx: PanelContext) -> Dict[str, Any]:
    """The last backup's age in seconds and a note on the nights missed; empty when none is found."""
    if ctx.read_backups is None:
        return {}
    try:
        backups = ctx.read_backups()
    except Exception as exc:  # noqa: BLE001 - the backup directory must never fail the figures
        _log.warning("monitor.backups_not_read", error=type(exc).__name__)
        return {}
    age = backups.get("age_seconds")
    if age is None:
        return {}
    missed, days = int(backups.get("missed_nights") or 0), int(backups.get("days") or 30)
    nights = "no night" if missed == 0 else "1 night" if missed == 1 else f"{missed} nights"
    return {"value": _tidy(float(age)), "note": f"{nights} missed in {days}"}


_FIGURES: Tuple[Tuple[str, str, str], ...] = (
    ("availability", "Availability", "pct"),
    ("requests_per_second", "Requests per second", "perSec"),
    ("worst_p99", "Worst p99", "ms"),
    ("longest_wait", "Longest wait in the queue", "s"),
    ("peak_connections", "Peak connections", "n"),
)


def _build_key_figures(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """The figures above the charts, for the range and (when asked) the one before it."""
    now = _figures(ctx, window)
    before = _figures(ctx, window.previous()) if compare else {}
    rows = []
    for key, name, unit in _FIGURES:
        cells: Dict[str, Any] = {"figure": name, "value": _tidy(now[key])}
        if compare:
            cells["previous"] = _tidy(before.get(key))
        if key == "peak_connections":
            cells["of"] = _tidy(_connections_allowed(ctx, window))
        rows.append({"id": key, "unit": unit, "cells": cells})
    # The last backup is read now, from the manifests on disk: it has no range and no period before.
    rows.append({"id": "last_backup", "unit": "s", "cells": {"figure": "Last backup", "value": None, **_last_backup(ctx)}})
    return {"columns": _columns(panel, compare), "rows": rows}, any(v is not None for v in now.values())


def _route_figures(ctx: PanelContext, window: TimeWindow) -> Dict[str, Dict[str, Optional[float]]]:
    """Each REST route's requests, p50, p95, p99 (ms) and share of 5xx (percent) over a window."""
    buckets: Dict[str, List[Tuple[float, float]]] = {}
    for sample in ctx.instant(Q_ROUTE_BUCKETS, window):
        upper = _upper(sample.labels.get("le", ""))
        if upper is not None and sample.labels.get("route"):
            buckets.setdefault(sample.labels["route"], []).append((upper, sample.value))
    errors = {s.labels.get("route", ""): s.value for s in ctx.instant(Q_ROUTE_ERRORS, window)}
    statements = {s.labels.get("route", ""): s.value for s in ctx.instant(Q_ROUTE_STATEMENTS, window)}
    out: Dict[str, Dict[str, Optional[float]]] = {}
    for route, column in buckets.items():
        requests = max((count for upper, count in column if math.isinf(upper)), default=0.0)
        if requests <= 0:
            continue
        p50, p95, p99 = (histogram_quantile(q, column) for q in (0.5, 0.95, 0.99))
        out[route] = {
            "requests": round(requests, 3),
            "p50": None if p50 is None else p50 * 1000,
            "p95": None if p95 is None else p95 * 1000,
            "p99": None if p99 is None else p99 * 1000,
            "errors": 100.0 * errors.get(route, 0.0) / requests,
            "statements": None if route not in statements else statements[route] / requests,
        }
    return out


def _trend_window(window: TimeWindow) -> TimeWindow:
    """The range again on a coarse grid of about :data:`TREND_POINTS` points, ending where it ends."""
    step = max(window.step, int(math.ceil(window.span / TREND_POINTS / window.step)) * window.step)
    return TimeWindow(window.end - (window.span // step) * step, window.end, step)


def _route_trends(ctx: PanelContext, window: TimeWindow, routes: Sequence[str]) -> Dict[str, Values]:
    """The p99 of each of ``routes`` in milliseconds, at each time of ``window``."""
    by_route: Dict[str, Dict[float, Values]] = {route: {} for route in routes}
    for series in ctx.range(Q_ROUTE_TREND, window):
        upper = _upper(series.labels.get("le", ""))
        route = series.labels.get("route", "")
        if route in by_route and upper is not None:
            by_route[route][upper] = _grid(window, series.points)
    out: Dict[str, Values] = {}
    for route, by_upper in by_route.items():
        (p99,) = _quantiles(by_upper, window.count, (0.99,))
        out[route] = [None if value is None else _tidy(value * 1000) for value in p99]
    return out


#: Rows of the slowest routes table.
MAX_ROUTE_ROWS = 10


def _build_slowest_routes(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """The ten REST routes with the highest p99 over the range, each with its p99 over time."""
    routes = _route_figures(ctx, window)
    before = _route_figures(ctx, window.previous()) if compare else {}
    ranked = sorted(routes, key=lambda route: (-(routes[route]["p99"] or 0.0), route))[:MAX_ROUTE_ROWS]
    rows = []
    for route in ranked:
        cells: Dict[str, Any] = {"route": route, **{key: _tidy(value) for key, value in routes[route].items()}}
        if compare:
            cells["p99_previous"] = _tidy((before.get(route) or {}).get("p99"))
        rows.append({"id": route, "cells": cells})
    if rows:
        trends = _route_trends(ctx, _trend_window(window), ranked)
        for row in rows:
            row["trend"] = trends[row["id"]]
    return {"columns": _columns(panel, compare), "rows": rows}, bool(rows)


#: Rows of the table of statements.
MAX_STATEMENT_ROWS = 10


def _statement_figures(ctx: PanelContext, window: TimeWindow) -> Dict[str, Dict[str, Any]]:
    """Each statement's calls a second, mean time, database time a second and share of it, over a window.

    The time is PostgreSQL's own for the statement. The share is of the time of every statement the metrics
    database holds, the 50 costliest: what the others took is not in it.
    """
    read = next((sample.value for sample in ctx.instant(Q_PG_READ_SECONDS, window)), 0.0)
    if read <= 0:
        return {}
    calls = {s.labels.get("queryid", ""): s.value for s in ctx.instant(Q_PG_STATEMENT_CALLS, window)}
    times = [s for s in ctx.instant(Q_PG_STATEMENT_SECONDS, window) if s.labels.get("queryid") and s.value > 0]
    total = sum(s.value for s in times)
    out: Dict[str, Dict[str, Any]] = {}
    for sample in times:
        queryid = sample.labels["queryid"]
        called = calls.get(queryid, 0.0)
        out[queryid] = {
            "statement": sample.labels.get("name") or queryid,
            "calls_per_second": _tidy(called / read),
            "mean": _tidy(1000.0 * sample.value / called) if called > 0 else None,
            "share": _tidy(100.0 * sample.value / total),
            "time": _tidy(1000.0 * sample.value / read),
        }
    return out


def _build_top_statements(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """The ten statements that took the most of PostgreSQL's time over the range, each with its time over it.

    A statement is its verb and first table, never its text: two rows can have the same name.
    """
    statements = _statement_figures(ctx, window)
    before = _statement_figures(ctx, window.previous()) if compare else {}
    ranked = sorted(statements, key=lambda queryid: (-statements[queryid]["time"], queryid))[:MAX_STATEMENT_ROWS]
    coarse = _trend_window(window)
    trends = _by_label(ctx.range(Q_PG_STATEMENT_TIME, coarse), coarse, "queryid") if ranked else {}
    rows = []
    for queryid in ranked:
        cells = dict(statements[queryid])
        if compare:
            cells["time_previous"] = before.get(queryid, {}).get("time")
        trend = [_tidy(value) for value in trends.get(queryid, [None] * coarse.count)]
        rows.append({"id": queryid, "cells": cells, "trend": trend})
    return {"columns": _columns(panel, compare), "rows": rows}, bool(rows)


#: A container last read this many seconds before the newest reading of any is not running any more. Longer
#: than the minute Docker waits at most before it starts one again that keeps failing.
CONTAINER_GONE_SECONDS = 300


def _service_versions(ctx: PanelContext, window: TimeWindow) -> Dict[str, str]:
    """The release each service of Apiome said last that it runs, by its job: its Compose service."""
    samples = sorted(ctx.instant(Q_SERVICE_VERSIONS, window), key=lambda s: s.value)
    return {s.labels.get("job", ""): s.labels.get("version", "") for s in samples}


def _build_containers(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """The containers that run at the end of the range: version, time up, and what went wrong in 7 days.

    Processor, memory and held back are the last readings of the three panels of those names. A container
    without a processor limit is never held back: it has no value there.
    """
    last_read: Dict[Tuple[Container, str], float] = {}
    for sample in ctx.instant(Q_CONTAINER_LAST_READ, window):
        container = _container_of(sample.labels)
        if container:
            last_read[(container, sample.labels.get("version", ""))] = sample.value
    # A container that was upgraded in the last minutes has two versions here: the one started last is there now.
    running: Dict[Container, Tuple[float, float, str]] = {}
    for sample in ctx.instant(Q_CONTAINER_STARTED, window):
        container, version = _container_of(sample.labels), sample.labels.get("version", "")
        read = last_read.get((container, version)) if container else None
        if container and read is not None and read >= max(last_read.values()) - CONTAINER_GONE_SECONDS:
            running[container] = max(running.get(container, (0.0, 0.0, "")), (sample.value, read, version))

    def seven_days(query: str) -> Dict[Optional[Container], float]:
        return {_container_of(s.labels): s.value for s in ctx.instant(query, window)}

    def now(lines: List[Line]) -> Dict[str, Optional[float]]:
        return {key: _tidy(next(iter(_finite(values[::-1])), None)) for key, _, values in lines}

    restarts, kills = seven_days(Q_CONTAINER_RESTARTS), seven_days(Q_CONTAINER_OOM_KILLS)
    processor, memory = now(_container_cpu_lines(ctx, panel, window)), now(_container_memory_lines(ctx, panel, window))
    held_back, keys = now(_held_back_lines(ctx, panel, window)), _container_keys(ctx, window)
    versions = _service_versions(ctx, window)
    rows = []
    for container, (started, read, version) in running.items():
        key = keys.get(container, container[1])
        # Apiome's own images have no tag to tell a release by; its services say it. Only where the name is theirs.
        own = versions.get(container[1]) if key == container[1] else None
        cells = {
            "container": key,
            "version": own or version or None,
            "up": _tidy(max(0.0, read - started)),
            "restarts": restarts.get(container),
            "oom_kills": kills.get(container),
            "processor": processor.get(key),
            "memory": memory.get(key),
            "held_back": held_back.get(key),
        }
        rows.append({"id": key, "cells": cells})
    return {"columns": _columns(panel, compare), "rows": sorted(rows, key=lambda row: row["id"])}, bool(rows)


#: Rows of the import and export failures table.
MAX_FAILURE_ROWS = 20


def _build_import_export_failures(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """Import and export failures over the range, by kind, error code and adapter or target."""
    samples = sorted(
        ctx.instant(Q_IMPORT_EXPORT_FAILURES, window),
        key=lambda s: (-s.value, s.labels.get("kind", ""), s.labels.get("code", ""), s.labels.get("adapter", "")),
    )
    rows = []
    for sample in samples[:MAX_FAILURE_ROWS]:
        kind, code, adapter = (sample.labels.get(label, "") for label in ("kind", "code", "adapter"))
        rows.append(
            {
                "id": f"{kind}:{code}:{adapter}",
                "cells": {"kind": kind, "code": code, "adapter": adapter, "failures": round(sample.value, 3)},
            }
        )
    return {"columns": _columns(panel, compare), "rows": rows}, bool(rows)


#: The stages of an import and of an export (:mod:`app.import_export_metrics`) as the six steps the
#: dashboard's columns name.
FAILURE_STAGES: Mapping[str, Tuple[str, ...]] = {
    "fetch": ("intake", "remote-refs", "loading-source"),
    "parse": ("parse", "parse:normalize"),
    "convert": ("analyze", "normalize", "route", "analyzing-fidelity"),
    "validate": ("lint", "phase:verify", "validating"),
    "write": (
        "version",
        "persist",
        "finalize",
        "phase:buildPropertyLibrary",
        "phase:writeClasses",
        "phase:importPaths",
        "emitting",
    ),
    "deliver": ("packaging",),
}
_STEP_OF_STAGE = {stage: step for step, stages in FAILURE_STAGES.items() for stage in stages}

#: Rows of the failures by format and stage; the formats after them count together as ``Other``.
MAX_FAILURE_FORMATS = 12


def _build_failures_by_stage(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """Failed imports and exports over the range: a row a format, a column a step, the most failures first.

    A range without a failure is ``ok`` with no rows. ``no_data`` is a range in which neither REST
    nor a worker was collected. A failure at a stage nobody recorded counts under ``unknown``, a
    column that is there only when it holds one.
    """
    from .browse_facets import format_label

    steps = [key for key, _, _ in panel.columns if key != "format"]
    counts: Dict[str, Dict[str, float]] = {}
    for sample in ctx.instant(Q_STAGE_FAILURES, window):
        key = sample.labels.get("format", "other")
        name = "Other" if key == "other" else format_label(key)
        row = counts.setdefault(name, dict.fromkeys(steps, 0.0))
        row[_STEP_OF_STAGE.get(sample.labels.get("stage", ""), "unknown")] += sample.value
    named = sorted((name for name in counts if name != "Other"), key=lambda name: (-sum(counts[name].values()), name))
    for name in named[MAX_FAILURE_FORMATS:]:
        other = counts.setdefault("Other", dict.fromkeys(steps, 0.0))
        for step in steps:
            other[step] += counts[name][step]
    shown = named[:MAX_FAILURE_FORMATS] + (["Other"] if "Other" in counts else [])
    columns = _columns(panel, compare)
    if not any(row["unknown"] for row in counts.values()):
        columns = [column for column in columns if column["id"] != "unknown"]
    kept = {column["id"] for column in columns}
    rows = [
        {
            "id": name,
            "cells": {"format": name, **{step: round(counts[name][step]) for step in steps if step in kept}},
        }
        for name in shown
    ]
    read = bool(rows) or any(sample.value > 0 for sample in ctx.instant(Q_FAILURES_READ, window))
    return {"columns": columns, "rows": rows}, read


#: Rows of the certificates table, the soonest to end first.
MAX_CERTIFICATE_ROWS = 200


def _build_certificates(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """Days left of each certificate the proxy holds at the end of the range, the soonest to end first."""
    samples = sorted(
        (s for s in ctx.instant(Q_CERTIFICATE_DAYS, window) if s.labels.get("hostname")),
        key=lambda s: (s.value, s.labels["hostname"]),
    )
    rows = [
        {"id": s.labels["hostname"], "cells": {"hostname": s.labels["hostname"], "days_left": round(s.value, 2)}}
        for s in samples[:MAX_CERTIFICATE_ROWS]
    ]
    return {"columns": _columns(panel, compare), "rows": rows}, bool(rows)


def _one(ctx: PanelContext, expr: str) -> Optional[float]:
    """The one number ``expr`` has now; ``None`` without a reading."""
    found = ctx.kept(expr)
    return found[0].value if found else None


def _numbers_kept(ctx: PanelContext) -> Optional[float]:
    """Every number kept over time now, the hourly counts included; ``None`` when nothing could be counted."""
    total = _one(ctx, Q_NUMBERS_ALL)
    hourly = _one(ctx, Q_NUMBERS_COUNTS)
    if total is None and hourly is None:
        return None
    return (total or 0.0) - (_one(ctx, Q_NUMBERS_COUNTS_NOW) or 0.0) + (hourly or 0.0)


def _budget(attribute: str) -> Optional[float]:
    """A budget of :data:`app.config.settings`; ``None`` when it is off (``0``)."""
    value = float(getattr(settings, attribute))
    return value if value > 0 else None


#: The readings of the metrics database itself: row id, name, unit, query, and the setting of its budget.
_WATCHING: Tuple[Tuple[str, str, str, str, str], ...] = (
    ("history_on_disk", "History on disk", "mb", Q_WATCH_DISK_NOW, "monitor_budget_disk_mb"),
    (
        "metrics_database_processor",
        "Metrics database processor",
        "pct",
        Q_WATCH_PROCESSOR_NOW,
        "monitor_budget_processor_percent",
    ),
    ("metrics_database_memory", "Metrics database memory", "mb", Q_WATCH_MEMORY_NOW, "monitor_budget_memory_mb"),
)


def _build_watching_cost(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """What watching costs now, whatever range is asked for: numbers kept, readings a minute, the history kept, and
    the metrics database's own disk, processor and memory, each beside its budget."""
    kept = _numbers_kept(ctx)
    rows: List[Dict[str, Any]] = [
        {"id": "numbers_kept", "unit": "n", "cells": {"figure": "Numbers kept over time", "value": _tidy(kept)}},
        {
            "id": "readings_per_minute",
            "unit": "n",
            "cells": {"figure": "Readings a minute", "value": _tidy(_one(ctx, Q_WATCH_READINGS))},
        },
        {
            "id": "history_kept_days",
            "unit": "n",
            "cells": {"figure": "History kept for", "value": parse_retention(settings.metrics_retention) // 86400},
        },
    ]
    read = kept is not None
    for key, name, unit, expr, setting in _WATCHING:
        value = _one(ctx, expr)
        read = read or value is not None
        rows.append({"id": key, "unit": unit, "cells": {"figure": name, "value": _tidy(value), "budget": _budget(setting)}})
    return {"columns": _columns(panel, compare), "rows": rows}, read


def _build_number_sources(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """How many numbers are kept of each source now, whatever range is asked for, and how often each is read.

    The services' own counters have no query: they are what the other sources leave of the total, so
    the rows always add up to it.
    """
    total = _numbers_kept(ctx)
    counted = {key: _one(ctx, expr) or 0.0 for key, expr, _ in NUMBER_SOURCES if expr}
    rows = []
    for key, expr, every in NUMBER_SOURCES:
        if total is None:
            numbers: Optional[float] = None
        elif expr:
            numbers = counted[key]
        else:
            numbers = max(0.0, total - sum(counted.values()))
        rows.append({"id": key, "cells": {"source": key, "numbers": numbers, "every": every}})
    return {"columns": _columns(panel, compare), "rows": rows}, total is not None


#: How many nights the backups panel shows: today and the 29 before it.
BACKUP_NIGHTS = 30


class PanelUnavailableError(Exception):
    """A panel's source cannot be read, for a reason worth saying: the message is the answer's ``detail``."""


def _build_backups(ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool) -> Tuple[Dict[str, Any], bool]:
    """The last 30 nights of backups, one row a night, and the last practised restore. It has no range.

    A night is a UTC day. It is ``taken`` when a full backup was made on it (the row has the size and the
    duration of the last one), ``missed`` when it is over and none was, and ``none`` otherwise: before
    the first backup, or today with none yet.
    """
    if ctx.read_backup_history is None:
        raise PanelUnavailableError("No backup directory is set for this installation.")
    now = datetime.now(timezone.utc)
    history = ctx.read_backup_history(now)
    if history.get("status") == "unconfigured":
        raise PanelUnavailableError("No backup directory is set for this installation.")
    if history.get("status") != "ok":
        raise PanelUnavailableError("The backup directory could not be read.")
    # Newest first: the first full backup met on a day is its last.
    last_of: Dict[str, Dict[str, Any]] = {}
    for backup in history["backups"]:
        if backup.get("kind") == "full":
            last_of.setdefault(str(backup["created_at"])[:10], backup)
    missed = set(history["missed_nights"])
    rows = []
    for back in range(BACKUP_NIGHTS - 1, -1, -1):
        night = (now.date() - timedelta(days=back)).isoformat()
        backup = last_of.get(night)
        state = "taken" if backup else "missed" if night in missed else "none"
        cells: Dict[str, Any] = {"night": night, "state": state, "size_bytes": None, "duration_seconds": None}
        if backup:
            cells["size_bytes"] = backup.get("size_bytes")
            cells["duration_seconds"] = _tidy(backup.get("duration_seconds"))
        rows.append({"id": night, "cells": cells})
    restore = history.get("last_restore_drill")
    data: Dict[str, Any] = {"columns": _columns(panel, compare), "rows": rows}
    if restore:
        data["restore"] = restore
    return data, bool(restore) or any(row["cells"]["state"] != "none" for row in rows)


def _build_database(ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool) -> Tuple[Dict[str, Any], bool]:
    """Whether PostgreSQL can be reached now, and when it last answered. It has no range."""
    state = postgres_state(ctx)
    if state.answers is None:
        return {"columns": _columns(panel, compare), "rows": []}, False
    last = state.last_reading
    cells = {
        "database": "PostgreSQL",
        "state": "ok" if state.answers else "unreachable",
        "last_reading": None if last is None else datetime.fromtimestamp(last, tz=timezone.utc).isoformat(),
    }
    return {"columns": _columns(panel, compare), "rows": [{"id": "postgres", "cells": cells}]}, True


def _record(ctx: PanelContext) -> Dict[str, Any]:
    """The track record of the last 90 days, whatever range is on screen (PostgreSQL)."""
    if ctx.read_record is None:
        raise MetricsUnavailableError("no track record reader")
    if _postgres_down(ctx) is not None:
        raise MetricsUnavailableError("PostgreSQL cannot be reached; it is not asked")
    # Four panels show it: asked for together, they read it once.
    return ctx.cache.get(("record",), STATE_CACHE_SECONDS, ctx.read_record, ctx.store.timeout_seconds + 1)


def _build_track_record(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """The figures of the last 90 days: time on target, incidents and deploys."""
    figures = _record(ctx)["figures"]
    fix_share = figures["needing_fix_share"]
    rows = [
        ("time_on_target", "Time on target", "pct", f"{figures['minutes_off']} minutes off"),
        ("incidents", "Incidents", "n", None),
        ("noticed_after", "Noticed after", "s", "median"),
        ("back_after", "Back to normal after", "s", "median"),
        ("deploys", "Deploys", "n", f"{figures['deploys_a_week']:.1f} a week"),
        (
            "deploys_needing_fix",
            "Deploys that needed a fix",
            "n",
            None if fix_share is None else f"{fix_share:.0f}% of them",
        ),
    ]
    data = {
        "columns": _columns(panel, compare),
        "rows": [
            {
                "id": key,
                "unit": unit,
                # Not rounded as a chart's reading is: 99.9662% must not become 99.97 or 100.
                "cells": {"figure": name, "value": figures[key], "note": None if figures[key] is None else note},
            }
            for key, name, unit, note in rows
        ],
    }
    return data, figures["time_on_target"] is not None or figures["deploys"] > 0


def _build_days_on_target(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """Today and the 89 days before it, one row a UTC day."""
    days = _record(ctx)["days"]
    rows = [{"id": day["day"], "cells": day} for day in days]
    return {"columns": _columns(panel, compare), "rows": rows}, any(day["state"] != "none" for day in days)


def _build_deploys_per_week(
    ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool
) -> Tuple[Dict[str, Any], bool]:
    """This week and the 12 before it: deploys, and how many of them needed a fix."""
    weeks = _record(ctx)["weeks"]
    rows = [{"id": week["week"], "cells": week} for week in weeks]
    return {"columns": _columns(panel, compare), "rows": rows}, any(week["deploys"] for week in weeks)


def _build_incidents(ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool) -> Tuple[Dict[str, Any], bool]:
    """The incidents of the last 90 days, newest first, with the lines written in the admin console.

    No incident is an answer (``ok`` without rows) once the rules are worked out.
    """
    record = _record(ctx)
    rows = []
    for incident in record["incidents"]:
        started, noticed, ended = (
            None if incident[key] is None else datetime.fromisoformat(incident[key]).timestamp()
            for key in ("started_at", "noticed_at", "ended_at")
        )
        cells = {
            "started": incident["started_at"],
            "ended": incident["ended_at"],
            "saw": incident["saw"],
            "noticed_after": noticed - started,
            "back_after": None if ended is None else ended - started,
            "cause": incident["cause"],
            "changed": incident["changed"],
            "rules": ", ".join(rule["name"] for rule in incident["rules"]),
            "lines_updated": incident["lines_updated_at"],
        }
        rows.append({"id": incident["id"], "cells": cells})
    return {"columns": _columns(panel, compare), "rows": rows}, record["figures"]["time_on_target"] is not None


# ----- events -------------------------------------------------------------------------------


def _build_timeline(ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool) -> Tuple[Dict[str, Any], bool]:
    """The deploys, changes and threshold marks in the range, oldest first (PostgreSQL)."""
    if ctx.read_events is None:
        raise MetricsUnavailableError("no events reader")
    if _postgres_down(ctx) is not None:
        raise MetricsUnavailableError("PostgreSQL cannot be reached; it is not asked")
    since = datetime.fromtimestamp(window.start, tz=timezone.utc)
    until = datetime.fromtimestamp(window.end, tz=timezone.utc)
    events = []
    for row in reversed(ctx.read_events(since, until)):
        occurred = datetime.fromisoformat(str(row["occurred_at"]))
        events.append(
            {
                "id": str(row["id"]),
                "t": int(_epoch(occurred) * 1000),
                "kind": row["kind"],
                "service": row["service"],
                "summary": row["summary"],
                "version": row.get("version"),
                "note": row.get("note"),
            }
        )
    return {"events": events}, bool(events)


# --------------------------------------------------------------------------------------------
# The panels
# --------------------------------------------------------------------------------------------

_REQUEST_SERVICES = SERVICES[:5]

_PANELS: Tuple[Panel, ...] = (
    # Above the charts
    Panel(
        id="key_figures",
        kind="table",
        title="Key figures",
        section="overview",
        build=_build_key_figures,
        columns=(
            ("figure", "Figure", "text"),
            ("value", "In this range", "n"),
            ("previous", "The range before", "n"),
            ("of", "Out of", "n"),
            ("note", "Note", "text"),
        ),
    ),
    Panel(
        id="timeline",
        kind="events",
        title="What changed",
        section="overview",
        source="postgres",
        build=_build_timeline,
    ),
    Panel(
        id="collectors",
        kind="series",
        title="Collections answered by service",
        section="overview",
        unit="pct",
        legend=SERVICES,
        lines=_collector_lines,
    ),
    Panel(
        id="database",
        kind="table",
        title="Database",
        section="overview",
        build=_build_database,
        columns=(
            ("database", "Database", "text"),
            ("state", "State", "text"),
            ("last_reading", "Last reading", "text"),
        ),
    ),
    # Traffic: what users feel
    Panel(
        id="service_health",
        kind="series",
        title="Service health",
        section="traffic",
        unit="level",
        chart="strip",
        legend=SERVICES,
        lines=_service_health_lines,
    ),
    Panel(
        id="response_time_heatmap",
        kind="heatmap",
        title="Response time distribution, REST",
        section="traffic",
        unit="ms",
        build=_build_heatmap,
    ),
    Panel(
        id="latency_percentiles",
        kind="series",
        title="Latency percentiles",
        section="traffic",
        unit="ms",
        limit=(1000.0, "Target p99"),
        legend=(("p50", "p50"), ("p95", "p95"), ("p99", "p99")),
        lines=_latency_lines,
    ),
    Panel(
        id="requests_by_result",
        kind="series",
        title="Requests per second by result",
        section="traffic",
        unit="perSec",
        chart="stack",
        legend=(("ok", "2xx and 3xx"), ("4xx", "4xx"), ("5xx", "5xx")),
        lines=_requests_by_result_lines,
    ),
    Panel(
        id="error_rate",
        kind="series",
        title="Error rate (5xx)",
        section="traffic",
        unit="pct",
        limit=(1.0, "Alert"),
        legend=(("5xx", "5xx"),),
        lines=_error_rate_lines,
    ),
    Panel(
        id="requests_by_client",
        kind="series",
        title="Requests per second by client",
        section="traffic",
        unit="perSec",
        chart="stack",
        legend=(
            ("web", "Web app"),
            ("mcp", "MCP agents"),
            ("api_key", "API keys"),
            ("ci", "CI actions"),
            ("cli", "Command line"),
        ),
        zero_where_read=True,
        queries=(SeriesQuery(Q_CLIENTS, by="client"),),
    ),
    Panel(
        id="error_budget",
        kind="series",
        title="Error budget left, 30 days at 99.9%",
        section="traffic",
        unit="pct",
        legend=(("budget", "Budget"),),
        lines=_error_budget_lines,
    ),
    Panel(
        id="error_budget_burn",
        kind="series",
        title="How fast the budget is burning",
        section="traffic",
        unit="x",
        limit=(14.4, "Page someone at"),
        legend=(("hour", "Over the last hour"), ("six_hours", "Over the last 6 hours")),
        lines=_error_budget_burn_lines,
    ),
    Panel(
        id="requests_in_flight",
        kind="series",
        title="Requests in flight by service",
        section="traffic",
        legend=_REQUEST_SERVICES,
        queries=(SeriesQuery("sum by (job) (avg_over_time(apiome_http_requests_in_flight[$window]))", by="job"),),
    ),
    Panel(
        id="sql_statements_per_request",
        kind="series",
        title="SQL statements per request, p95",
        section="traffic",
        limit=(50.0, "Warn"),
        queries=(
            SeriesQuery(
                "histogram_quantile(0.95, sum by (le) (rate(apiome_http_request_sql_statements_bucket[$window])))",
                id="statements",
                name="Statements",
            ),
        ),
    ),
    Panel(
        id="open_streams",
        kind="series",
        title="Open streams",
        section="traffic",
        queries=(
            SeriesQuery(
                "sum(avg_over_time(apiome_mcp_sessions_open[$window]))", id="mcp_sessions", name="MCP sessions"
            ),
            SeriesQuery(
                "sum(avg_over_time(apiome_mock_streams_open[$window]))",
                id="mock_streams",
                name="Mock event streams",
            ),
        ),
    ),
    Panel(
        id="slowest_routes",
        kind="table",
        title="Slowest routes in this range",
        section="traffic",
        build=_build_slowest_routes,
        columns=(
            ("route", "Route", "text"),
            ("requests", "Requests", "n"),
            ("p50", "p50", "ms"),
            ("p95", "p95", "ms"),
            ("p99", "p99", "ms"),
            ("p99_previous", "p99, the range before", "ms"),
            ("errors", "5xx", "pct"),
            ("statements", "Statements", "n"),
        ),
    ),
    # Product use: what people do with Apiome
    Panel(
        id="imports_by_outcome",
        kind="series",
        title="Imports per hour by outcome",
        section="product",
        chart="stack",
        legend=(
            ("imported", "Imported"),
            ("imported_with_warnings", "Imported with warnings"),
            ("failed", "Failed"),
        ),
        zero_where_read=True,
        queries=(SeriesQuery(Q_IMPORTS, by="outcome"),),
    ),
    Panel(
        id="mcp_questions",
        kind="series",
        title="Questions answered over MCP, per minute",
        section="product",
        chart="stack",
        zero_where_read=True,
        queries=(SeriesQuery("60 * sum by (tool) (rate(apiome_mcp_questions_total[$window]))", by="tool"),),
    ),
    # Counted once an hour (OPS-1.16, #8189)
    Panel(
        id="product_figures",
        kind="table",
        title="Product use, in numbers",
        section="product",
        build=_build_product_figures,
        columns=(("figure", "Figure", "text"), ("value", "Now", "n"), ("note", "Note", "text")),
    ),
    Panel(
        id="projects_by_format",
        kind="series",
        title="Projects in the library, by format",
        section="product",
        chart="stack",
        queries=(SeriesQuery(Q_USE_PROJECTS, by="format"),),
        lines=_format_lines,
        build=_build_counted_series,
    ),
    Panel(
        id="active_workspaces",
        kind="series",
        title="Workspaces that did something",
        section="product",
        legend=tuple((key, name) for key, name, _ in ACTIVE_WITHIN),
        queries=(SeriesQuery(Q_USE_ACTIVE, by="within"),),
        build=_build_counted_series,
    ),
    Panel(
        id="quality_scores",
        kind="series",
        title="Quality score across all projects",
        section="product",
        legend=(("median", "Median"), ("lowest_tenth", "Lowest tenth")),
        queries=(SeriesQuery(Q_USE_QUALITY, by="part"),),
        build=_build_counted_series,
    ),
    Panel(
        id="versions_imported",
        kind="series",
        title="First and second versions imported, last 7 days",
        section="product",
        legend=IMPORT_ORDER,
        queries=(SeriesQuery(Q_USE_IMPORTED, by="order"),),
        build=_build_counted_series,
    ),
    Panel(
        id="sign_up_steps",
        kind="table",
        title="From sign-up to first value, last 30 days",
        section="product",
        build=_build_sign_up_steps,
        columns=(("step", "Step", "text"), ("people", "People", "n")),
    ),
    Panel(
        id="free_plan_use",
        kind="table",
        title="Free workspaces, by projects used",
        section="product",
        build=_build_free_plan_use,
        columns=(("used", "Projects used", "text"), ("workspaces", "Workspaces", "n")),
    ),
    # Adoption: counted once an hour with the product-use counts (OPS-1.24, #8199)
    Panel(
        id="adoption_figures",
        kind="table",
        title="Adoption, in numbers",
        section="adoption",
        build=_build_adoption_figures,
        columns=(("figure", "Figure", "text"), ("value", "Now", "n"), ("note", "Note", "text")),
    ),
    # Retention: who comes back
    Panel(
        id="retention_by_first_import",
        kind="table",
        title="Still active, by weeks since a first import",
        section="retention",
        unit="pct",
        build=_build_cohorts,
        columns=(
            ("week_of", "First import in the week of", "date"),
            ("workspaces", "Workspaces", "n"),
            *((f"week_{after}", f"Week {after}", "pct") for after in range(COHORT_ROWS)),
        ),
    ),
    Panel(
        id="retention_after_first_import",
        kind="series",
        title="Still active after a first import",
        section="retention",
        unit="pct",
        legend=tuple(
            (str(after), f"{after} week{'s' if after > 1 else ''} later") for after in adoption.RETAINED_AFTER
        ),
        lines=_retention_lines,
        build=_build_retention,
    ),
    Panel(
        id="workspaces_by_last_active",
        kind="series",
        title="Workspaces, by when they were last active",
        section="retention",
        chart="stack",
        legend=adoption.LAST_ACTIVE,
        queries=(SeriesQuery(Q_ADOPT_LAST_ACTIVE, by="when"),),
        build=_build_counted_series,
    ),
    Panel(
        id="workspaces_gained_and_quiet",
        kind="series",
        title="Workspaces gained and gone quiet, per week",
        section="retention",
        legend=adoption.CHANGES,
        queries=(SeriesQuery(Q_ADOPT_CHANGED, by="how"),),
        build=_build_counted_series,
    ),
    # Depth of use: how much of Apiome a workspace uses
    Panel(
        id="versions_imported_per_week",
        kind="series",
        title="Versions imported per week",
        section="depth",
        chart="stack",
        legend=adoption.IMPORT_ORDER,
        queries=(SeriesQuery(Q_ADOPT_IMPORTED, by="order"),),
        build=_build_counted_series,
    ),
    Panel(
        id="versions_per_project",
        kind="series",
        title="Versions per project",
        section="depth",
        legend=adoption.PER_PROJECT,
        queries=(SeriesQuery(Q_ADOPT_PER_PROJECT, by="part"),),
        build=_build_counted_series,
    ),
    Panel(
        id="active_workspaces_did",
        kind="table",
        title="What active workspaces did in a week",
        section="depth",
        build=_build_active_did,
        columns=(
            ("action", "What", "text"),
            ("share", "Share of the active", "pct"),
            ("workspaces", "Workspaces", "n"),
        ),
    ),
    Panel(
        id="mcp_questions_per_workspace",
        kind="series",
        title="Questions over MCP in a week, per workspace that asks",
        section="depth",
        legend=adoption.QUESTIONS,
        queries=(SeriesQuery(Q_ADOPT_QUESTIONS, by="part"),),
        build=_build_counted_series,
    ),
    # Growth: the people coming in
    Panel(
        id="sign_ups_per_week",
        kind="series",
        title="Sign-ups per week",
        section="growth",
        queries=(SeriesQuery(Q_ADOPT_SIGN_UPS, id="signed_up", name="Signed up"),),
        build=_build_counted_series,
    ),
    Panel(
        id="time_to_first_value",
        kind="series",
        title="From sign-up to first value, median",
        section="growth",
        unit="s",
        legend=adoption.FIRST_VALUE,
        queries=(SeriesQuery(Q_ADOPT_SECONDS_TO, by="step"),),
        build=_build_counted_series,
    ),
    # The system behind it: what it costs to run
    Panel(
        id="cost_per_active_workspace",
        kind="series",
        title="Cost to run, per active workspace a month",
        section="system",
        unit="usd",
        lines=_cost_lines,
        build=_build_cost,
    ),
    # Jobs: worker, scheduler and queue
    Panel(
        id="jobs_waiting",
        kind="series",
        title="Waiting jobs by type",
        section="jobs",
        from_postgres=True,
        chart="stack",
        queries=(SeriesQuery("sum by (kind) (avg_over_time(apiome_jobs_waiting[$window]))", by="kind"),),
        zero_where_read=True,
    ),
    Panel(
        id="jobs_oldest_waiting",
        kind="series",
        title="Oldest waiting job by type",
        section="jobs",
        from_postgres=True,
        unit="s",
        limit_setting=("job_alert_queue_age_seconds", "Alert"),
        queries=(SeriesQuery(Q_OLDEST_WAITING, by="kind"),),
    ),
    Panel(
        id="worker_slots_in_use",
        kind="series",
        title="Worker slots in use",
        section="jobs",
        unit="pct",
        queries=(SeriesQuery(Q_WORKER_SLOTS, by="pool"),),
    ),
    Panel(
        id="job_run_time",
        kind="series",
        title="Run time by type, p95",
        section="jobs",
        from_postgres=True,
        unit="s",
        queries=(
            SeriesQuery(
                'max by (kind) (max_over_time(apiome_jobs_run_time_seconds{quantile="0.95"}[$window]))',
                by="kind",
            ),
        ),
    ),
    Panel(
        id="jobs_finished",
        kind="series",
        title="Finished per minute by outcome",
        section="jobs",
        chart="stack",
        legend=(
            ("succeeded", "Succeeded"),
            ("failed", "Failed"),
            ("cancelled", "Cancelled"),
            ("timed_out", "Timed out"),
            ("memory_killed", "Out of memory"),
            ("released", "Given back"),
        ),
        zero_where_read=True,
        queries=(SeriesQuery("60 * sum by (outcome) (rate(apiome_job_runner_jobs_total[$window]))", by="outcome"),),
    ),
    Panel(
        id="scheduler_lag",
        kind="series",
        title="Scheduler lag",
        section="jobs",
        from_postgres=True,
        unit="s",
        limit_setting=("job_alert_scheduler_lag_seconds", "Alert"),
        queries=(SeriesQuery("max(max_over_time(apiome_schedule_lag_seconds[$window]))", id="lag", name="Lag"),),
    ),
    Panel(
        id="webhook_deliveries",
        kind="series",
        title="Webhook deliveries per minute by outcome",
        section="jobs",
        chart="stack",
        legend=(("delivered", "Delivered"), ("retried", "Retried"), ("gave_up", "Gave up")),
        zero_where_read=True,
        queries=(SeriesQuery("60 * sum by (outcome) (rate(apiome_webhook_deliveries_total[$window]))", by="outcome"),),
    ),
    Panel(
        id="job_lease_expiries",
        kind="series",
        title="Jobs whose lease ran out, per hour",
        section="jobs",
        from_postgres=True,
        limit=(5.0, "Alert"),
        queries=(SeriesQuery(Q_LEASES_EXPIRED, id="expired", name="Leases expired"),),
    ),
    Panel(
        id="failures_by_stage",
        kind="table",
        title="Failures by format and stage",
        section="jobs",
        build=_build_failures_by_stage,
        columns=(
            ("format", "Format", "text"),
            ("fetch", "Fetch", "n"),
            ("parse", "Parse", "n"),
            ("convert", "Convert", "n"),
            ("validate", "Validate", "n"),
            ("write", "Write", "n"),
            ("deliver", "Deliver", "n"),
            ("unknown", "Not known", "n"),
        ),
    ),
    Panel(
        id="import_export_failures",
        kind="table",
        title="Import and export failures",
        section="jobs",
        build=_build_import_export_failures,
        columns=(
            ("kind", "Import or export", "text"),
            ("code", "Error", "text"),
            ("adapter", "Source or target", "text"),
            ("failures", "Failures", "n"),
        ),
    ),
    # Database: PostgreSQL
    Panel(
        id="connections_by_service",
        kind="series",
        title="Connections by service",
        section="database",
        from_postgres=True,
        chart="stack",
        limit_query=(Q_PG_CONNECTIONS_MAX, "max_connections"),
        legend=tuple((key, name) for _, key, name in CONNECTION_SERVICES) + (("other", "Other"),),
        lines=_connection_lines,
    ),
    Panel(
        id="statement_time",
        kind="series",
        title="Time spent by statement",
        section="database",
        from_postgres=True,
        unit="ms",
        chart="stack",
        queries=(SeriesQuery(Q_PG_STATEMENT_TIME, by="queryid", named_by="name"),),
        zero_where_read=True,
    ),
    Panel(
        id="lock_waits",
        kind="series",
        title="Sessions waiting on a lock",
        section="database",
        from_postgres=True,
        queries=(
            SeriesQuery(
                "max(max_over_time(apiome_pg_sessions_waiting_on_lock[$window]))", id="waiting", name="Waiting"
            ),
        ),
    ),
    Panel(
        id="cache_hit_ratio",
        kind="series",
        title="Cache hit ratio",
        section="database",
        from_postgres=True,
        unit="pct",
        queries=(
            SeriesQuery(
                "100 * sum(rate(apiome_pg_cache_hit_blocks_total[$window])) "
                "/ (sum(rate(apiome_pg_cache_hit_blocks_total[$window])) "
                "+ sum(rate(apiome_pg_cache_read_blocks_total[$window])))",
                id="hit_ratio",
                name="Hit ratio",
            ),
        ),
    ),
    Panel(
        id="longest_transaction",
        kind="series",
        title="Longest open transaction",
        section="database",
        from_postgres=True,
        unit="s",
        limit_setting=("monitor_long_transaction_seconds", "Warn"),
        queries=(
            SeriesQuery(
                "max(max_over_time(apiome_pg_sessions_longest_transaction_seconds[$window]))",
                id="longest",
                name="Longest",
            ),
        ),
    ),
    Panel(
        id="write_ahead_log",
        kind="series",
        title="Write-ahead log",
        section="database",
        from_postgres=True,
        unit="mbs",
        queries=(SeriesQuery("sum(rate(apiome_pg_wal_written_bytes_total[$window])) / 1048576", id="wal", name="WAL"),),
    ),
    Panel(
        id="dead_rows",
        kind="series",
        title="Dead rows by table",
        section="database",
        from_postgres=True,
        unit="pct",
        limit_query=(Q_PG_VACUUM_AT, "Vacuum"),
        queries=(SeriesQuery(Q_PG_DEAD_ROWS, by="table_name"),),
    ),
    Panel(
        id="table_sizes",
        kind="series",
        title="Size by table",
        section="database",
        from_postgres=True,
        unit="gb",
        chart="stack",
        lines=_table_size_lines,
    ),
    Panel(
        id="transactions",
        kind="series",
        title="Transactions per second",
        section="database",
        from_postgres=True,
        unit="perSec",
        chart="stack",
        queries=(
            SeriesQuery(Q_PG_COMMITTED, id="committed", name="Committed"),
            SeriesQuery(Q_PG_ROLLED_BACK, id="rolled_back", name="Rolled back"),
        ),
    ),
    Panel(
        id="checkpoints",
        kind="series",
        title="Checkpoints per hour",
        section="database",
        from_postgres=True,
        chart="stack",
        queries=(
            SeriesQuery(Q_PG_CHECKPOINTS_SCHEDULED, id="scheduled", name="On schedule"),
            SeriesQuery(Q_PG_CHECKPOINTS_FORCED, id="forced", name="Forced by load"),
        ),
    ),
    Panel(
        id="temporary_files",
        kind="series",
        title="Temporary files written",
        section="database",
        from_postgres=True,
        unit="mbs",
        queries=(SeriesQuery(Q_PG_TEMP_FILES, id="spilled", name="Spilled to disk"),),
    ),
    Panel(
        id="rows_read",
        kind="series",
        title="Rows read per second, by how",
        section="database",
        from_postgres=True,
        unit="perSec",
        chart="stack",
        queries=(
            SeriesQuery(Q_PG_ROWS_BY_INDEX, id="index", name="Through an index"),
            SeriesQuery(Q_PG_ROWS_BY_SCAN, id="scan", name="By scanning the table"),
        ),
    ),
    Panel(
        id="top_statements",
        kind="table",
        title="Statements that take the most database time",
        section="database",
        build=_build_top_statements,
        columns=(
            ("statement", "Statement", "text"),
            ("calls_per_second", "Calls per second", "perSec"),
            ("mean", "Mean time", "ms"),
            ("share", "Share of database time", "pct"),
            ("time", "Database time per second", "ms"),
            ("time_previous", "Database time per second, the range before", "ms"),
        ),
    ),
    # Machines and storage
    Panel(
        id="container_cpu",
        kind="series",
        title="Processor by container, % of its limit",
        section="machines",
        unit="pct",
        lines=_container_cpu_lines,
    ),
    Panel(
        id="container_memory",
        kind="series",
        title="Memory by container, % of its limit",
        section="machines",
        unit="pct",
        lines=_container_memory_lines,
    ),
    Panel(
        id="disk_used",
        kind="series",
        title="Disk used",
        section="machines",
        unit="pct",
        queries=(
            SeriesQuery(
                "100 * (1 - min by (mountpoint) (min_over_time(node_filesystem_avail_bytes[$window])) "
                "/ max by (mountpoint) (max_over_time(node_filesystem_size_bytes[$window])))",
                by="mountpoint",
            ),
        ),
    ),
    Panel(
        id="proxy_network",
        kind="series",
        title="Network at the proxy",
        section="machines",
        unit="mbs",
        queries=(
            SeriesQuery(
                'sum(rate(container_network_transmit_bytes_total{service="caddy"}[$window])) / 1048576',
                id="out",
                name="Out",
            ),
            SeriesQuery(
                'sum(rate(container_network_receive_bytes_total{service="caddy"}[$window])) / 1048576',
                id="in",
                name="In",
            ),
        ),
    ),
    Panel(
        id="held_back",
        kind="series",
        title="Held back at its processor limit",
        section="machines",
        unit="pct",
        lines=_held_back_lines,
    ),
    Panel(
        id="time_waiting",
        kind="series",
        title="Time work stood waiting, whole machine",
        section="machines",
        unit="pct",
        queries=(
            SeriesQuery(Q_WAITING_PROCESSOR, id="processor", name="For a processor"),
            SeriesQuery(Q_WAITING_MEMORY, id="memory", name="For memory"),
            SeriesQuery(Q_WAITING_DISK, id="disk", name="For the disk"),
        ),
    ),
    Panel(
        id="disk_response_time",
        kind="series",
        title="Disk response time",
        section="machines",
        unit="ms",
        queries=(
            SeriesQuery(Q_DISK_READ, id="read", name="Read"),
            SeriesQuery(Q_DISK_WRITE, id="write", name="Write"),
        ),
    ),
    Panel(
        id="event_loop_delay",
        kind="series",
        title="Event loop delay, p99",
        section="machines",
        unit="ms",
        limit=(100.0, "Warn"),
        legend=(("studio", "UI"), ("browse", "Browse"), ("mcp", "MCP"), ("mock", "Mock")),
        queries=(SeriesQuery(Q_EVENT_LOOP_DELAY, by="job"),),
    ),
    Panel(
        id="rest_threads_busy",
        kind="series",
        title="REST worker threads busy",
        section="machines",
        unit="pct",
        limit=(90.0, "Warn"),
        queries=(SeriesQuery(Q_REQUEST_THREADS, id="busy", name="Busy"),),
    ),
    Panel(
        id="containers",
        kind="table",
        title="Containers",
        section="machines",
        build=_build_containers,
        columns=(
            ("container", "Container", "text"),
            ("version", "Version", "text"),
            ("up", "Up for", "s"),
            ("restarts", "Restarts, 7 days", "n"),
            ("oom_kills", "Out-of-memory kills, 7 days", "n"),
            ("processor", "Processor", "pct"),
            ("memory", "Memory", "pct"),
            ("held_back", "Held back", "pct"),
        ),
    ),
    # Safety net
    Panel(
        id="certificates",
        kind="table",
        title="Certificate days left",
        section="safety",
        build=_build_certificates,
        columns=(("hostname", "Hostname", "text"), ("days_left", "Days left", "n")),
    ),
    Panel(
        id="backups",
        kind="table",
        title="Backups, last 30 nights",
        section="safety",
        source="backups",
        build=_build_backups,
        columns=(
            ("night", "Night", "text"),
            ("state", "State", "text"),
            ("size_bytes", "Size", "bytes"),
            ("duration_seconds", "Took", "s"),
        ),
    ),
    Panel(
        id="proxy_refusals",
        kind="series",
        title="Refused at the proxy, per minute",
        section="safety",
        chart="stack",
        legend=(("404", "404 internal path"), ("413", "413 body too large"), ("429", "429 rate limited")),
        lines=_proxy_refusal_lines,
    ),
    Panel(
        id="sign_ins",
        kind="series",
        title="Sign-ins per minute",
        section="safety",
        chart="stack",
        legend=(("succeeded", "Succeeded"), ("failed", "Failed")),
        zero_where_read=True,
        queries=(SeriesQuery("60 * sum by (outcome) (rate(apiome_auth_sign_ins_total[$window]))", by="outcome"),),
    ),
    Panel(
        id="alerts_firing",
        kind="series",
        title="Alerts firing",
        section="safety",
        unit="level",
        chart="strip",
        legend=tuple((rule.id, rule_name(rule.id)) for rule in RULES),
        lines=_alert_lines,
    ),
    # Cost of watching: the metrics database's own readings of itself, against budgets
    Panel(
        id="watching_cost",
        kind="table",
        title="Cost of watching",
        section="cost",
        build=_build_watching_cost,
        columns=(("figure", "Figure", "text"), ("value", "Now", "n"), ("budget", "Budget", "n")),
    ),
    Panel(
        id="number_sources",
        kind="table",
        title="Where every number comes from",
        section="cost",
        build=_build_number_sources,
        columns=(("source", "Source", "text"), ("numbers", "Numbers kept", "n"), ("every", "Read every", "s")),
    ),
    Panel(
        id="metrics_database_processor",
        kind="series",
        title="Metrics database processor, % of one core",
        section="cost",
        unit="pct",
        limit_setting=("monitor_budget_processor_percent", "Budget"),
        queries=(SeriesQuery(Q_WATCH_PROCESSOR, id="metrics_database", name="Metrics database"),),
    ),
    Panel(
        id="metrics_database_memory",
        kind="series",
        title="Metrics database memory",
        section="cost",
        unit="mb",
        limit_setting=("monitor_budget_memory_mb", "Budget"),
        queries=(SeriesQuery(Q_WATCH_MEMORY, id="metrics_database", name="Metrics database"),),
    ),
    Panel(
        id="history_on_disk",
        kind="series",
        title="History on disk",
        section="cost",
        unit="mb",
        limit_setting=("monitor_budget_disk_mb", "Budget"),
        queries=(SeriesQuery(Q_WATCH_DISK, id="history", name="History"),),
    ),
    # Seen from outside: the probe on another machine
    Panel(
        id="outside_reachable",
        kind="series",
        title="Reachable from outside, by address",
        section="outside",
        unit="level",
        chart="strip",
        legend=PROBE_ADDRESSES,
        queries=(SeriesQuery(Q_PROBE_LEVEL, by="address"),),
        lines=_probe_lines,
    ),
    Panel(
        id="outside_first_byte_steps",
        kind="series",
        title="Time to first byte from outside, by step",
        section="outside",
        unit="ms",
        chart="stack",
        legend=PROBE_STEPS,
        queries=(SeriesQuery(Q_PROBE_STEPS, by="step"),),
        zero_where_read=True,
        lines=_probe_lines,
    ),
    Panel(
        id="browser_page_load",
        kind="series",
        title="Page load in the browser, p75",
        section="outside",
        unit="ms",
        limit=(2500.0, "Good under"),
        legend=BROWSER_APPS,
        queries=(SeriesQuery(Q_BROWSER_PAGE_LOAD, by="app"),),
    ),
    Panel(
        id="browser_click_delay",
        kind="series",
        title="Delay after a click in the browser, p75",
        section="outside",
        unit="ms",
        limit=(200.0, "Good under"),
        legend=BROWSER_APPS,
        queries=(SeriesQuery(Q_BROWSER_CLICK_DELAY, by="app"),),
    ),
    # Track record: the last 90 days
    Panel(
        id="track_record",
        kind="table",
        title="Track record",
        section="record",
        source="postgres",
        build=_build_track_record,
        columns=(("figure", "Figure", "text"), ("value", "In 90 days", "n"), ("note", "Note", "text")),
    ),
    Panel(
        id="days_on_target",
        kind="table",
        title="On target, day by day",
        section="record",
        source="postgres",
        build=_build_days_on_target,
        columns=(
            ("day", "Day", "text"),
            ("state", "State", "text"),
            ("minutes_off", "Minutes off target", "n"),
            ("incidents", "Incidents", "n"),
            ("longest", "Longest incident, minutes", "n"),
        ),
    ),
    Panel(
        id="deploys_per_week",
        kind="table",
        title="Deploys per week",
        section="record",
        source="postgres",
        build=_build_deploys_per_week,
        columns=(("week", "Week of", "text"), ("deploys", "Deploys", "n"), ("needed_fix", "Needed a fix", "n")),
    ),
    Panel(
        id="incidents",
        kind="table",
        title="Incidents",
        section="record",
        source="postgres",
        build=_build_incidents,
        columns=(
            ("started", "Started", "text"),
            ("ended", "Ended", "text"),
            ("saw", "What people saw", "text"),
            ("noticed_after", "Noticed after", "s"),
            ("back_after", "Back to normal after", "s"),
            ("cause", "Cause", "text"),
            ("changed", "What changed", "text"),
            ("rules", "Rules that fired", "text"),
            ("lines_updated", "Lines written", "text"),
        ),
    ),
)

#: Every panel, by the name a caller asks for.
PANELS: Mapping[str, Panel] = {panel.id: panel for panel in _PANELS}

_BUILDERS: Mapping[str, Callable[..., Tuple[Dict[str, Any], bool]]] = {"series": _build_series}

_UNAVAILABLE = {
    "metrics": "The metrics database did not answer.",
    "postgres": "PostgreSQL did not answer.",
    "backups": "The backup directory could not be read.",
}


def catalogue() -> List[Dict[str, Any]]:
    """Every panel as the API lists it: what it is called and how it is drawn, never its query."""
    out = []
    for panel in _PANELS:
        entry: Dict[str, Any] = {
            "id": panel.id,
            "kind": panel.kind,
            "title": panel.title,
            "section": panel.section,
            "unit": panel.unit,
            "source": panel.source,
        }
        if panel.kind == "series":
            entry["chart"] = panel.chart
            entry["series"] = [
                {"id": key, "name": name}
                for key, name in (panel.legend or tuple((q.id, q.name) for q in panel.queries if q.id))
            ]
        if panel.kind == "table":
            entry["columns"] = _columns(panel, True)
        limit = panel.line()
        if limit is not None:
            entry["limit"] = limit
        out.append(entry)
    return out


def _head(panel: Panel, window: TimeWindow) -> Dict[str, Any]:
    """What every answer of a panel starts with."""
    head: Dict[str, Any] = {
        "panel": panel.id,
        "kind": panel.kind,
        "title": panel.title,
        "unit": panel.unit,
        "status": STATUS_OK,
        "start": window.start * 1000,
        "end": window.end * 1000,
        "step": window.step * 1000,
    }
    if panel.kind == "series":
        head["chart"] = panel.chart
    limit = panel.line()
    if limit is not None:
        head["limit"] = limit
    return head


def unknown_panel(name: str) -> Dict[str, Any]:
    """The answer for a name that is no panel: ``unavailable``, so the rest of a batch still draws."""
    return {
        "panel": name,
        "kind": "unknown",
        "status": STATUS_UNAVAILABLE,
        "detail": "There is no panel of this name.",
    }


def evaluate(ctx: PanelContext, panel: Panel, window: TimeWindow, compare: bool = False) -> Dict[str, Any]:
    """Answer one panel for a window. Never raises: a failure is the panel's own ``unavailable``.

    Args:
        ctx: The metrics database, the cache and the events reader.
        panel: The panel.
        window: The time range, on its grid.
        compare: Also return the period before, where the panel has one.

    Returns:
        The panel's answer: ``status`` is ``ok``, ``no_data`` (the range holds no reading) or
        ``unavailable`` (its source did not answer; ``detail`` says which, in words).
    """
    head = _head(panel, window)
    build = panel.build or _BUILDERS[panel.kind]
    try:
        data, has_data = build(ctx, panel, window, compare)
    except MetricsUnavailableError as exc:
        _log.warning("monitor.panel_unavailable", panel=panel.id, error=str(exc))
        detail = _UNAVAILABLE[panel.source]
        if panel.source == "metrics" and not ctx.store.configured:
            detail = "No metrics database is set for this installation."
        return {**head, "status": STATUS_UNAVAILABLE, "detail": detail}
    except PanelUnavailableError as exc:
        return {**head, "status": STATUS_UNAVAILABLE, "detail": str(exc)}
    except Exception as exc:  # noqa: BLE001 - one panel's failure must never blank the page
        _log.warning("monitor.panel_failed", panel=panel.id, error=repr(exc))
        return {**head, "status": STATUS_UNAVAILABLE, "detail": _UNAVAILABLE[panel.source]}
    head["status"] = STATUS_OK if has_data else STATUS_NO_DATA
    if compare and (panel.kind == "series" or any(key.endswith("previous") for key, _, _ in panel.columns)):
        # The period before is at the same offsets, this many milliseconds earlier.
        head["previous_offset"] = window.span * 1000
    return {**head, **data}
