"""No caller can make the HTTP server hold sessions (RCM-5, #7636).

The real HTTP app (:func:`apiome_mcp.http_app.build_http_app`) runs in this process, so the test can
count what a request leaves behind on the event loop. Both mounts must need a key on ``initialize``
and must keep nothing — no session id, no server task — once the answer is sent.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Awaitable, Callable, Generator
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastmcp import Context, FastMCP
from fastmcp.exceptions import AuthorizationError

from apiome_mcp.agent_access import (
    AGENT_KEY_REJECTED_CODE,
    AgentAccessDeniedError,
    AgentAccessMiddleware,
    AgentAccessReason,
    AgentKey,
)
from apiome_mcp.catalog_key_gate import MCP_KEY_REJECTED_CODE, McpKeyRequiredMiddleware
from apiome_mcp.http_app import build_http_app
from apiome_mcp.mcp_auth import MCP_KEY_REQUIRED_MESSAGE, McpAuthContext

SECRET = "ak_" + "d4" * 32
AUTH = {"Authorization": f"Bearer {SECRET}"}
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
#: Each mount with the JSON-RPC code of its key refusal.
MOUNTS = [("/mcp", MCP_KEY_REJECTED_CODE), ("/agent/mcp", AGENT_KEY_REJECTED_CODE)]
PATHS = [path for path, _code in MOUNTS]
REQUESTS = 20


async def _validate_catalog_key(_pool: Any, secret: str, **_kwargs: Any) -> McpAuthContext:
    if secret != SECRET:
        raise AuthorizationError("Invalid or unknown MCP API key.")
    return McpAuthContext(key_id="k", tenant_id="t", label="stateless")


async def _resolve_agent_key(_ctx: Context, secret: str) -> AgentKey:
    if secret != SECRET:
        raise AgentAccessDeniedError(AgentAccessReason.KEY_INVALID)
    return AgentKey(key_id="k", tenant_id="t", toolset_id="s", tool_allowlist=frozenset({"probe"}))


def _server(middleware: Any) -> FastMCP:
    server = FastMCP("stateless-probe")
    server.add_middleware(middleware)

    @server.tool
    def probe() -> str:
        return "ok"

    return server


@pytest.fixture(autouse=True)
def _catalog_keys() -> Generator[None, None, None]:
    """Verify API Library keys without a database."""
    with (
        patch("apiome_mcp.catalog_key_gate.get_db_pool", return_value=MagicMock()),
        patch("apiome_mcp.catalog_key_gate.validate_mcp_api_key", new=_validate_catalog_key),
    ):
        yield


@asynccontextmanager
async def _client() -> AsyncGenerator[httpx.AsyncClient, None]:
    """An HTTP client on the real two-mount app, its lifespan running."""
    agent_gate = AgentAccessMiddleware(key_resolver=_resolve_agent_key, enabled_tools=AsyncMock(return_value={"probe"}))
    app = build_http_app(_server(McpKeyRequiredMiddleware()), _server(agent_gate))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1", headers=HEADERS) as client:
            yield client


def _run(check: Callable[[httpx.AsyncClient], Awaitable[None]]) -> None:
    async def run() -> None:
        async with _client() as client:
            await check(client)

    asyncio.run(run())


def _message(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}


def _initialize(meta: dict[str, str] | None = None) -> dict[str, Any]:
    params: dict[str, Any] = {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "t", "version": "1"},
    }
    if meta:
        params["_meta"] = meta
    return _message("initialize", params)


def _body(response: httpx.Response) -> dict[str, Any]:
    """The JSON-RPC message of a JSON or SSE answer."""
    text = response.text
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        text = next(line[5:] for line in text.splitlines() if line.startswith("data:"))
    return json.loads(text)


async def _settled_task_count(at_most: int) -> int:
    """The live task count, once finished request tasks had a moment to wind down."""
    for _ in range(50):
        if len(asyncio.all_tasks()) <= at_most:
            break
        await asyncio.sleep(0.02)
    return len(asyncio.all_tasks())


@pytest.mark.parametrize("headers", [{}, AUTH], ids=["no-key", "valid-key"])
@pytest.mark.parametrize("path", PATHS)
def test_repeated_initialize_leaves_nothing_running(path: str, headers: dict[str, str]) -> None:
    async def check(client: httpx.AsyncClient) -> None:
        # The first SSE answer starts sse-starlette's one watcher task per event loop; count from there.
        await client.post(path, json=_initialize(), headers=headers)
        before = await _settled_task_count(2)
        responses = [await client.post(path, json=_initialize(), headers=headers) for _ in range(REQUESTS)]
        after = await _settled_task_count(before)
        assert after <= before, f"{REQUESTS} requests left {after - before} tasks running"
        assert not any("mcp-session-id" in response.headers for response in responses)

    _run(check)


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong-key-000000"}], ids=["no-key", "unknown-key"])
@pytest.mark.parametrize(("path", "code"), MOUNTS)
def test_initialize_needs_a_valid_key(path: str, code: int, headers: dict[str, str]) -> None:
    async def check(client: httpx.AsyncClient) -> None:
        body = _body(await client.post(path, json=_initialize(), headers=headers))
        assert body["error"]["code"] == code
        assert "result" not in body

    _run(check)


def test_a_tool_call_without_a_key_gets_the_key_required_result() -> None:
    """The answer on the wire, which the golden path recognises (``scripts/golden_path/golden_path_auth.py``).

    The MCP SDK turns the gate's error into an error result on ``tools/call``: the message, no code.
    """

    async def check(client: httpx.AsyncClient) -> None:
        call = _message("tools/call", {"name": "probe", "arguments": {}})
        body = _body(await client.post("/mcp", json=call))
        assert "error" not in body
        assert body["result"] == {"content": [{"type": "text", "text": MCP_KEY_REQUIRED_MESSAGE}], "isError": True}
        assert MCP_KEY_REQUIRED_MESSAGE.startswith("MCP API key required:")
        served = _body(await client.post("/mcp", json=call, headers=AUTH))
        assert served["result"]["isError"] is False

    _run(check)


@pytest.mark.parametrize("path", PATHS)
def test_initialize_accepts_the_key_in_its_meta(path: str) -> None:
    """``params._meta`` carries the key for a client that cannot set headers, on ``initialize`` too."""

    async def check(client: httpx.AsyncClient) -> None:
        body = _body(await client.post(path, json=_initialize({"apiome_api_key": SECRET})))
        assert body["result"]["protocolVersion"] == "2025-06-18"

    _run(check)


@pytest.mark.parametrize("path", PATHS)
def test_a_session_id_from_before_a_restart_still_works(path: str) -> None:
    """A client that kept an old ``Mcp-Session-Id`` is served, on its own key only."""

    async def check(client: httpx.AsyncClient) -> None:
        stale = {"Mcp-Session-Id": "0" * 32}
        listed = _body(await client.post(path, json=_message("tools/list"), headers={**AUTH, **stale}))
        assert [tool["name"] for tool in listed["result"]["tools"]] == ["probe"]
        refused = _body(await client.post(path, json=_message("tools/list"), headers=stale))
        assert "error" in refused

    _run(check)


@pytest.mark.parametrize("path", PATHS)
def test_no_event_stream_can_be_held_open(path: str) -> None:
    """There is no server-initiated message to wait for, so ``GET`` is refused rather than parked."""

    async def check(client: httpx.AsyncClient) -> None:
        response = await asyncio.wait_for(client.get(path, headers=AUTH), timeout=5)
        assert response.status_code == 405

    _run(check)
