"""Job handling against a real, migrated PostgreSQL: crash, retry, idempotency, fairness, skew (JOB-1.11, #7909).

Every scenario runs the shipped code — :class:`app.job_queue_pg.PostgresJobQueue`, the worker's
:class:`app.job_runner.JobRunner`, the :class:`app.job_scheduler.JobScheduler` on
:class:`app.job_scheduler.PostgresScheduleStore`, and :func:`app.job_api.respond_after_wait` — on the
tables the migrations create (``apiome.job`` and ``apiome.job_schedule``, apiome-db V496). Nothing is
faked but the handlers, which record what they did.

The scenarios:

1. A worker process killed mid-job: the job completes exactly once from the user's point of view.
2. A duplicate submit with the same idempotency key: one job.
3. A handler that raises: retried with back-off, then failed with the error recorded.
4. A lease that runs out while the handler is still running: no double effect.
5. Two schedulers: one enqueue per due slot.
6. One tenant floods the queue: another tenant's job starts in the same claim pass.
7. An old worker meets a newer payload version: it leaves the job for a newer worker.
8. Submit-and-wait answers ``200`` or ``202`` correctly on both sides of the wait.

Rows are committed (the scenarios need several connections and a second process), so every test
uses job kinds and schedule names of its own (``test.jh_<tag>…``) and deletes them, and the tenants it
created, afterwards. Where a scenario needs time to pass (a lease to run out, a retry to come due)
it moves the row's timestamps instead of sleeping.

Needs ``DATABASE_URL`` on a database migrated to at least V496; skipped otherwise. CI sets
``APIOME_JOB_DB_TESTS_REQUIRED=1`` (``.github/workflows/apiome-rest-job-handling-db.yml``), which
turns the skip into a failure so the suite can never pass by not running.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

import pytest
from pydantic import BaseModel

from app.job_contract import (
    BackoffPolicy,
    ClaimedJob,
    JobKind,
    JobState,
    LeaseLostError,
    NewJob,
    idempotency_key,
)
from app.job_handlers import HandlerRegistry, JobContext, JobHandler
from app.job_pools import JobPool
from app.job_runner import JobRunner

pytestmark = pytest.mark.requires_db

#: Set to ``1`` to fail, rather than skip, when no migrated database is reachable (CI sets it).
REQUIRED_ENV = "APIOME_JOB_DB_TESTS_REQUIRED"

#: The ``apiome-rest`` directory: the working directory of the worker process scenario 1 kills.
REST_ROOT = Path(__file__).resolve().parents[1]


def _no_database(reason: str) -> None:
    """Skip the test, or fail it when :data:`REQUIRED_ENV` says the database must be there.

    Args:
        reason: What is missing.
    """
    if os.environ.get(REQUIRED_ENV) == "1":
        pytest.fail(f"{reason} ({REQUIRED_ENV}=1: the job handling suite must run, not skip)")
    pytest.skip(reason)


class Handle:
    """The database handle a runner gives each running job; these handlers never use it."""

    def release_connections(self, this_thread_only: bool = False) -> int:
        """Nothing to give back."""
        return 0


class Env:
    """One test's database handles, its names and the tenants it made; cleaned up by the fixture.

    Args:
        db: A :class:`app.database.Database` handle of the test's own.
        tag: A random tag every job kind and schedule name of the test carries.
    """

    def __init__(self, db: Any, tag: str) -> None:
        self.db = db
        self.tag = tag
        self.tenants: List[str] = []
        self.handles: List[Any] = [db]

    def kind_name(self, name: str) -> str:
        """A job kind name only this test uses."""
        return f"test.jh_{self.tag}_{name}"

    def schedule_name(self, name: str) -> str:
        """A schedule name only this test uses."""
        return f"jh_{self.tag}_{name}"

    def handle(self) -> Any:
        """A further :class:`app.database.Database` handle (its own connections), closed at teardown."""
        from app.database import Database

        handle = Database()
        self.handles.append(handle)
        return handle

    def queue(self, handle: Optional[Any] = None) -> Any:
        """A PostgreSQL queue on ``apiome.job`` over ``handle`` (a new handle when ``None``)."""
        from app.job_queue_pg import PostgresJobQueue

        return PostgresJobQueue((handle or self.handle()).connect)

    def tenant(self) -> str:
        """A new tenant (``apiome.job.tenant_id`` references ``apiome.tenants``); returns its id."""
        suffix = uuid.uuid4().hex[:10]
        row = self.db.execute_query(
            "INSERT INTO apiome.tenants (name, slug) VALUES (%s, %s) RETURNING id::text AS id",
            (f"job handling {suffix}", f"jh-{self.tag}-{suffix}"),
        )[0]
        self.tenants.append(row["id"])
        return row["id"]

    def row(self, job_id: str) -> Dict[str, Any]:
        """The job row, with the gap between ``retry_at`` and the last write in seconds."""
        return self.db.execute_query(
            """
            SELECT state, attempts, max_attempts, leased_by, last_error, result, finished_at,
                   EXTRACT(EPOCH FROM (retry_at - updated_at))::float8 AS retry_delay
            FROM apiome.job WHERE id = %s::uuid
            """,
            (job_id,),
        )[0]

    def count(self, kind: str) -> int:
        """How many job rows ``kind`` has."""
        return int(self.db.execute_query("SELECT count(*) AS n FROM apiome.job WHERE kind = %s", (kind,))[0]["n"])

    def expire_lease(self, job_id: str) -> None:
        """Let the running job's lease run out now (instead of waiting for it)."""
        self.db.execute_query(
            "UPDATE apiome.job SET leased_until = now() - interval '1 second' "
            "WHERE id = %s::uuid AND state = 'running' RETURNING id",
            (job_id,),
        )

    def make_due(self, job_id: str) -> None:
        """Bring a queued job's retry forward to now (instead of waiting out its back-off)."""
        self.db.execute_query(
            "UPDATE apiome.job SET retry_at = now() WHERE id = %s::uuid AND state = 'queued' RETURNING id",
            (job_id,),
        )


