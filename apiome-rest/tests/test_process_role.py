"""Process roles: api / worker / scheduler / all (JOB-1.3, #7901; JOB-1.4, #7902).

Covers the role table (every background task has exactly one owner), that ``app.main`` holds no
sweep any more, the startup itself in each role (``api`` starts zero background tasks, ``all``
starts every one), the per-role connection budget, the graceful wait for running ticks, the
worker/scheduler health app and the ``python -m app`` role argument.
"""

from __future__ import annotations

import asyncio
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import background_tasks, process_role, sweep_runtime
from app.process_role import (
    HTTP_BUFFER_TASKS,
    ROLE_CONNECTION_BUDGETS,
    SCHEDULER_TASKS,
    SWEEP_ROLES,
    WORKER_SWEEPS,
    WORKER_TASKS,
    apply_role_connection_budget,
    runs_task,
    start_sweep,
)

MAIN_SOURCE = (Path(__file__).resolve().parents[1] / "src" / "app" / "main.py").read_text()


# ── The role table ──────────────────────────────────────────────────────────────────────────


def test_every_background_task_has_exactly_one_owner(monkeypatch):
    monkeypatch.setattr(background_tasks.settings, "mock_server_enabled", True)
    names = set(background_tasks.background_task_factories())
    assert names == set(SWEEP_ROLES) | HTTP_BUFFER_TASKS
    # Three queue drains, the job runner, the scheduler, and the two buffers: the mock's and the workspaces'.
    assert len(names) == 7
    assert not WORKER_TASKS & SCHEDULER_TASKS
    assert not (WORKER_TASKS | SCHEDULER_TASKS) & HTTP_BUFFER_TASKS
    assert SCHEDULER_TASKS == {"job_scheduler"}
    assert WORKER_TASKS == WORKER_SWEEPS | {"job_runner"}


def test_main_holds_no_sweep():
    # JOB-1.4 acceptance: the lifespan creates no sweep task.
    assert "asyncio.create_task(" not in MAIN_SOURCE
    assert "start_sweep(" not in MAIN_SOURCE
    assert "sweep_database(" not in MAIN_SOURCE
    assert not re.search(r"async def _\w+_sweep\(", MAIN_SOURCE)
    assert not re.search(r"^_\w+_task\b", MAIN_SOURCE, flags=re.MULTILINE)
    assert MAIN_SOURCE.count("start_background_tasks(") == 1
    assert MAIN_SOURCE.count("stop_background_tasks(") == 1


def test_every_former_scheduler_sweep_is_a_scheduled_job():
    from app.scheduled_jobs import SCHEDULED_JOBS

    # The eighteen timed sweeps JOB-1.3 assigned to the scheduler.
    former = {
        "repository_refresh",
        "url_import_refresh",
        "repository_quality",
        "mcp_health",
        "catalog_refresh",
        "mcp_catalog_digest",
        "catalog_graph",
        "usage_index",
        "lint_waiver_expiry",
        "verification_schedule",
        "contract_automation",
        "pact_remediation",
        "pact_migration_sync",
        "async_job_retention",
        "document_lifecycle",
        "repository_webhook_secret",
        "repository_webhook_ip_range",
        "agreement_lifecycle",
    }
    assert former <= {job.name for job in SCHEDULED_JOBS}
    assert not former & set(SWEEP_ROLES)


def test_queue_drains_belong_to_the_worker():
    # The drains JOB-1.4 named, less SDK regeneration, which JOB-1.17 (#8000) made the scheduled
    # job sweep.sdk_regen, and MCP discovery, which JOB-1.19 (#8002) made sweep.mcp_discovery;
    # everything else on a timer is the scheduler's.
    assert WORKER_SWEEPS == {
        "webhook_delivery",
        "repository_file_scan",
        "export_auto",
    }


@pytest.mark.parametrize("name", sorted(SWEEP_ROLES))
def test_runs_task_per_role(name):
    owner = SWEEP_ROLES[name]
    assert runs_task(name, "all") is True
    assert runs_task(name, "api") is False
    assert runs_task(name, owner) is True
    other = "scheduler" if owner == "worker" else "worker"
    assert runs_task(name, other) is False


