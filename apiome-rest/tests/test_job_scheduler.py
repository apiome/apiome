"""The scheduler: seeding, leadership, due slots, missed and overlapping slots (JOB-1.4, #7902).

Most tests run the scheduler on an in-memory schedule store and :class:`InMemoryJobQueue` with a
clock the test moves. The ``requires_db`` tests run :class:`PostgresScheduleStore` and the
PostgreSQL queue against a migrated database (``DATABASE_URL``, at least V496).
"""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from app.job_contract import JobState
from app.job_queue_memory import InMemoryJobQueue
from app.job_scheduler import (
    DueSchedule,
    JobScheduler,
    PostgresScheduleStore,
    TickResult,
    scheduler_loop,
    scheduler_status,
)
from app.scheduled_jobs import MISSED_RUN_ONCE, SCHEDULED_JOBS, ScheduledJob


class Clock:
    """A clock the test moves."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def forward(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class Table:
    """The schedule rows and the leader lock two in-memory stores share."""

    def __init__(self) -> None:
        self.rows: Dict[str, Dict[str, Any]] = {}
        self.leader: Optional[str] = None


class MemoryStore:
    """A :class:`app.job_scheduler.ScheduleStore` on a :class:`Table`."""

    def __init__(self, table: Table, clock: Clock, owner: str = "a", honour_lock: bool = True) -> None:
        self.table = table
        self.clock = clock
        self.owner = owner
        self.honour_lock = honour_lock
        self.stale_due: Optional[List[DueSchedule]] = None

    def try_lock(self) -> bool:
        if not self.honour_lock:
            return True
        if self.table.leader in (None, self.owner):
            self.table.leader = self.owner
            return True
        return False

    def unlock(self) -> None:
        if self.table.leader == self.owner:
            self.table.leader = None

    def seed(self, name: str, interval_seconds: float, first_delay_seconds: float, enabled: bool) -> bool:
        if name in self.table.rows:
            return False
        self.table.rows[name] = {
            "interval": interval_seconds,
            "cron": None,
            "next": self.clock() + timedelta(seconds=first_delay_seconds),
            "last": None,
            "enabled": enabled,
        }
        return True

    def due(self, names, limit: int) -> List[DueSchedule]:
        if self.stale_due is not None:
            due, self.stale_due = self.stale_due, None
            return due
        rows = [
            DueSchedule(name, row["next"], row["interval"])
            for name, row in self.table.rows.items()
            if name in names and row["enabled"] and row["next"] <= self.clock()
        ]
        return sorted(rows, key=lambda d: d.slot)[:limit]

    def advance(self, name: str, slot: datetime) -> bool:
        row = self.table.rows[name]
        if row["next"] != slot or row["interval"] is None:
            return False
        row["last"] = self.clock()
        row["next"] = self.clock() + timedelta(seconds=row["interval"])
        return True


def _job(name: str, interval: float = 60, **kw) -> ScheduledJob:
    """A scheduled job that does nothing, every ``interval`` seconds."""
    return ScheduledJob(name, f"test.{name}", lambda db: None, lambda _s: interval, f"test {name}", **kw)


def _scheduler(jobs, clock=None, table=None, owner="a", queue=None, honour_lock=True):
    """A scheduler with its store, queue and clock."""
    clock = clock or Clock()
    table = table or Table()
    queue = queue or InMemoryJobQueue(clock=clock)
    store = MemoryStore(table, clock, owner, honour_lock)
    return JobScheduler(store, queue, jobs=jobs, source=SimpleNamespace()), store, queue, clock


def _jobs_of(queue: InMemoryJobQueue) -> list:
    """Every job in the in-memory queue."""
    return list(queue._jobs.values())  # noqa: SLF001 - the test queue has no listing call


# ── Seeding ─────────────────────────────────────────────────────────────────────────────────


def test_sync_creates_each_row_once_and_keeps_an_operators_edit():
    scheduler, store, _, clock = _scheduler([_job("alpha", 60), _job("beta", 300)])
    assert scheduler.sync_schedules() == 2
    assert store.table.rows["alpha"]["next"] == clock() + timedelta(seconds=60)
    # An operator slows alpha down and turns beta off.
    store.table.rows["alpha"]["interval"] = 600
    store.table.rows["beta"]["enabled"] = False
    assert scheduler.sync_schedules() == 0
    assert store.table.rows["alpha"]["interval"] == 600
    assert store.table.rows["beta"]["enabled"] is False


def test_a_zero_interval_setting_seeds_the_row_disabled():
    scheduler, store, queue, clock = _scheduler([_job("off", 0, disabled_interval=120)])
    scheduler.sync_schedules()
    row = store.table.rows["off"]
    assert row["enabled"] is False and row["interval"] == 120
    clock.forward(10_000)
    assert scheduler.tick().enqueued == 0
    assert _jobs_of(queue) == []


def test_first_delay_sets_the_first_slot():
    scheduler, store, _, clock = _scheduler([_job("soon", 3600, first_delay=lambda _s: 20)])
    scheduler.sync_schedules()
    assert store.table.rows["soon"]["next"] == clock() + timedelta(seconds=20)


# ── Due slots ───────────────────────────────────────────────────────────────────────────────


def test_a_due_schedule_enqueues_one_job_and_moves_on():
    scheduler, store, queue, clock = _scheduler([_job("alpha", 60)])
    assert scheduler.tick() == TickResult(leader=True)  # nothing due yet
    clock.forward(61)
    result = scheduler.tick()
    assert (result.leader, result.enqueued, result.skipped) == (True, 1, 0)
    (job,) = _jobs_of(queue)
    assert job.kind == "test.alpha"
    assert job.state is JobState.QUEUED
    assert job.tenant_id is None
    assert job.max_attempts == 1
    assert job.payload["schedule"] == "alpha"
    assert store.table.rows["alpha"]["next"] == clock() + timedelta(seconds=60)
    assert store.table.rows["alpha"]["last"] == clock()
    # Not due again until the interval passes.
    assert scheduler.tick().enqueued == 0


def test_the_scheduler_runs_no_handler():
    called = []
    job = ScheduledJob("work", "test.work", lambda db: called.append(db), lambda _s: 10, "does work")
    scheduler, _, queue, clock = _scheduler([job])
    scheduler.tick()
    clock.forward(11)
    assert scheduler.tick().enqueued == 1
    assert called == []


def test_a_missed_stretch_is_caught_up_with_one_run():
    scheduler, store, queue, clock = _scheduler([_job("alpha", 60)])
    scheduler.tick()
    clock.forward(60 * 50)  # the scheduler was down for fifty slots
    assert scheduler.tick().enqueued == 1
    assert len(_jobs_of(queue)) == 1
    assert store.table.rows["alpha"]["next"] == clock() + timedelta(seconds=60)
    assert scheduler.tick().enqueued == 0
    assert all(job.missed == MISSED_RUN_ONCE for job in SCHEDULED_JOBS)


def test_a_slot_is_skipped_while_the_previous_job_is_unfinished():
    scheduler, store, queue, clock = _scheduler([_job("slow", 10)])
    scheduler.tick()
    clock.forward(11)
    assert scheduler.tick().enqueued == 1
    (first,) = _jobs_of(queue)
    # The job is still queued (no worker) when the next slot comes due: skipped, rhythm kept.
    clock.forward(11)
    result = scheduler.tick()
    assert (result.enqueued, result.skipped) == (0, 1)
    assert len(_jobs_of(queue)) == 1
    # Still running: skipped again.
    (claimed,) = queue.claim("w1", [scheduler._jobs["slow"].kind], limit=1)  # noqa: SLF001
    clock.forward(11)
    assert scheduler.tick().skipped == 1
    # Finished: the next slot enqueues again.
    queue.complete(claimed, {"count": 0})
    clock.forward(11)
    assert scheduler.tick().enqueued == 1
    assert len(_jobs_of(queue)) == 2
    assert first.id in {job.id for job in _jobs_of(queue)}


def test_unknown_and_cron_rows_are_left_alone():
    scheduler, store, queue, clock = _scheduler([_job("alpha", 60)])
    scheduler.tick()
    past = clock() - timedelta(seconds=5)
    row = {"next": past, "last": None, "enabled": True}
    store.table.rows["from_a_newer_release"] = {**row, "interval": 60, "cron": None}
    store.table.rows["nightly"] = {**row, "interval": None, "cron": "0 2 * * *"}
    scheduler._jobs["nightly"] = _job("nightly")  # noqa: SLF001 - a known name with a cron row
    result = scheduler.tick()
    assert result.enqueued == 0
    assert store.table.rows["from_a_newer_release"]["next"] == past
    assert store.table.rows["nightly"]["next"] == past
    assert _jobs_of(queue) == []


def test_rows_of_another_release_never_crowd_out_the_known_ones():
    scheduler, store, queue, clock = _scheduler([_job("alpha", 60)])
    scheduler.tick()
    long_ago = clock() - timedelta(days=30)
    for i in range(500):  # more overdue than alpha, and more of them than one batch
        store.table.rows[f"unknown_{i}"] = {
            "interval": 60,
            "cron": None,
            "next": long_ago,
            "last": None,
            "enabled": True,
        }
    clock.forward(61)
    assert scheduler.tick().enqueued == 1


def test_a_disabled_row_is_never_due():
    scheduler, store, queue, clock = _scheduler([_job("alpha", 60)])
    scheduler.tick()
    store.table.rows["alpha"]["enabled"] = False
    clock.forward(600)
    assert scheduler.tick().enqueued == 0


def test_each_pass_applies_the_stuck_job_rule():
    scheduler, _, queue, clock = _scheduler([_job("alpha", 60, lease_seconds=30)])
    scheduler.tick()
    clock.forward(61)
    scheduler.tick()
    (claimed,) = queue.claim("w1", [scheduler._jobs["alpha"].kind], limit=1)  # noqa: SLF001
    clock.forward(31)  # the worker died; its lease ran out
    assert scheduler.tick().recovered == 1
    job = queue.get(claimed.id)
    # One attempt only: the job ends as failed and the next slot is the retry.
    assert job.state is JobState.FAILED
    assert job.last_error == "lease expired"
    clock.forward(61)
    assert scheduler.tick().enqueued == 1


# ── One active scheduler ────────────────────────────────────────────────────────────────────


def test_two_schedulers_started_together_enqueue_each_tick_once():
    clock, table = Clock(), Table()
    queue = InMemoryJobQueue(clock=clock)
    jobs = [_job("alpha", 60), _job("beta", 60)]
    first, _, _, _ = _scheduler(jobs, clock, table, "a", queue)
    second, _, _, _ = _scheduler(jobs, clock, table, "b", queue)
    assert first.tick().leader is True
    assert second.tick().leader is False
    for _ in range(5):
        clock.forward(61)
        results = [first.tick(), second.tick()]
        assert [r.leader for r in results] == [True, False]
        assert sum(r.enqueued for r in results) == 2
        for job in _jobs_of(queue):
            if job.state is JobState.QUEUED:
                (claimed,) = queue.claim("w", [j.kind for j in jobs if j.kind_name == job.kind], limit=1)
                queue.complete(claimed)
    assert len(_jobs_of(queue)) == 10  # five ticks × two schedules, never doubled


def test_a_standby_takes_over_when_the_leader_stops():
    clock, table = Clock(), Table()
    queue = InMemoryJobQueue(clock=clock)
    jobs = [_job("alpha", 60)]
    first, _, _, _ = _scheduler(jobs, clock, table, "a", queue)
    second, _, _, _ = _scheduler(jobs, clock, table, "b", queue)
    first.tick()
    assert second.tick().leader is False
    assert scheduler_status()["leader"] is False
    first.close()
    clock.forward(61)
    result = second.tick()
    assert (result.leader, result.enqueued) == (True, 1)
    assert scheduler_status()["leader"] is True
    second.close()
    assert scheduler_status()["leader"] is False


def test_overlapping_passes_without_the_lock_still_enqueue_a_slot_once():
    # The lock is the first guard; the slot key and the guarded update are the second.
    clock, table = Clock(), Table()
    queue = InMemoryJobQueue(clock=clock)
    jobs = [_job("alpha", 60)]
    first, store_a, _, _ = _scheduler(jobs, clock, table, "a", queue, honour_lock=False)
    second, store_b, _, _ = _scheduler(jobs, clock, table, "b", queue, honour_lock=False)
    first.tick()
    clock.forward(61)
    stale = store_b.due(["alpha"], 10)  # both read the same due row
    assert first.tick().enqueued == 1
    moved_to = table.rows["alpha"]["next"]
    store_b.stale_due = stale
    assert second.tick().enqueued == 0
    assert len(_jobs_of(queue)) == 1
    assert table.rows["alpha"]["next"] == moved_to


# ── The loop ────────────────────────────────────────────────────────────────────────────────


def test_the_loop_passes_until_cancelled_then_gives_the_lock_up():
    scheduler, store, queue, clock = _scheduler([_job("alpha", 1)])

    async def run() -> None:
        task = asyncio.create_task(scheduler_loop(scheduler, poll_seconds=0.05, standby_seconds=0.05))
        await asyncio.sleep(0.15)
        assert store.table.leader == "a"
        clock.forward(2)
        await asyncio.sleep(0.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert len(_jobs_of(queue)) == 1
    assert store.table.leader is None


def test_the_loop_survives_a_failing_pass():
    scheduler, store, queue, clock = _scheduler([_job("alpha", 1)])
    calls = {"n": 0}
    real_due = store.due

    def flaky(names, limit):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database went away")
        return real_due(names, limit)

    store.due = flaky

    async def run() -> None:
        task = asyncio.create_task(scheduler_loop(scheduler, poll_seconds=0.05, standby_seconds=0.05))
        await asyncio.sleep(0.1)
        clock.forward(2)
        await asyncio.sleep(0.2)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())
    assert calls["n"] >= 2
    assert len(_jobs_of(queue)) == 1


# ── PostgreSQL ──────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def pg():
    """Two separate database handles on a migrated database, and names to clean up."""
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("scheduler PostgreSQL tests need DATABASE_URL")
    from app.database import Database

    first, second = Database(), Database()
    exists = first.execute_query("SELECT to_regclass('apiome.job_schedule') AS t")
    if not exists or exists[0]["t"] is None:
        first.close()
        pytest.skip("apiome.job_schedule is missing (migrate to V496)")
    tag = uuid.uuid4().hex[:10]
    lock_key = f"apiome-job-scheduler-test-{tag}"
    try:
        yield SimpleNamespace(first=first, second=second, tag=tag, lock_key=lock_key)
    finally:
        for handle in (first, second):
            try:
                handle.execute_query("SELECT pg_advisory_unlock_all()")
            except Exception:
                pass
        first.execute_query("DELETE FROM apiome.job_schedule WHERE name LIKE %s RETURNING name", (f"t_{tag}_%",))
        first.execute_query("DELETE FROM apiome.job WHERE kind LIKE %s RETURNING id", (f"test.t_{tag}_%",))
        first.close()
        second.close()


@pytest.mark.requires_db
def test_pg_two_schedulers_enqueue_each_slot_once_and_the_standby_takes_over(pg):
    from app.job_queue_pg import PostgresJobQueue

    jobs = [_job(f"t_{pg.tag}_a", 3600), _job(f"t_{pg.tag}_b", 3600)]
    names = [job.name for job in jobs]

    # Only the rows a scheduler knows are read, so other rows of a shared database stay untouched.
    store_a = PostgresScheduleStore(pg.first, lock_key=pg.lock_key)
    store_b = PostgresScheduleStore(pg.second, lock_key=pg.lock_key)
    first = JobScheduler(store_a, PostgresJobQueue(pg.first.connect), jobs=jobs, source=SimpleNamespace())
    second = JobScheduler(store_b, PostgresJobQueue(pg.second.connect), jobs=jobs, source=SimpleNamespace())

    assert first.tick().leader is True
    assert second.tick().leader is False  # the session lock is held by the first handle
    assert first.tick().leader is True  # and stays held from pass to pass

    def make_due() -> None:
        pg.first.execute_query(
            "UPDATE apiome.job_schedule SET next_run_at = now() - interval '5 minutes' "
            "WHERE name = ANY(%s) RETURNING name",
            (names,),
        )

    def job_count() -> int:
        return pg.first.execute_query(
            "SELECT count(*) AS n FROM apiome.job WHERE kind = ANY(%s)", ([job.kind_name for job in jobs],)
        )[0]["n"]

    make_due()
    results = [first.tick(), second.tick()]
    assert sum(r.enqueued for r in results) == 2
    assert job_count() == 2
    rows = pg.first.execute_query(
        "SELECT name, next_run_at > now() + interval '59 minutes' AS moved, last_run_at IS NOT NULL AS ran "
        "FROM apiome.job_schedule WHERE name = ANY(%s)",
        (names,),
    )
    assert all(r["moved"] and r["ran"] for r in rows) and len(rows) == 2

    # The previous jobs are still queued: a due slot is skipped, not doubled.
    make_due()
    assert first.tick().skipped == 2
    assert job_count() == 2

    # The leader stops; the standby takes the lock and enqueues the next slot.
    first.close()
    make_due()
    result = second.tick()
    assert result.leader is True
    assert result.enqueued == 2
    assert job_count() == 4
    second.close()


@pytest.mark.requires_db
def test_pg_seed_never_changes_an_existing_row(pg):
    name = f"t_{pg.tag}_seed"
    store = PostgresScheduleStore(pg.first, lock_key=pg.lock_key)
    assert store.seed(name, 60, 20, True) is True
    pg.first.execute_query(
        "UPDATE apiome.job_schedule SET run_interval = interval '10 minutes', enabled = false "
        "WHERE name = %s RETURNING name",
        (name,),
    )
    assert store.seed(name, 60, 20, True) is False
    row = pg.first.execute_query(
        "SELECT EXTRACT(EPOCH FROM run_interval)::int AS secs, enabled FROM apiome.job_schedule WHERE name = %s",
        (name,),
    )[0]
    assert (row["secs"], row["enabled"]) == (600, False)
