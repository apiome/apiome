"""The table of scheduled jobs: schedules, kinds, handlers and the retention purges (JOB-1.4, #7902)."""

from __future__ import annotations

import asyncio
import importlib
from types import SimpleNamespace
from typing import Any, List, Tuple

import pytest

from app import scheduled_jobs
from app.job_contract import PRIORITY_BACKGROUND
from app.scheduled_jobs import (
    JOB_RETENTION_MAX_BATCHES,
    RETENTION_LANE,
    RETENTION_PURGE_MAX_BATCHES,
    SCHEDULED_JOBS,
    clamp_retention_days,
    scheduled_job,
    scheduled_kinds,
)

#: What each sweep's handler calls, in order: the functions the old lifespan loop called.
SWEEP_CALLS = {
    "repository_refresh": [
        ("app.repository_refresh_sweep", "process_repository_refresh_sweep"),
        ("app.catalog_connector_sync", "process_connector_refresh_sweep"),
    ],
    "url_import_refresh": [("app.url_import_refresh_sweep", "process_url_import_refresh_sweep")],
    "repository_quality": [("app.repository_quality_sweep", "process_repository_spec_quality_batch")],
    "mcp_health": [("app.mcp_health_sweep", "process_mcp_health_sweep")],
    # JOB-1.19 (#8002): the former mcp_discovery worker loop; it now only queues discoveries.
    "mcp_discovery": [("app.mcp_discovery_sweep", "process_mcp_discovery_sweep")],
    "catalog_refresh": [("app.catalog_refresh_sweep", "process_catalog_refresh_sweep")],
    "mcp_catalog_digest": [("app.mcp_catalog_digest_sweep", "process_mcp_catalog_digest_sweep")],
    "catalog_graph": [("app.catalog_graph", "sweep")],
    "usage_index": [("app.usage_sweep", "run_usage_sweep_with_settings")],
    "lint_waiver_expiry": [("app.lint_waiver_expiry_sweep", "process_lint_waiver_expiry_sweep")],
    "verification_schedule": [("app.verification_schedule_sweep", "process_verification_schedule_sweep")],
    "contract_automation": [
        ("app.contract_automation", "process_contract_automation_sweep"),
        ("app.contract_events", "process_contract_events"),
    ],
    # #7572: the draft-change step of contract_automation, split out on its own longer interval.
    "contract_draft_changes": [("app.contract_automation", "process_contract_draft_sweep")],
    "pact_remediation": [("app.pact_remediation_sweep", "process_pact_remediation_sweep")],
    "pact_migration_sync": [("app.pact_migration_sync", "process_migration_sync_sweep")],
    "async_job_retention": [
        ("app.async_job_retention_sweep", "process_async_job_retention_sweep"),
        ("app.operational_retention_sweep", "process_operational_retention_sweep"),
        ("app.contract_run_store", "fail_stale_runs"),
        ("app.contract_run_store", "prune_contract_runs"),
        ("app.contract_automation", "fail_stale_queue"),
        ("app.contract_automation", "prune_contract_automation"),
        ("app.pact_retention_policy_store", "run_nightly_clean_up"),
        ("app.pact_cleanup_store", "purge_deleted"),
    ],
    "document_lifecycle": [("app.document_lifecycle", "run_document_lifecycle")],
    "repository_webhook_secret": [("app.repository_webhook_secret_sweep", "process_repository_webhook_secret_sweep")],
    "repository_webhook_ip_range": [("app.repository_webhook_ip_allowlist", "refresh_due_provider_ip_ranges")],
    "agreement_lifecycle": [("app.agreement_lifecycle", "process_agreement_lifecycle")],
    # JOB-1.17 (#8000): the former sdk_regen worker loop.
    "sdk_regen": [("app.sdk_regen_worker", "process_sdk_regen_sweep")],
    # OPS-1.17 (#8190): records when each alert rule was off target, and the incidents.
    "alert_rules": [("app.ops_incidents", "process_alert_rules")],
    # OPS-1.16 (#8189): counts what people do with Apiome.
    "product_use": [("app.product_use", "process_product_use")],
}

# JOB-1.19 (#8002): the MCP health sweep only queues ``mcp.health_check`` jobs now, so it is plain.
ASYNC_SWEEPS = {"url_import_refresh", "catalog_refresh"}

