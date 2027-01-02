"""What a workspace did today, where no table says so already (OPS-1.24, #8199).

The Adoption counts (:mod:`app.adoption`) call a workspace active in a week when it did something on at
least two different days. Most things leave a row that says when: a version, an export, a contract run.
Two do not, and are recorded here, in ``apiome.workspace_activity_day`` (V526):

* ``quality_score``: somebody, or some key, opened a quality report;
* ``library``: somebody, or some key, listed the projects or the API Library.

The MCP server adds the third, ``mcp_question``, itself.

**No request waits for it.** :func:`record` counts in memory and never touches the database;
:func:`activity_flush_loop` adds the counts to their rows every :data:`FLUSH_SECONDS`, in one statement,
wherever HTTP is served. A process that is killed loses what it counted since its last flush, and a
stop flushes first.

**Counts only.** Which workspace, which UTC day, which of the two, how many times. No person, key or project.
"""

from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

__all__ = [
    "ACTIONS",
    "FLUSH_SECONDS",
    "ActivityDays",
    "activity_days",
    "activity_flush_loop",
    "flush_activity_days",
    "record",
]

logger = logging.getLogger(__name__)

#: What REST records. The table's CHECK (V526) allows these and the MCP server's ``mcp_question``.
ACTIONS: Tuple[str, ...] = ("quality_score", "library")

#: How often the counts are written.
FLUSH_SECONDS = 15.0
#: How many rows (workspace, day and action) are held between two flushes; more are not counted.
MAX_PENDING = 50_000

_ADD = """
INSERT INTO apiome.workspace_activity_day AS a (tenant_id, day, action, times)
SELECT b.tenant_id, b.day, b.action, b.times
FROM unnest(%s::uuid[], %s::date[], %s::text[], %s::bigint[]) AS b(tenant_id, day, action, times)
JOIN apiome.tenants t ON t.id = b.tenant_id
ORDER BY b.tenant_id, b.day, b.action
ON CONFLICT (tenant_id, day, action) DO UPDATE SET times = a.times + EXCLUDED.times
"""

Row = Tuple[str, date, str, int]


class ActivityDays:
    """Counts what workspaces did until the next flush."""

    def __init__(self, *, max_pending: int = MAX_PENDING) -> None:
        self._max = max(1, int(max_pending))
        self._lock = threading.Lock()
        self._pending: Dict[Tuple[str, date, str], int] = {}

    def record(self, tenant_id: Any, action: str, *, at: Optional[datetime] = None) -> None:
        """Count one thing a workspace did. Never touches the database and never raises.

        Args:
            tenant_id: The workspace; nothing is counted without one.
            action: One of :data:`ACTIONS`; anything else is not counted.
            at: When; now when omitted. The day is its UTC day.
        """
        if not tenant_id or action not in ACTIONS:
            return
        day = (at or datetime.now(timezone.utc)).astimezone(timezone.utc).date()
        self._add([(str(tenant_id), day, action, 1)])

    def _add(self, rows: List[Row]) -> None:
        with self._lock:
            for tenant_id, day, action, times in rows:
                key = (tenant_id, day, action)
                if key in self._pending:
                    self._pending[key] += times
                elif len(self._pending) < self._max:
                    self._pending[key] = times

    def drain(self) -> List[Row]:
        """Take everything counted so far; the buffer is left empty."""
        with self._lock:
            pending, self._pending = self._pending, {}
        return [(tenant_id, day, action, times) for (tenant_id, day, action), times in pending.items()]

    def restore(self, batch: List[Row]) -> None:
        """Put back a batch whose write failed, so the next flush retries it."""
        self._add(batch)

    def __len__(self) -> int:
        with self._lock:
            return len(self._pending)


#: The process-wide counter the routes record into.
activity_days = ActivityDays()


def record(auth_data: Any, action: str) -> None:
    """Count one thing the caller's workspace did.

    Args:
        auth_data: What :func:`app.auth.validate_authentication` returned: a person's session or an API key.
        action: One of :data:`ACTIONS`.
    """
    try:
        activity_days.record(auth_data.get("tenant_id"), action)
    except Exception:  # counting must never fail a request
        logger.debug("workspace activity not recorded", exc_info=True)


def flush_activity_days(database: Any, buffer: Optional[ActivityDays] = None) -> int:
    """Add the buffered counts to their rows, in one statement.

    Best effort: a failure is logged and the batch is kept for the next flush. A workspace deleted in the
    meantime is skipped.

    Returns:
        How many rows were written.
    """
    target = buffer if buffer is not None else activity_days
    batch = target.drain()
    if not batch:
        return 0
    try:
        columns = list(zip(*batch))
        return int(database._execute_write(_ADD, tuple(list(column) for column in columns)) or 0)
    except Exception as exc:  # accounting must never raise
        logger.warning("Failed to flush workspace activity (%d row(s)): %s", len(batch), exc)
        target.restore(batch)
        return 0


async def activity_flush_loop() -> None:
    """Write this process's buffered counts every :data:`FLUSH_SECONDS`.

    An idle pass touches neither a thread nor the database. The buffer is this process's own, so the loop
    runs wherever HTTP is served (``app.process_role.HTTP_BUFFER_TASKS``) and is not a scheduled job.
    """
    import asyncio

    from .sweep_runtime import sweep_database, sweep_tick

    sweep_db = sweep_database()
    while True:
        await asyncio.sleep(FLUSH_SECONDS)
        if not len(activity_days):
            continue
        try:

            def _flush() -> int:
                with sweep_tick(sweep_db) as thread_db:
                    return flush_activity_days(thread_db)

            await asyncio.to_thread(_flush)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("workspace activity flush")
