"""The scheduler: decide which schedules are due and enqueue one job for each (JOB-1.4, #7902).

The scheduler does **no work itself**. Each pass it reads the enabled rows of
``apiome.job_schedule`` whose ``next_run_at`` has passed, enqueues one job per row on the shared job
queue (:mod:`app.job_contract`), and moves ``next_run_at`` on. A worker's runner
(:mod:`app.job_runner`) claims and runs the jobs.

**One active scheduler.** A scheduler works only while it holds a PostgreSQL session advisory lock
(:data:`LEADER_LOCK_KEY`) on its own connection. A second scheduler is a standby: it retries the
lock every ``APIOME_JOB_SCHEDULER_STANDBY_SECONDS`` and takes over when the holder's session ends
(the process stopped, or lost its connection).

**A slot is enqueued once.** The job's idempotency key is built from the schedule name and the slot
(the row's ``next_run_at``), and the row is moved on only where ``next_run_at`` still equals that
slot. So if two schedulers ever did pass at once — or one stopped between the enqueue and the
update — the slot still produces one job.

**Missed and overlapping slots** (:data:`app.scheduled_jobs.MISSED_RUN_ONCE`). The next slot is
always ``now + interval``, counted from the pass that handled the row: after downtime a schedule
runs once, not once per slot it missed. A slot that comes due while the schedule's previous job is
still queued or running is skipped, so a slow sweep or a stopped worker never builds a backlog.

**Schedule rows.** :meth:`JobScheduler.sync_schedules` inserts a row for every
:class:`~app.scheduled_jobs.ScheduledJob` that has none, with the interval the settings give. It
never changes a row that exists: after the first start the row is where an operator changes an
interval or turns a schedule off. Rows whose name this release does not know are never read (a
newer release's schedule), and rows with a ``cron_expression`` are left alone: this scheduler runs
interval schedules only.

Each pass also applies the stuck-job rule (``recover_expired_leases``), so a job whose worker died
ends instead of staying ``running``.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Protocol, Sequence

from .config import settings
from .job_contract import TERMINAL_STATES, Job, JobQueue, NewJob, idempotency_key
from .scheduled_jobs import ScheduledJob, scheduled_jobs_in_service

__all__ = [
    "DueSchedule",
    "JobScheduler",
    "LEADER_LOCK_KEY",
    "PostgresScheduleStore",
    "ScheduleStore",
    "TickResult",
    "build_scheduler",
    "scheduler_loop",
    "scheduler_status",
]

log = logging.getLogger(__name__)

#: Name hashed into the session advisory lock every scheduler contends for.
LEADER_LOCK_KEY = "apiome-job-scheduler"

#: Most due rows one pass handles; the rest are due again on the next pass.
DUE_BATCH = 200


@dataclass(frozen=True)
class DueSchedule:
    """A schedule row that is due.

    Attributes:
        name: The row's name.
        slot: Its ``next_run_at``: the slot being enqueued.
        interval_seconds: Its ``run_interval`` in seconds; ``None`` for a cron row.
    """

    name: str
    slot: datetime
    interval_seconds: Optional[float]


@dataclass(frozen=True)
class TickResult:
    """What one scheduler pass did.

    Attributes:
        leader: This scheduler held the lock (a standby does nothing else).
        enqueued: Jobs created.
        skipped: Slots passed over because the schedule's previous job had not finished.
        recovered: Jobs the stuck-job rule ended or put back.
    """

    leader: bool
    enqueued: int = 0
    skipped: int = 0
    recovered: int = 0


class ScheduleStore(Protocol):
    """The schedule table as the scheduler uses it (PostgreSQL in production, a dict in tests)."""

    def try_lock(self) -> bool:
        """Take, or confirm this store still holds, the leader lock."""
        ...

    def unlock(self) -> None:
        """Give the leader lock up (shutdown)."""
        ...

    def seed(self, name: str, interval_seconds: float, first_delay_seconds: float, enabled: bool) -> bool:
        """Insert the row ``name`` unless it exists; return whether it was inserted."""
        ...

    def due(self, names: Sequence[str], limit: int) -> List[DueSchedule]:
        """The enabled rows among ``names`` whose ``next_run_at`` has passed, most overdue first.

        Only the named rows are read, so rows this release does not know — which it never moves
        on — cannot crowd the ones it does out of the batch.
        """
        ...

    def advance(self, name: str, slot: datetime) -> bool:
        """Move ``name`` on from ``slot`` to now + its interval; ``False`` when it already moved."""
        ...


class PostgresScheduleStore:
    """:class:`ScheduleStore` on ``apiome.job_schedule``.

    Args:
        db: A dedicated :class:`~app.database.Database` handle used from **one thread** — the
            advisory lock lives on that thread's connection, so the handle must not be shared and
            its connections must not be released between passes.
        lock_key: The advisory lock's name.
    """

    def __init__(self, db: Any, *, lock_key: str = LEADER_LOCK_KEY) -> None:
        self._db = db
        self._lock_key = lock_key
        self._lock_conn: Any = None

    def try_lock(self) -> bool:
        """See :meth:`ScheduleStore.try_lock`.

        The lock is a session lock, so it is held for as long as the connection that took it lives.
        When the handle hands out a different connection (the old one died), the lock went with it
        and is asked for again.
        """
        conn = self._db.connect()
        if self._lock_conn is conn and not getattr(conn, "closed", False):
            return True
        self._lock_conn = None
        rows = self._db.execute_query("SELECT pg_try_advisory_lock(hashtext(%s)) AS locked", (self._lock_key,))
        if rows and rows[0].get("locked"):
            self._lock_conn = self._db.connect()
            return True
        return False

    def unlock(self) -> None:
        """See :meth:`ScheduleStore.unlock`."""
        if self._lock_conn is None:
            return
        self._lock_conn = None
        self._db.execute_query("SELECT pg_advisory_unlock(hashtext(%s)) AS unlocked", (self._lock_key,))

    def seed(self, name: str, interval_seconds: float, first_delay_seconds: float, enabled: bool) -> bool:
        """See :meth:`ScheduleStore.seed`."""
        rows = self._db.execute_query(
            """
            INSERT INTO apiome.job_schedule (name, run_interval, next_run_at, enabled)
            VALUES (%s, make_interval(secs => %s), now() + make_interval(secs => %s), %s)
            ON CONFLICT (name) DO NOTHING
            RETURNING name
            """,
            (name, float(interval_seconds), float(first_delay_seconds), bool(enabled)),
        )
        return bool(rows)

    def due(self, names: Sequence[str], limit: int) -> List[DueSchedule]:
        """See :meth:`ScheduleStore.due`."""
        if not names:
            return []
        rows = self._db.execute_query(
            """
            SELECT name, next_run_at, EXTRACT(EPOCH FROM run_interval)::float8 AS interval_seconds
            FROM apiome.job_schedule
            WHERE enabled AND next_run_at <= now() AND name = ANY(%s)
            ORDER BY next_run_at
            LIMIT %s
            """,
            (list(names), max(1, int(limit))),
        )
        return [
            DueSchedule(
                name=str(r["name"]),
                slot=r["next_run_at"],
                interval_seconds=None if r.get("interval_seconds") is None else float(r["interval_seconds"]),
            )
            for r in rows
        ]

    def advance(self, name: str, slot: datetime) -> bool:
        """See :meth:`ScheduleStore.advance`."""
        rows = self._db.execute_query(
            """
            UPDATE apiome.job_schedule
            SET last_run_at = now(), next_run_at = now() + run_interval, updated_at = now()
            WHERE name = %s AND next_run_at = %s AND run_interval IS NOT NULL
            RETURNING name
            """,
            (name, slot),
        )
        return bool(rows)


_status_lock = threading.Lock()
_status: Dict[str, Any] = {"leader": False, "last_tick_at": None, "enqueued_total": 0, "skipped_total": 0}


def scheduler_status() -> Dict[str, Any]:
    """This process's scheduler state, for the role's ``/status`` and ``/metrics``.

    Returns:
        ``leader`` (holds the lock), ``last_tick_at`` (``time.time()`` of the last pass, or
        ``None``), ``enqueued_total`` and ``skipped_total`` since start.
    """
    with _status_lock:
        return dict(_status)


def _record(result: Optional[TickResult]) -> None:
    """Fold one pass into :func:`scheduler_status` (``None`` resets it at shutdown)."""
    with _status_lock:
        if result is None:
            _status.update(leader=False, last_tick_at=None, enqueued_total=0, skipped_total=0)
            return
        _status["leader"] = result.leader
        _status["last_tick_at"] = time.time()
        _status["enqueued_total"] += result.enqueued
        _status["skipped_total"] += result.skipped


class JobScheduler:
    """Enqueues the due schedules. Call every method from one thread.

    Args:
        store: The schedule table.
        queue: The job queue to enqueue on.
        jobs: The scheduled jobs to run; every one this server runs when left out
            (:func:`app.scheduled_jobs.scheduled_jobs_in_service`).
        source: The settings object the default intervals are read from.
    """

    def __init__(
        self,
        store: ScheduleStore,
        queue: JobQueue,
        *,
        jobs: Optional[Sequence[ScheduledJob]] = None,
        source: Any = None,
    ) -> None:
        self._store = store
        self._queue = queue
        self._source = source if source is not None else settings
        if jobs is None:
            # Every scheduled job this server runs: a switched-off feature's sweep is left out.
            jobs = scheduled_jobs_in_service(self._source)
        self._jobs: Dict[str, ScheduledJob] = {job.name: job for job in jobs}
        self._seeded = False
        # Schedule name → id of the job its last slot produced (the overlap rule).
        self._last_job: Dict[str, str] = {}
        self._warned: set = set()

    def sync_schedules(self) -> int:
        """Insert a schedule row for every scheduled job that has none.

        Returns:
            How many rows were inserted. Existing rows are never changed.
        """
        created = 0
        for job in self._jobs.values():
            inserted = self._store.seed(
                job.name,
                job.default_interval_seconds(self._source),
                job.first_delay_seconds(self._source),
                job.default_enabled(self._source),
            )
            created += 1 if inserted else 0
        if created:
            log.info("job scheduler: created %d schedule row(s)", created)
        self._seeded = True
        return created

    def _unfinished(self, name: str) -> bool:
        """Whether the job the schedule's last slot produced is still queued or running."""
        job_id = self._last_job.get(name)
        if job_id is None:
            return False
        job = self._queue.get(job_id)
        if job is None or job.state in TERMINAL_STATES:
            self._last_job.pop(name, None)
            return False
        return True

    def _warn_once(self, name: str, message: str) -> None:
        """Log ``message`` for the row ``name`` the first time only."""
        if name not in self._warned:
            self._warned.add(name)
            log.warning("job scheduler: schedule %r %s", name, message)

    def run_due(self) -> TickResult:
        """Enqueue one job for every due schedule and move each on.

        Returns:
            The pass's counts (``leader`` is ``True``; the caller checked the lock).
        """
        enqueued: List[Job] = []
        skipped = 0
        for due in self._store.due(list(self._jobs), DUE_BATCH):
            job = self._jobs.get(due.name)
            if job is None:  # a store that returned a row it was not asked for
                continue
            if due.interval_seconds is None:
                self._warn_once(due.name, "has a cron expression; only interval schedules run")
                continue
            if self._unfinished(due.name):
                # The overlap rule: pass the slot over, keep the rhythm.
                if self._store.advance(due.name, due.slot):
                    skipped += 1
                continue
            kind = job.kind
            created_job, created = self._queue.enqueue(
                NewJob(
                    kind=kind.name,
                    idempotency_key=idempotency_key(kind.name, due.name, due.slot.isoformat()),
                    payload={"schedule": due.name, "slot": due.slot.isoformat()},
                ),
                kind,
            )
            self._last_job[due.name] = created_job.id
            self._store.advance(due.name, due.slot)
            if created:
                enqueued.append(created_job)
        return TickResult(leader=True, enqueued=len(enqueued), skipped=skipped)

    def tick(self) -> TickResult:
        """One pass: take or keep the lock, seed the rows once, enqueue what is due.

        Returns:
            What the pass did; ``leader=False`` when another scheduler holds the lock.
        """
        if not self._store.try_lock():
            result = TickResult(leader=False)
            _record(result)
            return result
        if not self._seeded:
            self.sync_schedules()
        result = self.run_due()
        recovered = int(self._queue.recover_expired_leases() or 0)
        result = TickResult(leader=True, enqueued=result.enqueued, skipped=result.skipped, recovered=recovered)
        _record(result)
        return result

    def close(self) -> None:
        """Give the lock up so a standby takes over at once."""
        try:
            self._store.unlock()
        finally:
            _record(None)