PURGES = {
    "retention_verification_evidence": ("purge_verification_evidence", "verification_evidence_retention_days"),
    "retention_verification_target_audit": (
        "purge_verification_target_audit",
        "verification_target_audit_retention_days",
    ),
    "retention_payload_analysis": ("purge_payload_analysis", "payload_analysis_retention_days"),
    "retention_conversion_evidence_snapshots": (
        "purge_conversion_evidence_snapshots",
        "conversion_evidence_snapshot_retention_days",
    ),
    "retention_preservation_claims": ("purge_preservation_claims", "preservation_claim_retention_days"),
    "retention_provider_verification_reports": (
        "purge_provider_verification_reports",
        "provider_verification_report_retention_days",
    ),
    "retention_verification_schedule_runs": (
        "purge_verification_schedule_runs",
        "verification_schedule_run_retention_days",
    ),
    "retention_security_probe_reports": ("purge_security_probe_reports", "security_probe_report_retention_days"),
    # V500 (#7787): tables that had no retention.
    "retention_export_git_delivery_runs": ("purge_export_git_delivery_runs", "export_run_retention_days"),
    "retention_export_webhook_delivery_runs": ("purge_export_webhook_delivery_runs", "export_run_retention_days"),
    "retention_export_object_storage_delivery_runs": (
        "purge_export_object_storage_delivery_runs",
        "export_run_retention_days",
    ),
    "retention_export_auto_runs": ("purge_export_auto_runs", "export_run_retention_days"),
    "retention_portal_magic_links": ("purge_portal_magic_links", "portal_magic_link_retention_days"),
    "retention_portal_reader_sessions": ("purge_portal_reader_sessions", "portal_reader_session_retention_days"),
    "retention_email_verification_tokens": (
        "purge_email_verification_tokens",
        "email_verification_token_retention_days",
    ),
    # V506 (#7923): quality history.
    "retention_quality_snapshots": ("purge_quality_snapshots", "quality_snapshot_retention_days"),
}

#: Purges without a retention argument: they work by the rows' own expiry or state.
ARGLESS_PURGES = {
    "retention_mock_capture_exchanges": "purge_mock_capture_exchanges",
    "retention_export_webhook_payloads": "scrub_export_webhook_delivery_runs",
}


class FakeDb:
    """Records the statements a handler runs and answers each with ``rows``."""

    def __init__(self, rows=None) -> None:
        self.calls: List[Tuple[str, Any]] = []
        self.rows = rows if rows is not None else [{"purged": 0}]

    def execute_query(self, query: str, params: Any = None):
        self.calls.append((" ".join(query.split()), params))
        rows = self.rows
        return rows(len(self.calls)) if callable(rows) else rows


def _run(job, db: Any) -> Any:
    """Call a scheduled job's handler, plain or async."""
    if job.is_async:
        return asyncio.run(job.handler(db))
    return job.handler(db)


def _record(monkeypatch, name: str, calls: List[str], result: Any = 1) -> None:
    """Replace every function the sweep ``name`` calls with one that records its name."""
    for module_name, function in SWEEP_CALLS[name]:
        module = importlib.import_module(module_name)
        assert callable(getattr(module, function)), f"{module_name}.{function} is gone"
        is_async = name in ASYNC_SWEEPS

        def make(fn=function):
            if is_async:

                async def recorded(*_a, **_k):
                    calls.append(fn)
                    return result

            else:

                def recorded(*_a, **_k):
                    calls.append(fn)
                    return SimpleNamespace(as_dict=lambda: {"ran": True}) if fn == "run_document_lifecycle" else result

            return recorded

        monkeypatch.setattr(module, function, make())


# ── The table ───────────────────────────────────────────────────────────────────────────────


def test_names_and_kinds_are_unique_and_shaped():
    names = [job.name for job in SCHEDULED_JOBS]
    kinds = [job.kind_name for job in SCHEDULED_JOBS]
    assert len(set(names)) == len(names) == 43
    assert len(set(kinds)) == len(kinds)
    assert len(scheduled_kinds()) == 43
    for job in SCHEDULED_JOBS:
        assert job.name.replace("_", "").isalnum() and job.name == job.name.lower()
        assert job.kind_name.startswith(("sweep.", "retention."))
        assert job.description
        assert scheduled_job(job.name) is job
    assert scheduled_job("not_a_schedule") is None


