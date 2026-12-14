"""Tests for the ``mcp.probe`` job kind (JOB-1.19, #8002).

DB-free: the handler gets a :class:`~unittest.mock.MagicMock` database on its context and a fake
probe runner. Covers:

* a ``running`` run is rebuilt from its audit row and completed, its answer the route's ``200``;
* a run that already ended is never sent again — its stored outcome is answered;
* the worker re-checks the gates with its own settings, and has no runner, no endpoint or a failing
  run answered and closed;
* a cancel (queued or running) and a worker stop close the run, so no ``running`` row is left;
* the run's own row is not counted against the tenant's concurrency cap;
* the time bound on the usage SQL (#7539).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from app import job_submit, mcp_probe_jobs
from app import mcp_probe as mp
from app.database import Database
from app.job_contract import JobState
from app.job_handlers import JobContext, NonRetryableJobError
from app.mcp_probe_jobs import (
    CANCELLED_REASON,
    INTERRUPTED_REASON,
    MCP_PROBE,
    PROBE_RUN_STALE_SECONDS,
    cancel_probe,
    probe_handlers,
    probe_payload,
    run_mcp_probe_job,
    submit_probe,
)

_TENANT = "99999999-9999-9999-9999-999999999999"
_EP = "11111111-1111-1111-1111-111111111111"
_V1 = "22222222-2222-2222-2222-222222222222"
_RUN = "55555555-5555-5555-5555-555555555555"
_NOW = datetime(2026, 12, 13, 12, 0, 0, tzinfo=timezone.utc)


class _FakeTransport:
    async def send(self, method, params):
        if method == "tools/list":
            return mp.ProbeResponse(ok=True, error_code=None, result_keys=("tools",))
        if method.startswith("$apiome.probe/"):
            return mp.ProbeResponse(ok=True, error_code=-32601)
        return mp.ProbeResponse(ok=True)


async def _factory(endpoint, consent, isolation):
    return _FakeTransport()


def _consent() -> mp.ConsentRecord:
    return mp.ConsentRecord(
        target_endpoint_id=_EP,
        target_locator="https://mcp.acme.example/mcp",
        transport="http",
        allowlisted=True,
        ownership_declared=True,
        acknowledged_by="user-1",
        acknowledged_at=_NOW.isoformat(),
        test_identity="cred-1",
        dedicated_credentials=True,
        explicit_approval=False,
    )


def _run_row(**overrides):
    row = {
        "id": _RUN,
        "status": "running",
        "consent": _consent().as_dict(),
        "limits": mp.ProbeLimits(max_requests=50).as_dict(),
        "isolation": None,
        "report": None,
        "refusal_reason": None,
    }
    row.update(overrides)
    return row


def _db(run=None):
    db = MagicMock()
    db.get_mcp_probe_run.return_value = run if run is not None else _run_row()
    db.get_mcp_endpoint.return_value = {
        "id": _EP,
        "tenant_id": _TENANT,
        "endpoint_url": "https://mcp.acme.example/mcp",
        "transport": "streamable_http",
    }
    db.get_mcp_endpoint_version.return_value = {
        "id": _V1,
        "protocol_version": "2025-06-18",
        "server_name": "acme",
        "server_version": "1.0.0",
        "capabilities": {"authentication": {"required": True}},
    }
    db.get_mcp_capability_items.return_value = [
        {
            "item_type": "tool",
            "name": "echo",
            "description": "Echoes text.",
            "input_schema": {"type": "object"},
            "raw": {},
            "ordinal": 0,
        }
    ]
    # The run itself is one of the running rows the usage counts.
    db.get_mcp_probe_tenant_usage.return_value = {"active_runs": 1, "runs_last_hour": 1}
    return db


def _context(db, *, cancel=False) -> JobContext:
    context = JobContext(
        job_id="job-1",
        kind=MCP_PROBE.name,
        tenant_id=_TENANT,
        attempt=1,
        payload=probe_payload(
            tenant_id=_TENANT, run_id=_RUN, endpoint_id=_EP, version_id=_V1, profile="safe-active"
        ),
        db=db,
    )
    if cancel:
        context.request_cancel()
    return context


@pytest.fixture
def probing(monkeypatch):
    """Probing on (one run per tenant at a time) and a fake runner registered."""
    monkeypatch.setattr("app.config.settings.mcp_probe_enabled", True)
    monkeypatch.setattr("app.config.settings.mcp_probe_max_concurrent_per_tenant", 1)
    monkeypatch.setattr("app.config.settings.mcp_probe_max_runs_per_hour_per_tenant", 20)
    mcp_probe_jobs.register_probe_runner(_factory)
    yield
    mcp_probe_jobs.register_probe_runner(None)


async def test_a_running_run_completes_and_answers_200(probing):
    db = _db()

    result = await run_mcp_probe_job(_context(db))

    assert result["http_status"] == 200
    assert result["body"]["run_id"] == _RUN
    assert result["body"]["profile"] == "safe-active"
    db.complete_mcp_probe_run.assert_called_once()
    assert db.complete_mcp_probe_run.call_args.args == (_RUN,)
    # The run's own row is not counted against a cap of one: it is not refused by itself.
    db.refuse_mcp_probe_run.assert_not_called()
    assert db.get_mcp_probe_tenant_usage.call_args.kwargs["running_stale_seconds"] == PROBE_RUN_STALE_SECONDS


async def test_a_finished_run_is_never_sent_again(probing):
    report = {"profile": "safe-active", "exploited_count": 0}
    db = _db(_run_row(status="completed", report=report))

    result = await run_mcp_probe_job(_context(db))

    assert result == {"http_status": 200, "body": {**report, "run_id": _RUN}}
    db.get_mcp_endpoint.assert_not_called()
    db.complete_mcp_probe_run.assert_not_called()


@pytest.mark.parametrize("status, http_status", [("refused", 403), ("failed", 502)])
async def test_an_ended_run_answers_its_stored_outcome(probing, status, http_status):
    db = _db(_run_row(status=status, refusal_reason="nope"))
    result = await run_mcp_probe_job(_context(db))
    assert result["http_status"] == http_status
    assert "nope" in result["body"]["detail"]


async def test_a_missing_run_answers_404(probing):
    db = _db()
    db.get_mcp_probe_run.return_value = None
    result = await run_mcp_probe_job(_context(db))
    assert result["http_status"] == 404


async def test_the_worker_rechecks_the_kill_switch(probing, monkeypatch):
    monkeypatch.setattr("app.config.settings.mcp_probe_enabled", False)
    db = _db()

    result = await run_mcp_probe_job(_context(db))

    assert result["http_status"] == 403
    db.refuse_mcp_probe_run.assert_called_once()
    db.complete_mcp_probe_run.assert_not_called()


async def test_a_worker_without_a_runner_closes_the_run_with_503(probing):
    mcp_probe_jobs.register_probe_runner(None)
    db = _db()

    result = await run_mcp_probe_job(_context(db))

    assert result["http_status"] == 503
    db.fail_mcp_probe_run.assert_called_once()


async def test_a_deleted_version_closes_the_run_with_404(probing):
    db = _db()
    db.get_mcp_endpoint_version.return_value = None
    result = await run_mcp_probe_job(_context(db))
    assert result["http_status"] == 404
    db.fail_mcp_probe_run.assert_called_once()


async def test_a_failing_run_is_closed_and_answers_502(probing):
    async def _broken(endpoint, consent, isolation):
        raise RuntimeError("sandbox unavailable")

    mcp_probe_jobs.register_probe_runner(_broken)
    db = _db()

    result = await run_mcp_probe_job(_context(db))

    assert result["http_status"] == 502
    assert "sandbox unavailable" in result["body"]["detail"]
    db.fail_mcp_probe_run.assert_called_once()


async def test_a_cancel_before_it_starts_closes_the_run(probing):
    db = _db()
    result = await run_mcp_probe_job(_context(db, cancel=True))
    assert result["http_status"] == 409
    db.fail_mcp_probe_run.assert_called_once_with(_RUN, reason=CANCELLED_REASON)


async def test_a_worker_stop_closes_the_run_instead_of_repeating_it(probing):
    async def _stopped(endpoint, consent, isolation):
        raise asyncio.CancelledError()

    mcp_probe_jobs.register_probe_runner(_stopped)
    db = _db()

    with pytest.raises(asyncio.CancelledError):
        await run_mcp_probe_job(_context(db))

    db.fail_mcp_probe_run.assert_called_once_with(_RUN, reason=INTERRUPTED_REASON)


async def test_a_payload_without_a_run_fails_for_good():
    context = _context(_db())
    context.payload = {"tenant_id": _TENANT}
    with pytest.raises(NonRetryableJobError):
        await run_mcp_probe_job(context)


def test_cancelling_a_queued_probe_closes_its_run():
    db = MagicMock()
    job = submit_probe(
        probe_payload(tenant_id=_TENANT, run_id=_RUN, endpoint_id=_EP, version_id=_V1, profile="safe-active")
    )

    cancelled = cancel_probe(job.id, db=db)

    assert cancelled.state is JobState.CANCELLED
    db.fail_mcp_probe_run.assert_called_once_with(_RUN, reason=CANCELLED_REASON)


def test_one_run_is_one_job():
    payload = probe_payload(tenant_id=_TENANT, run_id=_RUN, endpoint_id=_EP, version_id=_V1, profile="safe-active")
    assert submit_probe(payload).id == submit_probe(payload).id


async def test_the_inline_hook_runs_queued_probes(probing, monkeypatch):
    db = _db()
    job = submit_probe(
        probe_payload(tenant_id=_TENANT, run_id=_RUN, endpoint_id=_EP, version_id=_V1, profile="safe-active")
    )
    assert await mcp_probe_jobs.run_queued_probes(db) == 1
    assert job_submit.get_job(job.id).state is JobState.SUCCEEDED


def test_the_kind_runs_once_and_is_registered():
    (handler,) = probe_handlers()
    assert handler.name == "mcp.probe"
    assert handler.mode == "async"
    assert handler.on_limit == "fail"
    assert MCP_PROBE.max_attempts == 1

    from app.job_routes import FEATURE_CANCEL, RESULT_PERMISSIONS, cancel_permission
    from app.permissions import Action, Resource

    assert "mcp.probe" in FEATURE_CANCEL
    assert RESULT_PERMISSIONS["mcp.probe"] == (Resource.MCP_CATALOG, Action.EDIT)
    assert cancel_permission("mcp.probe") == (Resource.MCP_CATALOG, Action.EDIT)


# ── Database: the stale bound and the final-state guard (#7539) ─────────────────────────────


def _capture(monkeypatch, db: Database, rows):
    captured = {}

    def _fake(query, params=None):
        captured["query"] = " ".join(query.split())
        captured["params"] = params
        return rows

    monkeypatch.setattr(db, "execute_query", _fake)
    return captured


def test_usage_counts_only_running_rows_younger_than_the_bound(monkeypatch):
    db = Database()
    captured = _capture(monkeypatch, db, [{"active_runs": 2, "runs_last_hour": 5}])

    usage = db.get_mcp_probe_tenant_usage(_TENANT, running_stale_seconds=900)

    assert usage == {"active_runs": 2, "runs_last_hour": 5}
    assert "status = 'running' AND started_at >= CURRENT_TIMESTAMP - make_interval(secs => %s)" in captured["query"]
    assert captured["params"] == (900, _TENANT)


def test_usage_bound_is_at_least_a_second(monkeypatch):
    db = Database()
    captured = _capture(monkeypatch, db, [{}])
    assert db.get_mcp_probe_tenant_usage(_TENANT, running_stale_seconds=0) == {"active_runs": 0, "runs_last_hour": 0}
    assert captured["params"] == (1, _TENANT)


@pytest.mark.parametrize("method", ["fail_mcp_probe_run", "refuse_mcp_probe_run"])
def test_closing_a_run_never_rewrites_a_final_one(monkeypatch, method):
    db = Database()
    captured = _capture(monkeypatch, db, [])
    getattr(db, method)(_RUN, reason="x")
    assert "WHERE id = %s::uuid AND status = 'running'" in captured["query"]


def test_reading_a_run_by_id(monkeypatch):
    db = Database()
    captured = _capture(monkeypatch, db, [{"id": _RUN, "status": "running"}])
    assert db.get_mcp_probe_run(_RUN) == {"id": _RUN, "status": "running"}
    assert "FROM apiome.mcp_probe_runs WHERE id = %s::uuid" in captured["query"]
    assert db.get_mcp_probe_run.__doc__
    _capture(monkeypatch, db, [])
    assert db.get_mcp_probe_run(_RUN) is None
