"""The worker's job runner: claim, run, heartbeat, limit, retry, share fairly, stop (JOB-1.5, #7903).

Everything here runs on the in-memory queue. Child-process kinds are in ``test_job_child.py``.
"""

from __future__ import annotations

import asyncio
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, List, Optional

import pytest
from structlog.contextvars import get_contextvars

from app import job_runner
from app.job_contract import BackoffPolicy, JobKind, JobState, LeaseLostError, NewJob, idempotency_key
from app.job_handlers import (
    ON_LIMIT_FAIL,
    HandlerRegistry,
    JobContext,
    JobHandler,
    NonRetryableJobError,
    scheduled_handlers,
)
from app.job_pools import JobPool
from app.job_queue_memory import InMemoryJobQueue
from app.job_runner import JobRunner, job_result, runner_loop
from app.scheduled_jobs import ScheduledJob


class Handle:
    """A database handle that only counts how often a tick gave its connections back."""

    def __init__(self) -> None:
        self.released = 0

    def release_connections(self, this_thread_only: bool = False) -> int:
        self.released += 1
        return 0


def _job(name: str, handler, **kw) -> ScheduledJob:
    return ScheduledJob(name, f"test.{name}", handler, lambda _s: 60, f"test {name}", **kw)


def _enqueue(queue: InMemoryJobQueue, job: ScheduledJob, slot: str = "1") -> str:
    created, _ = queue.enqueue(NewJob(job.kind_name, idempotency_key(job.kind_name, job.name, slot)), job.kind)
    return created.id


def _runner(queue, jobs, handles=None, max_running=8) -> JobRunner:
    """A runner for scheduled-style jobs (``handler(db)``) in one pool of ``max_running`` slots."""
    made: List[Handle] = handles if handles is not None else []

    def factory() -> Handle:
        made.append(Handle())
        return made[-1]

    return JobRunner(
        queue,
        handlers=HandlerRegistry(scheduled_handlers(jobs)),
        pools=[JobPool("test", ("*",), max_running, None)],
        worker_id="w-test",
        handle_factory=factory,
    )


def _spec(name: str, handler, *, attempts: int = 3, lease: int = 5, **kw) -> JobHandler:
    """A handler for an on-demand kind ``name`` (``handler(context)``)."""
    kind = JobKind(name, max_attempts=attempts, lease_seconds=lease, backoff=BackoffPolicy(base_seconds=30, jitter=0))
    return JobHandler(kind, handler, **kw)


def _kind_runner(queue, specs, pools=None, active=None, worker_id="w-test") -> JobRunner:
    """A runner for on-demand kinds; one pool of eight slots with no tenant cap unless given."""
    return JobRunner(
        queue,
        handlers=HandlerRegistry(specs),
        pools=pools or [JobPool("test", ("*",), 8, None)],
        active_pools=active,
        worker_id=worker_id,
        handle_factory=Handle,
    )


def _add(queue, spec: JobHandler, key: str = "1", *, tenant: Optional[str] = None, payload=None, version=None) -> str:
    job, _ = queue.enqueue(
        NewJob(spec.name, idempotency_key(spec.name, key), payload or {}, tenant_id=tenant, payload_version=version),
        spec.kind,
    )
    return job.id


async def _settle(runner: JobRunner) -> None:
    """Wait for every job the runner started."""
    await runner.drain(5)


def test_a_plain_handler_runs_on_a_thread_and_the_job_succeeds():
    seen = {}

    def handler(db: Any) -> int:
        seen["thread"] = threading.current_thread().name
        seen["db"] = db
        return 7

    job = _job("count", handler)
    queue = InMemoryJobQueue()
    job_id = _enqueue(queue, job)
    handles: List[Handle] = []
    runner = _runner(queue, [job], handles)

    async def run() -> int:
        started = await runner.run_once()
        await _settle(runner)
        return started

    assert asyncio.run(run()) == 1
    done = queue.get(job_id)
    assert done.state is JobState.SUCCEEDED
    assert done.result == {"count": 7}
    assert done.leased_by is None
    assert seen["thread"] != threading.main_thread().name
    assert seen["db"] is handles[0]
    assert handles[0].released == 1  # the tick gave its connection back


def test_a_result_reference_is_recorded_as_the_jobs_result_ref():
    """JOB-1.15: a handler that stored a large outcome returns its reference under ``result_ref``."""

    def handler(context: JobContext) -> dict:
        return {"score": 90, "result_ref": "document:t/abc"}

    spec = _spec("test.large_result", handler)
    queue = InMemoryJobQueue()
    job_id = _add(queue, spec)
    runner = _kind_runner(queue, [spec])

    async def run() -> None:
        await runner.run_once()
        await _settle(runner)

    asyncio.run(run())
    done = queue.get(job_id)
    assert done.state is JobState.SUCCEEDED
    assert done.result == {"score": 90}
    assert done.result_ref == "document:t/abc"


