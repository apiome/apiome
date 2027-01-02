"""The questions each workspace asked on each day (OPS-1.24, #8199)."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from typing import Any

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware
from prometheus_client import CollectorRegistry, Counter

from apiome_mcp import question_days as module
from apiome_mcp.mcp_auth import McpAuthContext, bind_current_mcp_auth, reset_current_mcp_auth
from apiome_mcp.mcp_metrics import QuestionMiddleware
from apiome_mcp.question_days import QuestionDays, flush_question_days, record_question

ACME = "00000000-0000-4000-8000-000000000002"
NOON = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)


class _KeyGate(Middleware):
    """Stands in for the capability gate: the verified key is this request's only while the call runs."""

    async def on_call_tool(self, context: Any, call_next: Any) -> Any:
        token = bind_current_mcp_auth(McpAuthContext(key_id="k", tenant_id=ACME, label="l"))
        try:
            return await call_next(context)
        finally:
            reset_current_mcp_auth(token)


@pytest.fixture
def counted(monkeypatch: pytest.MonkeyPatch) -> QuestionDays:
    buffer = QuestionDays()
    monkeypatch.setattr(module, "question_days", buffer)
    return buffer


def test_each_answer_is_counted_for_the_workspace_of_the_key_that_asked(counted: QuestionDays) -> None:
    probe = FastMCP("question-days-probe")
    # As the API Library adds them: the gate first, the count last.
    probe.add_middleware(_KeyGate())
    counter = Counter("apiome_mcp_questions", "Questions.", ("tool",), registry=CollectorRegistry())
    probe.add_middleware(QuestionMiddleware(counter, record_question))

    @probe.tool(name="spec.search")
    def search(fail: bool = False) -> str:
        if fail:
            raise ToolError("no such project")
        return "found"

    @probe.tool(name="ping")
    def ping() -> str:
        return "pong"

    async def scenario() -> None:
        async with Client(probe) as client:
            await client.call_tool("spec.search", {})
            await client.call_tool("spec.search", {})
            await client.call_tool("ping", {})  # asks nothing
            with pytest.raises(ToolError):
                await client.call_tool("spec.search", {"fail": True})  # no answer

    asyncio.run(scenario())
    assert [(tenant, times) for tenant, _, times in counted.drain()] == [(ACME, 2)]


def test_the_api_library_counts_inside_the_gate_that_verifies_the_key() -> None:
    from apiome_mcp.capability_middleware import CapabilityCallGateMiddleware
    from apiome_mcp.server import mcp

    kinds = [type(middleware) for middleware in mcp.middleware]
    assert kinds.index(CapabilityCallGateMiddleware) < kinds.index(QuestionMiddleware)


def test_a_call_without_a_verified_key_is_nobodys(counted: QuestionDays) -> None:
    record_question()
    assert len(counted) == 0


def test_questions_are_counted_by_utc_day() -> None:
    buffer = QuestionDays(max_pending=2)
    buffer.record(ACME, at=datetime(2027, 1, 2, 23, 59, tzinfo=UTC))
    buffer.record(ACME, at=datetime(2027, 1, 3, 0, 0, tzinfo=UTC))
    buffer.record(ACME, at=datetime(2027, 1, 3, 0, 1, tzinfo=UTC))
    buffer.record(None, at=NOON)
    buffer.record("another", at=NOON)  # more than it may hold: not counted
    assert sorted(buffer.drain()) == [(ACME, date(2027, 1, 2), 1), (ACME, date(2027, 1, 3), 2)]
    assert len(buffer) == 0


class _Pool:
    """A pool whose one connection keeps what was executed, or fails."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.executed: list[tuple[str, Any]] = []
        self.committed = 0

    def connection(self) -> _Pool:
        return self

    async def __aenter__(self) -> _Pool:
        if self.fail:
            raise OSError("the database is away")
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def execute(self, sql: str, params: Any) -> Any:
        self.executed.append((sql, params))
        return type("Cursor", (), {"rowcount": len(params[0])})()

    async def commit(self) -> None:
        self.committed += 1


def test_a_flush_adds_every_count_in_one_statement_and_a_failed_one_is_kept() -> None:
    buffer = QuestionDays()
    for _ in range(3):
        buffer.record(ACME, at=NOON)

    away = _Pool(fail=True)
    assert asyncio.run(flush_question_days(away, buffer)) == 0  # type: ignore[arg-type]
    assert len(buffer) == 1, "kept for the next flush"

    pool = _Pool()
    assert asyncio.run(flush_question_days(pool, buffer)) == 1  # type: ignore[arg-type]
    ((sql, params),) = pool.executed
    assert "ON CONFLICT (tenant_id, day, action) DO UPDATE SET times = a.times + EXCLUDED.times" in sql
    assert params == ([ACME], [NOON.date()], [3])
    assert pool.committed == 1 and len(buffer) == 0
    assert asyncio.run(flush_question_days(pool, buffer)) == 0  # type: ignore[arg-type]
    assert len(pool.executed) == 1, "an idle flush does not touch the database"