def test_the_table_is_the_twenty_three_sweeps_job_retention_the_eighteen_purges_and_deleted_tenants():
    names = {job.name for job in SCHEDULED_JOBS}
    assert set(SWEEP_CALLS) <= names and len(SWEEP_CALLS) == 23
    assert {"retention_jobs", "retention_deleted_tenants"} <= names
    assert set(PURGES) | set(ARGLESS_PURGES) <= names
    # The nine purges nothing called, the eight V502 added (#7787), and V506's (#7923).
    assert len(PURGES) + len(ARGLESS_PURGES) == 9 + 8 + 1
    assert len(names) == 23 + 1 + 18 + 1


def test_sdk_regen_sweeps_with_the_worker_version(monkeypatch):
    """JOB-1.17 (#8000): the regen sweep stamps the version the worker started with."""
    from app import sdk_regen_worker

    seen: List[Any] = []

    def regen(db: Any, *, apiome_version: Any = None) -> int:
        seen.append((db, apiome_version))
        return 2

    monkeypatch.setattr(sdk_regen_worker, "process_sdk_regen_sweep", regen)
    monkeypatch.setattr(sdk_regen_worker, "_worker_apiome_version", "")
    job = scheduled_job("sdk_regen")
    assert job.kind_name == "sweep.sdk_regen"
    handle = FakeDb()
    assert _run(job, handle) == 2
    sdk_regen_worker.set_worker_apiome_version("9.8.7")
    _run(job, handle)
    assert seen == [(handle, None), (handle, "9.8.7")]


def test_scheduled_kinds_have_one_attempt_and_background_priority():
    for job in SCHEDULED_JOBS:
        kind = job.kind
        assert kind.max_attempts == 1, job.name  # the next slot is the retry
        assert kind.priority == PRIORITY_BACKGROUND
        assert kind.lease_seconds >= 60


def test_only_the_retention_jobs_share_a_lane():
    shared = {job.name for job in SCHEDULED_JOBS if job.lane_name == RETENTION_LANE}
    assert shared == {job.name for job in SCHEDULED_JOBS if job.name.startswith("retention_")}
    for job in SCHEDULED_JOBS:
        if job.name not in shared:
            assert job.lane_name == job.name


def test_async_handlers_are_the_two_that_still_await():
    assert {job.name for job in SCHEDULED_JOBS if job.is_async} == ASYNC_SWEEPS


# ── Default intervals come from the settings ────────────────────────────────────────────────