def test_an_async_handler_runs_on_the_event_loop():
    seen = {}

    async def handler(db: Any) -> dict:
        seen["thread"] = threading.current_thread().name
        await asyncio.sleep(0)
        return {"checked": 3}

    job = _job("probe", handler)
    queue = InMemoryJobQueue()
    job_id = _enqueue(queue, job)
    runner = _runner(queue, [job])

    async def run() -> None:
        await runner.run_once()
        await _settle(runner)

    asyncio.run(run())
    assert queue.get(job_id).result == {"checked": 3}
    assert seen["thread"] == threading.main_thread().name


def test_a_result_ref_from_the_handler_is_recorded_on_the_job():
    """JOB-1.14: a large outcome lives in object storage; the job keeps its reference, not its bytes."""

    def handler(context: Any) -> dict:
        return {"state": "completed", "result_ref": "export-artifact:acme/job-1"}

    spec = _spec("export.test", handler)
    queue = InMemoryJobQueue()
    job_id = _add(queue, spec)
    runner = _kind_runner(queue, [spec])

    async def run() -> None:
        await runner.run_once()
        await _settle(runner)

    asyncio.run(run())
    done = queue.get(job_id)
    assert done.state is JobState.SUCCEEDED
    assert done.result == {"state": "completed"}
    assert done.result_ref == "export-artifact:acme/job-1"


def test_a_failing_handler_fails_the_job_with_its_error():
    def handler(db: Any) -> None:
        raise RuntimeError("upstream said no")

    job = _job("broken", handler)
    queue = InMemoryJobQueue()
    job_id = _enqueue(queue, job)
    runner = _runner(queue, [job])

    async def run() -> None:
        await runner.run_once()
        await _settle(runner)
        # The lane is free again: the next slot's job runs.
        assert await runner.run_once() == 0

    asyncio.run(run())
    failed = queue.get(job_id)
    assert failed.state is JobState.FAILED  # one attempt; the next slot is the retry
    assert "upstream said no" in failed.last_error


def test_one_lane_runs_one_job_at_a_time_and_lanes_run_side_by_side():
    gate = threading.Event()
    running = []

    def slow(db: Any) -> None:
        running.append("slow")
        gate.wait(5)

    def quick(db: Any) -> None:
        running.append("quick")

    first = _job("purge_a", slow, lane="retention")
    second = _job("purge_b", quick, lane="retention")
    other = _job("refresh", quick)
    queue = InMemoryJobQueue()
    ids = [_enqueue(queue, j) for j in (first, second, other)]
    runner = _runner(queue, [first, second, other])

    async def run() -> None:
        # Both retention jobs are claimable; one runs, the other is handed back uncounted.
        assert await runner.run_once() == 2
        await asyncio.sleep(0.1)
        assert queue.get(ids[1]).state is JobState.QUEUED
        assert queue.get(ids[1]).attempts == 0
        assert queue.get(ids[2]).state is JobState.SUCCEEDED
        # While the lane is busy its kinds are not claimed.
        assert await runner.run_once() == 0
        gate.set()
        await _settle(runner)
        assert await runner.run_once() == 1
        await _settle(runner)

    asyncio.run(run())
    assert [queue.get(i).state for i in ids] == [JobState.SUCCEEDED] * 3
    # The first two start side by side (in either order); the lane's second job runs last.
    assert sorted(running[:2]) == ["quick", "slow"] and running[2] == "quick"


def test_scheduled_jobs_without_a_tenant_are_not_held_to_one_per_claim():
    done = []
    jobs = [_job(f"s{i}", lambda db, i=i: done.append(i)) for i in range(4)]
    queue = InMemoryJobQueue()
    for job in jobs:
        _enqueue(queue, job)
    runner = _runner(queue, jobs)

    async def run() -> int:
        started = await runner.run_once()
        await _settle(runner)
        return started

    assert asyncio.run(run()) == 4
    assert sorted(done) == [0, 1, 2, 3]


def test_no_more_jobs_run_at_once_than_the_concurrency_allows():
    # A worker that starts with every schedule due must not open a connection per schedule.
    gate = threading.Event()
    at_work = []
    peak = []

    def handler(db: Any) -> None:
        at_work.append(1)
        peak.append(len(at_work))
        gate.wait(5)
        at_work.pop()

    jobs = [_job(f"due{i}", handler) for i in range(6)]
    queue = InMemoryJobQueue()
    ids = [_enqueue(queue, job) for job in jobs]
    runner = _runner(queue, jobs, max_running=2)

    async def run() -> None:
        assert await runner.run_once() == 2
        assert await runner.run_once() == 0  # full
        await asyncio.sleep(0.1)
        gate.set()
        for _ in range(4):
            await _settle(runner)
            await runner.run_once()
        await _settle(runner)

    asyncio.run(run())
    assert max(peak) == 2
    assert [queue.get(i).state for i in ids] == [JobState.SUCCEEDED] * 6