@pytest.fixture
def pg() -> Iterator[Env]:
    """A migrated database with ``apiome.job`` and ``apiome.job_schedule``, and a clean-up afterwards."""
    if not os.environ.get("DATABASE_URL"):
        _no_database("job handling tests need DATABASE_URL")
    from app.database import Database

    db = Database()
    tables = db.execute_query(
        "SELECT to_regclass('apiome.job') AS job, to_regclass('apiome.job_schedule') AS schedule"
    )[0]
    if tables["job"] is None or tables["schedule"] is None:
        db.close()
        _no_database("apiome.job is missing: migrate the database to V496 or later")
    env = Env(db, uuid.uuid4().hex[:10])
    try:
        yield env
    finally:
        from app.job_submit import set_job_queue

        set_job_queue(None)
        db.execute_query("DELETE FROM apiome.job WHERE kind LIKE %s RETURNING id", (f"test.jh_{env.tag}_%",))
        db.execute_query("DELETE FROM apiome.job_schedule WHERE name LIKE %s RETURNING name", (f"jh_{env.tag}_%",))
        if env.tenants:
            try:
                db.execute_query("DELETE FROM apiome.tenants WHERE id = ANY(%s::uuid[]) RETURNING id", (env.tenants,))
            except Exception:  # noqa: BLE001 - best effort: a stray test tenant does no harm
                pass
        for handle in env.handles:
            try:
                handle.execute_query("SELECT pg_advisory_unlock_all()")
                handle.release_connections()
                handle.close()
            except Exception:  # noqa: BLE001 - the connection may already be gone
                pass


# ── helpers ─────────────────────────────────────────────────────────────────────────────────


def _kind(name: str, *, attempts: int = 3, lease: int = 60, **kw: Any) -> JobKind:
    """A job kind with a fixed back-off (30 s, doubling, no jitter) so delays can be checked."""
    return JobKind(
        name,
        max_attempts=attempts,
        lease_seconds=lease,
        backoff=BackoffPolicy(base_seconds=30, factor=2, jitter=0),
        **kw,
    )


def _runner(env: Env, handlers: List[JobHandler], *, worker: str, pool: Optional[JobPool] = None) -> JobRunner:
    """A worker's runner on the real queue, with its own database handle for queue calls."""
    handle = env.handle()
    return JobRunner(
        env.queue(handle),
        handlers=HandlerRegistry(handlers),
        pools=[pool or JobPool("test", ("*",), 8, None)],
        worker_id=worker,
        handle_factory=Handle,
        release_queue_connection=lambda: handle.release_connections(this_thread_only=True),
    )