def build_scheduler() -> "tuple[JobScheduler, Any]":
    """The scheduler on its own database handle.

    Returns:
        The scheduler and its handle (closed with the other sweep handles at shutdown).
    """
    from .job_queue_pg import PostgresJobQueue
    from .sweep_runtime import sweep_database

    handle = sweep_database()
    return JobScheduler(PostgresScheduleStore(handle), PostgresJobQueue(handle.connect)), handle


async def scheduler_loop(
    scheduler: Optional[JobScheduler] = None,
    *,
    poll_seconds: Optional[float] = None,
    standby_seconds: Optional[float] = None,
) -> None:
    """Run scheduler passes until cancelled.

    Every pass runs on **one** dedicated thread, so the handle's connection — and the leader lock
    on it — is the same from pass to pass. On cancellation the lock is given up before the loop
    ends.

    Args:
        scheduler: The scheduler (tests pass one on an in-memory store); built when ``None``.
        poll_seconds: Pause between passes while leader (``APIOME_JOB_SCHEDULER_POLL_SECONDS``).
        standby_seconds: Pause between lock attempts while standby
            (``APIOME_JOB_SCHEDULER_STANDBY_SECONDS``).
    """
    if scheduler is None:
        scheduler, _ = build_scheduler()
    poll = max(0.05, float(settings.job_scheduler_poll_seconds if poll_seconds is None else poll_seconds))
    standby = max(0.05, float(settings.job_scheduler_standby_seconds if standby_seconds is None else standby_seconds))
    loop = asyncio.get_running_loop()
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="apiome-scheduler")
    was_leader: Optional[bool] = None
    try:
        while True:
            leader = False
            try:
                leader = (await loop.run_in_executor(executor, scheduler.tick)).leader
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("job scheduler pass")
            if leader != was_leader:
                log.info("job scheduler: %s", "active" if leader else "standby")
                was_leader = leader
            await asyncio.sleep(poll if leader else standby)
    finally:
        # A pass still on the thread finishes first (one worker thread), then the lock goes.
        try:
            await asyncio.shield(loop.run_in_executor(executor, scheduler.close))
        except (Exception, asyncio.CancelledError):
            pass  # shutdown: the session's end frees the lock anyway
        executor.shutdown(wait=False)
