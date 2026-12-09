"""The worker's runner for scheduled jobs: claim, run, heartbeat, report, drain (JOB-1.4, #7902)."""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, List

import pytest

from app import job_runner
from app.job_contract import JobState, LeaseLostError, NewJob, idempotency_key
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
    made: List[Handle] = handles if handles is not None else []

    def factory() -> Handle:
        made.append(Handle())
        return made[-1]

    return JobRunner(queue, jobs=jobs, worker_id="w-test", handle_factory=factory, max_running=max_running)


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
    assert running == ["slow", "quick", "quick"]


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
        jobs=[job],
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
