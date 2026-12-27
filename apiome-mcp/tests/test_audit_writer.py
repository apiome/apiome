"""DBP-1.21 (#7204): the bounded, batched audit writer.

Covers the contract the call paths rely on: ``submit`` never does I/O, a flush is one transaction
with one multi-row INSERT per table (parents first), a full queue drops the whole new group and
counts it, a failed batch is retried group by group, and ``close`` writes everything still queued.

RCM-14 (#7645): a connection failure keeps the rows and backs off, a large batch is split below
PostgreSQL's bind parameter limit, ``close`` is bounded, and the running counts are logged.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from psycopg_pool import PoolTimeout
from structlog.testing import capture_logs

from apiome_mcp import audit_writer
from apiome_mcp.audit_writer import (
    TABLES,
    AuditWriter,
    audit_writer_for,
    register_audit_writer,
    running_audit_writer,
    unregister_audit_writer,
)
from apiome_mcp.settings import Settings

_NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
_TENANT = "11111111-1111-4111-8111-111111111111"
_KEY = "22222222-2222-4222-8222-222222222222"


class _Pool:
    """Records checkouts, transactions and statements.

    Can fail statements matching a needle, and refuse connections with ``down`` while it is set.
    """

    def __init__(self, *, fail_when: Any = None, down: Exception | None = None) -> None:
        self.down = down
        self.checkouts = 0
        self.transactions = 0
        self.statements: list[tuple[str, list[Any]]] = []
        self.committed: list[tuple[str, list[Any]]] = []
        self.fail_when = fail_when

    @asynccontextmanager
    async def connection(self) -> Any:
        self.checkouts += 1
        if self.down is not None:
            raise self.down
        yield _Conn(self)


class _Conn:
    def __init__(self, pool: _Pool) -> None:
        self._pool = pool
        self._pending: list[tuple[str, list[Any]]] = []

    @asynccontextmanager
    async def transaction(self) -> Any:
        self._pool.transactions += 1
        self._pending = []
        yield
        self._pool.committed.extend(self._pending)

    async def execute(self, sql: str, params: list[Any]) -> None:
        self._pool.statements.append((sql, params))
        if self._pool.fail_when is not None and self._pool.fail_when(sql, params):
            raise RuntimeError("constraint violated")
        self._pending.append((sql, params))


def _denial(tool: str = "spec.list") -> tuple[Any, ...]:
    return (_KEY, _TENANT, tool, _NOW, "http", "not_in_ceiling")


def _invocation(invocation_id: str) -> tuple[Any, ...]:
    return (invocation_id, _TENANT, _KEY, _KEY, "listPets", "prod", _NOW, 12, "success", None, 200, 2, 3, True)


def _sample(invocation_id: str) -> tuple[Any, ...]:
    return (invocation_id, _TENANT, "{}", "[]", False, False)


def test_submit_queues_without_touching_the_pool() -> None:
    pool = _Pool()
    writer = AuditWriter(pool)  # type: ignore[arg-type]
    assert writer.submit("mcp_capability_denials", _denial())
    assert writer.queued_rows == 1
    assert pool.checkouts == 0


def test_a_flush_is_one_transaction_with_one_multi_row_insert_per_table() -> None:
    pool = _Pool()
    writer = AuditWriter(pool)  # type: ignore[arg-type]
    for tool in ("a", "b", "c"):
        writer.submit("mcp_capability_denials", _denial(tool))
    writer.submit_group([("agent_invocation_samples", _sample("i1")), ("agent_invocations", _invocation("i1"))])

    assert asyncio.run(writer.flush()) == 5
    assert pool.checkouts == 1 and pool.transactions == 1
    tables = [sql.split("apiome.")[1].split(" ")[0] for sql, _ in pool.statements]
    # Parents first: the sample's foreign key must find its invocation.
    assert tables == ["agent_invocations", "agent_invocation_samples", "mcp_capability_denials"]
    denials_sql, denials_params = pool.statements[2]
    assert denials_sql.count("(%s::uuid, %s::uuid, %s, %s, %s, %s)") == 3
    assert len(denials_params) == 18
    assert writer.stats.written == 5 and writer.queued_rows == 0


def test_a_backlog_is_written_in_batches_of_at_most_batch_max_rows() -> None:
    pool = _Pool()
    writer = AuditWriter(pool, batch_max_rows=2)  # type: ignore[arg-type]
    for tool in "abcde":
        writer.submit("mcp_capability_denials", _denial(tool))
    assert asyncio.run(writer.flush()) == 5
    assert pool.transactions == 3


def test_a_full_queue_drops_the_whole_new_group_and_counts_it() -> None:
    """Overflow: the newest submission is refused whole, the queue is untouched, calls never wait."""
    pool = _Pool()
    writer = AuditWriter(pool, max_queue_rows=3)  # type: ignore[arg-type]
    assert writer.submit("mcp_capability_denials", _denial("a"))
    assert writer.submit("mcp_capability_denials", _denial("b"))
    group = [("agent_invocations", _invocation("i1")), ("agent_invocation_samples", _sample("i1"))]
    assert writer.submit_group(group) is False
    assert writer.queued_rows == 2
    assert writer.stats.dropped == 2
    assert writer.stats.dropped_by_table == {"agent_invocations": 1, "agent_invocation_samples": 1}
    assert writer.submit("mcp_capability_denials", _denial("c"))
    assert asyncio.run(writer.flush()) == 3


def test_an_unknown_table_is_a_programming_error() -> None:
    writer = AuditWriter(_Pool())  # type: ignore[arg-type]
    with pytest.raises(KeyError):
        writer.submit("users", ("x",))
    assert writer.queued_rows == 0


def test_a_failed_batch_is_retried_group_by_group_and_only_the_bad_group_is_lost() -> None:
    pool = _Pool(fail_when=lambda sql, params: "poison" in params)
    writer = AuditWriter(pool)  # type: ignore[arg-type]
    writer.submit("mcp_capability_denials", _denial("good-1"))
    writer.submit("mcp_capability_denials", _denial("poison"))
    writer.submit("mcp_capability_denials", _denial("good-2"))

    assert asyncio.run(writer.flush()) == 2
    assert writer.stats.failed == 1
    written_tools = [params[2] for _, params in pool.committed if len(params) == 6]
    assert written_tools == ["good-1", "good-2"]


def test_close_writes_everything_still_queued_and_refuses_later_rows() -> None:
    """Graceful shutdown loses nothing: the lifespan closes the writer before the pool."""
    pool = _Pool()

    async def run() -> AuditWriter:
        writer = AuditWriter(pool, flush_interval_seconds=60)  # type: ignore[arg-type]
        writer.start()
        for tool in "abc":
            writer.submit("mcp_capability_denials", _denial(tool))
        await writer.close()
        assert writer.submit("mcp_capability_denials", _denial("late")) is False
        return writer

    writer = asyncio.run(run())
    assert writer.stats.written == 3
    assert writer.stats.dropped == 1
    assert writer.queued_rows == 0


def test_the_timer_flushes_without_being_asked() -> None:
    pool = _Pool()

    async def run() -> None:
        writer = AuditWriter(pool, flush_interval_seconds=0.01)  # type: ignore[arg-type]
        writer.start()
        writer.submit("mcp_capability_denials", _denial())
        for _ in range(100):
            if writer.stats.written:
                break
            await asyncio.sleep(0.01)
        await writer.close()

    asyncio.run(run())
    assert len(pool.committed) == 1


def test_running_audit_writer_registers_for_the_pool_and_flushes_on_exit() -> None:
    pool = _Pool()
    settings = Settings.model_validate(
        {
            "database_url": "postgresql://u:p@localhost:5432/apiome",
            "internal_secret": "x" * 32,
            "audit_flush_interval_ms": 60_000,
        }
    )

    async def run() -> None:
        async with running_audit_writer(pool, settings) as writer:  # type: ignore[arg-type]
            assert audit_writer_for(pool) is writer
            writer.submit("mcp_capability_denials", _denial())
            assert pool.statements == []
        assert audit_writer_for(pool) is None

    asyncio.run(run())
    assert len(pool.committed) == 1


def test_register_and_unregister() -> None:
    pool = _Pool()
    writer = AuditWriter(pool)  # type: ignore[arg-type]
    register_audit_writer(pool, writer)
    assert audit_writer_for(pool) is writer
    unregister_audit_writer(pool)
    assert audit_writer_for(pool) is None
    assert audit_writer_for(object.__new__(type("NoWeakref", (), {"__slots__": ()}))) is None


@pytest.mark.parametrize("name", list(TABLES))
def test_every_table_template_has_one_placeholder_per_column(name: str) -> None:
    table = TABLES[name]
    assert table.placeholders.count("%s") == len(table.columns.split(","))
    assert table.insert_sql(2).startswith(f"INSERT INTO apiome.{name} (")


# ============================================================================
# RCM-14 (#7645): outages, large batches, bounded shutdown, visible counts
# ============================================================================
def _written_tools(pool: _Pool) -> list[str]:
    """The ``tool_id`` of every committed capability denial, in commit order."""
    return [params[i + 2] for sql, params in pool.committed if "denials" in sql for i in range(0, len(params), 6)]


def _settings(**overrides: Any) -> Settings:
    return Settings.model_validate(
        {"database_url": "postgresql://u:p@localhost:5432/apiome", "internal_secret": "x" * 32, **overrides}
    )


@pytest.mark.parametrize(
    "error",
    [
        PoolTimeout("couldn't get a connection after 30.00 sec"),
        psycopg.OperationalError("the connection is lost"),
        psycopg.errors.AdminShutdown("terminating connection due to administrator command"),
        psycopg.errors.ReadOnlySqlTransaction("cannot execute INSERT in a read-only transaction"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_a_connection_failure_keeps_the_rows_queued_in_order_until_the_database_returns(error: Exception) -> None:
    pool = _Pool(down=error)
    writer = AuditWriter(pool, batch_max_rows=2)  # type: ignore[arg-type]
    for tool in "abc":
        writer.submit("mcp_capability_denials", _denial(tool))

    assert asyncio.run(writer.flush()) == 0
    assert pool.checkouts == 1  # one wait for the pool, not one per row
    assert writer.queued_rows == 3 and writer.stats.failed == 0

    pool.down = None
    writer.submit("mcp_capability_denials", _denial("d"))
    assert asyncio.run(writer.flush()) == 4
    assert _written_tools(pool) == ["a", "b", "c", "d"]
    assert writer.queued_rows == 0 and writer.stats.written == 4


def test_the_queue_stays_bounded_during_an_outage() -> None:
    pool = _Pool(down=PoolTimeout("down"))
    writer = AuditWriter(pool, max_queue_rows=2)  # type: ignore[arg-type]
    assert writer.submit("mcp_capability_denials", _denial("a"))
    assert writer.submit("mcp_capability_denials", _denial("b"))
    asyncio.run(writer.flush())
    assert writer.submit("mcp_capability_denials", _denial("c")) is False
    assert writer.queued_rows == 2 and writer.stats.dropped == 1


def test_rows_being_written_count_against_the_queue_bound() -> None:
    """A batch that has to go back must find its room still free."""
    pool = _Pool()
    writer = AuditWriter(pool, max_queue_rows=1)  # type: ignore[arg-type]
    accepted: list[bool] = []

    def submit_during_the_write(sql: str, params: list[Any]) -> bool:
        if not accepted:
            accepted.append(writer.submit("mcp_capability_denials", _denial("late")))
        return False

    pool.fail_when = submit_during_the_write
    writer.submit("mcp_capability_denials", _denial("a"))
    assert asyncio.run(writer.flush()) == 1
    assert accepted == [False]


def test_a_connection_lost_during_the_group_retry_keeps_only_the_unwritten_groups() -> None:
    pool = _Pool()

    def fail(sql: str, params: list[Any]) -> bool:
        if "lost" in params and len(params) == 6:
            raise psycopg.OperationalError("the connection is lost")
        return len(params) > 6 and "poison" in params

    pool.fail_when = fail
    writer = AuditWriter(pool)  # type: ignore[arg-type]
    for tool in ("good", "lost", "poison"):
        writer.submit("mcp_capability_denials", _denial(tool))

    assert asyncio.run(writer.flush()) == 1
    assert _written_tools(pool) == ["good"]
    assert writer.queued_rows == 2 and writer.stats.failed == 0


def test_a_program_limit_error_is_about_the_rows_not_the_connection() -> None:
    """Keeping such a batch would block the queue for good."""
    pool = _Pool(down=psycopg.errors.ProgramLimitExceeded("row is too big"))
    writer = AuditWriter(pool)  # type: ignore[arg-type]
    writer.submit("mcp_capability_denials", _denial())
    asyncio.run(writer.flush())
    assert writer.queued_rows == 0 and writer.stats.failed == 1


def test_the_timer_backs_off_during_an_outage_and_recovers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audit_writer, "_BACKOFF_MIN_SECONDS", 0.05)
    pool = _Pool(down=PoolTimeout("down"))

    async def run() -> AuditWriter:
        writer = AuditWriter(pool, flush_interval_seconds=0.001, batch_max_rows=1)  # type: ignore[arg-type]
        writer.start()
        for _ in range(20):  # a full batch on every submit must not cut the back-off short
            writer.submit("mcp_capability_denials", _denial())
            await asyncio.sleep(0.005)
        assert 1 <= pool.checkouts <= 3
        pool.down = None
        for _ in range(200):
            if writer.stats.written == 20:
                break
            await asyncio.sleep(0.01)
        assert writer.stats.written == 20
        await writer.close()
        return writer

    writer = asyncio.run(run())
    assert writer.stats.failed == 0 and writer.stats.dropped == 0


def test_a_large_batch_is_split_below_the_bind_parameter_limit() -> None:
    pool = _Pool(fail_when=lambda sql, params: len(params) > 65_535)
    writer = AuditWriter(pool, batch_max_rows=10_000)  # type: ignore[arg-type]
    for index in range(10_000):
        writer.submit("agent_invocations", _invocation(str(index)))

    assert asyncio.run(writer.flush()) == 10_000
    assert pool.transactions == 1  # no row-by-row fallback
    assert [len(params) // 14 for _, params in pool.statements] == [4681, 4681, 638]
    assert [params[i] for _, params in pool.committed for i in range(0, len(params), 14)] == [
        str(index) for index in range(10_000)
    ]


def test_a_retry_after_a_lost_commit_answer_skips_rows_that_carry_their_id() -> None:
    for name, table in TABLES.items():
        skips = table.insert_sql(1).endswith(" ON CONFLICT DO NOTHING")
        assert skips is (name in {"agent_invocations", "agent_invocation_samples"})


class _HangingPool(_Pool):
    """A database that accepts a statement and never answers; ``stubborn`` ignores the first cancel."""

    def __init__(self, *, stubborn: bool = False) -> None:
        super().__init__()
        self.stubborn = stubborn

    @asynccontextmanager
    async def connection(self) -> Any:
        self.checkouts += 1
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            if self.stubborn:
                await asyncio.Event().wait()
            raise
        yield


@pytest.mark.parametrize("stubborn", [False, True])
@pytest.mark.parametrize("hangs_before_close", [False, True])
def test_close_returns_within_its_timeout_when_the_database_hangs(stubborn: bool, hangs_before_close: bool) -> None:
    pool = _HangingPool(stubborn=stubborn)
    settings = _settings(audit_flush_interval_ms=10 if hangs_before_close else 60_000, audit_close_timeout_seconds=0.3)

    async def run() -> AuditWriter:
        async with running_audit_writer(pool, settings) as writer:  # type: ignore[arg-type]
            for tool in "abc":
                writer.submit("mcp_capability_denials", _denial(tool))
            await asyncio.sleep(0.05)
            assert pool.checkouts == (1 if hangs_before_close else 0)
            started = asyncio.get_running_loop().time()
        assert asyncio.get_running_loop().time() - started < 1.0
        return writer

    with capture_logs() as logs:
        writer = asyncio.run(asyncio.wait_for(run(), timeout=3))
    [unwritten] = [entry for entry in logs if entry["event"] == "audit_rows_unwritten_at_close"]
    assert unwritten["rows"] == 3
    assert writer.stats.failed == 3 and writer.queued_rows == 0


def test_close_tries_again_while_the_database_comes_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audit_writer, "_CLOSE_RETRY_SECONDS", 0.01)
    pool = _Pool(down=psycopg.OperationalError("the connection is lost"))

    async def run() -> AuditWriter:
        writer = AuditWriter(pool, flush_interval_seconds=60)  # type: ignore[arg-type]
        writer.start()
        writer.submit("mcp_capability_denials", _denial())
        asyncio.get_running_loop().call_later(0.05, setattr, pool, "down", None)
        await writer.close()
        return writer

    writer = asyncio.run(run())
    assert writer.stats.written == 1 and writer.stats.failed == 0
    assert pool.checkouts > 1


def test_the_running_counts_are_logged_when_they_change() -> None:
    pool = _Pool()

    async def run() -> None:
        writer = AuditWriter(  # type: ignore[arg-type]
            pool, flush_interval_seconds=0.005, max_queue_rows=2, stats_log_interval_seconds=0
        )
        for tool in "abc":
            writer.submit("mcp_capability_denials", _denial(tool))
        writer.start()
        await asyncio.sleep(0.1)
        await writer.close()

    with capture_logs() as logs:
        asyncio.run(run())
    [stats] = [entry for entry in logs if entry["event"] == "audit_writer_stats"]
    assert {key: stats[key] for key in ("queued", "submitted", "written", "dropped", "failed")} == {
        "queued": 0,
        "submitted": 2,
        "written": 2,
        "dropped": 1,
        "failed": 0,
    }
