"""The worker's wake-up: ``LISTEN`` for queued jobs (JOB-1.5, #7903).

The job table's insert trigger sends ``NOTIFY apiome_jobs, '<kind>'`` once per kind a statement
queued (JOB-1.2). A :class:`JobListener` keeps one connection of its own listening on that channel
and calls the runner back with each kind, so a new job is claimed at once instead of at the next
scan.

A notification is only a hint. It is not sent for a retry coming due or a job handed back, and one
can be lost while the connection is down — the runner's slow scan
(``APIOME_JOB_RUNNER_POLL_SECONDS``) finds those. When the connection fails the listener closes
it, waits and connects again; until then the worker runs on the scan alone.

The listener's connection is outside the database handle's pool: one more connection per worker
on top of ``DB_POOL_MAX_IN_USE``.
"""

from __future__ import annotations

import asyncio
import logging
import select
import threading
from typing import Any, Callable, Optional

from .job_contract import NOTIFY_CHANNEL

__all__ = ["JobListener", "open_listen_connection"]

log = logging.getLogger(__name__)

#: Longest the listener's thread waits on the socket before it checks whether to stop, in seconds.
_WAIT_SECONDS = 1.0


def open_listen_connection() -> Any:
    """A new PostgreSQL connection for ``LISTEN``, outside the pool, with the service's options."""
    from .database import Database

    return Database._open_connection()


def _socket_ready(conn: Any, timeout: float) -> bool:
    """Whether ``conn``'s socket has something to read within ``timeout`` seconds."""
    return bool(select.select([conn], [], [], timeout)[0])


class JobListener:
    """Listens for queued jobs on a thread and reports each notification to the event loop.

    Args:
        connect: Opens the listening connection (:func:`open_listen_connection`).
        channel: The channel; a plain identifier (:data:`app.job_contract.NOTIFY_CHANNEL`).
        retry_seconds: Pause before connecting again after a failure.
        wait: ``(connection, timeout) -> bool``: whether the connection has input (tests replace it).

    Raises:
        ValueError: ``channel`` is not a plain identifier (it is written into the statement).
    """

    def __init__(
        self,
        connect: Callable[[], Any] = open_listen_connection,
        *,
        channel: str = NOTIFY_CHANNEL,
        retry_seconds: float = 5.0,
        wait: Callable[[Any, float], bool] = _socket_ready,
    ) -> None:
        if not str(channel).isidentifier():
            raise ValueError(f"not a channel name: {channel!r}")
        self._connect = connect
        self._channel = channel
        self._retry = max(0.01, float(retry_seconds))
        self._wait = wait
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._listening = False

    @property
    def listening(self) -> bool:
        """Whether the connection is up and listening right now."""
        return self._listening

    def start(self, on_notify: Callable[[str], Any], loop: Optional[asyncio.AbstractEventLoop] = None) -> None:
        """Start listening. Call it from the event loop the callback belongs to.

        Args:
            on_notify: Called on the event loop with the notification's payload (the job kind).
            loop: The event loop; the running one when ``None``.
        """
        if self._thread is not None:
            return
        loop = loop or asyncio.get_running_loop()
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, args=(loop, on_notify), name="apiome-job-listener", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        """Stop listening and close the connection. Blocks up to ``timeout`` seconds."""
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout)

    def _run(self, loop: asyncio.AbstractEventLoop, on_notify: Callable[[str], Any]) -> None:
        """The thread: connect, listen, pass notifications on; reconnect after a failure."""
        while not self._stop.is_set():
            conn = None
            try:
                conn = self._connect()
                conn.autocommit = True
                with conn.cursor() as cursor:
                    cursor.execute(f"LISTEN {self._channel}")
                self._listening = True
                log.info("job listener: listening on %s", self._channel)
                # A job queued while the connection was down sent its notification to no one.
                self._deliver(loop, on_notify, "")
                while not self._stop.is_set():
                    if not self._wait(conn, _WAIT_SECONDS):
                        continue
                    conn.poll()
                    while conn.notifies:
                        self._deliver(loop, on_notify, str(conn.notifies.pop(0).payload or ""))
            except Exception:  # noqa: BLE001 - any failure means: reconnect
                if not self._stop.is_set():
                    log.warning("job listener: connection lost; the slow scan carries on", exc_info=True)
            finally:
                self._listening = False
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:  # noqa: BLE001
                        pass
            self._stop.wait(self._retry)

    @staticmethod
    def _deliver(loop: asyncio.AbstractEventLoop, on_notify: Callable[[str], Any], kind: str) -> None:
        """Hand one notification to the event loop; a closed loop means the worker is stopping."""
        try:
            loop.call_soon_threadsafe(on_notify, kind)
        except RuntimeError:
            pass
