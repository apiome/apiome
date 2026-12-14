"""Tests for the ``mcp.discovery`` job kind (JOB-1.19, #8002).

DB-free: the queue is the test :class:`~app.job_queue_memory.InMemoryJobQueue` (``conftest``) and the
database is a small fake of the discovery rows.

* **Submit** — one row is one job (keyed by the row id); a coalesced request returns the active
  row's job; a row its job left behind (the job ended, the row did not) is closed as
  ``worker_lost`` and a fresh row is queued (#7539).
* **Handler** — runs the pipeline with ``resume`` and the configured timeout; never runs a finished
  row twice; closes a row whose earlier attempt already recorded its version without connecting
  again; closes the row on a cancel; leaves it for the next attempt on any other stop.
* **Cancel** — a queued job's row is closed at once.
* **Registry** — the registry connector queues instead of discovering in the sync.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from app import job_submit, mcp_discovery_engine, mcp_discovery_jobs
from app.job_contract import JobState
from app.job_handlers import JobContext, NonRetryableJobError
from app.mcp_discovery_jobs import (
    CANCELLED_CODE,
    ENDPOINT_GONE_CODE,
    MCP_DISCOVERY,
    WORKER_LOST_CODE,
    cancel_discovery,
    discovery_handlers,
    run_mcp_discovery_job,
    run_queued_discoveries,
    submit_discovery,
    submit_discovery_async,
)

_TENANT = "99999999-9999-9999-9999-999999999999"
_EP = "11111111-1111-1111-1111-111111111111"


def _endpoint() -> Dict[str, Any]:
    return {
        "id": _EP,
        "tenant_id": _TENANT,
        "endpoint_url": "https://mcp.example.com/mcp",
        "transport": "streamable_http",
        "enabled": True,
    }


class _FakeDb:
    """The discovery rows, with the advisory-locked dedupe of ``enqueue_mcp_discovery_job``."""

    def __init__(self) -> None:
        self.rows: Dict[str, Dict[str, Any]] = {}
        self.endpoint: Optional[Dict[str, Any]] = _endpoint()
        self.latest_version: Optional[Dict[str, Any]] = None
        self.enqueue_calls: List[tuple] = []

    def enqueue_mcp_discovery_job(self, endpoint_id, tenant_id, trigger="manual", *, sweep_run_id=None):
        self.enqueue_calls.append((endpoint_id, tenant_id, trigger, sweep_run_id))
        for row in self.rows.values():
            if row["endpoint_id"] == endpoint_id and row["state"] in ("queued", "running"):
                return {"job": dict(row), "deduplicated": True}
        row_id = f"row-{len(self.rows) + 1}"
        self.rows[row_id] = {
            "id": row_id,
            "endpoint_id": endpoint_id,
            "tenant_id": tenant_id,
            "state": "queued",
            "trigger": trigger,
            "result": {},
        }
        return {"job": dict(self.rows[row_id]), "deduplicated": False}

    def get_mcp_discovery_job(self, tenant_id, job_id):
        row = self.rows.get(job_id)
        return dict(row) if row and row["tenant_id"] == tenant_id else None

    def finish_mcp_discovery_job(self, job_id, state, *, result=None, error=None):
        row = self.rows[job_id]
        row.update(state=state, error=error)
        if result is not None:
            row["result"] = result
        return dict(row)

    def get_mcp_endpoint(self, tenant_id, endpoint_id):
        return self.endpoint

    def get_latest_mcp_endpoint_version(self, endpoint_id):
        return self.latest_version


@pytest.fixture
def fake_db(monkeypatch):
    db = _FakeDb()
    monkeypatch.setattr(mcp_discovery_engine, "db", db)
    monkeypatch.setattr("app.config.settings.mcp_discovery_endpoint_timeout_seconds", 150)
    return db


@pytest.fixture
def runs(monkeypatch, fake_db):
    """Replace the pipeline: complete the row and record how it was called."""
    calls: List[Dict[str, Any]] = []

    async def _run(job_id, endpoint, *, timeout_seconds=None, resume=False):
        calls.append({"job_id": job_id, "endpoint": endpoint["id"], "timeout": timeout_seconds, "resume": resume})
        fake_db.finish_mcp_discovery_job(job_id, "completed", result={"version_id": "v1", "changed": True})

    monkeypatch.setattr(mcp_discovery_engine, "run_discovery_job", _run)
    return calls


def _context(row_id: str, *, attempt: int = 1, cancel: bool = False) -> JobContext:
    context = JobContext(
        job_id="job-1",
        kind=MCP_DISCOVERY.name,
        tenant_id=_TENANT,
        attempt=attempt,
        payload={"tenant_id": _TENANT, "endpoint_id": _EP, "discovery_job_id": row_id, "trigger": "manual"},
    )
    if cancel:
        context.request_cancel()
    return context


# ── Submit ─────────────────────────────────────────────────────────────────────────────────


def test_submit_queues_one_job_keyed_by_the_row(fake_db):
    submission = submit_discovery(_TENANT, _endpoint())

    assert submission.deduplicated is False
    assert submission.row["id"] == "row-1"
    job = submission.job
    assert job.kind == "mcp.discovery"
    assert job.state is JobState.QUEUED
    assert job.tenant_id == _TENANT
    assert job.payload == {
        "tenant_id": _TENANT,
        "endpoint_id": _EP,
        "discovery_job_id": "row-1",
        "trigger": "manual",
    }


def test_a_coalesced_submit_returns_the_active_rows_job(fake_db):
    first = submit_discovery(_TENANT, _endpoint())
    second = submit_discovery(_TENANT, _endpoint())

    assert second.deduplicated is True
    assert second.row["id"] == first.row["id"]
    assert second.job.id == first.job.id


def test_sweep_and_registry_jobs_take_background_priority(fake_db):
    manual = submit_discovery(_TENANT, _endpoint())
    fake_db.finish_mcp_discovery_job(manual.row["id"], "completed")
    sweep = submit_discovery(_TENANT, _endpoint(), trigger="sweep", sweep_run_id="run-1")
    assert sweep.job.priority > manual.job.priority
    assert fake_db.enqueue_calls[-1] == (_EP, _TENANT, "sweep", "run-1")


def test_a_row_its_job_left_behind_is_closed_and_replaced(fake_db):
    # The row is still running, but its job ended (its worker was lost on the last attempt).
    first = submit_discovery(_TENANT, _endpoint())
    fake_db.rows[first.row["id"]]["state"] = "running"
    queue = job_submit.job_queue()
    (claimed,) = queue.claim("w1", [MCP_DISCOVERY], limit=1, per_tenant=1)
    queue.fail(claimed, "lease lost", retryable=False)

    second = submit_discovery(_TENANT, _endpoint())

    orphan = fake_db.rows[first.row["id"]]
    assert orphan["state"] == "failed"
    assert orphan["result"]["error"]["code"] == WORKER_LOST_CODE
    assert orphan["error"].startswith(f"{WORKER_LOST_CODE}: ")
    assert second.deduplicated is False
    assert second.row["id"] != first.row["id"]
    assert second.job.id != first.job.id
    assert second.job.state is JobState.QUEUED


def test_a_row_from_before_the_queue_gets_a_job_that_resumes_it(fake_db):
    # A row the old in-process path left running has no job yet: submitting creates one for it.
    fake_db.rows["row-old"] = {
        "id": "row-old",
        "endpoint_id": _EP,
        "tenant_id": _TENANT,
        "state": "running",
        "trigger": "manual",
        "result": {},
    }
    submission = submit_discovery(_TENANT, _endpoint())
    assert submission.deduplicated is True
    assert submission.row["id"] == "row-old"
    assert submission.job.payload["discovery_job_id"] == "row-old"
    assert submission.job.state is JobState.QUEUED


async def test_submit_async_leaves_the_job_queued(fake_db, runs):
    submission = await submit_discovery_async(_TENANT, _endpoint())
    assert submission.job.state is JobState.QUEUED
    assert runs == []  # the API process runs nothing


async def test_the_inline_hook_runs_the_job_as_a_worker_would(fake_db, runs, monkeypatch):
    monkeypatch.setattr(mcp_discovery_jobs, "_run_inline", True)
    submission = await submit_discovery_async(_TENANT, _endpoint())
    assert runs == [{"job_id": "row-1", "endpoint": _EP, "timeout": 150.0, "resume": True}]
    assert job_submit.get_job(submission.job.id).state is JobState.SUCCEEDED
    assert fake_db.rows["row-1"]["state"] == "completed"


# ── Handler ────────────────────────────────────────────────────────────────────────────────


async def test_handler_runs_the_pipeline_and_returns_the_rows_result(fake_db, runs):
    submit_discovery(_TENANT, _endpoint())

    result = await run_mcp_discovery_job(_context("row-1"))

    assert runs == [{"job_id": "row-1", "endpoint": _EP, "timeout": 150.0, "resume": True}]
    assert result == {
        "discovery_job_id": "row-1",
        "endpoint_id": _EP,
        "state": "completed",
        "version_id": "v1",
        "changed": True,
    }


async def test_handler_never_runs_a_finished_row_twice(fake_db, runs):
    submit_discovery(_TENANT, _endpoint())
    fake_db.finish_mcp_discovery_job("row-1", "completed", result={"version_id": "v0"})

    result = await run_mcp_discovery_job(_context("row-1", attempt=2))

    assert runs == []
    assert result["skipped"] is True
    assert result["version_id"] == "v0"


async def test_handler_closes_from_a_version_an_earlier_attempt_recorded(fake_db, runs):
    # Attempt 1 stored the version, then the worker died before it closed the row.
    submit_discovery(_TENANT, _endpoint())
    fake_db.rows["row-1"]["state"] = "running"
    fake_db.latest_version = {
        "id": "v9",
        "version_seq": 9,
        "version_tag": "2026-12-13T12:00Z",
        "surface_fingerprint": "fp",
        "discovery_job_id": "row-1",
    }

    result = await run_mcp_discovery_job(_context("row-1", attempt=2))

    assert runs == []  # no second connect, no second version, no second webhook
    assert fake_db.rows["row-1"]["state"] == "completed"
    assert result["version_id"] == "v9"
    assert result["recovered"] is True
    assert result["resumed"] is True


async def test_handler_closes_a_row_whose_endpoint_was_deleted(fake_db, runs):
    submit_discovery(_TENANT, _endpoint())
    fake_db.endpoint = None

    result = await run_mcp_discovery_job(_context("row-1"))

    assert runs == []
    assert result["state"] == "failed"
    assert fake_db.rows["row-1"]["result"]["error"]["code"] == ENDPOINT_GONE_CODE


async def test_handler_closes_the_row_when_cancelled_before_it_starts(fake_db, runs):
    submit_discovery(_TENANT, _endpoint())

    result = await run_mcp_discovery_job(_context("row-1", cancel=True))

    assert runs == []
    assert result["state"] == "failed"
    assert fake_db.rows["row-1"]["result"]["error"]["code"] == CANCELLED_CODE


async def test_handler_with_a_gone_row_does_nothing(fake_db, runs):
    result = await run_mcp_discovery_job(_context("row-missing"))
    assert result["skipped"] is True
    assert runs == []


async def test_handler_without_a_row_id_fails_for_good(fake_db):
    context = _context("row-1")
    context.payload = {"tenant_id": _TENANT, "endpoint_id": _EP}
    with pytest.raises(NonRetryableJobError):
        await run_mcp_discovery_job(context)


async def _cancelled_run(job_id, endpoint, *, timeout_seconds=None, resume=False):
    raise asyncio.CancelledError()


async def test_a_cancel_while_running_closes_the_row(fake_db, monkeypatch):
    submit_discovery(_TENANT, _endpoint())
    monkeypatch.setattr(mcp_discovery_engine, "run_discovery_job", _cancelled_run)

    with pytest.raises(asyncio.CancelledError):
        await run_mcp_discovery_job(_context_cancelled_after_start(_context("row-1")))

    assert fake_db.rows["row-1"]["result"]["error"]["code"] == CANCELLED_CODE


def _context_cancelled_after_start(context: JobContext) -> JobContext:
    """A context whose cancel flag reads unset at the start of the run and set afterwards."""
    reads = {"n": 0}

    class _Late(JobContext):
        @property
        def cancel_requested(self) -> bool:  # type: ignore[override]
            reads["n"] += 1
            return reads["n"] > 1

    return _Late(
        job_id=context.job_id,
        kind=context.kind,
        tenant_id=context.tenant_id,
        attempt=context.attempt,
        payload=context.payload,
    )


async def test_any_other_stop_leaves_the_row_for_the_next_attempt(fake_db, monkeypatch):
    # Shutdown, a lost lease or the time limit: the row stays running and the job's next attempt
    # (or the next submit, once the job has ended) takes it up.
    submit_discovery(_TENANT, _endpoint())
    fake_db.rows["row-1"]["state"] = "running"
    monkeypatch.setattr(mcp_discovery_engine, "run_discovery_job", _cancelled_run)

    with pytest.raises(asyncio.CancelledError):
        await run_mcp_discovery_job(_context("row-1"))

    assert fake_db.rows["row-1"]["state"] == "running"


# ── Cancel ─────────────────────────────────────────────────────────────────────────────────


def test_cancelling_a_queued_discovery_closes_its_row(fake_db):
    submission = submit_discovery(_TENANT, _endpoint())

    job = cancel_discovery(submission.job.id)

    assert job.state is JobState.CANCELLED
    assert fake_db.rows["row-1"]["state"] == "failed"
    assert fake_db.rows["row-1"]["result"]["error"]["code"] == CANCELLED_CODE


def test_cancelling_a_running_discovery_leaves_the_row_to_its_handler(fake_db):
    submission = submit_discovery(_TENANT, _endpoint())
    job_submit.job_queue().claim("w1", [MCP_DISCOVERY], limit=1, per_tenant=1)

    job = cancel_discovery(submission.job.id)

    assert job.state is JobState.RUNNING
    assert job.cancel_requested is True
    assert fake_db.rows["row-1"]["state"] == "queued"


def test_cancelling_an_unknown_job_is_none(fake_db):
    assert cancel_discovery("no-such-job") is None


def test_the_job_route_cancels_through_the_discovery():
    from app.job_routes import FEATURE_CANCEL, cancel_permission
    from app.permissions import Action, Resource

    assert "mcp.discovery" in FEATURE_CANCEL
    assert cancel_permission("mcp.discovery") == (Resource.MCP_CATALOG, Action.EDIT)


# ── Registration and other callers ──────────────────────────────────────────────────────────


def test_handler_is_bounded_by_the_discovery_settings(monkeypatch):
    monkeypatch.setattr("app.config.settings.mcp_discovery_max_concurrency", 3)
    monkeypatch.setattr("app.config.settings.mcp_discovery_endpoint_timeout_seconds", 90)
    (handler,) = discovery_handlers()
    assert handler.name == "mcp.discovery"
    assert handler.mode == "async"
    assert handler.max_running == 3
    assert handler.time_limit_seconds == 90 + mcp_discovery_jobs.TIME_LIMIT_MARGIN_SECONDS
    assert handler.on_limit == "fail"
    assert MCP_DISCOVERY.max_attempts == 3


async def test_run_queued_discoveries_records_a_crash_as_the_jobs_failure(fake_db, monkeypatch):
    submission = submit_discovery(_TENANT, _endpoint())

    async def _boom(job_id, endpoint, *, timeout_seconds=None, resume=False):
        raise RuntimeError("boom")

    monkeypatch.setattr(mcp_discovery_engine, "run_discovery_job", _boom)
    assert await run_queued_discoveries() == 1
    assert job_submit.get_job(submission.job.id).state is JobState.FAILED


def test_the_registry_connector_queues_instead_of_discovering(monkeypatch):
    from app import mcp_registry_connector_source

    seen = []
    monkeypatch.setattr("app.config.settings.mcp_discovery_enabled", True)
    monkeypatch.setattr(
        mcp_discovery_jobs,
        "submit_discovery",
        lambda tenant_id, endpoint, *, trigger="manual", sweep_run_id=None: seen.append((tenant_id, trigger))
        or SimpleNamespace(),
    )
    assert mcp_registry_connector_source._default_discover(_endpoint()) is None
    assert seen == [(_TENANT, "registry")]


def test_the_registry_connector_queues_nothing_when_discovery_is_off(monkeypatch):
    from app import mcp_registry_connector_source

    monkeypatch.setattr("app.config.settings.mcp_discovery_enabled", False)

    def _no_submit(*_a, **_k):  # pragma: no cover - must not be called
        raise AssertionError("discovery is off")

    monkeypatch.setattr(mcp_discovery_jobs, "submit_discovery", _no_submit)
    assert mcp_registry_connector_source._default_discover(_endpoint()) is None