def _enqueue(queue: Any, kind: JobKind, key: str, *, tenant: Optional[str] = None, **kw: Any) -> Tuple[Any, bool]:
    """Enqueue one job of ``kind`` under ``key``."""
    return queue.enqueue(NewJob(kind.name, idempotency_key(kind.name, key), tenant_id=tenant, **kw), kind)


async def _run_and_settle(runner: JobRunner, *, recover: bool = False) -> int:
    """One claim pass (after the stuck-job rule when ``recover``), then wait for what it started."""
    if recover:
        await runner.recover()
    started = await runner.run_once()
    await runner.drain(10)
    return started


class Effects:
    """What handlers did, in order; thread-safe."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.items: List[Tuple[Any, ...]] = []

    def add(self, *item: Any) -> None:
        """Record one effect."""
        with self._lock:
            self.items.append(item)


# ── 1. a worker killed mid-job ──────────────────────────────────────────────────────────────

#: The worker scenario 1 kills: it claims one job of the kind in argv[1] (lease argv[2] seconds) as
#: worker argv[3], prints the job id and then "works" until it is killed.
_DOOMED_WORKER = """
import sys, time
from app.database import Database
from app.job_contract import JobKind
from app.job_queue_pg import PostgresJobQueue

kind = JobKind(sys.argv[1], lease_seconds=int(sys.argv[2]), max_attempts=3)
claimed = PostgresJobQueue(Database().connect).claim(sys.argv[3], [kind], limit=1)
print(claimed[0].id if claimed else "", flush=True)
time.sleep(600)
"""


def test_a_worker_killed_mid_job_leaves_a_job_that_completes_exactly_once(pg: Env) -> None:
    # A long lease, so it cannot run out on its own while the test looks; the test ends it.
    kind = _kind(pg.kind_name("crash"), lease=30)
    queue = pg.queue()
    job, created = _enqueue(queue, kind, "report-42", payload={"report": 42})
    assert created

    # A real worker process claims the job and is killed with SIGKILL while it holds it.
    doomed = subprocess.Popen(
        [sys.executable, "-c", _DOOMED_WORKER, kind.name, str(kind.lease_seconds), "w-doomed"],
        cwd=REST_ROOT,
        env={**os.environ, "PYTHONPATH": os.pathsep.join([str(REST_ROOT / "src"), os.environ.get("PYTHONPATH", "")])},
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert doomed.stdout is not None
        assert doomed.stdout.readline().strip() == job.id
    finally:
        doomed.kill()
        doomed.wait(timeout=30)
    held = pg.row(job.id)
    assert (held["state"], held["leased_by"], held["attempts"]) == ("running", "w-doomed", 1)

    # Nobody else may take it while the dead worker's lease lasts.
    effects = Effects()

    def handler(context: JobContext) -> Dict[str, Any]:
        effects.add(context.job_id, context.attempt)
        return {"report": context.payload["report"], "attempt": context.attempt}

    survivor = _runner(pg, [JobHandler(kind, handler)], worker="w-survivor")
    try:
        assert asyncio.run(_run_and_settle(survivor, recover=True)) == 0
        assert pg.row(job.id)["state"] == "running"

        # The lease runs out: the stuck-job rule hands the job to a live worker, which finishes it.
        pg.expire_lease(job.id)
        assert asyncio.run(_run_and_settle(survivor, recover=True)) == 1
    finally:
        survivor.close()

    done = pg.row(job.id)
    assert done["state"] == "succeeded"
    assert done["attempts"] == 2
    assert done["result"] == {"report": 42, "attempt": 2}
    assert done["leased_by"] is None and done["finished_at"] is not None
    assert effects.items == [(job.id, 2)]

    # From the user's point of view: one job, finished once. Submitting the same work again
    # returns that job, and the dead worker's attempt can no longer write anything.
    again, created_again = _enqueue(queue, kind, "report-42", payload={"report": 42})
    assert (again.id, created_again, again.state) == (job.id, False, JobState.SUCCEEDED)
    assert pg.count(kind.name) == 1
    stale = ClaimedJob(job=queue.get(job.id), worker_id="w-doomed", attempt=1)
    with pytest.raises(LeaseLostError):
        queue.complete(stale, {"report": "stale"})
    assert pg.row(job.id)["result"] == {"report": 42, "attempt": 2}


# ── 2. duplicate submits ────────────────────────────────────────────────────────────────────


def test_duplicate_submits_with_one_idempotency_key_make_one_job(pg: Env) -> None:
    kind = _kind(pg.kind_name("dupe"))
    tenant = pg.tenant()
    queue = pg.queue()
    callers = 8
    barrier = threading.Barrier(callers)

    def submit(_: int) -> Tuple[str, bool]:
        barrier.wait(timeout=30)
        job, created = _enqueue(queue, kind, "export-7", tenant=tenant, payload={"export": 7})
        return job.id, created

    # Eight requests race on their own connections (the queue's handle is per thread).
    with ThreadPoolExecutor(max_workers=callers) as pool:
        outcomes = list(pool.map(submit, range(callers)))

    assert len({job_id for job_id, _ in outcomes}) == 1
    assert sum(1 for _, created in outcomes if created) == 1
    assert pg.count(kind.name) == 1

    # The request side (submit_job with a key) returns the same job, also once it has finished.
    from app.job_submit import set_job_queue, submit_job

    set_job_queue(queue)
    job_id = outcomes[0][0]
    assert submit_job(kind, {"export": 7}, tenant_id=tenant, key="export-7").id == job_id
    worker = _runner(pg, [JobHandler(kind, lambda context: {"ok": True})], worker="w-dupe")
    try:
        assert asyncio.run(_run_and_settle(worker)) == 1
    finally:
        worker.close()
    finished = submit_job(kind, {"export": 7}, tenant_id=tenant, key="export-7")
    assert (finished.id, finished.state) == (job_id, JobState.SUCCEEDED)
    assert pg.count(kind.name) == 1


# ── 3. a handler that raises ────────────────────────────────────────────────────────────────


def test_a_failing_handler_is_retried_with_backoff_then_failed_with_its_error(pg: Env) -> None:
    kind = _kind(pg.kind_name("flaky"), attempts=3)
    job, _ = _enqueue(pg.queue(), kind, "flaky-1")
    calls = Effects()

    def handler(context: JobContext) -> None:
        calls.add(context.attempt)
        raise RuntimeError(f"upstream refused (attempt {context.attempt})")

    worker = _runner(pg, [JobHandler(kind, handler)], worker="w-flaky")
    try:
        # Attempt 1 fails: back to the queue, due 30 s later (base 30, no jitter).
        assert asyncio.run(_run_and_settle(worker)) == 1
        first = pg.row(job.id)
        assert (first["state"], first["attempts"]) == ("queued", 1)
        assert first["retry_delay"] == pytest.approx(30, abs=0.01)
        assert first["last_error"] == "upstream refused (attempt 1)"
        # Not before it is due.
        assert asyncio.run(_run_and_settle(worker)) == 0

        # Attempt 2 fails: the back-off doubles.
        pg.make_due(job.id)
        assert asyncio.run(_run_and_settle(worker)) == 1
        second = pg.row(job.id)
        assert (second["state"], second["attempts"]) == ("queued", 2)
        assert second["retry_delay"] == pytest.approx(60, abs=0.01)
        assert second["last_error"] == "upstream refused (attempt 2)"

        # Attempt 3 is the last: the job fails for good, with the error recorded.
        pg.make_due(job.id)
        assert asyncio.run(_run_and_settle(worker)) == 1
        pg.make_due(job.id)  # a no-op: a failed job is never due again
        assert asyncio.run(_run_and_settle(worker)) == 0
    finally:
        worker.close()

    failed = pg.row(job.id)
    assert (failed["state"], failed["attempts"]) == ("failed", 3)
    assert failed["last_error"] == "upstream refused (attempt 3)"
    assert failed["finished_at"] is not None and failed["leased_by"] is None
    assert calls.items == [(1,), (2,), (3,)]


def test_a_non_retryable_error_fails_the_job_at_once(pg: Env) -> None:
    from app.job_handlers import NonRetryableJobError

    kind = _kind(pg.kind_name("bad_payload"), attempts=5)
    job, _ = _enqueue(pg.queue(), kind, "bad-1")

    def handler(context: JobContext) -> None:
        raise NonRetryableJobError("payload names a project that does not exist")

    worker = _runner(pg, [JobHandler(kind, handler)], worker="w-bad")
    try:
        assert asyncio.run(_run_and_settle(worker)) == 1
    finally:
        worker.close()
    row = pg.row(job.id)
    assert (row["state"], row["attempts"]) == ("failed", 1)
    assert row["last_error"] == "payload names a project that does not exist"


# ── 4. a lease that runs out while the handler still runs ──────────────────────────────────


def test_a_lease_lost_mid_run_stops_the_async_handler_before_its_effect(pg: Env) -> None:
    """The slow worker's handler is cancelled at its next heartbeat; only the new holder's effect lands."""
    kind = _kind(pg.kind_name("slow_async"), lease=5)
    job, _ = _enqueue(pg.queue(), kind, "slow-1")
    effects = Effects()

    async def slow(context: JobContext) -> Dict[str, Any]:
        await asyncio.sleep(30)  # longer than the test waits: only a cancel ends it early
        effects.add("slow", context.attempt)
        return {"by": "slow"}

    def fast(context: JobContext) -> Dict[str, Any]:
        effects.add("fast", context.attempt)
        return {"by": "fast"}

    slow_worker = _runner(pg, [JobHandler(kind, slow)], worker="w-slow")
    fast_worker = _runner(pg, [JobHandler(kind, fast)], worker="w-fast")

    async def scenario() -> None:
        assert await slow_worker.run_once() == 1
        # The slow worker stalls past its lease (it heartbeats every lease/3 = 1.7 s; the lease is
        # made to run out before the first beat), so the stuck-job rule hands the job on.
        await asyncio.to_thread(pg.expire_lease, job.id)
        assert await _run_and_settle(fast_worker, recover=True) == 1
        # At its next heartbeat the slow worker learns it lost the lease and stops its handler.
        await slow_worker.drain(10)

    try:
        asyncio.run(scenario())
    finally:
        slow_worker.close()
        fast_worker.close()

    done = pg.row(job.id)
    assert (done["state"], done["attempts"], done["result"]) == ("succeeded", 2, {"by": "fast"})
    assert effects.items == [("fast", 2)]


def test_a_lease_lost_mid_run_never_lets_the_old_holder_overwrite_the_outcome(pg: Env) -> None:
    """A thread cannot be stopped: its late outcome is refused, so the job is written once."""
    kind = _kind(pg.kind_name("slow_thread"), lease=5)
    job, _ = _enqueue(pg.queue(), kind, "slow-2")
    release = threading.Event()
    returned = threading.Event()

    def slow(context: JobContext) -> Dict[str, Any]:
        release.wait(timeout=30)
        returned.set()
        return {"by": "slow"}

    slow_worker = _runner(pg, [JobHandler(kind, slow)], worker="w-slow-thread")
    fast_worker = _runner(pg, [JobHandler(kind, lambda context: {"by": "fast"})], worker="w-fast-thread")

    async def scenario() -> None:
        assert await slow_worker.run_once() == 1
        await asyncio.to_thread(pg.expire_lease, job.id)
        assert await _run_and_settle(fast_worker, recover=True) == 1
        # Now the old handler returns and its worker tries to record "slow".
        release.set()
        await slow_worker.drain(10)

    try:
        asyncio.run(scenario())
    finally:
        release.set()
        slow_worker.close()
        fast_worker.close()

    assert returned.is_set()
    done = pg.row(job.id)
    assert (done["state"], done["attempts"], done["result"]) == ("succeeded", 2, {"by": "fast"})
    # Every write the old attempt could make is fenced off.
    stale = ClaimedJob(job=pg.queue().get(job.id), worker_id="w-slow-thread", attempt=1)
    queue = pg.queue()
    late_writes: List[Callable[[], Any]] = [
        lambda: queue.complete(stale, {"by": "slow"}),
        lambda: queue.fail(stale, "late"),
        lambda: queue.heartbeat(stale, 5),
        lambda: queue.release(stale),
    ]
    for write in late_writes:
        with pytest.raises(LeaseLostError):
            write()
    assert pg.row(job.id)["result"] == {"by": "fast"}


# ── 5. two schedulers ───────────────────────────────────────────────────────────────────────


def _scheduled(env: Env, name: str) -> Any:
    """A scheduled job that runs hourly (its row is seeded one hour out)."""
    from app.scheduled_jobs import ScheduledJob

    schedule = env.schedule_name(name)
    return ScheduledJob(schedule, f"test.{schedule}", lambda db: None, lambda _s: 3600, f"job handling {name}")


def _tick_together(schedulers: List[Any], executors: List[ThreadPoolExecutor]) -> List[Any]:
    """Run one ``tick`` of every scheduler at the same moment, each on its own thread."""
    barrier = threading.Barrier(len(schedulers))

    def tick(scheduler: Any) -> Any:
        barrier.wait(timeout=30)
        return scheduler.tick()

    futures = [executor.submit(tick, scheduler) for scheduler, executor in zip(schedulers, executors)]
    return [future.result(timeout=60) for future in futures]


def _two_schedulers(
    env: Env, jobs: List[Any], lock_keys: Tuple[str, str]
) -> Tuple[List[Any], List[ThreadPoolExecutor]]:
    """Two schedulers on separate handles, each driven from one thread of its own (its lock lives there)."""
    from app.job_scheduler import JobScheduler, PostgresScheduleStore

    schedulers, executors = [], []
    for lock_key in lock_keys:
        handle = env.handle()
        store = PostgresScheduleStore(handle, lock_key=lock_key)
        schedulers.append(JobScheduler(store, env.queue(handle), jobs=jobs, source=SimpleNamespace()))
        executors.append(ThreadPoolExecutor(max_workers=1))
    return schedulers, executors


def _make_schedules_due(env: Env, jobs: List[Any]) -> None:
    """Move the schedules' next slot into the past."""
    env.db.execute_query(
        "UPDATE apiome.job_schedule SET next_run_at = now() - interval '5 minutes' WHERE name = ANY(%s) RETURNING name",
        ([job.name for job in jobs],),
    )