def test_recording_an_outcome_is_tried_again_when_the_database_is_away(monkeypatch):
    monkeypatch.setattr(job_runner, "FINISH_RETRY_SECONDS", 0.01)
    job = _job("flaky_db", lambda db: 5)
    queue = InMemoryJobQueue()
    job_id = _enqueue(queue, job)
    runner = _runner(queue, [job])
    real = queue.complete
    calls = {"n": 0}

    def complete(*a, **k):
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("no connection free")
        return real(*a, **k)

    queue.complete = complete

    async def run() -> None:
        await runner.run_once()
        await _settle(runner)

    asyncio.run(run())
    assert calls["n"] == 3
    assert queue.get(job_id).state is JobState.SUCCEEDED


def test_an_outcome_that_cannot_be_recorded_is_left_to_the_lease(monkeypatch):
    monkeypatch.setattr(job_runner, "FINISH_RETRY_SECONDS", 0.01)
    job = _job("db_gone", lambda db: 5)
    queue = InMemoryJobQueue()
    job_id = _enqueue(queue, job)
    runner = _runner(queue, [job])
    queue.complete = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("database is down"))

    async def run() -> None:
        await runner.run_once()
        await _settle(runner)
        assert await runner.run_once() == 0  # the lane is free; the runner did not stop

    asyncio.run(run())
    assert queue.get(job_id).state is JobState.RUNNING  # until its lease runs out


def test_the_lease_is_extended_while_the_handler_works():
    now = [datetime(2026, 12, 8, tzinfo=timezone.utc)]
    queue = InMemoryJobQueue(clock=lambda: now[0])
    beats = []
    real = queue.heartbeat

    def heartbeat(claimed, lease_seconds):
        beats.append(lease_seconds)
        return real(claimed, lease_seconds)

    queue.heartbeat = heartbeat
    release = threading.Event()
    job = _job("long", lambda db: release.wait(5), lease_seconds=5)
    job_id = _enqueue(queue, job)
    runner = _runner(queue, [job])

    async def run() -> None:
        await runner.run_once()
        # lease 5 s → a heartbeat every 1.67 s.
        await asyncio.sleep(1.9)
        release.set()
        await _settle(runner)

    asyncio.run(run())
    assert beats == [5]
    assert queue.get(job_id).state is JobState.SUCCEEDED


def test_a_lost_lease_leaves_the_job_to_its_new_holder():
    queue = InMemoryJobQueue()
    release = threading.Event()
    job = _job("taken", lambda db: release.wait(5), lease_seconds=5)
    job_id = _enqueue(queue, job)
    runner = _runner(queue, [job])
    completed = []
    real_complete = queue.complete

    def heartbeat(claimed, lease_seconds):
        raise LeaseLostError("another worker has it")

    queue.heartbeat = heartbeat
    queue.complete = lambda *a, **k: completed.append(a) or real_complete(*a, **k)

    async def run() -> None:
        await runner.run_once()
        await asyncio.sleep(1.9)
        release.set()
        await _settle(runner)

    asyncio.run(run())
    assert completed == []  # the outcome is the new holder's to record
    assert queue.get(job_id).state is JobState.RUNNING


def test_shutdown_lets_a_running_job_finish_within_the_grace():
    release = threading.Event()
    job = _job("finishing", lambda db: release.wait(5) and 1)
    queue = InMemoryJobQueue()
    job_id = _enqueue(queue, job)
    runner = _runner(queue, [job])

    async def run() -> None:
        task = asyncio.create_task(runner_loop(runner, poll_seconds=0.05, grace_seconds=5))
        await asyncio.sleep(0.2)
        assert runner.running == 1
        task.cancel()
        asyncio.get_running_loop().call_later(0.2, release.set)
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    assert queue.get(job_id).state is JobState.SUCCEEDED


def test_shutdown_hands_back_a_job_that_outlasts_the_grace():
    async def handler(db: Any) -> None:
        await asyncio.sleep(60)

    job = _job("endless", handler)
    queue = InMemoryJobQueue()
    job_id = _enqueue(queue, job)
    runner = _runner(queue, [job])

    async def run() -> None:
        task = asyncio.create_task(runner_loop(runner, poll_seconds=0.05, grace_seconds=0.1))
        await asyncio.sleep(0.2)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())
    back = queue.get(job_id)
    assert back.state is JobState.QUEUED
    assert back.attempts == 0  # handed back: the attempt is not counted


