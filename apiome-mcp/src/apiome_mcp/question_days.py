"""How many questions each workspace asked on each day (OPS-1.24, #8199).

The Adoption counts (apiome-rest, ``app/adoption.py``) call a workspace active in a week when it did
something on at least two different days, and a question over MCP is something done. Until now only a
key's last use was on record, which says nothing about the days before it.

:class:`~apiome_mcp.mcp_metrics.QuestionMiddleware` calls :func:`record_question` for each question the
API Library answered: the same calls ``apiome_mcp_questions`` counts. They are counted in memory, by
workspace and UTC day, and :func:`question_days_loop` adds them to ``apiome.workspace_activity_day``
(V526) every :data:`FLUSH_SECONDS`, in one statement. So no answer waits for it, and a process that is
killed loses what it counted since its last flush; a stop flushes first.

**Counts only.** Which workspace, which day, how many. No key, tool, project or question.
"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

import structlog

from apiome_mcp.mcp_auth import current_mcp_auth

if TYPE_CHECKING:
    from psycopg_pool import AsyncConnectionPool

_log = structlog.get_logger(__name__)

__all__ = [
    "FLUSH_SECONDS",
    "QuestionDays",
    "flush_question_days",
    "question_days",
    "question_days_loop",
    "record_question",
    "start_question_days",
    "stop_question_days",
]

#: How often the counts are written.
FLUSH_SECONDS = 15.0
#: How many rows (a workspace and a day) are held between two flushes; more are not counted.
MAX_PENDING = 50_000

_ADD_QUESTIONS = """
    INSERT INTO apiome.workspace_activity_day AS a (tenant_id, day, action, times)
    SELECT b.tenant_id, b.day, 'mcp_question', b.times
    FROM unnest(%s::uuid[], %s::date[], %s::bigint[]) AS b(tenant_id, day, times)
    JOIN apiome.tenants t ON t.id = b.tenant_id
    ORDER BY b.tenant_id, b.day
    ON CONFLICT (tenant_id, day, action) DO UPDATE SET times = a.times + EXCLUDED.times
"""

Row = tuple[str, date, int]


class QuestionDays:
    """Counts answered questions by workspace and UTC day until the next flush."""

    def __init__(self, *, max_pending: int = MAX_PENDING) -> None:
        self._max = max(1, int(max_pending))
        self._pending: dict[tuple[str, date], int] = {}

    def record(self, tenant_id: str | None, *, at: datetime | None = None) -> None:
        """Count one question of a workspace; nothing without one. Never raises."""
        if not tenant_id:
            return
        day = (at or datetime.now(UTC)).astimezone(UTC).date()
        self.restore([(str(tenant_id), day, 1)])

    def drain(self) -> list[Row]:
        """Take everything counted so far; the buffer is left empty."""
        pending, self._pending = self._pending, {}
        return [(tenant_id, day, times) for (tenant_id, day), times in pending.items()]

    def restore(self, batch: list[Row]) -> None:
        """Add rows, or put back a batch whose write failed so the next flush retries it."""
        for tenant_id, day, times in batch:
            key = (tenant_id, day)
            if key in self._pending:
                self._pending[key] += times
            elif len(self._pending) < self._max:
                self._pending[key] = times

    def __len__(self) -> int:
        return len(self._pending)


#: This process's counter.
question_days = QuestionDays()


def record_question() -> None:
    """Count one answered question for the workspace of the key that asked it."""
    auth = current_mcp_auth()
    if auth is not None:
        question_days.record(auth.tenant_id)


async def flush_question_days(pool: AsyncConnectionPool, buffer: QuestionDays | None = None) -> int:
    """Add the buffered counts to their rows. Best effort: a failed batch is kept for the next flush.

    Returns:
        How many rows were written (a workspace deleted in the meantime is skipped).
    """
    target = buffer if buffer is not None else question_days
    batch = target.drain()
    if not batch:
        return 0
    tenants, days, times = (list(column) for column in zip(*batch, strict=True))
    try:
        async with pool.connection() as conn:
            cursor = await conn.execute(_ADD_QUESTIONS, (tenants, days, times))
            await conn.commit()
            return int(cursor.rowcount or 0)
    except Exception as exc:
        _log.warning("question_days_flush_failed", rows=len(batch), error=str(exc))
        target.restore(batch)
        return 0


async def question_days_loop(pool: AsyncConnectionPool, *, interval_seconds: float = FLUSH_SECONDS) -> None:
    """Flush every ``interval_seconds``; an idle pass does not touch the database."""
    while True:
        await asyncio.sleep(interval_seconds)
        if len(question_days):
            await flush_question_days(pool)


def start_question_days(pool: AsyncConnectionPool) -> asyncio.Task[None]:
    """Start :func:`question_days_loop` in the background; ``pool`` must stay open while it runs."""
    return asyncio.get_running_loop().create_task(question_days_loop(pool), name="question_days")


async def stop_question_days(task: asyncio.Task[None], pool: AsyncConnectionPool) -> None:
    """Cancel the loop, then write what was counted since its last flush."""
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    with contextlib.suppress(Exception):
        await asyncio.wait_for(flush_question_days(pool), timeout=5.0)