def _close(schedulers: List[Any], executors: List[ThreadPoolExecutor]) -> None:
    """Give up each scheduler's lock on its own thread, then stop the threads."""
    for scheduler, executor in zip(schedulers, executors):
        executor.submit(scheduler.close).result(timeout=30)
        executor.shutdown(wait=True)


def test_two_schedulers_ticking_together_enqueue_each_due_slot_once(pg: Env) -> None:
    jobs = [_scheduled(pg, "alpha"), _scheduled(pg, "beta")]
    lock_key = f"apiome-job-scheduler-test-{pg.tag}"
    schedulers, executors = _two_schedulers(pg, jobs, (lock_key, lock_key))
    try:
        first = _tick_together(schedulers, executors)  # one takes the lock and seeds the rows
        assert sorted(r.leader for r in first) == [False, True]
        for _ in range(3):
            _make_schedules_due(pg, jobs)
            results = _tick_together(schedulers, executors)
            assert sorted(r.leader for r in results) == [False, True]
            assert sum(r.enqueued for r in results) + sum(r.skipped for r in results) == len(jobs)
    finally:
        _close(schedulers, executors)

    # Three due slots, one job each per schedule — the later slots are passed over while the first
    # jobs are still queued (the overlap rule), never doubled.
    for job in jobs:
        assert pg.count(job.kind_name) == 1