def test_the_loop_survives_a_failing_claim():
    job = _job("later", lambda db: 1)
    queue = InMemoryJobQueue()
    job_id = _enqueue(queue, job)
    runner = _runner(queue, [job])
    calls = {"n": 0}
    real = queue.claim

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("database went away")
        return real(*a, **k)

    queue.claim = flaky

    async def run() -> None:
        task = asyncio.create_task(runner_loop(runner, poll_seconds=0.05, grace_seconds=2))
        await asyncio.sleep(0.4)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())
    assert queue.get(job_id).state is JobState.SUCCEEDED


def test_queue_connections_are_given_back_after_each_call():
    released = []
    job = _job("one", lambda db: None)
    queue = InMemoryJobQueue()
    _enqueue(queue, job)
    runner = JobRunner(
        queue,
        handlers=HandlerRegistry(scheduled_handlers([job])),
        pools=[JobPool("test", ("*",), 8, None)],
        handle_factory=Handle,
        release_queue_connection=lambda: released.append(threading.current_thread().name),
    )

    async def run() -> None:
        await runner.run_once()
        await _settle(runner)

    asyncio.run(run())
    assert len(released) == 2  # the claim and the complete


@dataclass
class _Counts:
    scored: int
    skipped: int


@pytest.mark.parametrize(
    "value, expected",
    [
        (None, None),
        (3, {"count": 3}),
        ({"purged": 2}, {"purged": 2}),
        (_Counts(4, 1), {"scored": 4, "skipped": 1}),
        (object(), None),
        ({"when": timedelta(seconds=1)}, None),  # not JSON: dropped, never a failure
        ({"big": "x" * 70_000}, None),
    ],
)
def test_job_result(value, expected):
    assert job_result(value) == expected


def test_a_result_reference_the_handler_returns_is_kept_on_the_job():
    """A handler whose answer went to object storage returns its reference (JOB-1.16, #7999)."""
    ref = "document:550e8400-e29b-41d4-a716-446655440000/" + "a" * 64
    job = _job("large", lambda db: {"http_status": 200, "size_bytes": 99999, "result_ref": ref})
    queue = InMemoryJobQueue()
    job_id = _enqueue(queue, job)
    runner = _runner(queue, [job])

    async def run() -> None:
        await runner.run_once()
        await _settle(runner)

    asyncio.run(run())
    done = queue.get(job_id)
    assert done.state is JobState.SUCCEEDED
    assert done.result == {"http_status": 200, "size_bytes": 99999}
    assert done.result_ref == ref


def test_runner_status_counts_outcomes():
    before = job_runner.runner_status()
    ok = _job("ok", lambda db: 1)
    queue = InMemoryJobQueue()
    _enqueue(queue, ok)
    runner = _runner(queue, [ok])

    async def run() -> None:
        await runner.run_once()
        await _settle(runner)

    asyncio.run(run())
    after = job_runner.runner_status()
    assert after["succeeded_total"] == before["succeeded_total"] + 1
    assert after["running"] == []


# ── On-demand kinds: context, retries, version tolerance ────────────────────────────────────


def test_a_handler_gets_the_job_as_its_context_and_logs_carry_the_jobs_fields():
    seen = {}
    tenant = str(uuid.uuid4())

    def handler(context: JobContext) -> dict:
        seen["context"] = context
        seen["log_fields"] = dict(get_contextvars())  # on the worker thread
        return {"ok": True}

    spec = _spec("export.build", handler)
    queue = InMemoryJobQueue()
    job_id = _add(queue, spec, tenant=tenant, payload={"run_id": "r-1"})
    runner = _kind_runner(queue, [spec])

    async def run() -> None:
        await runner.run_once()
        await _settle(runner)
        assert "job_id" not in get_contextvars()  # the fields stay on the job's own task

    asyncio.run(run())
    context = seen["context"]
    assert (context.job_id, context.kind, context.tenant_id, context.attempt) == (job_id, "export.build", tenant, 1)
    assert context.payload == {"run_id": "r-1"} and context.payload_version == 1
    assert isinstance(context.db, Handle)
    assert seen["log_fields"] == {"job_id": job_id, "kind": "export.build", "tenant_id": tenant, "attempt": 1}
    assert queue.get(job_id).result == {"ok": True}


