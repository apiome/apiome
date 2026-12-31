"""Request metrics in the Prometheus format, shared by MCP and the mock (OPS-1.3, #8174).

REST publishes them since OPS-1.2 (#8173, ``app.prometheus_metrics``); this module gives MCP and the
mock **the same names, labels and buckets**, so one query covers every service:

* ``apiome_http_request_duration_seconds`` — time to answer a request, a histogram by ``route``,
  ``method`` and ``status_class``, with REST's twelve buckets (:data:`REQUEST_DURATION_BUCKETS`);
* ``apiome_http_requests_in_flight`` — requests being answered now;
* ``apiome_http_server_errors`` — requests answered with a 5xx status, by ``route`` and ``method``.

Each service adds its own families to the same registry (MCP: open sessions; the mock: open event
streams and rate-limited requests).

**Served privately.** :func:`start_metrics_server` answers on a port of its own
(``APIOME_MCP_METRICS_PORT``, ``APIOME_MOCK_METRICS_PORT``), which no proxy forwards to: the public
proxy only reaches each service's main port. Unset, nothing is served and nothing listens.

**Labels are bounded.** A route is a template or a fixed name chosen by the service, never the path
asked for; a method outside :data:`KNOWN_METHODS` is ``other``. No label holds a workspace, a user, a
tool argument or a URL.

**Never fails a request.** Recording costs a few microseconds; an error while recording is logged and
the request goes on.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

import structlog
from app.prometheus_metrics import (
    CONTENT_TYPE,
    KNOWN_METHODS,
    OTHER,
    REQUEST_DURATION_BUCKETS,
    UNMATCHED_ROUTE,
    method_label,
    status_class,
)
from prometheus_client import CollectorRegistry, Counter, Histogram, start_http_server
from prometheus_client.core import GaugeMetricFamily, Metric

__all__ = [
    "CLIENT_CLOSED_REQUEST",
    "CONTENT_TYPE",
    "KNOWN_METHODS",
    "OTHER",
    "REQUEST_DURATION_BUCKETS",
    "UNMATCHED_ROUTE",
    "HttpMetrics",
    "HttpMetricsMiddleware",
    "Scope",
    "start_metrics_server",
]

_log = structlog.get_logger(__name__)

#: The status recorded for a request whose caller went away before it was answered (as nginx logs it):
#: a ``4xx``, so a caller who gives up is never counted as a server error.
CLIENT_CLOSED_REQUEST = 499

#: An ASGI scope.
Scope = MutableMapping[str, Any]
#: An ASGI ``receive`` or ``send`` callable.
_Message = MutableMapping[str, Any]
_Receive = Callable[[], Awaitable[_Message]]
_Send = Callable[[_Message], Awaitable[None]]
_App = Callable[[Scope, _Receive, _Send], Awaitable[None]]


class HttpMetrics:
    """A service's request metrics, in a registry of their own.

    Attributes:
        registry: The registry the metrics server reads; a service registers its own collectors in it too.
    """

    def __init__(self) -> None:
        self.registry = CollectorRegistry(auto_describe=False)
        self.duration = Histogram(
            "apiome_http_request_duration_seconds",
            "Time to answer a request, by route template, method and status class.",
            ("route", "method", "status_class"),
            buckets=REQUEST_DURATION_BUCKETS,
            registry=self.registry,
        )
        self.server_errors = Counter(
            "apiome_http_server_errors",
            "Requests answered with a 5xx status, by route template and method.",
            ("route", "method"),
            registry=self.registry,
        )
        self._lock = threading.Lock()
        self._in_flight = 0
        self.registry.register(_InFlightCollector(self))

    @property
    def in_flight(self) -> int:
        """Requests being answered now."""
        return self._in_flight

    def started(self) -> None:
        """Count one request as being answered."""
        with self._lock:
            self._in_flight += 1

    def finished(self, *, route: str, method: str, status_code: int, seconds: float) -> None:
        """Record one request that is over, answered or not.

        Args:
            route: The route label (a template or a fixed name, never a path).
            method: The request's method (folded by :func:`app.prometheus_metrics.method_label`).
            status_code: The status answered; 500 when the app failed before answering,
                :data:`CLIENT_CLOSED_REQUEST` when the caller went away first.
            seconds: Time from the request's start to its end.
        """
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)
        method_name = method_label(method)
        status = status_class(status_code)
        self.duration.labels(route, method_name, status).observe(max(0.0, float(seconds)))
        if status == "5xx":
            self.server_errors.labels(route, method_name).inc()


class _InFlightCollector:
    """``apiome_http_requests_in_flight``, read from :class:`HttpMetrics` at each scrape."""

    def __init__(self, metrics: HttpMetrics) -> None:
        self._metrics = metrics

    def collect(self) -> list[Metric]:
        """The one gauge."""
        family = GaugeMetricFamily("apiome_http_requests_in_flight", "Requests being answered now.")
        family.add_metric([], float(self._metrics.in_flight))
        return [family]


class HttpMetricsMiddleware:
    """ASGI middleware that records every HTTP request in :class:`HttpMetrics`.

    A request is in flight from its first byte until the app returns, which for a stream is when
    the stream closes (or the client goes away). WebSocket and lifespan scopes pass through untouched.

    Args:
        app: The ASGI app to wrap.
        metrics: Where to record.
        route: Gives a request's route label from its scope once the app has run (so a router's
            matched template is there). Must return a bounded value, never the path.
    """

    def __init__(self, app: _App, *, metrics: HttpMetrics, route: Callable[[Scope], str]) -> None:
        self.app = app
        self._metrics = metrics
        self._route = route

    async def __call__(self, scope: Scope, receive: _Receive, send: _Send) -> None:
        """Run the app, counting the request in flight and recording how it ended."""
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        status = {"code": 500, "sent": False}

        async def send_with_status(message: _Message) -> None:
            if message.get("type") == "http.response.start":
                status["code"] = int(message.get("status") or 500)
                status["sent"] = True
            await send(message)

        started = time.perf_counter()
        self._metrics.started()
        try:
            await self.app(scope, receive, send_with_status)
        except asyncio.CancelledError:
            if not status["sent"]:
                status["code"] = CLIENT_CLOSED_REQUEST  # the caller went away before an answer
            raise
        finally:
            self._record(scope, int(status["code"]), time.perf_counter() - started)

    def _record(self, scope: Scope, status_code: int, seconds: float) -> None:
        """Record the request; never raises."""
        try:
            route = self._route(scope)
        except Exception:  # noqa: BLE001 - a label must never fail the request
            route = UNMATCHED_ROUTE
        try:
            self._metrics.finished(
                route=route, method=str(scope.get("method") or ""), status_code=status_code, seconds=seconds
            )
        except Exception as exc:  # noqa: BLE001 - a metric must never fail the request it measures
            _log.warning("metrics_observe_failed", error=type(exc).__name__)


def start_metrics_server(registry: CollectorRegistry, port: int | None, *, host: str = "0.0.0.0") -> bool:  # noqa: S104
    """Serve ``registry`` in the Prometheus text format on a port of its own, in a background thread.

    Any path answers (the metrics database reads ``/metrics``). The port is meant for the internal
    network only: publish it nowhere, and no proxy routes to it.

    Args:
        registry: What to serve.
        port: The port; ``None`` or ``0`` serves nothing.
        host: The address to listen on; every interface by default, so the metrics database can reach it
            over the Compose network.

    Returns:
        ``True`` when the server listens. A port that cannot be opened is logged and ``False`` is
        returned: the service runs on without metrics rather than not at all.
    """
    if not port:
        return False
    try:
        start_http_server(port, addr=host, registry=registry)
    except OSError as exc:
        _log.warning("metrics_server_not_started", port=port, error=type(exc).__name__)
        return False
    _log.info("metrics_server_started", port=port)
    return True
