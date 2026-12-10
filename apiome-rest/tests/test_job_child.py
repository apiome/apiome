"""A job in a child process of its own: result, errors, crash, kill, memory guard (JOB-1.5, #7903).

These tests start real ``spawn`` children running ``tests.job_child_handlers``.
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from typing import Any, List

from app import job_child, job_runner
from app.job_child import CHILD_CRASHED, CHILD_ERROR, CHILD_KILLED, CHILD_OK, ChildJob, child_rss_mb
from app.job_contract import BackoffPolicy, JobKind, JobState, NewJob, idempotency_key
from app.job_handlers import ON_LIMIT_FAIL, HandlerRegistry, JobHandler
from app.job_pools import JobPool
from app.job_queue_memory import InMemoryJobQueue
from app.job_runner import JobRunner

HANDLERS = "tests.job_child_handlers"
INFO = {"job_id": "j-1", "kind": "test.child", "tenant_id": None, "attempt": 1, "payload_version": 1}


def _child(function: str, payload: dict | None = None, **kw: Any) -> ChildJob:
    return ChildJob(f"{HANDLERS}:{function}", payload or {}, INFO, kill_grace_seconds=1.0, **kw)


def test_a_child_returns_the_handlers_result_from_another_process():
    result = _child("double", {"n": 21}).run()
    assert result.status == CHILD_OK
    assert result.value["doubled"] == 42
    assert result.value["kind"] == "test.child" and result.value["attempt"] == 1
    assert result.value["pid"] != os.getpid()
    assert result.exit_code == 0


def test_a_handlers_error_comes_back_as_retryable():
    result = _child("explode").run()
    assert result.status == CHILD_ERROR
    assert result.retryable is True
    assert "RuntimeError: the document would not parse" in result.error


def test_a_non_retryable_error_is_marked_so():
    result = _child("refuse").run()
    assert result.status == CHILD_ERROR
    assert result.retryable is False
    assert "names no document" in result.error


def test_a_child_that_dies_without_an_answer_is_a_crash():
    result = _child("crash", {"code": 7}).run()
    assert result.status == CHILD_CRASHED
    assert result.exit_code == 7
    assert "exit code 7" in result.error


def test_a_handler_that_cannot_be_imported_is_an_error_not_a_hang():
    result = ChildJob("tests.no_such_module:nothing", {}, INFO).run()
    assert result.status == CHILD_ERROR
    assert "ModuleNotFoundError" in result.error


def test_kill_stops_a_running_child():
    child = _child("sleep", {"seconds": 60})
    results: List[Any] = []
    thread = threading.Thread(target=lambda: results.append(child.run()))
    began = time.monotonic()
    thread.start()
    while child.pid is None and time.monotonic() - began < 10:
        time.sleep(0.02)
    assert child.rss_mb() is None or child.rss_mb() > 0
    child.kill()
    thread.join(15)
    assert results and results[0].status == CHILD_KILLED
    assert results[0].exit_code not in (0, None)
    assert time.monotonic() - began < 20


def test_a_child_killed_before_it_starts_never_runs():
    child = _child("double", {"n": 1})
    child.kill()
    result = child.run()
    assert result.status == CHILD_KILLED
    assert child.pid is None


def test_the_child_logs_with_the_jobs_fields():
    result = _child("log_fields").run()
    assert result.status == CHILD_OK
    assert result.value == {"job_id": "j-1", "kind": "test.child", "tenant_id": None, "attempt": 1}


def test_rss_of_this_process_is_readable_and_of_a_missing_one_is_none():
    assert child_rss_mb(os.getpid()) > 1
    assert child_rss_mb(2_000_000_000) is None


# ── Through the runner ───────────────────────────────────────────────────────────────────────


def _runner_for(spec: JobHandler, queue: InMemoryJobQueue) -> JobRunner:
    return JobRunner(
        queue,
        handlers=HandlerRegistry([spec]),
        pools=[JobPool("test", ("*",), 4, None)],
        worker_id="w-test",
        handle_factory=lambda: None,
        kill_grace_seconds=1.0,
    )


def _spec(function: str, **kw: Any) -> JobHandler:
    kind = JobKind(f"test.{function}", max_attempts=3, lease_seconds=5, backoff=BackoffPolicy(base_seconds=30))
    return JobHandler(kind, f"{HANDLERS}:{function}", **kw)


def _enqueue(queue: InMemoryJobQueue, spec: JobHandler, payload: dict | None = None) -> str:
    job, _ = queue.enqueue(NewJob(spec.name, idempotency_key(spec.name, "1"), payload or {}), spec.kind)
    return job.id


async def _run_to_end(runner: JobRunner) -> None:
    assert await runner.run_once() == 1
    await runner.drain(30)


def test_the_runner_runs_a_process_kind_in_a_child_and_keeps_its_result():
    spec = _spec("double")
    queue = InMemoryJobQueue()
    job_id = _enqueue(queue, spec, {"n": 4})
    asyncio.run(_run_to_end(_runner_for(spec, queue)))
    done = queue.get(job_id)
    assert done.state is JobState.SUCCEEDED
    assert done.result["doubled"] == 8
    assert done.result["pid"] != os.getpid()


def test_a_child_past_its_time_limit_is_killed_and_the_job_retried():
    spec = _spec("sleep", time_limit_seconds=1.0)
    queue = InMemoryJobQueue()
    job_id = _enqueue(queue, spec)
    before = job_runner.runner_status()["timed_out_total"]
    began = time.monotonic()
    asyncio.run(_run_to_end(_runner_for(spec, queue)))
    assert time.monotonic() - began < 20  # stopped, not left to sleep its 60 s
    job = queue.get(job_id)
    assert job.state is JobState.QUEUED  # retried per its policy
    assert job.attempts == 1
    assert job.last_error == "time limit of 1 s exceeded"
    assert job_runner.runner_status()["timed_out_total"] == before + 1


def test_a_child_past_its_time_limit_fails_for_good_when_its_policy_says_fail():
    spec = _spec("sleep", time_limit_seconds=1.0, on_limit=ON_LIMIT_FAIL)
    queue = InMemoryJobQueue()
    job_id = _enqueue(queue, spec)
    asyncio.run(_run_to_end(_runner_for(spec, queue)))
    assert queue.get(job_id).state is JobState.FAILED


def test_a_child_over_its_memory_limit_is_killed(monkeypatch):
    monkeypatch.setattr(job_runner, "MEMORY_CHECK_SECONDS", 0.1)
    # The child sleeps; report it as using 900 MiB once it is up.
    monkeypatch.setattr(job_child.ChildJob, "rss_mb", lambda self: 900.0 if self.pid else None)
    spec = _spec("sleep", memory_limit_mb=256)
    queue = InMemoryJobQueue()
    job_id = _enqueue(queue, spec)
    before = job_runner.runner_status()["memory_killed_total"]
    asyncio.run(_run_to_end(_runner_for(spec, queue)))
    job = queue.get(job_id)
    assert job.state is JobState.QUEUED
    assert job.last_error == "memory limit of 256 MiB exceeded (the job used 900 MiB)"
    assert job_runner.runner_status()["memory_killed_total"] == before + 1


def test_a_child_under_its_memory_limit_is_left_alone(monkeypatch):
    monkeypatch.setattr(job_runner, "MEMORY_CHECK_SECONDS", 0.05)
    spec = _spec("sleep", memory_limit_mb=4096)
    queue = InMemoryJobQueue()
    job_id = _enqueue(queue, spec, {"seconds": 0.5})
    asyncio.run(_run_to_end(_runner_for(spec, queue)))
    assert queue.get(job_id).state is JobState.SUCCEEDED


def test_a_crashed_child_is_retried_and_a_refusing_one_is_not():
    for function, state in (("crash", JobState.QUEUED), ("explode", JobState.QUEUED), ("refuse", JobState.FAILED)):
        spec = _spec(function)
        queue = InMemoryJobQueue()
        job_id = _enqueue(queue, spec)
        asyncio.run(_run_to_end(_runner_for(spec, queue)))
        job = queue.get(job_id)
        assert job.state is state, function
        assert job.last_error


def test_shutdown_kills_a_child_and_hands_its_job_back():
    spec = _spec("sleep")
    queue = InMemoryJobQueue()
    job_id = _enqueue(queue, spec)
    runner = _runner_for(spec, queue)

    async def run() -> None:
        assert await runner.run_once() == 1
        await asyncio.sleep(0.5)
        await runner.drain(0)

    began = time.monotonic()
    asyncio.run(run())
    assert time.monotonic() - began < 20
    back = queue.get(job_id)
    assert back.state is JobState.QUEUED
    assert back.attempts == 0  # handed back: the attempt is not counted