def test_a_failed_attempt_is_retried_after_the_kinds_back_off():
    now = [datetime(2026, 12, 8, tzinfo=timezone.utc)]
    queue = InMemoryJobQueue(clock=lambda: now[0])
    calls = []

    def handler(context: JobContext) -> int:
        calls.append(context.attempt)
        if context.attempt == 1:
            raise RuntimeError("receiver timed out")
        return 1

    spec = _spec("webhook.deliver", handler)
    job_id = _add(queue, spec)
    runner = _kind_runner(queue, [spec])

    async def run() -> None:
        await runner.run_once()
        await _settle(runner)
        retry = queue.get(job_id)
        assert retry.state is JobState.QUEUED and retry.attempts == 1
        assert "receiver timed out" in retry.last_error
        assert retry.retry_at == now[0] + timedelta(seconds=30)
        assert await runner.run_once() == 0  # not due yet
        now[0] += timedelta(seconds=31)
        assert await runner.run_once() == 1
        await _settle(runner)

    asyncio.run(run())
    assert calls == [1, 2]
    assert queue.get(job_id).state is JobState.SUCCEEDED


def test_a_non_retryable_error_fails_the_job_at_once():
    def handler(context: JobContext) -> None:
        raise NonRetryableJobError("the run was deleted")

    spec = _spec("export.deliver", handler, attempts=5)
    queue = InMemoryJobQueue()
    job_id = _add(queue, spec)
    runner = _kind_runner(queue, [spec])

    async def run() -> None:
        await runner.run_once()
        await _settle(runner)

    asyncio.run(run())
    failed = queue.get(job_id)
    assert failed.state is JobState.FAILED and failed.attempts == 1
    assert failed.last_error == "the run was deleted"


def test_an_unknown_kind_and_a_newer_payload_version_are_left_for_a_newer_worker():
    ran = []
    spec = _spec("import.parse", lambda context: ran.append(context.payload_version))
    newer = JobKind("import.parse", payload_version=2, max_attempts=3, lease_seconds=5)
    unknown = JobKind("import.reindex")
    queue = InMemoryJobQueue()
    current_id = _add(queue, spec, "v1")
    newer_id = queue.enqueue(NewJob("import.parse", "k-v2", payload_version=2), newer)[0].id
    unknown_id = queue.enqueue(NewJob("import.reindex", "k-x"), unknown)[0].id
    runner = _kind_runner(queue, [spec])

    async def run() -> None:
        assert await runner.run_once() == 1
        await _settle(runner)
        assert await runner.run_once() == 0

    asyncio.run(run())
    assert ran == [1]
    assert queue.get(current_id).state is JobState.SUCCEEDED
    for left in (newer_id, unknown_id):
        assert queue.get(left).state is JobState.QUEUED
        assert queue.get(left).attempts == 0  # never claimed


# ── Time limits ─────────────────────────────────────────────────────────────────────────────


def test_an_async_handler_past_its_time_limit_is_cancelled_and_the_job_retried():
    stopped = []

    async def handler(context: JobContext) -> None:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            stopped.append(True)
            raise

    spec = _spec("probe.endpoint", handler, time_limit_seconds=0.1)
    queue = InMemoryJobQueue()
    job_id = _add(queue, spec)
    runner = _kind_runner(queue, [spec])
    before = job_runner.runner_status()["timed_out_total"]

    async def run() -> None:
        await runner.run_once()
        await _settle(runner)

    asyncio.run(run())
    assert stopped == [True]
    job = queue.get(job_id)
    assert job.state is JobState.QUEUED and job.attempts == 1  # retried per its policy
    assert job.last_error == "time limit of 0.1 s exceeded"
    assert job_runner.runner_status()["timed_out_total"] == before + 1


def test_a_time_limit_fails_the_job_for_good_when_its_policy_says_fail():
    async def handler(context: JobContext) -> None:
        await asyncio.sleep(60)

    spec = _spec("probe.once", handler, time_limit_seconds=0.1, on_limit=ON_LIMIT_FAIL)
    queue = InMemoryJobQueue()
    job_id = _add(queue, spec)
    runner = _kind_runner(queue, [spec])

    async def run() -> None:
        await runner.run_once()
        await _settle(runner)

    asyncio.run(run())
    job = queue.get(job_id)
    assert job.state is JobState.FAILED
    assert job.last_error == "time limit of 0.1 s exceeded"


def test_a_thread_past_its_time_limit_is_recorded_and_keeps_its_slot_until_it_returns():
    gate = threading.Event()
    seen = {}

    def handler(context: JobContext) -> str:
        gate.wait(10)
        seen["asked_to_stop"] = context.cancel_requested
        return "late"

    spec = _spec("sweep.slow", handler, time_limit_seconds=0.1)
    other = _spec("sweep.next", lambda context: 1)
    queue = InMemoryJobQueue()
    job_id = _add(queue, spec)
    runner = _kind_runner(queue, [spec, other], pools=[JobPool("one", ("*",), 1, None)])

    async def run() -> None:
        assert await runner.run_once() == 1
        await asyncio.sleep(0.4)
        # The outcome is on the job although the thread is still at work…
        job = queue.get(job_id)
        assert job.state is JobState.QUEUED and job.last_error == "time limit of 0.1 s exceeded"
        # …and its slot is still taken, so the pool's one slot admits nothing else.
        assert runner.running == 1
        other_id = _add(queue, other)
        assert await runner.run_once() == 0
        assert queue.get(other_id).attempts == 0
        gate.set()
        await asyncio.sleep(0.2)
        assert runner.running == 0
        assert await runner.run_once() == 1  # the slot is free again
        await _settle(runner)

    asyncio.run(run())
    assert seen["asked_to_stop"] is True
    assert queue.get(job_id).result is None  # the late return wrote nothing