def test_mock_activity_flush_follows_http_serving():
    assert runs_task("mock_activity_flush", "api") is True
    assert runs_task("mock_activity_flush", "all") is True
    assert runs_task("mock_activity_flush", "worker") is False
    assert runs_task("mock_activity_flush", "scheduler") is False


def test_workspace_activity_flush_follows_http_serving():
    assert runs_task("workspace_activity_flush", "api") is True
    assert runs_task("workspace_activity_flush", "all") is True
    assert runs_task("workspace_activity_flush", "worker") is False
    assert runs_task("workspace_activity_flush", "scheduler") is False


def test_unknown_task_is_refused():
    with pytest.raises(KeyError):
        runs_task("not_a_sweep", "all")


def test_current_role_falls_back_to_all(monkeypatch):
    monkeypatch.setattr(process_role.settings, "role", "nonsense")
    assert process_role.current_role() == "all"
    monkeypatch.setattr(process_role.settings, "role", "Worker")
    assert process_role.current_role() == "worker"


def test_start_sweep_builds_no_coroutine_when_skipped():
    process_role.reset_started_tasks()
    built = []

    async def body():
        built.append(True)

    async def run():
        assert start_sweep("webhook_delivery", lambda: body(), role="scheduler") is None
        task = start_sweep("webhook_delivery", lambda: body(), role="worker")
        await task
        return task

    task = asyncio.run(run())
    assert task.get_name() == "apiome-sweep:webhook_delivery"
    assert built == [True]
    assert process_role.started_tasks() == ["webhook_delivery"]
    process_role.reset_started_tasks()


# ── Startup in each role ────────────────────────────────────────────────────────────────────


@pytest.fixture
def quiet_startup(monkeypatch):
    """Run ``app.main.startup_event`` without a database, keys, toolchain or document store."""
    from app import main

    async def _noop_async(*_a, **_k):
        return None

    monkeypatch.setattr(main.db, "connect", lambda *a, **k: None)
    monkeypatch.setattr(main.db, "close", lambda *a, **k: None)
    monkeypatch.setattr(main.db, "ensure_system_change_report_template", lambda: None)
    monkeypatch.setattr(main, "configure_request_thread_pool", lambda *a, **k: 1)
    for name in (
        "validate_webhook_signing_key",
        "validate_credential_encryption_keys",
        "validate_registry_credential_keys",
        "validate_upstream_credential_keys",
        "validate_broker_credential_keys",
        "validate_slate_cdn_credential_keys",
        "validate_linked_account_token_keys",
        "validate_auth_config_encryption_keys",
        "initialize_document_store",
        "refresh_document_store_routing",
    ):
        monkeypatch.setattr(main, name, lambda *a, **k: None)
    monkeypatch.setattr(main, "enforce_toolchain_selfcheck", _noop_async)
    # Every task is replaced by one that only waits: this test is about which tasks a role starts,
    # not about what they do (no database handle is built).
    async def _idle():
        await asyncio.Event().wait()

    names = list(background_tasks.background_task_factories())
    monkeypatch.setattr(
        background_tasks,
        "background_task_factories",
        lambda _version="": {
            name: _idle for name in names if name != "mock_activity_flush" or main.settings.mock_server_enabled
        },
    )
    monkeypatch.setattr("app.mock_data_plane.flush_activity", lambda *_a, **_k: 0)
    monkeypatch.setattr("app.workspace_activity.flush_activity_days", lambda *_a, **_k: 0)
    monkeypatch.setattr(main, "close_sweep_databases", lambda: None)
    # Keep the budget change off the shared settings object.
    monkeypatch.setattr(main.settings, "db_pool_max_in_use", main.settings.db_pool_max_in_use)
    monkeypatch.setattr(main.settings, "request_thread_pool_size", main.settings.request_thread_pool_size)
    monkeypatch.setattr(main.settings, "mock_server_enabled", True)
    monkeypatch.setattr(main.settings, "shutdown_grace_seconds", 1.0)
    process_role.reset_started_tasks()
    yield main
    process_role.reset_started_tasks()