def _settings(**overrides):
    base = dict(
        refresh_min_interval_seconds=60,
        repository_quality_interval_seconds=30,
        mcp_health_min_interval_seconds=60,
        mcp_discovery_min_interval_seconds=60,
        catalog_refresh_tick_seconds=300,
        mcp_digest_min_interval_seconds=300,
        usage_sweep_interval_seconds=3600,
        verification_schedule_interval_seconds=60,
        contracts_automation_interval_seconds=10,
        contracts_draft_sweep_interval_seconds=60,
        pact_remediation_interval_seconds=300,
        pact_migration_sync_interval_seconds=60,
        document_lifecycle_interval_seconds=3600,
        agreement_lifecycle_interval_seconds=3600,
        job_retention_interval_seconds=900,
        retention_purge_interval_seconds=86400,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


@pytest.mark.parametrize(
    "name, setting, value, expected",
    [
        ("repository_refresh", "refresh_min_interval_seconds", 120, 120),
        ("repository_refresh", "refresh_min_interval_seconds", 0, 1),  # floored, as the loop did
        ("pact_remediation", "pact_remediation_interval_seconds", 5, 30),
        ("pact_migration_sync", "pact_migration_sync_interval_seconds", 1, 15),
        ("contract_automation", "contracts_automation_interval_seconds", 45, 45),
        ("contract_draft_changes", "contracts_draft_sweep_interval_seconds", 300, 300),
        ("contract_draft_changes", "contracts_draft_sweep_interval_seconds", 0, 1),
        ("usage_index", "usage_sweep_interval_seconds", 900, 900),
        ("mcp_discovery", "mcp_discovery_min_interval_seconds", 120, 120),
        ("mcp_discovery", "mcp_discovery_min_interval_seconds", 0, 1),
        ("retention_payload_analysis", "retention_purge_interval_seconds", 43200, 43200),
    ],
)
def test_default_interval_reads_the_setting(name, setting, value, expected):
    job = scheduled_job(name)
    source = _settings(**{setting: value})
    assert job.default_interval_seconds(source) == expected
    assert job.default_enabled(source) is True
    assert job.setting and job.setting.startswith("APIOME_")


@pytest.mark.parametrize(
    "name, setting",
    [
        ("catalog_refresh", "catalog_refresh_tick_seconds"),
        ("usage_index", "usage_sweep_interval_seconds"),
        ("document_lifecycle", "document_lifecycle_interval_seconds"),
        ("agreement_lifecycle", "agreement_lifecycle_interval_seconds"),
        ("retention_jobs", "job_retention_interval_seconds"),
        ("retention_security_probe_reports", "retention_purge_interval_seconds"),
    ],
)
def test_a_zero_interval_setting_means_a_disabled_row(name, setting):
    job = scheduled_job(name)
    source = _settings(**{setting: 0})
    assert job.default_enabled(source) is False
    assert job.default_interval_seconds(source) == job.disabled_interval > 0


def test_first_runs_match_the_old_loops():
    source = _settings()
    # Most loops slept one interval before their first tick.
    assert scheduled_job("lint_waiver_expiry").first_delay_seconds(source) == 300
    # Two did not: IP ranges within the first minute, agreements a minute after start.
    assert scheduled_job("repository_webhook_ip_range").first_delay_seconds(source) == 20
    assert scheduled_job("repository_webhook_ip_range").default_interval_seconds(source) == 3600
    assert scheduled_job("agreement_lifecycle").first_delay_seconds(source) == 60
    short = _settings(agreement_lifecycle_interval_seconds=30)
    assert scheduled_job("agreement_lifecycle").first_delay_seconds(short) == 30


def test_real_settings_give_every_schedule_a_positive_interval():
    for job in SCHEDULED_JOBS:
        assert job.default_interval_seconds() > 0, job.name
        assert job.first_delay_seconds() >= 0, job.name


# ── Sweep handlers call what the loops called ───────────────────────────────────────────────


@pytest.mark.parametrize("name", sorted(SWEEP_CALLS))
def test_a_sweep_handler_calls_its_tick_functions(name, monkeypatch):
    calls: List[str] = []
    _record(monkeypatch, name, calls, result={"n": 1} if name == "contract_automation" else 1)
    for setting in (
        "catalog_refresh_tick_seconds",
        "usage_sweep_interval_seconds",
        "document_lifecycle_interval_seconds",
        "agreement_lifecycle_interval_seconds",
    ):
        monkeypatch.setattr(scheduled_jobs.settings, setting, 60)
    monkeypatch.setattr(scheduled_jobs.settings, "pact_migration_sync_enabled", True)
    _run(scheduled_job(name), FakeDb())
    assert calls == [function for _, function in SWEEP_CALLS[name]]


@pytest.mark.parametrize(
    "name, setting",
    [
        ("catalog_refresh", "catalog_refresh_tick_seconds"),
        ("usage_index", "usage_sweep_interval_seconds"),
        ("document_lifecycle", "document_lifecycle_interval_seconds"),
        ("agreement_lifecycle", "agreement_lifecycle_interval_seconds"),
    ],
)
def test_a_zero_interval_setting_still_turns_a_seeded_sweep_off(name, setting, monkeypatch):
    calls: List[str] = []
    _record(monkeypatch, name, calls)
    monkeypatch.setattr(scheduled_jobs.settings, setting, 0)
    result = _run(scheduled_job(name), FakeDb())
    assert calls == []
    assert "skipped" in result


def test_pact_migration_sync_honours_its_kill_switch(monkeypatch):
    calls: List[str] = []
    _record(monkeypatch, "pact_migration_sync", calls)
    monkeypatch.setattr(scheduled_jobs.settings, "pact_migration_sync_enabled", False)
    assert "skipped" in _run(scheduled_job("pact_migration_sync"), FakeDb())
    assert calls == []


def test_a_fault_in_one_retention_step_does_not_stop_the_others(monkeypatch):
    calls: List[str] = []
    _record(monkeypatch, "async_job_retention", calls, result={"reaped": 2})

    def boom(*_a, **_k):
        calls.append("process_operational_retention_sweep")
        raise RuntimeError("slate table locked")

    monkeypatch.setattr("app.operational_retention_sweep.process_operational_retention_sweep", boom)
    assert _run(scheduled_job("async_job_retention"), FakeDb()) == {"reaped": 2}
    assert calls == [function for _, function in SWEEP_CALLS["async_job_retention"]]


def test_a_connector_fault_does_not_fail_the_repository_refresh(monkeypatch):
    calls: List[str] = []
    _record(monkeypatch, "repository_refresh", calls, result=4)
    monkeypatch.setattr(
        "app.catalog_connector_sync.process_connector_refresh_sweep",
        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("source down")),
    )
    assert _run(scheduled_job("repository_refresh"), FakeDb()) == 4