def test_two_schedulers_that_both_think_they_lead_still_enqueue_one_job_per_slot(pg: Env) -> None:
    """Split brain (each holds a different lock): the slot's idempotency key and the guarded advance
    keep it to one job per slot."""
    jobs = [_scheduled(pg, "gamma"), _scheduled(pg, "delta")]
    schedulers, executors = _two_schedulers(
        pg, jobs, (f"apiome-job-scheduler-test-{pg.tag}-a", f"apiome-job-scheduler-test-{pg.tag}-b")
    )
    try:
        assert all(r.leader for r in _tick_together(schedulers, executors))
        _make_schedules_due(pg, jobs)
        results = _tick_together(schedulers, executors)
        assert all(r.leader for r in results)
        assert sum(r.enqueued for r in results) == len(jobs)
    finally:
        _close(schedulers, executors)

    for job in jobs:
        assert pg.count(job.kind_name) == 1
    rows = pg.db.execute_query(
        "SELECT next_run_at > now() + interval '59 minutes' AS moved FROM apiome.job_schedule WHERE name = ANY(%s)",
        ([job.name for job in jobs],),
    )
    assert len(rows) == len(jobs) and all(r["moved"] for r in rows)


# ── 6. one tenant floods the queue ──────────────────────────────────────────────────────────


