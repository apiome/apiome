"""Tests for the MCP endpoint reachability / latency probe sweep (V2-MCP-27.3 / MCAT-13.3, #3713).

All DB-free, three layers:

* **DB layer** — the due-selection, record, history and prune methods build the right SQL (live,
  enabled, non-stdio endpoints; quarantined ones included; least recently probed first) and guard
  their inputs.
* **Probe** — :func:`probe_endpoint` runs the ``initialize`` handshake only, times it, and turns every
  failure (classified error, timeout, credential-read crash) into a ``down`` result, never a raise.
* **Sweep** — :func:`process_mcp_health_sweep` honours the kill switch, queues one
  ``mcp.health_check`` job per due endpoint (once per cadence slot), and isolates a failed prune.
* **Job** — :func:`run_mcp_health_check_job` probes with the configured timeout and records one row;
  it records nothing when the kill switch is off, the endpoint is gone, or a check newer than the
  job already exists (a retried job never writes twice) (JOB-1.19, #8002).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import job_submit, mcp_health_sweep
from app.database import Database
from app.job_handlers import JobContext, NonRetryableJobError
from app.mcp_client.transport_http import McpHttpStatusError, McpTransportError
from app.mcp_health_sweep import (
    HEALTH_CHECK_RETENTION_DAYS,
    MCP_HEALTH_CHECK,
    ProbeResult,
    health_check_handlers,
    health_check_key,
    probe_endpoint,
    process_mcp_health_sweep,
    run_mcp_health_check_job,
)

_EP1 = "11111111-1111-1111-1111-111111111111"
_EP2 = "22222222-2222-2222-2222-222222222222"
_EP3 = "33333333-3333-3333-3333-333333333333"


def _endpoint(endpoint_id: str, transport: str = "streamable_http") -> dict:
    return {
        "id": endpoint_id,
        "tenant_id": "t1",
        "slug": f"ep-{endpoint_id[:4]}",
        "endpoint_url": "https://mcp.example.com/mcp",
        "transport": transport,
    }


# ===========================================================================
# DB LAYER
# ===========================================================================


def _capture(monkeypatch, db: Database, method: str, result):
    captured = {}

    def _fake(query, params=None):
        captured["query"] = query
        captured["params"] = params
        return result

    monkeypatch.setattr(db, method, _fake)
    return captured


def test_list_due_health_endpoints_sql(monkeypatch):
    db = Database()
    captured = _capture(monkeypatch, db, "execute_query", [_endpoint(_EP1)])

    rows = db.list_due_mcp_health_endpoints(cadence_seconds=300, limit=50)

    assert [r["id"] for r in rows] == [_EP1]
    q = captured["query"]
    assert "deleted_at IS NULL" in q
    assert "AND enabled\n" in q
    # A stdio server has no URL to probe.
    assert "transport <> 'stdio'" in q
    # Quarantine pauses discovery, not monitoring: a down server must be seen coming back.
    where = q.split("WHERE deleted_at IS NULL", 1)[1]
    assert "quarantined_at" not in where
    assert "next_discovery_after" not in where
    # The stored latest probe (V426), not a max(checked_at) over every endpoint's history.
    assert "apiome.mcp_endpoint_health_checks" not in q
    assert "COALESCE(last_health_checked_at, '-infinity'::timestamptz)\n" in q
    assert "now() - make_interval(secs => %s)" in q
    assert "ORDER BY COALESCE(last_health_checked_at, '-infinity'::timestamptz) ASC, created_at ASC" in q
    assert "LIMIT %s" in q
    assert captured["params"] == (300, 50)


def test_list_due_health_endpoints_clamps_cadence_and_limit(monkeypatch):
    db = Database()
    captured = _capture(monkeypatch, db, "execute_query", [])
    db.list_due_mcp_health_endpoints(cadence_seconds=0, limit=-3)
    assert captured["params"] == (1, 1)


def test_record_health_check_uses_wall_clock_and_drops_error_for_up(monkeypatch):
    db = Database()
    captured = _capture(monkeypatch, db, "execute_query", [{"id": "h1", "status": "up"}])

    row = db.record_mcp_health_check(_EP1, status="up", latency_ms=42, error_code="ignored")

    assert row == {"id": "h1", "status": "up"}
    assert "clock_timestamp()" in captured["query"]
    assert "RETURNING" in captured["query"]
    assert captured["params"] == (_EP1, "up", 42, None)


def test_record_health_check_keeps_error_for_down(monkeypatch):
    db = Database()
    captured = _capture(monkeypatch, db, "execute_query", [{"id": "h2"}])
    db.record_mcp_health_check(_EP1, status="down", latency_ms=5, error_code="timeout")
    assert captured["params"] == (_EP1, "down", 5, "timeout")


@pytest.mark.parametrize(
    "kwargs", [{"status": "flaky", "latency_ms": 1}, {"status": "up", "latency_ms": -1}]
)
def test_record_health_check_rejects_bad_input(kwargs):
    with pytest.raises(ValueError):
        Database().record_mcp_health_check(_EP1, error_code=None, **kwargs)


def test_list_health_checks_sql(monkeypatch):
    db = Database()
    captured = _capture(monkeypatch, db, "execute_query", [])
    db.list_mcp_health_checks(_EP1, window_hours=0, limit=0)
    q = captured["query"]
    assert "WHERE endpoint_id = %s::uuid" in q
    assert "make_interval(hours => %s)" in q
    assert "ORDER BY checked_at DESC" in q
    assert captured["params"] == (_EP1, 1, 1)


def test_prune_health_checks(monkeypatch):
    db = Database()
    captured = _capture(monkeypatch, db, "_execute_write", 7)
    assert db.prune_mcp_health_checks(retention_days=30) == 7
    assert "DELETE FROM apiome.mcp_endpoint_health_checks" in captured["query"]
    assert captured["params"] == (30,)
    with pytest.raises(ValueError):
        db.prune_mcp_health_checks(retention_days=0)


# ===========================================================================
# PROBE
# ===========================================================================


class _FakeTransport:
    def __init__(self, fail_close: bool = False) -> None:
        self.closed = False
        self.fail_close = fail_close

    async def aclose(self) -> None:
        self.closed = True
        if self.fail_close:
            raise RuntimeError("close failed")


@pytest.fixture
def no_credentials(monkeypatch):
    monkeypatch.setattr(mcp_health_sweep, "load_endpoint_auth_headers", lambda _id: {})


async def test_probe_up_runs_initialize_only_and_closes(monkeypatch, no_credentials):
    transport = _FakeTransport()
    calls = []

    async def _open(url, **kwargs):
        calls.append((url, kwargs))
        return transport, object()

    monkeypatch.setattr(mcp_health_sweep, "open_session", _open)

    result = await probe_endpoint(_endpoint(_EP1, transport="sse"), 5.0)

    assert result.status == "up"
    assert result.error_code is None
    assert result.latency_ms >= 0
    assert transport.closed
    url, kwargs = calls[0]
    assert url == "https://mcp.example.com/mcp"
    assert kwargs["transport"] == "sse"
    assert kwargs["timeout"] == 5.0


async def test_probe_sends_stored_credentials(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        mcp_health_sweep, "load_endpoint_auth_headers", lambda _id: {"Authorization": "Bearer t"}
    )

    async def _open(url, **kwargs):
        seen.update(kwargs["headers"])
        return _FakeTransport(), object()

    monkeypatch.setattr(mcp_health_sweep, "open_session", _open)
    assert (await probe_endpoint(_endpoint(_EP1), 5.0)).status == "up"
    assert seen == {"Authorization": "Bearer t"}


async def test_probe_messy_close_is_still_up(monkeypatch, no_credentials):
    async def _open(url, **kwargs):
        return _FakeTransport(fail_close=True), object()

    monkeypatch.setattr(mcp_health_sweep, "open_session", _open)
    assert (await probe_endpoint(_endpoint(_EP1), 5.0)).status == "up"


@pytest.mark.parametrize(
    "exc, code",
    [
        (McpTransportError("connection refused"), None),
        (McpHttpStatusError(503, "unavailable"), "http_status"),
    ],
)
async def test_probe_failure_is_down_with_classified_code(monkeypatch, no_credentials, exc, code):
    async def _open(url, **kwargs):
        raise exc

    monkeypatch.setattr(mcp_health_sweep, "open_session", _open)
    result = await probe_endpoint(_endpoint(_EP1), 5.0)
    assert result.status == "down"
    assert result.error_code
    if code:
        assert result.error_code == code


async def test_probe_overrun_is_down_with_timeout(monkeypatch, no_credentials):
    async def _open(url, **kwargs):
        await asyncio.sleep(5)

    monkeypatch.setattr(mcp_health_sweep, "open_session", _open)
    result = await probe_endpoint(_endpoint(_EP1), 0.05)
    assert result == ProbeResult("down", result.latency_ms, "timeout")


async def test_probe_credential_crash_is_down_unknown_not_a_raise(monkeypatch):
    def _boom(_id):
        raise RuntimeError("credential store down")

    monkeypatch.setattr(mcp_health_sweep, "load_endpoint_auth_headers", _boom)
    result = await probe_endpoint(_endpoint(_EP1), 5.0)
    assert result.status == "down"
    assert result.error_code == "unknown"


async def test_probe_runner_seam_bypasses_the_network(monkeypatch, no_credentials):
    async def _runner(endpoint, headers, timeout):
        return ProbeResult("up", 7)

    monkeypatch.setattr(mcp_health_sweep, "_probe_runner", _runner)
    assert await probe_endpoint(_endpoint(_EP1), 5.0) == ProbeResult("up", 7)


# ===========================================================================
# SWEEP
# ===========================================================================


def _settings(**overrides):
    base = {
        "mcp_health_enabled": True,
        "mcp_health_cadence_seconds": 300,
        "mcp_health_min_interval_seconds": 60,
        "mcp_health_max_concurrency": 4,
        "mcp_health_timeout_seconds": 10,
        "mcp_health_max_per_tick": 200,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


_TENANT = "99999999-9999-9999-9999-999999999999"
_NOW = datetime(2026, 12, 13, 12, 0, 0, tzinfo=timezone.utc)


class _FakeDb:
    def __init__(self, due=(), *, fail_prune=False, endpoint=None, checks=()) -> None:
        self.due = list(due)
        self.fail_prune = fail_prune
        self.endpoint = endpoint
        self.checks = list(checks)
        self.recorded = []
        self.due_kwargs = None
        self.pruned_with = None

    def prune_mcp_health_checks(self, *, retention_days):
        self.pruned_with = retention_days
        if self.fail_prune:
            raise RuntimeError("prune failed")
        return 0

    def list_due_mcp_health_endpoints(self, **kwargs):
        self.due_kwargs = kwargs
        return self.due

    def get_mcp_endpoint(self, tenant_id, endpoint_id):
        return self.endpoint

    def list_mcp_health_checks(self, endpoint_id, *, window_hours, limit):
        return self.checks[:limit]

    def record_mcp_health_check(self, endpoint_id, **kwargs):
        self.recorded.append((endpoint_id, kwargs))
        return {"id": "h"}


def _ep(endpoint_id):
    return {**_endpoint(endpoint_id), "tenant_id": _TENANT, "enabled": True}


@pytest.fixture
def probes(monkeypatch):
    """Replace the probe with a canned result per endpoint id."""
    results = {}

    async def _probe(endpoint, timeout_seconds):
        return results.get(endpoint["id"], ProbeResult("up", 50))

    monkeypatch.setattr(mcp_health_sweep, "probe_endpoint", _probe)
    return results


def _patch_settings(monkeypatch, **overrides):
    monkeypatch.setattr("app.config.settings", _settings(**overrides), raising=False)


def _queued():
    """The ``mcp.health_check`` jobs in the test queue."""
    return list(reversed(job_submit.job_queue().list_jobs(_TENANT, limit=100, kind=MCP_HEALTH_CHECK.name)))


def test_sweep_queues_one_check_per_due_endpoint(monkeypatch):
    _patch_settings(monkeypatch, mcp_health_cadence_seconds=120, mcp_health_max_per_tick=10)
    db = _FakeDb([_ep(_EP1), _ep(_EP2)])

    assert process_mcp_health_sweep(db, now=_NOW) == 2

    assert db.due_kwargs == {"cadence_seconds": 120, "limit": 10}
    assert db.pruned_with == HEALTH_CHECK_RETENTION_DAYS
    jobs = _queued()
    assert sorted(job.payload["endpoint_id"] for job in jobs) == [_EP1, _EP2]
    assert {job.tenant_id for job in jobs} == {_TENANT}
    assert {job.payload["queued_at"] for job in jobs} == {_NOW.isoformat()}
    # The tick probes nothing itself: the worker does.
    assert db.recorded == []


def test_sweep_queues_a_check_once_per_cadence_slot(monkeypatch):
    _patch_settings(monkeypatch, mcp_health_cadence_seconds=300)
    db = _FakeDb([_ep(_EP1)])

    assert process_mcp_health_sweep(db, now=_NOW) == 1
    # A tick a minute later, in the same slot, finds the check already queued.
    assert process_mcp_health_sweep(db, now=_NOW + timedelta(seconds=60)) == 0
    assert len(_queued()) == 1
    # The next slot queues a new check.
    assert process_mcp_health_sweep(db, now=_NOW + timedelta(seconds=300)) == 1
    assert len(_queued()) == 2


def test_health_check_key_is_stable_within_a_slot():
    first = health_check_key(_EP1, cadence_seconds=300, now=_NOW)
    assert first == health_check_key(_EP1, cadence_seconds=300, now=_NOW + timedelta(seconds=299))
    assert first != health_check_key(_EP1, cadence_seconds=300, now=_NOW + timedelta(seconds=300))
    assert health_check_key(_EP1, cadence_seconds=0, now=_NOW).startswith(f"{_EP1}:")


def test_sweep_halts_on_kill_switch(monkeypatch):
    _patch_settings(monkeypatch, mcp_health_enabled=False)
    db = _FakeDb([_ep(_EP1)])
    assert process_mcp_health_sweep(db) == 0
    assert db.due_kwargs is None
    assert _queued() == []


def test_sweep_with_nothing_due_queues_nothing(monkeypatch):
    _patch_settings(monkeypatch)
    assert process_mcp_health_sweep(_FakeDb([])) == 0
    assert _queued() == []


def test_sweep_keeps_queuing_when_prune_fails(monkeypatch):
    _patch_settings(monkeypatch)
    assert process_mcp_health_sweep(_FakeDb([_ep(_EP1)], fail_prune=True)) == 1


def test_sweep_isolates_a_failed_submit(monkeypatch):
    _patch_settings(monkeypatch)
    real_submit = job_submit.submit_job

    def _submit(kind, payload, **kwargs):
        if payload["endpoint_id"] == _EP1:
            raise RuntimeError("queue unavailable")
        return real_submit(kind, payload, **kwargs)

    monkeypatch.setattr(job_submit, "submit_job", _submit)
    db = _FakeDb([_ep(_EP1), _ep(_EP2)])
    # EP1 failed to queue; EP2 was still queued.
    assert process_mcp_health_sweep(db, now=_NOW) == 1
    assert [job.payload["endpoint_id"] for job in _queued()] == [_EP2]


# ===========================================================================
# JOB — mcp.health_check
# ===========================================================================


def _context(db, *, queued_at=_NOW, endpoint_id=_EP1, attempt=1):
    return JobContext(
        job_id="job-1",
        kind=MCP_HEALTH_CHECK.name,
        tenant_id=_TENANT,
        attempt=attempt,
        payload={"tenant_id": _TENANT, "endpoint_id": endpoint_id, "queued_at": queued_at.isoformat()},
        db=db,
    )


async def test_job_records_one_check(monkeypatch, probes):
    _patch_settings(monkeypatch)
    probes[_EP1] = ProbeResult("down", 900, "connect_error")
    db = _FakeDb(endpoint=_ep(_EP1))

    result = await run_mcp_health_check_job(_context(db))

    assert result == {"endpoint_id": _EP1, "status": "down", "latency_ms": 900, "error_code": "connect_error"}
    assert db.recorded == [(_EP1, {"status": "down", "latency_ms": 900, "error_code": "connect_error"})]


async def test_job_retry_after_a_recorded_check_records_nothing(monkeypatch, probes):
    # An earlier attempt recorded the check after the job was queued, then lost its lease.
    _patch_settings(monkeypatch)
    db = _FakeDb(endpoint=_ep(_EP1), checks=[{"checked_at": _NOW + timedelta(seconds=5)}])

    result = await run_mcp_health_check_job(_context(db, attempt=2))

    assert result == {"endpoint_id": _EP1, "skipped": "already_checked"}
    assert db.recorded == []


async def test_job_with_only_an_older_check_records(monkeypatch, probes):
    _patch_settings(monkeypatch)
    db = _FakeDb(endpoint=_ep(_EP1), checks=[{"checked_at": _NOW - timedelta(minutes=5)}])
    await run_mcp_health_check_job(_context(db))
    assert len(db.recorded) == 1


async def test_job_skips_when_the_kill_switch_is_off(monkeypatch, probes):
    _patch_settings(monkeypatch, mcp_health_enabled=False)
    db = _FakeDb(endpoint=_ep(_EP1))
    assert (await run_mcp_health_check_job(_context(db)))["skipped"] == "disabled"
    assert db.recorded == []


async def test_job_skips_a_deleted_or_disabled_endpoint(monkeypatch, probes):
    _patch_settings(monkeypatch)
    for endpoint in (None, {**_ep(_EP1), "enabled": False}):
        db = _FakeDb(endpoint=endpoint)
        assert (await run_mcp_health_check_job(_context(db)))["skipped"] == "endpoint_gone"
        assert db.recorded == []


async def test_job_passes_the_configured_timeout(monkeypatch):
    _patch_settings(monkeypatch, mcp_health_timeout_seconds=3)
    seen = []

    async def _probe(endpoint, timeout_seconds):
        seen.append(timeout_seconds)
        return ProbeResult("up", 1)

    monkeypatch.setattr(mcp_health_sweep, "probe_endpoint", _probe)
    await run_mcp_health_check_job(_context(_FakeDb(endpoint=_ep(_EP1))))
    assert seen == [3.0]


async def test_job_without_an_endpoint_fails_for_good(monkeypatch):
    _patch_settings(monkeypatch)
    context = _context(_FakeDb())
    context.payload = {"tenant_id": _TENANT}
    with pytest.raises(NonRetryableJobError):
        await run_mcp_health_check_job(context)


def test_handler_is_bounded_by_the_settings(monkeypatch):
    _patch_settings(monkeypatch, mcp_health_max_concurrency=7, mcp_health_timeout_seconds=12)
    (handler,) = health_check_handlers()
    assert handler.name == "mcp.health_check"
    assert handler.mode == "async"
    assert handler.max_running == 7
    assert handler.time_limit_seconds == 12 + mcp_health_sweep.TIME_LIMIT_MARGIN_SECONDS
    assert handler.on_limit == "fail"