# ── Retention (#7787) ───────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "value, default, expected",
    [(-5, 365, 1), (0, 90, 1), (1, 90, 1), (30, 90, 30), ("45", 90, 45), (None, 90, 90), ("x", 30, 30), (-1, -7, 1)],
)
def test_clamp_retention_days(value, default, expected):
    assert clamp_retention_days(value, default) == expected


@pytest.mark.parametrize("name", sorted(PURGES))
def test_a_purge_calls_its_function_with_its_days_and_the_batch_size(name, monkeypatch):
    function, setting = PURGES[name]
    monkeypatch.setattr(scheduled_jobs.settings, setting, 120)
    monkeypatch.setattr(scheduled_jobs.settings, "retention_purge_batch_size", 500)
    db = FakeDb([{"purged": 9}])
    assert scheduled_job(name).handler(db) == {"purged": 9, "batches": 1}
    assert db.calls == [(f"SELECT apiome.{function}(%s, %s) AS purged", (120, 500))]


@pytest.mark.parametrize("name", sorted(PURGES))
@pytest.mark.parametrize("days", [-1, 0, -3650])
def test_a_purge_never_passes_a_window_that_deletes_everything(name, days, monkeypatch):
    # #7787: four of these functions put the cutoff in the future on a negative argument.
    _, setting = PURGES[name]
    monkeypatch.setattr(scheduled_jobs.settings, setting, days)
    db = FakeDb()
    scheduled_job(name).handler(db)
    assert db.calls[0][1][0] == 1


@pytest.mark.parametrize("name", sorted(ARGLESS_PURGES))
def test_a_purge_by_expiry_or_state_passes_only_the_batch_size(name, monkeypatch):
    monkeypatch.setattr(scheduled_jobs.settings, "retention_purge_batch_size", 250)
    db = FakeDb([{"purged": 3}])
    assert scheduled_job(name).handler(db) == {"purged": 3, "batches": 1}
    assert db.calls == [(f"SELECT apiome.{ARGLESS_PURGES[name]}(%s) AS purged", (250,))]


def test_a_purge_takes_batches_until_one_comes_back_short(monkeypatch):
    # #7787: one unbatched DELETE held its locks for as long as the whole backlog took.
    monkeypatch.setattr(scheduled_jobs.settings, "retention_purge_batch_size", 100)
    batches = {1: 100, 2: 100, 3: 40}
    db = FakeDb(lambda n: [{"purged": batches[n]}])
    assert scheduled_job("retention_export_auto_runs").handler(db) == {"purged": 240, "batches": 3}
    assert len(db.calls) == 3
    assert len({call for call in db.calls}) == 1  # the same statement each time


def test_a_purge_stops_after_its_batch_limit(monkeypatch):
    monkeypatch.setattr(scheduled_jobs.settings, "retention_purge_batch_size", 10)
    db = FakeDb([{"purged": 10}])
    result = scheduled_job("retention_mock_capture_exchanges").handler(db)
    assert len(db.calls) == RETENTION_PURGE_MAX_BATCHES
    assert result == {"purged": 10 * RETENTION_PURGE_MAX_BATCHES, "batches": RETENTION_PURGE_MAX_BATCHES}


@pytest.mark.parametrize("size", [0, -5, "x", None])
def test_a_purge_never_asks_for_an_empty_batch(size, monkeypatch):
    monkeypatch.setattr(scheduled_jobs.settings, "retention_purge_batch_size", size)
    db = FakeDb()
    scheduled_job("retention_portal_magic_links").handler(db)
    assert db.calls[0][1][1] >= 1
    assert len(db.calls) == 1


