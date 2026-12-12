"""The request side of a job: submit, look up, cancel, hand over a document (JOB-1.6, #7904)."""

from __future__ import annotations

import io
import threading
import time

import pytest

from app import job_submit, toolchain_runner
from app.document_store import FilesystemDocumentStore
from app.job_contract import JobKind, JobState, PayloadTooLargeError
from app.job_queue_memory import InMemoryJobQueue
from app.job_queue_pg import PostgresJobQueue

_KIND = JobKind("test.work")
_TENANT = "550e8400-e29b-41d4-a716-446655440000"


def test_submit_adds_a_queued_job_for_the_tenant():
    job = job_submit.submit_job(_KIND, {"n": 1}, tenant_id=_TENANT)
    assert (job.kind, job.state, job.tenant_id, job.payload) == ("test.work", JobState.QUEUED, _TENANT, {"n": 1})
    assert job_submit.get_job(job.id).id == job.id


def test_every_submit_without_a_key_is_its_own_job():
    first = job_submit.submit_job(_KIND, {}, tenant_id=_TENANT)
    second = job_submit.submit_job(_KIND, {}, tenant_id=_TENANT)
    assert first.id != second.id


def test_two_submits_with_one_key_are_one_job():
    first = job_submit.submit_job(_KIND, {"n": 1}, tenant_id=_TENANT, key="run-7")
    second = job_submit.submit_job(_KIND, {"n": 2}, tenant_id=_TENANT, key="run-7")
    assert second.id == first.id and second.payload == {"n": 1}


def test_submit_takes_a_priority():
    assert job_submit.submit_job(_KIND, {}, tenant_id=None, priority=0).priority == 0
    assert job_submit.submit_job(_KIND, {}, tenant_id=None).priority == _KIND.priority


def test_a_payload_over_the_limit_is_refused():
    with pytest.raises(PayloadTooLargeError):
        job_submit.submit_job(_KIND, {"blob": "x" * (65 * 1024)}, tenant_id=_TENANT)


def test_cancel_ends_a_queued_job_and_asks_a_running_one():
    queued = job_submit.submit_job(_KIND, {}, tenant_id=_TENANT)
    assert job_submit.cancel_job(queued.id).state == JobState.CANCELLED

    running = job_submit.submit_job(_KIND, {}, tenant_id=_TENANT)
    job_submit.job_queue().claim("worker-1", [_KIND], limit=1)
    asked = job_submit.cancel_job(running.id)
    assert asked.state == JobState.RUNNING and asked.cancel_requested

    assert job_submit.cancel_job("00000000-0000-0000-0000-000000000000") is None
    assert job_submit.get_job("00000000-0000-0000-0000-000000000000") is None


def test_the_queue_can_be_replaced_and_falls_back_to_postgresql():
    mine = InMemoryJobQueue()
    job_submit.set_job_queue(mine)
    assert job_submit.job_queue() is mine
    job_submit.set_job_queue(None)
    assert isinstance(job_submit.job_queue(), PostgresJobQueue)
    assert job_submit.job_queue() is job_submit.job_queue()


def test_a_document_goes_to_the_store_and_comes_back(tmp_path, monkeypatch):
    store = FilesystemDocumentStore(path=str(tmp_path))
    monkeypatch.setattr(job_submit, "_document_store", lambda: store)

    reference = job_submit.stash_job_document(_TENANT, b"openapi: 3.1.0\n", "application/yaml")

    assert set(reference) == {"tenant_id", "sha256", "size_bytes"}
    assert reference["tenant_id"] == _TENANT and reference["size_bytes"] == 15
    assert job_submit.load_job_document(reference) == b"openapi: 3.1.0\n"
    # A stream is read to its end; the same bytes are the same object.
    assert job_submit.stash_job_document(_TENANT, io.BytesIO(b"openapi: 3.1.0\n")) == reference


def test_a_missing_document_says_so(tmp_path, monkeypatch):
    store = FilesystemDocumentStore(path=str(tmp_path))
    monkeypatch.setattr(job_submit, "_document_store", lambda: store)
    reference = job_submit.stash_job_document(_TENANT, b"gone soon")
    store.delete(reference["tenant_id"], reference["sha256"])

    with pytest.raises(job_submit.JobDocumentMissingError, match="no longer in the document store"):
        job_submit.load_job_document(reference)
    with pytest.raises(job_submit.JobDocumentMissingError, match="no document reference"):
        job_submit.load_job_document({})


def _finished(**fields):
    """A succeeded job with the given result fields."""
    from app.job_contract import Job

    base = dict(
        id="j",
        kind="test.work",
        state=JobState.SUCCEEDED,
        tenant_id=_TENANT,
        priority=100,
        payload={},
        payload_version=1,
        idempotency_key="test.work:1",
        attempts=1,
        max_attempts=1,
    )
    return Job(**{**base, **fields})


def test_a_large_result_goes_to_the_store_and_comes_back(tmp_path, monkeypatch):
    """JOB-1.13 (#7996): a result over the row limit is kept as ``result_ref``."""
    store = FilesystemDocumentStore(path=str(tmp_path))
    monkeypatch.setattr(job_submit, "_document_store", lambda: store)

    ref = job_submit.stash_job_result(_TENANT, {"status": {"state": "completed"}, "big": "x" * 10})
    assert ref.startswith(job_submit.RESULT_REF_PREFIX + _TENANT + "/")

    stored = _finished(result={"state": "completed"}, result_ref=ref)
    assert job_submit.load_job_result(stored) == {"status": {"state": "completed"}, "big": "x" * 10}
    assert job_submit.load_job_result(_finished(result={"count": 1})) == {"count": 1}
    assert job_submit.load_job_result(_finished()) is None


def test_a_result_ref_that_is_not_one_says_so(tmp_path, monkeypatch):
    store = FilesystemDocumentStore(path=str(tmp_path))
    monkeypatch.setattr(job_submit, "_document_store", lambda: store)
    with pytest.raises(job_submit.JobDocumentMissingError):
        job_submit.load_job_result(_finished(result_ref="s3://elsewhere"))
    not_json = job_submit.stash_job_document(_TENANT, b"\xff\xfe")
    ref = f"{job_submit.RESULT_REF_PREFIX}{_TENANT}/{not_json['sha256']}"
    with pytest.raises(job_submit.JobDocumentMissingError, match="not JSON"):
        job_submit.load_job_result(_finished(result_ref=ref))


def test_blocking_tool_runs_share_one_cap(monkeypatch):
    """#7548: ``run_tool_blocking`` builds a runner per call, so the cap must live outside it."""
    monkeypatch.setattr(toolchain_runner, "_blocking_slots", threading.BoundedSemaphore(2))
    lock = threading.Lock()
    state = {"active": 0, "peak": 0}

    async def _slow_run(self, key, args=(), **_kwargs):
        with lock:
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
        time.sleep(0.05)
        with lock:
            state["active"] -= 1
        return key

    monkeypatch.setattr(toolchain_runner.ToolchainRunner, "run", _slow_run)

    results: list = []
    callers = [
        threading.Thread(target=lambda: results.append(toolchain_runner.run_tool_blocking("any-tool")))
        for _ in range(6)
    ]
    for caller in callers:
        caller.start()
    for caller in callers:
        caller.join(timeout=30)

    assert results == ["any-tool"] * 6
    assert state["peak"] == 2
