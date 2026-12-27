"""REL-17 (#8107): the warning at start when the service signs in as the owner of the database."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import psycopg
import pytest
import structlog
from structlog.testing import capture_logs

from apiome_mcp import database_role, server
from apiome_mcp.database_role import MCP_ROLE, warn_if_owner_role


@pytest.fixture(autouse=True)
def _fresh_logger(monkeypatch: pytest.MonkeyPatch) -> None:
    """A logger that ``capture_logs`` sees: one an earlier test used keeps that test's configuration."""
    monkeypatch.setattr(database_role, "_log", structlog.get_logger())


def _answer(pool: MagicMock, row: tuple[str, bool] | None) -> None:
    """Make the pool's connection answer the role question with ``row``."""
    cursor = MagicMock(fetchone=AsyncMock(return_value=row))
    pool.connection.return_value.__aenter__.return_value.execute = AsyncMock(return_value=cursor)


def _events(pool: MagicMock) -> list[Any]:
    with capture_logs() as logs:
        asyncio.run(warn_if_owner_role(pool, MCP_ROLE))
    return logs


def test_the_owner_is_warned_about_once_and_told_which_role_to_use(mock_pool: MagicMock) -> None:
    _answer(mock_pool, ("postgres", True))
    (event,) = _events(mock_pool)
    assert (event["event"], event["log_level"]) == ("database_role_is_owner", "warning")
    assert (event["role"], event["expected"]) == ("postgres", "apiome_mcp")
    assert "PRODUCTION_DEPLOY.md" in event["detail"]


def test_the_services_own_role_is_not_warned_about(mock_pool: MagicMock) -> None:
    _answer(mock_pool, (MCP_ROLE, False))
    assert _events(mock_pool) == []


def test_a_database_that_cannot_answer_does_not_stop_the_start(mock_pool: MagicMock) -> None:
    mock_pool.connection.side_effect = psycopg.OperationalError("starting up")
    (event,) = _events(mock_pool)
    assert event["event"] == "database_role_check_failed"


def test_the_server_checks_its_role_when_it_starts(monkeypatch: pytest.MonkeyPatch, mock_pool: MagicMock) -> None:
    monkeypatch.setenv("APIOME_MCP_DATABASE_URL", "postgresql://u:p@localhost:5432/apiome")
    monkeypatch.setenv("APIOME_MCP_INTERNAL_SECRET", "x" * 32)
    monkeypatch.setenv("APIOME_MCP_AGENT_USAGE_SWEEP_INTERVAL_SECONDS", "0")
    server.get_settings.cache_clear()
    check = AsyncMock()
    monkeypatch.setattr(server, "create_async_pool", lambda *args, **kwargs: mock_pool)
    monkeypatch.setattr(server, "warn_if_owner_role", check)

    async def run() -> None:
        async with server.database_lifespan(server.mcp):
            pass

    try:
        asyncio.run(run())
    finally:
        server.get_settings.cache_clear()
    check.assert_awaited_once_with(mock_pool, MCP_ROLE)