# ── Cancel requests ─────────────────────────────────────────────────────────────────────────


def test_a_cancel_request_stops_an_async_handler_and_the_job_ends_cancelled():
    async def handler(context: JobContext) -> None:
        await asyncio.sleep(60)

    spec = _spec("discover.endpoint", handler)
    queue = InMemoryJobQueue()
    job_id = _add(queue, spec)
    runner = _kind_runner(queue, [spec])

    async def run() -> None:
        await runner.run_once()
        await asyncio.sleep(0.1)
        assert queue.request_cancel(job_id).cancel_requested is True
        await _settle(runner)  # the next heartbeat (lease 5 s → 1.67 s) brings the request

    asyncio.run(run())
    assert queue.get(job_id).state is JobState.CANCELLED


def test_a_thread_handler_sees_a_cancel_request_at_its_next_safe_point():
    steps = []

    def handler(context: JobContext) -> None:
        while not context.cancel_requested and len(steps) < 400:
            steps.append(1)
            threading.Event().wait(0.02)

    spec = _spec("export.archive", handler)
    queue = InMemoryJobQueue()
    job_id = _add(queue, spec)
    runner = _kind_runner(queue, [spec])

    async def run() -> None:
        await runner.run_once()
        await asyncio.sleep(0.1)
        queue.request_cancel(job_id)
        await _settle(runner)

    asyncio.run(run())
    assert queue.get(job_id).state is JobState.CANCELLED
    assert len(steps) < 400  # it stopped early


# ── Caps, pools and fairness ────────────────────────────────────────────────────────────────


def test_a_kinds_cap_holds_across_tenants():
    gate = threading.Event()
    spec = _spec("import.convert", lambda context: gate.wait(5), max_running=1)
    queue = InMemoryJobQueue()
    ids = [_add(queue, spec, str(i), tenant=str(uuid.uuid4())) for i in range(3)]
    runner = _kind_runner(queue, [spec])

    async def run() -> None:
        assert await runner.run_once() == 1
        assert await runner.run_once() == 0  # at its cap: not even claimed
        states = [queue.get(i) for i in ids]
        assert [j.state for j in states].count(JobState.RUNNING) == 1
        assert all(j.attempts == 0 for j in states if j.state is JobState.QUEUED)
        gate.set()
        for _ in range(3):
            await _settle(runner)
            await runner.run_once()
        await _settle(runner)

    asyncio.run(run())
    assert [queue.get(i).state for i in ids] == [JobState.SUCCEEDED] * 3


def test_one_tenant_filling_the_queue_does_not_delay_another_tenants_job():
    # The stated bound: a tenant holds at most per_tenant of a pool's slots, so with
    # per_tenant < size another tenant's job starts at the very next claim.
    gate = threading.Event()
    spec = _spec("export.build", lambda context: gate.wait(5))
    queue = InMemoryJobQueue()
    busy, quiet = str(uuid.uuid4()), str(uuid.uuid4())
    busy_ids = [_add(queue, spec, f"busy-{i}", tenant=busy) for i in range(200)]
    runner = _kind_runner(queue, [spec], pools=[JobPool("default", ("*",), 4, 2)])

    async def run() -> None:
        # Two of four slots go to the busy tenant; the other two stay open.
        assert await runner.run_once() == 2
        assert await runner.run_once() == 0
        quiet_id = _add(queue, spec, "quiet-1", tenant=quiet)
        assert await runner.run_once() == 1  # the first claim after it was queued
        assert queue.get(quiet_id).state is JobState.RUNNING
        running = [i for i in busy_ids if queue.get(i).state is JobState.RUNNING]
        assert len(running) == 2
        assert all(queue.get(i).attempts == 0 for i in busy_ids if i not in running)  # none handed back
        gate.set()
        await _settle(runner)

    asyncio.run(run())


def test_jobs_without_a_tenant_are_not_held_to_the_tenant_cap():
    gate = threading.Event()
    spec = _spec("sweep.any", lambda context: gate.wait(5))
    queue = InMemoryJobQueue()
    for i in range(4):
        _add(queue, spec, str(i))
    runner = _kind_runner(queue, [spec], pools=[JobPool("default", ("*",), 4, 1)])

    async def run() -> None:
        assert await runner.run_once() == 4
        gate.set()
        await _settle(runner)

    asyncio.run(run())


