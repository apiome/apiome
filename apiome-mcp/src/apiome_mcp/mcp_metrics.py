"""MCP's metrics in the Prometheus format (OPS-1.3, #8174).

What ``apiome-mcp serve --transport http`` publishes on ``APIOME_MCP_METRICS_PORT`` (unset: nothing):

* the request metrics every service publishes (:mod:`apiome_mcp.service_metrics`), with ``route``
  one of :data:`ROUTES` or ``unmatched``;
* ``apiome_mcp_sessions_open`` — MCP sessions open now, by ``server`` (``catalog`` for ``/mcp``,
  ``agent`` for ``/agent/mcp``);
* ``apiome_http_client_requests`` — requests to an MCP endpoint, ``client="mcp"`` (OPS-1.12, #8185).
  REST publishes the same counter for its own clients, so one query covers both;
* ``apiome_mcp_questions`` — questions the API Library answered, by ``tool``: a registered tool or
  ``other`` (:class:`QuestionMiddleware`). A call that was refused or failed is not an answer, ``ping``
  asks nothing, and the agent runtime's tools are a customer's own operations: none of them is counted.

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

import mcp.types as mt
from app.mcp_tool_registry import mcp_tool_ids
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from prometheus_client import Counter
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, Metric

from apiome_mcp import __version__
from apiome_mcp.service_metrics import OTHER, UNMATCHED_ROUTE, HttpMetrics, HttpMetricsMiddleware, Scope

__all__ = [
    "MCP_CLIENT",
    "MCP_SERVERS",
    "QUESTION_TOOLS",
    "ROUTES",
    "McpSessionMiddleware",
    "QuestionMiddleware",
    "SessionCounter",
    "instrument",
    "mcp_metrics",
    "questions",
    "route_label",
    "server_of",
    "sessions",
]

#: The MCP endpoints, by path, and the ``server`` label of their sessions.
MCP_SERVERS: dict[str, str] = {"/mcp": "catalog", "/agent/mcp": "agent"}

#: The ``client`` label of every request to an MCP endpoint.
MCP_CLIENT = "mcp"

#: The tools whose answers are counted: every registered one that asks something.
QUESTION_TOOLS: tuple[str, ...] = tuple(tool for tool in mcp_tool_ids() if tool != "ping")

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
    """MCP sessions open now, by server, and how many were ever opened: one for each request."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open: dict[str, int] = dict.fromkeys(MCP_SERVERS.values(), 0)
        self._requests = 0

    def opened(self, server: str) -> None:
        """Count one session as open."""
        with self._lock:
            self._open[server] = self._open.get(server, 0) + 1
            self._requests += 1

    def closed(self, server: str) -> None:
        """Count one session as closed."""
        with self._lock:
            self._open[server] = max(0, self._open.get(server, 0) - 1)

    def counts(self) -> dict[str, int]:
        """Open sessions by server, every server listed."""
        with self._lock:
            return dict(self._open)

    def collect(self) -> list[Metric]:
        """The gauge, with a sample for each server, 0 included, and the requests from MCP clients."""
        family = GaugeMetricFamily("apiome_mcp_sessions_open", "MCP sessions open now, by server.", labels=("server",))
        for server, count in sorted(self.counts().items()):
            family.add_metric([server], float(count))
        requests = CounterMetricFamily(
            "apiome_http_client_requests",
            "Requests answered, by the kind of client that sent them.",
            labels=("client",),
        )
        requests.add_metric([MCP_CLIENT], float(self._requests))
        return [family, requests]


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


class QuestionMiddleware(Middleware):
    """FastMCP middleware that counts each tool call the API Library answered.

    Args:
        counter: A counter with the one label ``tool``.
        record: Called once for each call counted, while the caller's key is still this request's: the
            API Library passes :func:`apiome_mcp.question_days.record_question` (OPS-1.24, #8199).
    """

    def __init__(self, counter: Counter, record: Callable[[], None] | None = None) -> None:
        self._counter = counter
        self._record = record
        for tool in (*QUESTION_TOOLS, OTHER):
            counter.labels(tool)  # every tool has a series from the start, at 0

    async def on_call_tool(
        self,
        context: MiddlewareContext[mt.CallToolRequestParams],
        call_next: CallNext[mt.CallToolRequestParams, Any],
    ) -> Any:
        """Run the tool and count it once it answered; one that raises is not counted."""
        result = await call_next(context)
        tool = context.message.name
        if tool != "ping":
            self._counter.labels(tool if tool in QUESTION_TOOLS else OTHER).inc()
            if self._record is not None:
                self._record()
        return result


#: This process's request metrics; its registry is what the metrics port serves.
mcp_metrics = HttpMetrics(__version__)

#: This process's open sessions.
sessions = SessionCounter()
mcp_metrics.registry.register(sessions)

#: Questions the API Library answered; :mod:`apiome_mcp.server` adds the middleware that counts them.
questions = Counter(
    "apiome_mcp_questions",
    "Questions the API Library answered over MCP, by tool.",
    ("tool",),
    registry=mcp_metrics.registry,
)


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
