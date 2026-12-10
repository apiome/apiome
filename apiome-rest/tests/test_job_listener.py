"""The worker's wake-up listener: LISTEN, pass notifications on, reconnect (JOB-1.5, #7903)."""

from __future__ import annotations

import asyncio
import os
import threading
import uuid
from types import SimpleNamespace
from typing import List

import pytest

from app.job_listener import JobListener


class _Cursor:
    def __init__(self, conn: "_Connection") -> None:
        self._conn = conn

    def __enter__(self) -> "_Cursor":
        return self

    def __exit__(self, *exc) -> None:
        return None

    def execute(self, sql: str) -> None:
        self._conn.statements.append(sql)


class _Connection:
    """A connection that hands out queued notifications, then fails or idles."""

    def __init__(self, kinds: List[str], fail_after: bool = False) -> None:
        self.pending = list(kinds)
        self.fail_after = fail_after
        self.notifies: list = []
        self.statements: List[str] = []
        self.autocommit = False
        self.closed = False

    def cursor(self) -> _Cursor:
        return _Cursor(self)

    def poll(self) -> None:
        if self.pending:
            self.notifies.append(SimpleNamespace(payload=self.pending.pop(0)))
        elif self.fail_after:
            raise OSError("server closed the connection")

    def close(self) -> None:
        self.closed = True


def _wait(conn: _Connection, timeout: float) -> bool:
    """Input is ready while the connection has something to say; otherwise idle briefly."""
    if conn.pending or conn.fail_after:
        return True
    threading.Event().wait(0.01)
    return False


def test_notifications_reach_the_event_loop_with_their_kind():
    conn = _Connection(["export.build", "webhook.deliver"])
    listener = JobListener(lambda: conn, wait=_wait)
    seen: List[str] = []

    async def run() -> bool:
        listener.start(seen.append)
        await asyncio.sleep(0.2)
        listening = listener.listening
        listener.stop()
        return listening

    assert asyncio.run(run()) is True
    assert conn.autocommit is True
    assert conn.statements == ["LISTEN apiome_jobs"]
    # The empty first one means "look at everything": jobs queued before the listener was up.
    assert seen == ["", "export.build", "webhook.deliver"]
    assert conn.closed is True and listener.listening is False


def test_a_lost_connection_is_closed_and_opened_again():
    first = _Connection(["a.one"], fail_after=True)
    second = _Connection(["b.two"])
    opened = [first, second]
    listener = JobListener(lambda: opened.pop(0), retry_seconds=0.02, wait=_wait)
    seen: List[str] = []

    async def run() -> None:
        listener.start(seen.append)
        await asyncio.sleep(0.4)
        listener.stop()

    asyncio.run(run())
    assert first.closed is True
    assert seen == ["", "a.one", "", "b.two"]


def test_a_database_that_is_away_is_tried_again():
    attempts = []
    good = _Connection(["c.three"])

    def connect():
        attempts.append(1)
        if len(attempts) < 3:
            raise OSError("connection refused")
        return good

    listener = JobListener(connect, retry_seconds=0.02, wait=_wait)
    seen: List[str] = []

    async def run() -> None:
        listener.start(seen.append)
        await asyncio.sleep(0.4)
        listener.stop()

    asyncio.run(run())
    assert len(attempts) == 3
    assert seen == ["", "c.three"]


def test_the_channel_must_be_a_plain_identifier():
    with pytest.raises(ValueError, match="not a channel name"):
        JobListener(lambda: None, channel="jobs; DROP TABLE job")


@pytest.mark.requires_db
def test_a_real_notify_wakes_a_real_listener():
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("the PostgreSQL listener test needs DATABASE_URL")
    from app.database import db

    channel = f"apiome_jobs_test_{uuid.uuid4().hex[:8]}"
    listener = JobListener(channel=channel)
    seen: List[str] = []

    def notify(kind: str) -> None:
        conn = db.connect()
        with conn.cursor() as cursor:
            cursor.execute("SELECT pg_notify(%s, %s)", (channel, kind))
        conn.commit()

    async def run() -> None:
        listener.start(seen.append)
        for _ in range(100):
            if listener.listening:
                break
            await asyncio.sleep(0.05)
        await asyncio.to_thread(notify, "export.build")
        for _ in range(100):
            if "export.build" in seen:
                break
            await asyncio.sleep(0.05)
        listener.stop()

    try:
        asyncio.run(run())
    finally:
        db.release_connections()
    assert seen == ["", "export.build"]