def test_a_full_pool_does_not_delay_another_pools_kinds():
    gate = threading.Event()
    heavy = _spec("export.archive", lambda context: gate.wait(5))
    light = _spec("webhook.deliver", lambda context: "sent")
    pools = [JobPool("heavy", ("export.*",), 1, None), JobPool("default", ("*",), 2, None)]
    queue = InMemoryJobQueue()
    heavy_ids = [_add(queue, heavy, str(i)) for i in range(5)]
    runner = _kind_runner(queue, [heavy, light], pools=pools)

    async def run() -> None:
        assert await runner.run_once() == 1  # the heavy pool's one slot
        assert runner.pool_status() == {"heavy": {"size": 1, "running": 1}, "default": {"size": 2, "running": 0}}
        light_id = _add(queue, light)
        assert await runner.run_once() == 1
        await asyncio.sleep(0.1)
        assert queue.get(light_id).state is JobState.SUCCEEDED  # while four exports still wait
        assert [queue.get(i).state for i in heavy_ids].count(JobState.QUEUED) == 4
        gate.set()
        await _settle(runner)

    asyncio.run(run())


def test_a_worker_runs_only_the_pools_it_is_given():
    heavy = _spec("export.archive", lambda context: 1)
    light = _spec("webhook.deliver", lambda context: 1)
    pools = [JobPool("heavy", ("export.*",), 1, None), JobPool("default", ("*",), 2, None)]
    queue = InMemoryJobQueue()
    heavy_id, light_id = _add(queue, heavy), _add(queue, light)
    runner = _kind_runner(queue, [heavy, light], pools=pools, active={"heavy"})

    async def run() -> None:
        assert await runner.run_once() == 1
        await _settle(runner)
        assert await runner.run_once() == 0

    asyncio.run(run())
    assert queue.get(heavy_id).state is JobState.SUCCEEDED
    assert queue.get(light_id).state is JobState.QUEUED and queue.get(light_id).attempts == 0
    assert runner.pool_status() == {"heavy": {"size": 1, "running": 0}}


# ── A worker that dies, and waking up ───────────────────────────────────────────────────────


def test_a_job_whose_worker_died_is_run_by_another_worker_once_the_lease_is_out():
    now = [datetime(2026, 12, 8, tzinfo=timezone.utc)]
    queue = InMemoryJobQueue(clock=lambda: now[0])
    ran = []
    spec = _spec("import.parse", lambda context: ran.append(context.attempt), lease=30)
    job_id = _add(queue, spec)
    # A worker claims the job and is killed: no heartbeat, no outcome.
    [dead] = queue.claim("w-dead", [spec.kind], limit=1)
    survivor = _kind_runner(queue, [spec], worker_id="w-alive")

    async def run() -> None:
        task = asyncio.create_task(runner_loop(survivor, poll_seconds=0.05, grace_seconds=2))
        await asyncio.sleep(0.2)
        assert ran == []  # the lease still holds: nobody else may run it
        assert queue.get(job_id).leased_by == "w-dead"
        now[0] += timedelta(seconds=31)  # the lease time passes
        await asyncio.sleep(0.3)  # the next slow scan puts it back and claims it
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())
    assert ran == [2]  # the dead worker's claim was attempt 1
    assert queue.get(job_id).state is JobState.SUCCEEDED
    with pytest.raises(LeaseLostError):
        queue.complete(dead)  # the dead worker's claim can write nothing any more


def test_a_notification_wakes_the_runner_long_before_the_slow_scan():
    spec = _spec("webhook.deliver", lambda context: "sent")
    queue = InMemoryJobQueue()
    runner = _kind_runner(queue, [spec])

    async def run() -> str:
        task = asyncio.create_task(runner_loop(runner, poll_seconds=60, grace_seconds=2))
        await asyncio.sleep(0.1)  # the first scan found nothing; the next is a minute away
        job_id = _add(queue, spec)
        runner.notified("import.unknown")  # another worker's kind: no wake-up
        await asyncio.sleep(0.1)
        assert queue.get(job_id).state is JobState.QUEUED
        runner.notified("webhook.deliver")
        await asyncio.sleep(0.2)
        state = queue.get(job_id).state
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return state

    assert asyncio.run(run()) is JobState.SUCCEEDED