def test_a_flooding_tenant_does_not_hold_back_another_tenants_job(pg: Env) -> None:
    """The bound: with a per-tenant cap, another tenant's job starts in the same claim pass."""
    kind = _kind(pg.kind_name("fair"))
    flooder, other = pg.tenant(), pg.tenant()
    queue = pg.queue()
    # The flood is older than the other tenant's job, and more than one claim's scan (limit × 8).
    flood = [_enqueue(queue, kind, f"flood-{i}", tenant=flooder)[0].id for i in range(60)]
    late, _ = _enqueue(queue, kind, "late-1", tenant=other)

    release = threading.Event()
    started = Effects()

    def handler(context: JobContext) -> None:
        started.add(context.tenant_id, context.job_id)
        release.wait(timeout=30)

    per_tenant = 2
    worker = _runner(pg, [JobHandler(kind, handler)], worker="w-fair", pool=JobPool("fair", ("*",), 4, per_tenant))

    async def scenario() -> Tuple[int, Dict[str, str]]:
        count = await worker.run_once()
        states = await asyncio.to_thread(
            lambda: {job_id: pg.row(job_id)["state"] for job_id in [late.id, *flood]}
        )
        release.set()
        await worker.drain(10)
        return count, states

    try:
        count, states = asyncio.run(scenario())
    finally:
        release.set()
        worker.close()

    assert states[late.id] == "running"  # the other tenant's job started in the first pass
    assert sum(1 for job_id in flood if states[job_id] == "running") == per_tenant
    assert count == per_tenant + 1
    assert pg.row(late.id)["state"] == "succeeded"
    assert pg.db.execute_query(
        "SELECT count(*) AS n FROM apiome.job WHERE kind = %s AND tenant_id = %s::uuid AND state = 'queued'",
        (kind.name, flooder),
    )[0]["n"] == len(flood) - per_tenant


