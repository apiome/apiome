"""Queue metrics and alerts (JOB-1.9, #7907): app.job_metrics and GET /v1/ops/jobs.

The shaping and the alert rules are pure functions, tested on rows shaped like the three
aggregate reads return. A ``requires_db`` test runs the reads on a migrated database.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import job_metrics
from app.auth import validate_authentication
from app.job_metrics import (
    ALERT_FIRING,
    ALERT_LEASE_EXPIRIES,
    ALERT_NO_WORKER,
    ALERT_OFF,
    ALERT_OK,
    ALERT_QUEUE_AGE,
    ALERT_SCHEDULER_LAG,
    AlertLog,
    AlertThresholds,
    build_snapshot,
    job_queue_snapshot,
    parse_kind_thresholds,
    read_queue_rows,
)
from app.main import app

TENANT_A = "00000000-0000-0000-0000-00000000000a"
TENANT_B = "00000000-0000-0000-0000-00000000000b"
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def _live(kind: str, tenant: Any = None, *, total: bool = False, **counts: Any) -> Dict[str, Any]:
    """A row of the queued-and-running read."""
    return {
        "kind": kind,
        "tenant_id": None if total else tenant,
        "all_tenants": 1 if total else 0,
        "queued": counts.get("queued", 0),
        "queued_due": counts.get("queued_due", counts.get("queued", 0)),
        "running": counts.get("running", 0),
        "oldest_queued_seconds": counts.get("oldest"),
    }


def _window(kind: str, tenant: Any = None, *, total: bool = False, **counts: Any) -> Dict[str, Any]:
    """A row of the finished-in-window read."""
    return {
        "kind": kind,
        "tenant_id": None if total else tenant,
        "all_tenants": 1 if total else 0,
        "succeeded": counts.get("succeeded", 0),
        "failed": counts.get("failed", 0),
        "cancelled": counts.get("cancelled", 0),
        "attempts": counts.get("attempts", 0),
        "retried": counts.get("retried", 0),
        "lease_expiries": counts.get("lease_expiries", 0),
        "duration_percentiles": counts.get("percentiles"),
        "duration_max": counts.get("max"),
    }


def _schedule(name: str, *, lag: float = 0.0, enabled: bool = True, cron: bool = False) -> Dict[str, Any]:
    """A row of the schedule read."""
    return {
        "name": name,
        "enabled": enabled,
        "interval_seconds": None if cron else 60.0,
        "cron": cron,
        "next_run_at": NOW,
        "last_run_at": None,
        "lag_seconds": lag,
    }


def _snapshot(live=(), window=(), schedules=(), *, thresholds=None, **kw) -> Dict[str, Any]:
    return build_snapshot(
        live, window, schedules, thresholds=thresholds or AlertThresholds(), generated_at=NOW, **kw
    )


def _kind(snapshot: Dict[str, Any], name: str) -> Dict[str, Any]:
    return next(k for k in snapshot["kinds"] if k["kind"] == name)


# -------------------------------------------------------------------------------------------------
# Thresholds
# -------------------------------------------------------------------------------------------------


def test_parse_kind_thresholds_reads_a_json_object():
    assert parse_kind_thresholds('{"export.run": 1800, "lint.run": 60.5}') == {"export.run": 1800, "lint.run": 60}


@pytest.mark.parametrize("raw", ["", None, "not json", "[1, 2]", "42"])
def test_parse_kind_thresholds_ignores_what_is_not_an_object(raw):
    assert parse_kind_thresholds(raw) == {}


def test_parse_kind_thresholds_drops_bad_entries():
    assert parse_kind_thresholds({"a": -1, "b": "x", "c": True, "d": 0, "e": 5}) == {"d": 0, "e": 5}


def test_thresholds_from_settings_clamp_and_parse():
    source = SimpleNamespace(
        job_alert_window_seconds=10,
        job_alert_queue_age_seconds=-5,
        job_alert_queue_age_by_kind='{"export.run": 1800}',
        job_alert_lease_expiries=2,
        job_alert_scheduler_lag_seconds=120,
        job_alert_no_worker_seconds=0,
    )
    thresholds = AlertThresholds.from_settings(source)
    assert thresholds.window_seconds == 60
    assert thresholds.queue_age_seconds == 0
    assert thresholds.queue_age_for("export.run") == 1800
    assert thresholds.queue_age_for("lint.run") == 0
    assert thresholds.describe()["queue_age_by_kind"] == {"export.run": 1800}


def test_default_settings_give_the_documented_thresholds():
    thresholds = AlertThresholds.from_settings()
    assert thresholds.describe() == {
        "window_seconds": 900,
        "queue_age_seconds": 600,
        "queue_age_by_kind": {},
        "lease_expiries": 3,
        "scheduler_lag_seconds": 300,
        "no_worker_seconds": 300,
    }


# -------------------------------------------------------------------------------------------------
# Shaping
# -------------------------------------------------------------------------------------------------


def test_every_registered_kind_is_listed_even_without_rows():
    snapshot = _snapshot(kinds=["lint.run", "export.run"])
    assert [k["kind"] for k in snapshot["kinds"]] == ["export.run", "lint.run"]
    empty = _kind(snapshot, "lint.run")
    assert empty["queued"] == 0 and empty["running"] == 0 and empty["oldest_queued_seconds"] is None
    assert empty["duration_seconds"] == {"p50": None, "p95": None, "p99": None, "max": None}
    assert empty["registered"] is True
    assert empty["alerts"] == {ALERT_QUEUE_AGE: ALERT_OK, ALERT_LEASE_EXPIRIES: ALERT_OK, ALERT_NO_WORKER: ALERT_OK}
    assert snapshot["status"] == ALERT_OK and snapshot["alerts"] == []


def test_a_kind_with_rows_but_no_handler_is_listed_as_unregistered():
    snapshot = _snapshot([_live("old.kind", total=True, queued=1, oldest=5)], kinds=["export.run"])
    assert _kind(snapshot, "old.kind")["registered"] is False


def test_kind_totals_and_tenant_rows_are_folded_from_both_reads():
    live = [
        _live("export.run", total=True, queued=3, queued_due=2, running=1, oldest=42.1234),
        _live("export.run", TENANT_A, queued=2, queued_due=1, running=1, oldest=42.1234),
        _live("export.run", TENANT_B, queued=1, oldest=7),
    ]
    window = [
        _window("export.run", total=True, succeeded=5, failed=2, cancelled=1, attempts=10, retried=2,
                lease_expiries=1, percentiles=[1.5, 9.0, 12.25], max=30.0),
        _window("export.run", TENANT_A, succeeded=5, failed=2, attempts=9, retried=2, percentiles=[1, 2, 3], max=4),
        _window("export.run", TENANT_B, cancelled=1, attempts=1, lease_expiries=1),
    ]
    snapshot = _snapshot(live, window, kinds=["export.run"])
    kind = _kind(snapshot, "export.run")
    assert kind["queued"] == 3 and kind["queued_due"] == 2 and kind["running"] == 1
    assert kind["oldest_queued_seconds"] == 42.123
    assert (kind["succeeded"], kind["failed"], kind["cancelled"]) == (5, 2, 1)
    assert (kind["attempts"], kind["retried"], kind["lease_expiries"]) == (10, 2, 1)
    assert kind["duration_seconds"] == {"p50": 1.5, "p95": 9.0, "p99": 12.25, "max": 30.0}
    tenants = {t["tenant_id"]: t for t in snapshot["tenants"]}
    assert set(tenants) == {TENANT_A, TENANT_B}
    assert tenants[TENANT_A]["queued"] == 2 and tenants[TENANT_A]["succeeded"] == 5
    assert tenants[TENANT_B]["lease_expiries"] == 1 and tenants[TENANT_B]["queued"] == 1
    assert snapshot["totals"]["queued"] == 3 and snapshot["totals"]["oldest_queued_seconds"] == 42.123
    assert snapshot["generated_at"] == NOW.isoformat()


def test_installation_wide_jobs_are_a_tenant_row_with_a_null_tenant():
    snapshot = _snapshot([_live("sweep.x", total=True, running=1), _live("sweep.x", None, running=1)])
    assert snapshot["tenants"][0]["tenant_id"] is None and snapshot["tenants"][0]["running"] == 1


def test_tenant_rows_are_busiest_first_and_capped():
    live = [_live("k", f"t{i}", queued=i) for i in range(5)]
    snapshot = _snapshot(live, tenant_limit=2)
    assert [t["tenant_id"] for t in snapshot["tenants"]] == ["t4", "t3"]
    assert snapshot["tenants_total"] == 5 and snapshot["tenants_truncated"] is True
    none = _snapshot(live, tenant_limit=0)
    assert none["tenants"] == [] and none["tenants_truncated"] is True


def test_short_percentile_arrays_are_padded():
    snapshot = _snapshot(window=[_window("k", total=True, percentiles=[2.0])])
    assert _kind(snapshot, "k")["duration_seconds"] == {"p50": 2.0, "p95": None, "p99": None, "max": None}


def test_schedules_report_lag_and_whether_this_release_runs_them():
    snapshot = _snapshot(schedules=[_schedule("retention_jobs", lag=12.5), _schedule("gone", lag=9999)],
                         scheduled=["retention_jobs"])
    by_name = {s["name"]: s for s in snapshot["schedules"]}
    assert by_name["retention_jobs"]["lag_seconds"] == 12.5 and by_name["retention_jobs"]["known"] is True
    assert by_name["retention_jobs"]["next_run_at"] == NOW.isoformat()
    assert by_name["gone"]["known"] is False and by_name["gone"]["alert"] == ALERT_OFF


# -------------------------------------------------------------------------------------------------
# Alerts
# -------------------------------------------------------------------------------------------------


def test_queue_age_fires_over_the_kinds_threshold():
    thresholds = AlertThresholds(queue_age_seconds=600, queue_age_by_kind={"slow.kind": 3600})
    live = [
        _live("fast.kind", total=True, queued=1, running=1, oldest=601),
        _live("slow.kind", total=True, queued=1, running=1, oldest=601),
    ]
    snapshot = _snapshot(live, thresholds=thresholds)
    assert _kind(snapshot, "fast.kind")["alerts"][ALERT_QUEUE_AGE] == ALERT_FIRING
    assert _kind(snapshot, "slow.kind")["alerts"][ALERT_QUEUE_AGE] == ALERT_OK
    [alert] = snapshot["alerts"]
    assert alert["alert"] == ALERT_QUEUE_AGE and alert["kind"] == "fast.kind"
    assert alert["value"] == 601 and alert["threshold"] == 600 and "fast.kind" in alert["message"]
    assert snapshot["status"] == ALERT_FIRING


def test_lease_expiries_fire_at_the_threshold():
    snapshot = _snapshot(window=[_window("k", total=True, lease_expiries=3)],
                         thresholds=AlertThresholds(lease_expiries=3))
    assert _kind(snapshot, "k")["alerts"][ALERT_LEASE_EXPIRIES] == ALERT_FIRING
    snapshot = _snapshot(window=[_window("k", total=True, lease_expiries=2)],
                         thresholds=AlertThresholds(lease_expiries=3))
    assert _kind(snapshot, "k")["alerts"][ALERT_LEASE_EXPIRIES] == ALERT_OK


def test_no_worker_fires_only_when_nothing_of_the_kind_runs():
    thresholds = AlertThresholds(no_worker_seconds=300, queue_age_seconds=0)
    idle = _snapshot([_live("k", total=True, queued=4, oldest=301)], thresholds=thresholds)
    assert _kind(idle, "k")["alerts"][ALERT_NO_WORKER] == ALERT_FIRING
    busy = _snapshot([_live("k", total=True, queued=4, running=1, oldest=301)], thresholds=thresholds)
    assert _kind(busy, "k")["alerts"][ALERT_NO_WORKER] == ALERT_OK
    fresh = _snapshot([_live("k", total=True, queued=4, oldest=10)], thresholds=thresholds)
    assert _kind(fresh, "k")["alerts"][ALERT_NO_WORKER] == ALERT_OK


def test_scheduler_lag_fires_for_enabled_interval_schedules_this_release_runs():
    thresholds = AlertThresholds(scheduler_lag_seconds=300)
    rows = [
        _schedule("late", lag=301),
        _schedule("on_time", lag=10),
        _schedule("disabled", lag=9999, enabled=False),
        _schedule("cron_row", lag=9999, cron=True),
    ]
    snapshot = _snapshot(schedules=rows, scheduled=["late", "on_time", "disabled", "cron_row"], thresholds=thresholds)
    states = {s["name"]: s["alert"] for s in snapshot["schedules"]}
    assert states == {"late": ALERT_FIRING, "on_time": ALERT_OK, "disabled": ALERT_OFF, "cron_row": ALERT_OFF}
    [alert] = snapshot["alerts"]
    assert alert["alert"] == ALERT_SCHEDULER_LAG and alert["schedule"] == "late" and "not ticking" in alert["message"]


def test_a_zero_threshold_turns_each_alert_off():
    thresholds = AlertThresholds(queue_age_seconds=0, lease_expiries=0, no_worker_seconds=0, scheduler_lag_seconds=0)
    snapshot = _snapshot(
        [_live("k", total=True, queued=1, oldest=99999)],
        [_window("k", total=True, lease_expiries=50)],
        [_schedule("s", lag=99999)],
        scheduled=["s"],
        thresholds=thresholds,
    )
    assert set(_kind(snapshot, "k")["alerts"].values()) == {ALERT_OFF}
    assert snapshot["schedules"][0]["alert"] == ALERT_OFF
    assert snapshot["alerts"] == [] and snapshot["status"] == ALERT_OK


def test_alert_log_logs_each_change_once(caplog):
    log = AlertLog()
    fire = [{"alert": ALERT_QUEUE_AGE, "kind": "k", "value": 700, "threshold": 600, "message": "m"}]
    with caplog.at_level(logging.INFO):
        assert [state for state, _ in log.record(fire)] == [ALERT_FIRING]
        assert log.record(fire) == []
        changes = log.record([])
    assert [(state, alert["kind"]) for state, alert in changes] == [(ALERT_OK, "k")]
    assert log.record([]) == []


def test_alert_log_tells_kinds_and_schedules_apart():
    log = AlertLog()
    first = log.record([{"alert": ALERT_QUEUE_AGE, "kind": "a"}, {"alert": ALERT_SCHEDULER_LAG, "schedule": "s"}])
    assert len(first) == 2
    changes = log.record([{"alert": ALERT_QUEUE_AGE, "kind": "b"}, {"alert": ALERT_SCHEDULER_LAG, "schedule": "s"}])
    assert sorted((state, alert.get("kind")) for state, alert in changes) == [(ALERT_FIRING, "b"), (ALERT_OK, "a")]
    log.reset()
    assert len(log.record([{"alert": ALERT_QUEUE_AGE, "kind": "b"}])) == 1


# -------------------------------------------------------------------------------------------------
# Reading
# -------------------------------------------------------------------------------------------------


class _FakeDb:
    """Answers the three reads in order with canned rows and records what was asked."""

    def __init__(self, live: List[Dict[str, Any]], window: List[Dict[str, Any]], schedules: List[Dict[str, Any]]):
        self._answers = [live, window, schedules]
        self.calls: List[Any] = []

    def execute_query(self, sql: str, params: Any = None) -> List[Dict[str, Any]]:
        self.calls.append((sql, params))
        return self._answers[len(self.calls) - 1]


def test_read_queue_rows_passes_the_window_and_the_lease_error():
    fake = _FakeDb([], [], [])
    assert read_queue_rows(fake, 900) == ([], [], [])
    window_sql, params = fake.calls[1]
    assert params == {"window": 900, "lease_expired": "lease expired"}
    assert "GROUPING SETS ((kind, tenant_id), (kind))" in window_sql
    assert "apiome.job_schedule" in fake.calls[2][0]


def test_job_queue_snapshot_reads_evaluates_and_logs(monkeypatch):
    monkeypatch.setattr(job_metrics, "registered_kind_names", lambda: ("export.run", "lint.run"))
    monkeypatch.setattr(job_metrics, "scheduled_names", lambda: ("retention_jobs",))
    fake = _FakeDb([_live("export.run", total=True, queued=2, oldest=4000)], [], [_schedule("retention_jobs", lag=1)])
    log = AlertLog()
    snapshot = job_queue_snapshot(fake, tenant_limit=9999, log=log)
    assert [k["kind"] for k in snapshot["kinds"]] == ["export.run", "lint.run"]
    assert {a["alert"] for a in snapshot["alerts"]} == {ALERT_QUEUE_AGE, ALERT_NO_WORKER}
    assert log.record(snapshot["alerts"]) == []  # already recorded by the snapshot


def test_registered_kinds_and_schedules_come_from_this_release():
    kinds = job_metrics.registered_kind_names()
    assert "export.run" in kinds and list(kinds) == sorted(kinds)
    assert "retention_jobs" in job_metrics.scheduled_names()


@pytest.mark.requires_db
def test_the_reads_run_on_a_migrated_database():
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("needs DATABASE_URL")
    from app.database import db

    live, window, schedules = read_queue_rows(db, 900)
    assert isinstance(live, list) and isinstance(window, list) and isinstance(schedules, list)


# -------------------------------------------------------------------------------------------------
# Routes
# -------------------------------------------------------------------------------------------------

client = TestClient(app)
_AUTH = {
    "tenant_id": "11111111-1111-1111-1111-111111111111",
    "user_id": "22222222-2222-2222-2222-222222222222",
    "auth_method": "jwt",
    "user_email": "ops@acme.io",
}


@pytest.fixture
def _auth_override():
    app.dependency_overrides[validate_authentication] = lambda: _AUTH
    yield
    app.dependency_overrides.pop(validate_authentication, None)


def test_ops_jobs_requires_platform_admin(_auth_override):
    with patch("app.ops_routes.db") as mdb:
        mdb.is_platform_admin.return_value = False
        r = client.get("/v1/ops/jobs")
    assert r.status_code == 403


def test_ops_jobs_returns_the_snapshot(_auth_override):
    fake = {"status": "ok", "kinds": [], "tenants": [], "schedules": [], "alerts": []}
    with patch("app.ops_routes.db") as mdb, patch("app.ops_routes.job_queue_snapshot", return_value=fake) as snap:
        mdb.is_platform_admin.return_value = True
        r = client.get("/v1/ops/jobs", params={"tenant_limit": 5})
    assert r.status_code == 200 and r.json() == fake
    assert snap.call_args.kwargs["tenant_limit"] == 5


def test_ops_jobs_rejects_a_tenant_limit_out_of_range(_auth_override):
    with patch("app.ops_routes.db") as mdb:
        mdb.is_platform_admin.return_value = True
        assert client.get("/v1/ops/jobs", params={"tenant_limit": 501}).status_code == 422
        assert client.get("/v1/ops/jobs", params={"tenant_limit": -1}).status_code == 422


def test_ops_status_carries_the_queue_without_tenant_rows(_auth_override):
    fake = {"status": "ok", "kinds": [], "tenants": [], "schedules": [], "alerts": []}
    with patch("app.ops_routes.db") as mdb, patch("app.ops_routes.job_queue_snapshot", return_value=fake) as snap:
        mdb.is_platform_admin.return_value = True
        r = client.get("/v1/ops/status")
    assert r.status_code == 200 and r.json()["jobs"] == fake
    assert snap.call_args.kwargs["tenant_limit"] == 0


def test_ops_status_still_answers_when_the_queue_cannot_be_read(_auth_override):
    broken = patch("app.ops_routes.job_queue_snapshot", side_effect=RuntimeError("down"))
    with patch("app.ops_routes.db") as mdb, broken:
        mdb.is_platform_admin.return_value = True
        r = client.get("/v1/ops/status")
    assert r.status_code == 200
    assert r.json()["jobs"]["status"] == "unavailable" and "metrics" in r.json()


def test_ops_dashboard_renders_the_job_cards(_auth_override):
    with patch("app.ops_routes.db") as mdb:
        mdb.is_platform_admin.return_value = True
        r = client.get("/v1/ops/dashboard")
    assert r.status_code == 200
    for title in ("Job queue", "Job alerts", "Jobs by kind"):
        assert title in r.text