def _start_in_role(main, monkeypatch, role):
    """Run startup in ``role``; return the started task names and the sweep tasks left running."""
    monkeypatch.setattr(main.settings, "role", role)

    async def run():
        await main.startup_event()
        started = process_role.started_tasks()
        sweeps = [t for t in asyncio.all_tasks() if t.get_name().startswith("apiome-sweep:")]
        await main.shutdown_event()
        left = [t for t in asyncio.all_tasks() if t.get_name().startswith("apiome-sweep:")]
        return started, sweeps, left

    return asyncio.run(run())


def test_api_role_starts_no_sweep_but_its_own_buffer(quiet_startup, monkeypatch):
    main = quiet_startup
    monkeypatch.setattr(main.settings, "mock_server_enabled", False)
    started, sweeps, _ = _start_in_role(main, monkeypatch, "api")
    assert started == ["workspace_activity_flush"]
    assert not set(started) & set(SWEEP_ROLES)
    assert len(sweeps) == 1


def test_api_role_runs_only_the_request_buffers(quiet_startup, monkeypatch):
    started, sweeps, left = _start_in_role(quiet_startup, monkeypatch, "api")
    assert started == ["mock_activity_flush", "workspace_activity_flush"]
    assert not set(started) & set(SWEEP_ROLES)
    assert len(sweeps) == 2
    assert left == []


def test_worker_role_starts_the_drains_and_the_job_runner(quiet_startup, monkeypatch):
    started, _, left = _start_in_role(quiet_startup, monkeypatch, "worker")
    assert set(started) == WORKER_TASKS
    assert left == []


def test_scheduler_role_starts_only_the_scheduler(quiet_startup, monkeypatch):
    started, _, left = _start_in_role(quiet_startup, monkeypatch, "scheduler")
    assert started == ["job_scheduler"]
    assert left == []


def test_all_role_starts_every_task(quiet_startup, monkeypatch):
    started, sweeps, left = _start_in_role(quiet_startup, monkeypatch, "all")
    assert set(started) == set(SWEEP_ROLES) | HTTP_BUFFER_TASKS
    assert len(sweeps) == len(started)
    assert left == []


# ── Connection budget ───────────────────────────────────────────────────────────────────────


