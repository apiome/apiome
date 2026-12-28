"""MCP is read-only: every tool the server offers only reads (REL-25, #8127).

``docs/decisions/0002-mcp-is-read-only.md`` is a principle, not a missing feature: a chat bot can be talked
into doing harm and a valid key has to be obeyed, so MCP offers nothing harmful to obey. These tests ask the
real server, over an in-memory MCP session with a valid API key, so a new tool that writes — or that does not
say it only reads — fails the build.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Generator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.lifespan import lifespan
from mcp.types import Tool, ToolAnnotations
from pydantic import SecretStr

from apiome_mcp.effective_policy import TenantMcpPolicySnapshot
from apiome_mcp.mcp_auth import McpAuthContext
from apiome_mcp.server import mcp

#: The two tools that wrote before 1.0. Writing goes through REST or the CLI.
REMOVED = ("contract_run_start", "pact.record_deployment")


def _not_read_only(tools: list[Tool]) -> list[str]:
    """The names of the tools that do not say they only read (no annotation counts as a write)."""
    return sorted(
        tool.name
        for tool in tools
        if tool.annotations is None or tool.annotations.readOnlyHint is not True or tool.annotations.destructiveHint
    )


@pytest.fixture(autouse=True)
def _live_server_with_a_valid_key(monkeypatch: pytest.MonkeyPatch) -> Generator[None, None, None]:
    """The real server without a database: its host presents a key, which is found valid."""

    @lifespan
    async def _no_database(server: Any) -> Any:
        yield {}

    monkeypatch.setattr(mcp, "_lifespan", _no_database)
    auth = McpAuthContext(key_id=str(uuid.uuid4()), tenant_id=str(uuid.uuid4()), label="read-only")
    key = SimpleNamespace(api_key=SecretStr("mcp_live_0123456789abcdef"))
    policy = TenantMcpPolicySnapshot(default_mode="all", tools={})
    with (
        patch("apiome_mcp.mcp_auth.get_settings", return_value=key),
        patch("apiome_mcp.catalog_key_gate.get_db_pool", return_value=MagicMock()),
        patch("apiome_mcp.capability_middleware.get_db_pool", return_value=MagicMock()),
        patch("apiome_mcp.catalog_key_gate.validate_mcp_api_key", new=AsyncMock(return_value=auth)),
        patch("apiome_mcp.mcp_auth.validate_mcp_api_key", new=AsyncMock(return_value=auth)),
        patch("apiome_mcp.capability_middleware.load_tenant_mcp_policy_snapshot", new=AsyncMock(return_value=policy)),
    ):
        yield


def _with_client(check: Callable[[Client[Any]], Awaitable[Any]], server: FastMCP = mcp) -> Any:
    """Run ``check`` against a connected MCP client of ``server`` and return its answer."""

    async def run() -> Any:
        async with Client(server) as client:
            return await check(client)

    return asyncio.run(run())


def test_every_tool_offered_to_an_mcp_key_is_read_only() -> None:
    """The guard: a tool that writes, or says nothing, is not offered over MCP."""
    tools = _with_client(lambda client: client.list_tools())
    assert "contract_check" in {tool.name for tool in tools}
    assert _not_read_only(tools) == [], "MCP is read-only: see docs/decisions/0002-mcp-is-read-only.md"


@pytest.mark.parametrize(
    "annotations",
    [
        None,
        ToolAnnotations(),
        ToolAnnotations(readOnlyHint=False),
        ToolAnnotations(readOnlyHint=True, destructiveHint=True),
    ],
)
def test_the_guard_catches_a_tool_that_writes_or_says_nothing(annotations: ToolAnnotations | None) -> None:
    server = FastMCP("guard-probe")

    @server.tool(name="spec.delete", annotations=annotations)
    def spec_delete() -> str:
        return "deleted"

    tools = _with_client(lambda client: client.list_tools(), server)
    assert _not_read_only(tools) == ["spec.delete"]


@pytest.mark.parametrize("name", [*REMOVED, "spec.never_existed"])
def test_a_removed_tool_gets_the_unknown_tool_answer(name: str) -> None:
    """The two tools that wrote are gone: calling either is like calling any name that never existed."""
    tools = _with_client(lambda client: client.list_tools())
    assert name not in {tool.name for tool in tools}
    with pytest.raises(ToolError, match=f"Tool '{name}' is not registered .* Unknown tools fail closed"):
        _with_client(lambda client: client.call_tool(name, {}))
