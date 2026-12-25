"""The streamable-HTTP application ``apiome-mcp serve --transport http`` runs.

One process, one port, two MCP apps that never share a ``tools/list`` (``docs/AGX_COORDINATION.md``):

* ``/mcp`` — the API Library server (:data:`apiome_mcp.server.mcp`), plus ``GET /health``;
* ``/agent/mcp`` — the AGX-2.1 agent runtime (:func:`apiome_mcp.agent_server.build_agent_server`).

Each app keeps its own lifespan (pool, and for the API Library the AGX-3.3 usage sweep); this module only
mounts them side by side and runs both lifespans.

Both apps are **stateless** (RCM-5, #7636): each request gets a transport and a server task of its own,
gone once it is answered. No ``Mcp-Session-Id`` is issued, so there is no session to leak, cap or time
out, and no caller can make the process hold memory by repeating ``initialize``. Neither app sends
server-initiated messages, so ``GET`` (the stream they would arrive on) answers ``405``.

The agent app alone carries the AAU-4.1 protocol-version gate
(:class:`~apiome_mcp.protocol_version_gate.ProtocolVersionGateMiddleware`): ``/agent/mcp`` serves the
pinned table in ``docs/PROTOCOL_VERSIONS.md``, over Streamable HTTP only — never HTTP+SSE.
"""

from __future__ import annotations

from fastmcp import FastMCP
from fastmcp.utilities.lifespan import combine_lifespans
from starlette.applications import Starlette
from starlette.middleware import Middleware as StarletteMiddleware
from starlette.routing import Mount

from apiome_mcp.agent_server import AGENT_MCP_MOUNT
from apiome_mcp.protocol_version_gate import ProtocolVersionGateMiddleware

__all__ = ["MCP_PATH", "build_http_app"]

#: The MCP endpoint path inside each app (catalog at ``/mcp``, agent at ``/agent/mcp``).
MCP_PATH = "/mcp"


def build_http_app(catalog: FastMCP, agent: FastMCP | None) -> Starlette:
    """Mount the API Library app at ``/`` and, when given, the agent app at ``/agent``.

    Args:
        catalog: The API Library FastMCP server.
        agent: The agent runtime, or ``None`` to serve the API Library only.

    Returns:
        The ASGI app to run with Uvicorn (``lifespan="on"``).
    """
    middleware: list[StarletteMiddleware] = []
    catalog_app = catalog.http_app(
        path=MCP_PATH, transport="streamable-http", middleware=middleware, stateless_http=True
    )
    if agent is None:
        return catalog_app
    agent_middleware = [*middleware, StarletteMiddleware(ProtocolVersionGateMiddleware)]
    agent_app = agent.http_app(
        path=MCP_PATH, transport="streamable-http", middleware=agent_middleware, stateless_http=True
    )
    return Starlette(
        routes=[Mount(AGENT_MCP_MOUNT, app=agent_app), Mount("", app=catalog_app)],
        lifespan=combine_lifespans(catalog_app.lifespan, agent_app.lifespan),
    )
