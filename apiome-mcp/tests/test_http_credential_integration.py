"""Real-server regression tests for per-request credential reads (#7635).

A real Uvicorn server runs a FastMCP app whose tool reports the key
``agent_access._presented_secret`` resolves.  A session opened with
``Authorization: Bearer K`` must not authorize later messages that carry only
``Mcp-Session-Id``: the SDK runs a session's handlers in the context of the
session's *first* request, so any ContextVar stash would leak K.
"""

from __future__ import annotations

import json
from collections.abc import Generator
from typing import Any

import httpx
import pytest
from fastmcp import Context, FastMCP
from tests.http_server_harness import serve_http_app

from apiome_mcp.agent_access import _presented_secret

_test_mcp = FastMCP("IntegrationTestServer")


@_test_mcp.tool
async def echo_secret(ctx: Context) -> str:
    """Return the key resolved for this request, or ``none``."""
    return (await _presented_secret(ctx)) or "none"


@pytest.fixture(scope="module")
def server_url() -> Generator[str, None, None]:
    """Serve the test app on a free loopback port; yield the MCP endpoint URL."""
    with serve_http_app(_test_mcp.http_app(path="/mcp", transport="streamable-http")) as root:
        yield f"{root}/mcp"


_BASE = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _body(resp: httpx.Response) -> dict[str, Any]:
    """Parse a JSON or SSE JSON-RPC response body."""
    text = resp.text
    if resp.headers.get("content-type", "").startswith("text/event-stream"):
        text = next(line[5:] for line in text.splitlines() if line.startswith("data:"))
    return json.loads(text)


def _open_session(url: str, headers: dict[str, str]) -> dict[str, str]:
    """Initialize a session with ``headers``; return the headers a later call needs (no auth)."""
    init = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}},
    }
    r = httpx.post(url, json=init, headers={**_BASE, **headers})
    assert r.status_code == 200, r.text
    sid = r.headers["mcp-session-id"]
    follow = {**_BASE, "Mcp-Session-Id": sid}
    httpx.post(url, json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers={**follow, **headers})
    return follow


def _call(url: str, headers: dict[str, str]) -> str:
    payload = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "echo_secret", "arguments": {}}}
    r = httpx.post(url, json=payload, headers=headers)
    return str(_body(r)["result"]["content"][0]["text"])


def test_header_on_the_call_is_read(server_url: str) -> None:
    follow = _open_session(server_url, {"Authorization": "Bearer K"})
    assert _call(server_url, {**follow, "Authorization": "Bearer K2"}) == "K2"


def test_session_opener_bearer_does_not_authorize_later_calls(server_url: str) -> None:
    """A call with only the session id must not inherit the opener's key."""
    follow = _open_session(server_url, {"Authorization": "Bearer K"})
    assert _call(server_url, follow) == "none"