# ── 7. deploy skew ──────────────────────────────────────────────────────────────────────────


def test_an_old_worker_leaves_a_newer_payload_version_for_a_newer_worker(pg: Env) -> None:
    name = pg.kind_name("skew")
    old_kind = JobKind(name, payload_version=1)
    new_kind = JobKind(name, payload_version=2, min_payload_version=1)
    queue = pg.queue()
    newer, _ = _enqueue(queue, new_kind, "v2-job", payload={"shape": "v2"})
    older, _ = _enqueue(queue, old_kind, "v1-job", payload={"shape": "v1"})
    assert (pg.queue().get(newer.id).payload_version, pg.queue().get(older.id).payload_version) == (2, 1)
    seen = Effects()

    def old_handler(context: JobContext) -> Dict[str, Any]:
        seen.add("old", context.payload_version)
        return {"by": "old"}

    def new_handler(context: JobContext) -> Dict[str, Any]:
        seen.add("new", context.payload_version)
        return {"by": "new"}

    old_worker = _runner(pg, [JobHandler(old_kind, old_handler)], worker="w-old")
    new_worker = _runner(pg, [JobHandler(new_kind, new_handler)], worker="w-new")
    try:
        # The old worker runs the job it can read and never claims the newer one: no attempt is
        # spent on it, however often it looks.
        assert asyncio.run(_run_and_settle(old_worker)) == 1
        assert asyncio.run(_run_and_settle(old_worker)) == 0
        waiting = pg.row(newer.id)
        assert (waiting["state"], waiting["attempts"], waiting["leased_by"]) == ("queued", 0, None)

        # A newer worker takes it.
        assert asyncio.run(_run_and_settle(new_worker)) == 1
    finally:
        old_worker.close()
        new_worker.close()

    assert (pg.row(older.id)["result"], pg.row(newer.id)["result"]) == ({"by": "old"}, {"by": "new"})
    assert pg.row(newer.id)["attempts"] == 1
    assert sorted(seen.items) == [("new", 2), ("old", 1)]


# ── 8. submit-and-wait ──────────────────────────────────────────────────────────────────────


class Accepted(BaseModel):
    """The ``202`` body of the test's operation."""

    job_id: str