def test_a_finished_job_frees_its_slot_for_the_next_one_at_once():
    spec = _spec("export.build", lambda context: 1)
    queue = InMemoryJobQueue()
    ids = [_add(queue, spec, str(i)) for i in range(3)]
    runner = _kind_runner(queue, [spec], pools=[JobPool("one", ("*",), 1, None)])

    async def run() -> None:
        task = asyncio.create_task(runner_loop(runner, poll_seconds=60, grace_seconds=2))
        await asyncio.sleep(0.5)  # one slot, three jobs, no second scan
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())
    assert [queue.get(i).state for i in ids] == [JobState.SUCCEEDED] * 3


class _Listener:
    """A stand-in wake-up listener."""

    def __init__(self) -> None:
        self.listening = False
        self.started_with = None

    def start(self, on_notify) -> None:
        self.started_with, self.listening = on_notify, True

    def stop(self, timeout: float = 0.0) -> None:
        self.listening = False


def test_the_loop_starts_and_stops_its_listener_and_reports_it():
    spec = _spec("webhook.deliver", lambda context: 1)
    runner = _kind_runner(InMemoryJobQueue(), [spec])
    listener = _Listener()

    async def run() -> dict:
        task = asyncio.create_task(runner_loop(runner, poll_seconds=60, grace_seconds=1, listener=listener))
        await asyncio.sleep(0.05)
        status = job_runner.runner_status()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return status

    status = asyncio.run(run())
    assert listener.started_with == runner.notified
    assert status["listening"] is True
    assert status["pools"] == {"test": {"size": 8, "running": 0}}
    assert listener.listening is False


def test_pool_settings_are_checked_before_the_worker_starts(monkeypatch):
    assert job_runner.validate_runner_settings() == ["scheduled", "default"]
    monkeypatch.setattr(job_runner.settings, "job_worker_pools", "hevy")
    with pytest.raises(ValueError, match="unknown pool: 'hevy'"):
        job_runner.validate_runner_settings()
    from app.background_tasks import start_background_tasks

    # A worker with a typo in its pools does not start; nothing was started before the check.
    with pytest.raises(ValueError, match="unknown pool"):
        start_background_tasks(role="worker")


def test_heartbeats_do_not_wait_behind_running_jobs():
    # Handlers run on the runner's own threads, one per slot; queue calls have theirs. A worker
    # whose every slot is busy must still extend its leases.
    gate = threading.Event()
    spec = _spec("export.build", lambda context: gate.wait(10), lease=5)
    queue = InMemoryJobQueue()
    for i in range(6):
        _add(queue, spec, str(i))
    beats = []
    real = queue.heartbeat
    queue.heartbeat = lambda claimed, lease: beats.append(claimed.id) or real(claimed, lease)
    names = []
    runner = _kind_runner(queue, [spec], pools=[JobPool("full", ("*",), 6, None)])

    async def run() -> None:
        assert await runner.run_once() == 6
        await asyncio.sleep(1.9)  # lease 5 s → one heartbeat each at 1.67 s
        names.extend(t.name for t in threading.enumerate() if t.name.startswith("apiome-job"))
        gate.set()
        await _settle(runner)
        runner.close()

    asyncio.run(run())
    assert len(set(beats)) == 6
    assert len([n for n in names if not n.startswith("apiome-job-queue")]) == 6


def test_a_result_ref_the_handler_returns_is_kept_as_the_jobs_result_ref():
    """JOB-1.13 (#7996): a result the handler stored itself; the job keeps the reference."""

    def handler(context: JobContext) -> dict:
        return {"state": "completed", "result_ref": "platform/" + "a" * 64}

    spec = _spec("demo.large_result", handler)
    queue = InMemoryJobQueue()
    job_id = _add(queue, spec)
    runner = _kind_runner(queue, [spec])

    async def run() -> None:
        await runner.run_once()
        await _settle(runner)

    asyncio.run(run())
    done = queue.get(job_id)
    assert done.state is JobState.SUCCEEDED
    assert done.result == {"state": "completed"}
    assert done.result_ref == "platform/" + "a" * 64


def test_a_result_over_the_row_limit_is_kept_in_object_storage():
    """JOB-1.17 (#8000): the runner stores a large result and keeps ``result_ref``."""
    from app.job_contract import MAX_RESULT_BYTES
    from app.job_submit import load_job_result

    big = {"log": ["x" * 1024] * (MAX_RESULT_BYTES // 1024 + 1)}
    spec = _spec("test.big", lambda _context: big)
    queue = InMemoryJobQueue()
    job_id = _add(queue, spec, tenant="22222222-2222-4222-8222-222222222222")
    runner = _kind_runner(queue, [spec])

    async def run() -> None:
        await runner.run_once()
        await _settle(runner)

    asyncio.run(run())
    done = queue.get(job_id)
    assert done.state is JobState.SUCCEEDED
    assert done.result is None
    assert done.result_ref and load_job_result(done.result_ref) == big