def test_split_roles_fit_the_single_process_budget():
    split = sum(ROLE_CONNECTION_BUDGETS[r].db_pool_max_in_use for r in ("api", "worker", "scheduler"))
    assert split <= ROLE_CONNECTION_BUDGETS["all"].db_pool_max_in_use
    # Request threads stay within half the cap, so imports and exports keep the other half.
    for role, budget in ROLE_CONNECTION_BUDGETS.items():
        assert budget.request_thread_pool_size <= max(1, budget.db_pool_max_in_use // 2), role


def test_all_budget_matches_the_settings_defaults():
    from app.config import Settings

    fields = Settings.model_fields
    assert ROLE_CONNECTION_BUDGETS["all"].db_pool_max_in_use == fields["db_pool_max_in_use"].default
    assert ROLE_CONNECTION_BUDGETS["all"].request_thread_pool_size == fields["request_thread_pool_size"].default


@pytest.mark.parametrize("role", ["api", "worker", "scheduler", "all"])
def test_role_budget_applies_when_not_set(role):
    target = SimpleNamespace(model_fields_set=set(), db_pool_max_in_use=80, request_thread_pool_size=40)
    budget = apply_role_connection_budget(role, target=target)
    assert budget == ROLE_CONNECTION_BUDGETS[role]
    assert target.db_pool_max_in_use == ROLE_CONNECTION_BUDGETS[role].db_pool_max_in_use


def test_explicit_setting_wins_over_role_budget():
    target = SimpleNamespace(
        model_fields_set={"db_pool_max_in_use"}, db_pool_max_in_use=33, request_thread_pool_size=40
    )
    budget = apply_role_connection_budget("worker", target=target)
    assert budget.db_pool_max_in_use == 33
    assert target.request_thread_pool_size == ROLE_CONNECTION_BUDGETS["worker"].request_thread_pool_size


def test_role_setting_reads_apiome_role(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("APIOME_ROLE", "scheduler")
    monkeypatch.setenv("APIOME_ROLE_HEALTH_PORT", "9101")
    s = Settings()
    assert s.role == "scheduler"
    assert s.role_health_port == 9101
    monkeypatch.setenv("APIOME_ROLE", "janitor")
    with pytest.raises(Exception):
        Settings()


# ── Graceful shutdown: running ticks ────────────────────────────────────────────────────────


class _Handle:
    def __init__(self):
        self.released = 0

    def release_connections(self):
        self.released += 1


def test_wait_for_running_ticks_waits_for_a_thread_tick():
    handle = _Handle()
    entered = threading.Event()
    finish = threading.Event()

    def tick():
        with sweep_runtime.sweep_tick(handle):
            entered.set()
            finish.wait(5)

    worker = threading.Thread(target=tick)
    worker.start()
    assert entered.wait(5)
    assert sweep_runtime.running_ticks() == 1
    assert sweep_runtime.wait_for_running_ticks(0.05) is False
    threading.Timer(0.1, finish.set).start()
    started = time.monotonic()
    assert sweep_runtime.wait_for_running_ticks(5) is True
    assert time.monotonic() - started < 4
    worker.join(5)
    assert sweep_runtime.running_ticks() == 0
    assert handle.released == 1


def test_a_failing_tick_still_counts_down():
    handle = _Handle()
    with pytest.raises(RuntimeError):
        with sweep_runtime.sweep_tick(handle):
            raise RuntimeError("boom")
    assert sweep_runtime.running_ticks() == 0
    assert sweep_runtime.wait_for_running_ticks(0) is True


def test_async_tick_counts():
    handle = _Handle()

    async def run():
        async with sweep_runtime.async_sweep_tick(handle):
            assert sweep_runtime.running_ticks() == 1
        return sweep_runtime.running_ticks()

    assert asyncio.run(run()) == 0
    assert handle.released == 1


# ── Worker / scheduler health app ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("role", ["worker", "scheduler"])
def test_role_app_serves_only_health_and_metrics(role, monkeypatch):
    from app import ops_routes
    from app.role_runner import build_role_app

    monkeypatch.setattr(ops_routes, "_readiness_payload", lambda: (200, {"status": "ready", "database": "connected"}))
    role_app = build_role_app(role, run_lifespan=False)
    paths = {getattr(r, "path", None) for r in role_app.routes}
    assert paths == {"/livez", "/readyz", "/health", "/metrics", "/status"}
    with TestClient(role_app) as client:
        assert client.get("/livez").json() == {"status": "alive"}
        assert client.get("/readyz").status_code == 200
        assert client.get("/metrics").headers["content-type"].startswith("text/plain")
        body = client.get("/status").json()
        assert body["role"] == role
        assert set(body) == {
            "role",
            "uptime_seconds",
            "background_tasks",
            "background_task_count",
            "running_ticks",
            "db_pool_max_in_use",
        }
        assert client.get("/v1/projects").status_code == 404
        assert client.get("/openapi.json").status_code == 404


def test_role_app_refuses_http_roles():
    from app.role_runner import build_role_app

    for role in ("api", "all"):
        with pytest.raises(ValueError):
            build_role_app(role)


# ── python -m app <role> ────────────────────────────────────────────────────────────────────


def test_resolve_role_from_argument_then_environment():
    from app.__main__ import resolve_role

    assert resolve_role(["worker"], "api") == "worker"
    assert resolve_role([], "scheduler") == "scheduler"
    assert resolve_role([], None) == "all"
    assert resolve_role(["API"], None) == "api"
    with pytest.raises(SystemExit):
        resolve_role(["janitor"], None)
    with pytest.raises(SystemExit):
        resolve_role(["worker", "extra"], None)


def test_main_dispatches_background_roles(monkeypatch):
    import app.__main__ as entry
    import app.role_runner as runner

    seen = []
    monkeypatch.setattr(runner, "run_background_role", lambda role: seen.append(role))
    monkeypatch.setattr(entry.settings, "role", "all")
    monkeypatch.delenv("APIOME_ROLE", raising=False)
    entry.main(["scheduler"])
    assert seen == ["scheduler"]
    import os

    assert os.environ["APIOME_ROLE"] == "scheduler"
    monkeypatch.delenv("APIOME_ROLE", raising=False)
