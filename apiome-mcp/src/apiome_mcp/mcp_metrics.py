"""MCP's metrics in the Prometheus format (OPS-1.3, #8174).

What ``apiome-mcp serve --transport http`` publishes on ``APIOME_MCP_METRICS_PORT`` (unset: nothing):

* the request metrics every service publishes (:mod:`apiome_mcp.service_metrics`), with ``route``
  one of :data:`ROUTES` or ``unmatched``;
* ``apiome_mcp_sessions_open`` — MCP sessions open now, by ``server`` (``catalog`` for ``/mcp``,
  ``agent`` for ``/agent/mcp``).

Both MCP apps are stateless (RCM-5, #7636, :mod:`apiome_mcp.http_app`): a session is one transport,
opened when a request reaches the MCP endpoint and closed when it is answered or the caller goes
away. So a session that closes is no longer counted at the very next scrape.

The ATQ-4.4 OpenTelemetry metrics (:mod:`apiome_mcp.agent_telemetry`) stay as they are: they are
pushed to an OTLP collector only when one is configured, and describe agent tool calls, not requests.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from prometheus_client.core import GaugeMetricFamily, Metric

from apiome_mcp.service_metrics import UNMATCHED_ROUTE, HttpMetrics, HttpMetricsMiddleware, Scope

__all__ = [
    "MCP_SERVERS",
    "ROUTES",
    "McpSessionMiddleware",
    "SessionCounter",
    "instrument",
    "mcp_metrics",
    "route_label",
    "server_of",
    "sessions",
]

#: The MCP endpoints, by path, and the ``server`` label of their sessions.
MCP_SERVERS: dict[str, str] = {"/mcp": "catalog", "/agent/mcp": "agent"}

#: Every ``route`` label MCP gives, besides ``unmatched``.
ROUTES: frozenset[str] = frozenset({*MCP_SERVERS, "/health", "/.well-known"})


def _path(scope: Scope) -> str:
    """The request's path without a trailing slash (``/`` stays ``/``)."""
    path = str(scope.get("path") or "/")
    return path.rstrip("/") or "/"


def route_label(scope: Scope) -> str:
    """A request's ``route`` label: one of :data:`ROUTES`, or ``unmatched``.

    Args:
        scope: The request's ASGI scope.

    Returns:
        The label. Never the path asked for, so an unknown path adds no series.
    """
    path = _path(scope)
    if path in ROUTES:
        return path
    if path.startswith("/.well-known/"):
        return "/.well-known"
    return UNMATCHED_ROUTE


def server_of(scope: Scope) -> str | None:
    """The MCP server a request opens a session on (``catalog`` or ``agent``), or ``None``."""
    return MCP_SERVERS.get(_path(scope))


class SessionCounter:
    """MCP sessions open now, by server; a collector for ``apiome_mcp_sessions_open``."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open: dict[str, int] = dict.fromkeys(MCP_SERVERS.values(), 0)

    def opened(self, server: str) -> None:
        """Count one session as open."""
        with self._lock:
            self._open[server] = self._open.get(server, 0) + 1

    def closed(self, server: str) -> None:
        """Count one session as closed."""
        with self._lock:
            self._open[server] = max(0, self._open.get(server, 0) - 1)

    def counts(self) -> dict[str, int]:
        """Open sessions by server, every server listed."""
        with self._lock:
            return dict(self._open)

    def collect(self) -> list[Metric]:
        """The one gauge, with a sample for each server, 0 included."""
        family = GaugeMetricFamily("apiome_mcp_sessions_open", "MCP sessions open now, by server.", labels=("server",))
        for server, count in sorted(self.counts().items()):
            family.add_metric([server], float(count))
        return [family]


class McpSessionMiddleware:
    """ASGI middleware that counts a session open while a request to an MCP endpoint runs.

    Args:
        app: The ASGI app to wrap.
        counter: Where to count.
    """

    def __init__(self, app: Callable[..., Any], *, counter: SessionCounter) -> None:
        self.app = app
        self._counter = counter

    async def __call__(self, scope: Scope, receive: Callable[..., Any], send: Callable[..., Any]) -> None:
        """Run the app, the session counted open until it returns."""
        server = server_of(scope) if scope.get("type") == "http" else None
        if server is None:
            await self.app(scope, receive, send)
            return
        self._counter.opened(server)
        try:
            await self.app(scope, receive, send)
        finally:
            self._counter.closed(server)


#: This process's request metrics; its registry is what the metrics port serves.
mcp_metrics = HttpMetrics()

#: This process's open sessions.
sessions = SessionCounter()
mcp_metrics.registry.register(sessions)


def instrument(
    app: Callable[..., Any], *, metrics: HttpMetrics | None = None, counter: SessionCounter | None = None
) -> Callable[..., Any]:
    """Wrap the HTTP app so its requests and sessions are counted.

    Args:
        app: The ASGI app :func:`apiome_mcp.http_app.build_http_app` built.
        metrics: Where requests are recorded; :data:`mcp_metrics` by default.
        counter: Where sessions are counted; :data:`sessions` by default.

    Returns:
        The wrapped ASGI app (lifespan events pass through to ``app``).
    """
    counted = McpSessionMiddleware(app, counter=counter or sessions)
    return HttpMetricsMiddleware(counted, metrics=metrics or mcp_metrics, route=route_label)