class Answer(BaseModel):
    """The ``200`` body of the test's operation."""

    job_id: str
    answer: Any


async def _respond(job_id: str, wait_seconds: float) -> Any:
    """The submit-and-wait answer for ``job_id`` with ``Prefer: wait=<wait_seconds>``.

    Runs :func:`app.job_api.respond_after_wait` with its real wait, which reads the job row through
    :func:`app.job_submit.get_job` (the queue the test set with ``set_job_queue``).

    Returns:
        The response: ``200`` with an :class:`Answer`, or ``202`` with an :class:`Accepted`.
    """
    from app.job_api import respond_after_wait

    async def finished(job: Any) -> Optional[Answer]:
        if job.state is not JobState.SUCCEEDED:
            return None
        return Answer(job_id=job.id, answer=(job.result or {}).get("answer"))

    return await respond_after_wait(
        job_id, prefer=f"wait={wait_seconds:g}", accepted=Accepted(job_id=job_id), finished=finished
    )


def _submit(env: Env, kind: JobKind, key: str) -> str:
    """Submit one job through the request side (:func:`app.job_submit.submit_job`); returns its id."""
    from app.job_submit import submit_job

    return submit_job(kind, {"q": key}, tenant_id=None, key=f"{env.tag}-{key}").id


def test_submit_and_wait_answers_200_when_the_job_finishes_inside_the_wait(pg: Env) -> None:
    import json

    from app.job_submit import set_job_queue

    kind = _kind(pg.kind_name("wait_ok"))
    set_job_queue(pg.queue())
    job_id = _submit(pg, kind, "inside")
    worker = _runner(pg, [JobHandler(kind, lambda context: {"answer": 42})], worker="w-wait-ok")

    async def scenario() -> Any:
        response = asyncio.ensure_future(_respond(job_id, 5))
        await asyncio.sleep(0.3)  # the request is waiting on a queued job…
        assert not response.done()
        await _run_and_settle(worker)  # …which a worker finishes well inside the wait
        return await response

    try:
        response = asyncio.run(scenario())
    finally:
        worker.close()

    assert response.status_code == 200
    assert json.loads(response.body) == {"job_id": job_id, "answer": 42}
    assert response.headers["Preference-Applied"] == "wait=5"
    assert "Location" not in response.headers


def test_submit_and_wait_answers_202_when_the_job_outlasts_the_wait_then_200(pg: Env) -> None:
    import json

    from app.job_submit import set_job_queue

    kind = _kind(pg.kind_name("wait_late"))
    set_job_queue(pg.queue())
    job_id = _submit(pg, kind, "outside")
    release = threading.Event()

    def handler(context: JobContext) -> Dict[str, Any]:
        release.wait(timeout=30)
        return {"answer": "late"}

    worker = _runner(pg, [JobHandler(kind, handler)], worker="w-wait-late")

    async def scenario() -> Tuple[Any, Any]:
        assert await worker.run_once() == 1  # running, and it will not finish within the wait
        early = await _respond(job_id, 0.5)
        release.set()
        await worker.drain(10)
        later = await _respond(job_id, 0.5)  # the same request after the job finished
        return early, later

    try:
        early, later = asyncio.run(scenario())
    finally:
        release.set()
        worker.close()

    assert early.status_code == 202
    assert json.loads(early.body) == {"job_id": job_id}
    assert early.headers["Location"] == f"/v1/jobs/{job_id}"
    assert int(early.headers["Retry-After"]) >= 1
    assert early.headers["Preference-Applied"] == "wait=0.5"

    assert later.status_code == 200
    assert json.loads(later.body) == {"job_id": job_id, "answer": "late"}


def test_submit_and_wait_on_a_job_no_worker_runs_answers_202_without_waiting_longer(pg: Env) -> None:
    """A job nobody claims (no worker for its kind yet) answers 202 once the wait is over, not later."""
    import time

    from app.job_submit import set_job_queue

    kind = _kind(pg.kind_name("wait_none"))
    set_job_queue(pg.queue())
    job_id = _submit(pg, kind, "nobody")
    began = time.monotonic()
    response = asyncio.run(_respond(job_id, 0.5))
    elapsed = time.monotonic() - began
    assert response.status_code == 202
    assert 0.5 <= elapsed < 5
    assert pg.row(job_id)["state"] == "queued"