def test_real_settings_carry_every_retention_setting_the_purges_read():
    from app.config import Settings

    fields = Settings.model_fields
    assert fields["retention_purge_batch_size"].default == 10000
    for _, setting in PURGES.values():
        assert setting in fields, setting
        assert fields[setting].default >= 1


def test_job_retention_takes_batches_until_one_comes_back_short(monkeypatch):
    monkeypatch.setattr(scheduled_jobs.settings, "job_retention_hours", 24)
    monkeypatch.setattr(scheduled_jobs.settings, "job_history_retention_days", 30)
    monkeypatch.setattr(scheduled_jobs.settings, "job_retention_batch_size", 100)
    batches = {1: (100, 0), 2: (100, 5), 3: (40, 0)}
    db = FakeDb(lambda n: [dict(zip(("jobs_deleted", "history_pruned"), batches[n]))])
    assert scheduled_job("retention_jobs").handler(db) == {"jobs_deleted": 240, "history_pruned": 5}
    assert len(db.calls) == 3
    assert "apiome.prune_finished_jobs(" in db.calls[0][0]
    assert db.calls[0][1] == (24, 30, 100)


def test_job_retention_stops_after_its_batch_limit(monkeypatch):
    monkeypatch.setattr(scheduled_jobs.settings, "job_retention_batch_size", 10)
    db = FakeDb([{"jobs_deleted": 10, "history_pruned": 0}])
    result = scheduled_job("retention_jobs").handler(db)
    assert len(db.calls) == JOB_RETENTION_MAX_BATCHES
    assert result["jobs_deleted"] == 10 * JOB_RETENTION_MAX_BATCHES


# ── Deleted tenants (#7782) ─────────────────────────────────────────────────────────────────


class TenantPurgeDb:
    """Answers ``tenant_purges_due`` with ``steps``' tenants, and each purge after that many steps."""

    def __init__(self, steps) -> None:
        self.left = dict(steps)
        self.calls: List[Tuple[str, Any]] = []

    def execute_query(self, query: str, params: Any = None):
        self.calls.append((query, params))
        if "tenant_purges_due" in query:
            return [{"tenant_id": tenant} for tenant in self.left]
        tenant = params[0]
        if self.left[tenant] is None:
            raise RuntimeError("a key blocks the delete")
        self.left[tenant] -= 1
        return [{"done": self.left[tenant] <= 0}]


def test_deleted_tenants_are_purged_step_by_step(monkeypatch):
    monkeypatch.setattr(scheduled_jobs.settings, "tenant_purge_grace_days", 45)
    monkeypatch.setattr(scheduled_jobs.settings, "retention_purge_batch_size", 500)
    db = TenantPurgeDb({"t-1": 3, "t-2": 1})
    assert scheduled_job("retention_deleted_tenants").handler(db) == {"tenants_purged": 2, "steps": 4}
    assert db.calls[0][1] == (45, scheduled_jobs.TENANT_PURGE_MAX_TENANTS)
    assert [params for _, params in db.calls[1:]] == [("t-1", 500)] * 3 + [("t-2", 500)]


def test_no_deleted_tenant_means_one_query():
    db = TenantPurgeDb({})
    assert scheduled_job("retention_deleted_tenants").handler(db) == {"tenants_purged": 0, "steps": 0}
    assert len(db.calls) == 1


def test_a_tenant_that_cannot_be_purged_fails_the_job_after_the_others(caplog):
    db = TenantPurgeDb({"t-1": None, "t-2": 2})
    with pytest.raises(RuntimeError, match=r"1 tenant\(s\) could not be purged: t-1"):
        scheduled_job("retention_deleted_tenants").handler(db)
    assert db.left["t-2"] == 0
    assert "tenant purge of t-1" in caplog.text


def test_a_run_stops_at_its_step_limit(monkeypatch):
    monkeypatch.setattr(scheduled_jobs, "TENANT_PURGE_MAX_STEPS", 5)
    db = TenantPurgeDb({"t-1": 9, "t-2": 1})
    assert scheduled_job("retention_deleted_tenants").handler(db) == {"tenants_purged": 0, "steps": 5}
    assert db.left == {"t-1": 4, "t-2": 1}
