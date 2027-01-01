"""Ask the metrics database on the dashboard's behalf (OPS-1.6, #8177).

The history of every service's metrics is in a private VictoriaMetrics (OPS-1.1, #8172,
``docs/decisions/0003-metrics-history-in-victoriametrics.md``). The browser never reaches it: the
monitor API (:mod:`app.monitor_panel_routes`) asks it here, with queries the server holds
(:mod:`app.monitor_panels`). Nothing in this module takes a query from a caller of the API.

* **A time limit for each query.** ``APIOME_MONITOR_QUERY_TIMEOUT_SECONDS`` is sent to the database
  as the query's own limit and is the limit of the HTTP call, so a slow query ends on both sides.
* **Stopped is said once.** After a connection is refused, every query for the next
  :data:`DOWN_HOLD_SECONDS` fails at once instead of each waiting for its own refusal.
* **One write.** :meth:`MetricsStore.write` adds the readings of the outside probe (OPS-1.14, #8187),
  which no collector inside the stack can take: they are measured on another machine.
* **A gap stays a gap.** A reading the database has no value for is absent from what is returned;
  ``NaN`` and infinities are dropped. Nothing here fills in a zero.

Every failure is a :class:`MetricsUnavailableError`; its text is for the log, never for the caller.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence

import httpx

from .config import settings
from .logging_config import get_logger

__all__ = [
    "DOWN_HOLD_SECONDS",
    "MetricsStore",
    "MetricsUnavailableError",
    "Sample",
    "SeriesData",
    "metrics_store",
    "reset_metrics_store_for_tests",
]

_log = get_logger("app.monitor_metrics")

#: The metrics database's paths for :meth:`MetricsStore.write`: readings in the Prometheus text format,
#: making what was written findable at once, and forgetting the answers it kept. ``deploy/tests/
#: test_outside_probe.py`` calls the same three on the version production runs.
IMPORT_PATH = "/api/v1/import/prometheus"
FLUSH_PATH = "/internal/force_flush"
RESET_CACHE_PATH = "/internal/resetRollupResultCache"

#: After a refused connection, how long every query fails without trying again.
DOWN_HOLD_SECONDS = 5.0


class MetricsUnavailableError(Exception):
    """The metrics database is not set, did not answer in time, or answered with an error."""


@dataclass(frozen=True)
class SeriesData:
    """One series of a range query: its labels, and its readings by epoch second."""

    labels: Mapping[str, str]
    points: Mapping[int, float]


@dataclass(frozen=True)
class Sample:
    """One series of an instant query: its labels and its one reading."""

    labels: Mapping[str, str]
    value: float


def _number(raw: Any) -> Optional[float]:
    """A reading as a float, or ``None`` when it is not a finite number."""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


class _QuietQueries(logging.Filter):
    """Keep the HTTP client's line for each query to the metrics database out of the log.

    The client logs every request at INFO. A dashboard asks a dozen queries every few seconds; a
    failure is logged here, by panel (``monitor.panel_unavailable``), which is the line to read.
    """

    def __init__(self, base_url: str) -> None:
        super().__init__()
        self.base_url = base_url

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args if isinstance(record.args, tuple) else ()
        return not (len(args) > 1 and str(args[1]).startswith(self.base_url))


class MetricsStore:
    """A client of the metrics database's Prometheus-compatible query API.

    Args:
        base_url: The database's address (``http://victoriametrics:8428``); empty when unset.
        timeout_seconds: The time limit of one query.
        client: An ``httpx.Client`` to use (tests); one is made on first use otherwise.
    """

    def __init__(
        self,
        base_url: Optional[str],
        timeout_seconds: float,
        client: Optional[httpx.Client] = None,
    ) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self.timeout_seconds = max(0.5, float(timeout_seconds))
        self._client = client
        self._lock = threading.Lock()
        self._down_until = 0.0
        self._quiet = _QuietQueries(self.base_url) if self.base_url else None
        if self._quiet is not None:
            logging.getLogger("httpx").addFilter(self._quiet)

    @property
    def configured(self) -> bool:
        """Whether an address is set."""
        return bool(self.base_url)

    def _http(self) -> httpx.Client:
        with self._lock:
            if self._client is None:
                self._client = httpx.Client(
                    timeout=httpx.Timeout(self.timeout_seconds, connect=min(2.0, self.timeout_seconds)),
                    limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
                )
            return self._client

    def close(self) -> None:
        """Close the HTTP client, if one was made."""
        with self._lock:
            client, self._client = self._client, None
        if client is not None:
            client.close()
        if self._quiet is not None:
            logging.getLogger("httpx").removeFilter(self._quiet)

    def _get(self, path: str, params: Dict[str, str]) -> List[Dict[str, Any]]:
        """Run one query and return the ``result`` list of its answer.

        Raises:
            MetricsUnavailableError: No address is set, the database is held as down, the call failed
                or timed out, or the answer is not a success.
        """
        if not self.configured:
            raise MetricsUnavailableError("APIOME_METRICS_URL is not set")
        if time.monotonic() < self._down_until:
            raise MetricsUnavailableError("the metrics database refused a connection a moment ago")
        params = dict(params, timeout=f"{self.timeout_seconds:g}s")
        try:
            response = self._http().get(f"{self.base_url}{path}", params=params)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            self._down_until = time.monotonic() + DOWN_HOLD_SECONDS
            raise MetricsUnavailableError(f"cannot connect to the metrics database: {exc}") from exc
        except httpx.HTTPError as exc:
            raise MetricsUnavailableError(f"the metrics database did not answer: {exc!r}") from exc
        if response.status_code != 200:
            raise MetricsUnavailableError(
                f"the metrics database answered {response.status_code}: {response.text[:200]}"
            )
        try:
            body = response.json()
            if body.get("status") != "success":
                raise ValueError(str(body.get("error") or body.get("status")))
            result = body["data"]["result"]
            if not isinstance(result, list):
                raise ValueError("no result list")
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise MetricsUnavailableError(f"the metrics database's answer was not understood: {exc}") from exc
        return result

    def write(self, lines: Sequence[str], backfill: bool = False) -> None:
        """Write readings that no collector reads: the outside probe's (OPS-1.14, #8187).

        Args:
            lines: Readings in the Prometheus text format, each with its time in epoch milliseconds
                (``name{label="value"} 1.5 1767225600000``). The caller builds them from values it
                checked: nothing a client sent is put into a line as it came.
            backfill: Some readings are minutes old. The database keeps the answers to queries it
                was asked, and would go on giving them without the late readings. It is told to make
                the readings findable (:data:`FLUSH_PATH`), then to forget those answers
                (:data:`RESET_CACHE_PATH`).

        Raises:
            MetricsUnavailableError: No address is set, the call failed or timed out, or the
                database refused the readings.
        """
        if not self.configured:
            raise MetricsUnavailableError("APIOME_METRICS_URL is not set")
        if not lines:
            return
        body = ("\n".join(lines) + "\n").encode("utf-8")
        try:
            response = self._http().post(
                f"{self.base_url}{IMPORT_PATH}",
                content=body,
                headers={"Content-Type": "text/plain"},
            )
        except httpx.HTTPError as exc:
            raise MetricsUnavailableError(f"the metrics database did not take the readings: {exc!r}") from exc
        if response.status_code not in (200, 204):
            raise MetricsUnavailableError(
                f"the metrics database answered {response.status_code} to the readings: {response.text[:200]}"
            )
        if backfill:
            # In this order: a reset before the readings can be found would let the next query keep an
            # answer without them. Both are the database's own paths, and take a POST only.
            for path in (FLUSH_PATH, RESET_CACHE_PATH):
                try:
                    answer = self._http().post(f"{self.base_url}{path}")
                    problem = None if answer.status_code in (200, 204) else f"answered {answer.status_code}"
                except httpx.HTTPError as exc:
                    problem = repr(exc)
                if problem:
                    # The readings are written; a chart may go on without them for a while.
                    _log.warning("monitor.late_readings_not_shown_yet", path=path, error=problem)
                    break

    def query_range(self, expr: str, start: int, end: int, step: int) -> List[SeriesData]:
        """Evaluate ``expr`` at every ``step`` seconds from ``start`` to ``end`` (epoch seconds).

        Returns:
            One entry per series, with only the readings the database has: a time without a
            finite value is absent.

        Raises:
            MetricsUnavailableError: See :meth:`_get`.
        """
        result = self._get(
            "/api/v1/query_range",
            {"query": expr, "start": str(start), "end": str(end), "step": str(step)},
        )
        series: List[SeriesData] = []
        for entry in result:
            points: Dict[int, float] = {}
            for pair in entry.get("values") or []:
                value = _number(pair[1])
                if value is not None:
                    points[int(round(float(pair[0])))] = value
            series.append(SeriesData(labels=dict(entry.get("metric") or {}), points=points))
        return series

    def query(self, expr: str, at: int, fresh: bool = False) -> List[Sample]:
        """Evaluate ``expr`` once, at ``at`` (epoch seconds).

        Args:
            expr: The query.
            at: When to evaluate it.
            fresh: Count the readings of the last seconds too. The database leaves the newest 30 seconds
                out of an answer by default, so that a chart's last point is complete.

        Returns:
            One entry per series that has a finite reading.

        Raises:
            MetricsUnavailableError: See :meth:`_get`.
        """
        params = {"query": expr, "time": str(at)}
        if fresh:
            params["latency_offset"] = "1s"
        result = self._get("/api/v1/query", params)
        samples: List[Sample] = []
        for entry in result:
            pair = entry.get("value") or [None, None]
            value = _number(pair[1])
            if value is not None:
                samples.append(Sample(labels=dict(entry.get("metric") or {}), value=value))
        return samples


_store: Optional[MetricsStore] = None
_store_lock = threading.Lock()


def metrics_store() -> MetricsStore:
    """The process's client of the metrics database, from ``APIOME_METRICS_URL``."""
    global _store
    with _store_lock:
        if _store is None:
            _store = MetricsStore(settings.metrics_url, settings.monitor_query_timeout_seconds)
        return _store


def reset_metrics_store_for_tests(store: Optional[MetricsStore] = None) -> None:
    """Replace the process's client (or forget it, so the settings are read again). Tests only."""
    global _store
    with _store_lock:
        previous, _store = _store, store
    if previous is not None and previous is not store:
        previous.close()
