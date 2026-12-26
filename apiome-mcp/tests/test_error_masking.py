"""No raw exception text reaches an API Library client (RCM-9, #7640).

Every case goes through the real :data:`apiome_mcp.server.mcp` — its middleware, its masking setting
and its tools — over a fake database whose failures carry text a client must never see.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import mcp.types as mt
import psycopg
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from fastmcp.server.lifespan import lifespan
from psycopg_pool import PoolTimeout
from pydantic import SecretStr

from agent_invocation_fakes import RecordingPool
from apiome_mcp.database_pool import MCP_DB_POOL_KEY
from apiome_mcp.mcp_auth import reset_mcp_key_caches
from apiome_mcp.rest_internal import post_internal
from apiome_mcp.server import mcp
from apiome_mcp.settings import Settings
from apiome_mcp.spec_semantic_search_tool import build_spec_semantic_search_response
from test_dbp_call_budget import CATALOG_SECRET, CatalogDb

#: What a driver message can name: host, user, relation and SQL.
LEAK = 'connection to server at "db.internal" failed for user "apiome_admin": SELECT * FROM apiome.versions'

_SPEC = "11111111-1111-1111-1111-111111111111"


class _Database(CatalogDb):
    """A key that may call the tools under test; ``failure`` breaks the statements ``breaks`` picks."""

    def __init__(self) -> None:
        super().__init__()
        for tool in ("spec.list", "spec.describe"):
            self.tools[tool] = dict(self.tools["ping"])
        self.failure: BaseException | None = None
        self.breaks: Callable[[str], bool] = lambda sql: True

    def __call__(self, sql: str, params: Any) -> Any:
        if self.failure is not None and self.breaks(sql):
            raise self.failure
        if "apiome.mcp_api_keys" in sql or "apiome.tenant_mcp_policies" in sql:
            return super().__call__(sql, params)
        return None


def _is_tool_query(sql: str) -> bool:
    return "apiome.mcp_api_keys" not in sql


def _call(
    monkeypatch: pytest.MonkeyPatch,
    database: _Database,
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    before: Callable[[], None] | None = None,
) -> mt.CallToolResult:
    """Call ``name`` once while healthy, apply ``before``, and return the next call's result.

    The first call fills the MCP SDK's tool cache, so the second reaches ``tools/call`` directly.
    """
    pool = RecordingPool(database)

    @lifespan
    async def _fake_lifespan(server: Any) -> Any:
        yield {MCP_DB_POOL_KEY: pool}

    monkeypatch.setattr(mcp, "_lifespan", _fake_lifespan)
    reset_mcp_key_caches()

    async def send(client: Client, tool: str, args: dict[str, Any]) -> mt.CallToolResult:
        params = mt.CallToolRequestParams(name=tool, arguments=args, _meta={"api_key": CATALOG_SECRET})
        return await client.session.send_request(mt.ClientRequest(mt.CallToolRequest(params=params)), mt.CallToolResult)

    async def run() -> mt.CallToolResult:
        async with Client(mcp) as client:
            await send(client, "ping", {})
            if before is not None:
                before()
            return await send(client, name, arguments or {})

    return asyncio.run(run())


def _text(result: mt.CallToolResult) -> str:
    return " ".join(block.text for block in result.content if isinstance(block, mt.TextContent))


def _assert_no_leak(result: mt.CallToolResult) -> None:
    assert result.isError
    for fragment in ("db.internal", "apiome_admin", "SELECT", "apiome.versions"):
        assert fragment not in _text(result)


@pytest.mark.parametrize("failure", [PoolTimeout(LEAK), psycopg.errors.QueryCanceled(LEAK), OSError(LEAK)])
def test_a_key_that_cannot_be_verified_names_no_cause(monkeypatch: pytest.MonkeyPatch, failure: BaseException) -> None:
    database = _Database()

    def break_database() -> None:
        database.failure = failure

    result = _call(monkeypatch, database, "spec.list", before=break_database)

    _assert_no_leak(result)
    assert _text(result) == "The MCP API key could not be verified; try again later."


def test_a_failed_policy_read_names_no_cause(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken_policy(*_args: Any) -> Any:
        raise psycopg.OperationalError(LEAK)

    def drop_prefetched_policy() -> None:
        monkeypatch.setattr("apiome_mcp.capability_middleware.load_tenant_mcp_policy_snapshot", broken_policy)
        monkeypatch.setattr("apiome_mcp.mcp_auth.prefetched_policy_from_row", lambda row, tool: None)

    result = _call(monkeypatch, _Database(), "spec.list", before=drop_prefetched_policy)

    _assert_no_leak(result)
    assert _text(result) == "The MCP API key could not be verified; try again later."


@pytest.mark.parametrize("failure", [PoolTimeout(LEAK), psycopg.errors.QueryCanceled(LEAK)])
def test_a_failed_tool_query_answers_fixed_text_with_a_correlation_id(
    monkeypatch: pytest.MonkeyPatch, failure: BaseException
) -> None:
    database = _Database()
    database.breaks = _is_tool_query

    def break_database() -> None:
        database.failure = failure

    result = _call(monkeypatch, database, "spec.list", before=break_database)

    _assert_no_leak(result)
    assert _text(result).startswith("The call failed: the database or an upstream service did not answer.")
    assert "correlation id: " in _text(result)


def test_an_unexpected_exception_in_a_tool_is_masked(monkeypatch: pytest.MonkeyPatch) -> None:
    database = _Database()
    database.breaks = _is_tool_query

    def break_database() -> None:
        database.failure = RuntimeError(LEAK)

    result = _call(monkeypatch, database, "spec.list", before=break_database)

    _assert_no_leak(result)
    assert _text(result) == "Error calling tool 'spec.list'"


@pytest.mark.parametrize(
    ("name", "arguments", "message"),
    [
        ("spec.list", {"limit": 0}, "limit must be at least 1, got 0."),
        ("spec.list", {"tenant_id": "nope"}, "Invalid tenant_id: expected a UUID."),
        ("spec.list", {"cursor": "!!!"}, "Invalid spec.list cursor"),
        ("spec.describe", {"spec_id": "nope"}, "Invalid spec_id: expected a UUID."),
        ("spec.describe", {"spec_id": _SPEC}, "Unknown or non-public spec."),
    ],
)
def test_intended_messages_still_reach_the_client(
    monkeypatch: pytest.MonkeyPatch, name: str, arguments: dict[str, Any], message: str
) -> None:
    result = _call(monkeypatch, _Database(), name, arguments)

    assert result.isError
    assert _text(result).startswith(message)


def _raised(awaitable: Any) -> str:
    """The message of the ``ToolError`` that ``awaitable`` raises."""
    with pytest.raises(ToolError) as excinfo:
        asyncio.run(awaitable)
    return str(excinfo.value)


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(500, text=LEAK),
        httpx.Response(200, text=LEAK),
        httpx.Response(200, json={"data": []}),
        httpx.ConnectError(LEAK),
    ],
    ids=["error-status", "not-json", "no-data", "unreachable"],
)
def test_an_embedding_failure_names_neither_url_nor_body(answer: httpx.Response | Exception) -> None:
    def provider(_request: httpx.Request) -> httpx.Response:
        if isinstance(answer, Exception):
            raise answer
        return answer

    settings = Settings.model_construct(
        database_url="postgresql://unused",
        openai_api_key=SecretStr("sk-test"),
        openai_embedding_model="m",
        openai_embedding_dimensions=3,
        openai_embedding_url="http://embeddings.internal/v1/embeddings",
    )

    async def run() -> Any:
        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
            return await build_spec_semantic_search_response(
                RecordingPool(), settings=settings, q="pets", http_client=client
            )

    message = _raised(run())

    assert "correlation id: " in message
    for fragment in ("embeddings.internal", "db.internal", "apiome.versions"):
        assert fragment not in message


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(502, text=LEAK), httpx.ConnectError(LEAK)],
    ids=["not-json", "unreachable"],
)
def test_a_rest_failure_names_neither_address_nor_body(answer: httpx.Response | Exception) -> None:
    def rest(_request: httpx.Request) -> httpx.Response:
        if isinstance(answer, Exception):
            raise answer
        return answer

    settings = Settings.model_construct(
        database_url="postgresql://unused",
        rest_internal_url="http://rest.internal",
        rest_internal_service_token=SecretStr("token"),
    )

    message = _raised(
        post_internal(
            "/v1/internal/mcp/export/run",
            {},
            settings=settings,
            what="export",
            timeout_seconds=1,
            transport=httpx.MockTransport(rest),
        )
    )

    assert "correlation id: " in message
    for fragment in ("rest.internal", "db.internal", "apiome.versions"):
        assert fragment not in message
