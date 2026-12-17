"""Contract Agreements off for the MVP: the ``FEATURE_AGREEMENTS`` switch — SCP-6 (#8041).

The suite runs with the switch on (``tests/conftest.py``), so every other agreement test runs
unchanged. Here:

* the routes and the OpenAPI document with the switch **off** are read from a fresh process, since
  the routers are mounted when ``app.main`` is imported;
* the background work, roles and follow-ups are flipped off in-process with ``monkeypatch``;
* the pact migration agreement check, provider verification and can-i-deploy are shown not to
  depend on the switch.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute

from app import agreements_feature, job_submit, notification_jobs, scheduled_jobs
from app.agreements_feature import (
    AGREEMENT_SCHEDULE,
    OFF_REASON,
    agreement_routers,
    agreements_enabled,
    follow_up_allowed,
    is_agreement_step,
    mount_agreement_routers,
    offered_resources,
    role_pairs_to_store,
)
from app.config import Settings, settings
from app.job_contract import JobState, NewJob, idempotency_key
from app.job_handlers import HandlerRegistry, JobCancelledError, JobContext, scheduled_handlers
from app.job_pools import JobPool
from app.job_queue_memory import InMemoryJobQueue
from app.job_runner import JobRunner
from app.job_scheduler import JobScheduler
from app.notification_jobs import NOTIFY_FOLLOW_UP, STEPS, run_follow_up_job, submit_follow_up
from app.permissions import RESOURCES, Resource

ROOT = Path(__file__).resolve().parents[1]
_TENANT = "6f1c2a52-0000-4000-8000-000000000001"

#: The agreement path prefixes: ``…/agreements…`` and ``…/agreement-templates…``.
_AGREEMENT_PATH = re.compile(r"^/v1/tenants/[^/]+/agreement")

#: Run in a fresh process with the switch off: what the app mounts, documents and answers.
_PROBE = r"""
import json, re
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from app.agreements_feature import agreement_routers
from app.main import app

agreement = re.compile(r"^/v1/tenants/[^/]+/agreement")
client = TestClient(app, raise_server_exceptions=False)
answers = {}
for router in agreement_routers():
    for route in router.routes:
        if not isinstance(route, APIRoute):
            continue
        path = re.sub(r"\{[^}]+\}", "x", route.path.replace("{tenant_slug}", "acme"))
        for method in sorted(route.methods):
            answers[f"{method} {route.path}"] = client.request(method, path).status_code
paths = app.openapi()["paths"]
print("PROBE:" + json.dumps({
    "answers": answers,
    "routers": len(agreement_routers()),
    "mounted": sorted(r.path for r in app.routes if isinstance(r, APIRoute) and agreement.match(r.path)),
    "documented": sorted(p for p in paths if agreement.match(p)),
    "paths": sorted(paths),
}))
"""


@pytest.fixture(scope="module")
def switched_off() -> Dict[str, Any]:
    """What a server started with ``FEATURE_AGREEMENTS=false`` mounts, documents and answers."""
    env = {**os.environ, "FEATURE_AGREEMENTS": "false", "PYTHONPATH": str(ROOT / "src"), "PYTHONWARNINGS": "ignore"}
    done = subprocess.run(
        [sys.executable, "-c", _PROBE], cwd=ROOT, env=env, capture_output=True, text=True, timeout=600, check=False
    )
    line = next((x for x in done.stdout.splitlines() if x.startswith("PROBE:")), None)
    assert line, f"the probe did not report (exit {done.returncode}):\n{done.stderr[-4000:]}"
    return json.loads(line[len("PROBE:") :])


@pytest.fixture
def agreements_off(monkeypatch):
    """The switch off for this test (the suite runs with it on)."""
    monkeypatch.setattr(settings, "feature_agreements", False)


# ------------------------------------------------------------------------------------- the switch


def test_the_switch_is_off_by_default_and_read_from_feature_agreements(monkeypatch):
    for name in ("FEATURE_AGREEMENTS", "APIOME_FEATURE_AGREEMENTS"):
        monkeypatch.delenv(name, raising=False)
    assert Settings().feature_agreements is False
    monkeypatch.setenv("FEATURE_AGREEMENTS", "true")
    assert Settings().feature_agreements is True


def test_the_suite_runs_with_the_switch_on():
    assert agreements_enabled() is True


def test_agreements_enabled_reads_the_settings_it_is_given():
    assert agreements_enabled(SimpleNamespace(feature_agreements=True)) is True
    assert agreements_enabled(SimpleNamespace(feature_agreements=False)) is False
    assert agreements_enabled(SimpleNamespace()) is False


# ------------------------------------------------------------------------------------- the routes


def test_there_are_ten_agreement_routers_and_every_route_is_an_agreement_path():
    routers = agreement_routers()
    assert len(routers) == 10
    for router in routers:
        for route in router.routes:
            assert _AGREEMENT_PATH.match(route.path), route.path


def test_mounting_follows_the_switch():
    off, on = FastAPI(), FastAPI()
    assert mount_agreement_routers(off, SimpleNamespace(feature_agreements=False)) == 0
    assert mount_agreement_routers(on, SimpleNamespace(feature_agreements=True)) == 10
    assert not [r for r in off.routes if isinstance(r, APIRoute) and _AGREEMENT_PATH.match(r.path)]
    assert len([r for r in on.routes if isinstance(r, APIRoute) and _AGREEMENT_PATH.match(r.path)]) == sum(
        len(router.routes) for router in agreement_routers()
    )


def test_with_the_switch_off_every_agreement_path_answers_404(switched_off):
    answers = switched_off["answers"]
    assert switched_off["routers"] == 10
    assert len(answers) == sum(len(router.routes) for router in agreement_routers())
    assert {key: code for key, code in answers.items() if code != 404} == {}


def test_with_the_switch_off_no_agreement_route_is_mounted_or_documented(switched_off):
    assert switched_off["mounted"] == []
    assert switched_off["documented"] == []


def test_with_the_switch_on_every_agreement_route_is_mounted_and_documented():
    from app.main import app

    mounted = {(r.path, m) for r in app.routes if isinstance(r, APIRoute) for m in r.methods}
    wanted = {(r.path, m) for router in agreement_routers() for r in router.routes for m in r.methods}
    assert wanted <= mounted
    documented = {p for p in app.openapi()["paths"] if _AGREEMENT_PATH.match(p)}
    assert documented == {path for path, _ in wanted}


def test_the_committed_openapi_document_has_no_agreement_operation():
    document = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    assert [p for p in document["paths"] if _AGREEMENT_PATH.match(p)] == []


def test_pact_migration_provider_verification_and_can_i_deploy_stay_served_with_the_switch_off(switched_off):
    paths = set(switched_off["paths"])
    for path in (
        "/v1/tenants/{tenant_slug}/pact-migration/runs",
        "/v1/tenants/{tenant_slug}/pact-migration/runs/{run_id}",
        "/v1/tenants/{tenant_slug}/pact-migration/check",
        "/v1/tenants/{tenant_slug}/provider-verifications",
        "/v1/tenants/{tenant_slug}/pact-broker/can-i-deploy",
        "/v1/internal/mcp/pacts/can-i-deploy",
    ):
        assert path in paths, path


def test_the_pact_migration_agreement_check_works_with_the_switch_off(agreements_off):
    # The "agreement" of a broker migration is two brokers' can-i-deploy answers agreeing, not a
    # Contract Agreement: it runs the same with the switch off.
    from app.pact_migration_agreement import choose_questions
    from tests.test_pact_migration_agreement import _plan

    questions, not_asked = choose_questions(_plan())
    assert len(questions) == 3 and not_asked == 0


def test_no_pact_or_verification_module_reads_contract_agreements():
    readers = [
        "pact_migration_agreement.py",
        "pact_migration_job.py",
        "pact_migration_run_routes.py",
        "pact_migration_sync.py",
        "provider_verification.py",
        "provider_verification_store.py",
        "verification_schedule.py",
    ]
    for name in readers:
        text = (ROOT / "src" / "app" / name).read_text(encoding="utf-8")
        assert not re.search(r"from \.agreement[s_]|import app\.agreement|agreement_store", text), name


# ---------------------------------------------------------------------------------- background work


def test_the_lifecycle_sweep_is_scheduled_only_with_the_switch_on():
    on = [job.name for job in scheduled_jobs.scheduled_jobs_in_service(SimpleNamespace(feature_agreements=True))]
    off = [job.name for job in scheduled_jobs.scheduled_jobs_in_service(SimpleNamespace(feature_agreements=False))]
    assert AGREEMENT_SCHEDULE in on
    assert AGREEMENT_SCHEDULE not in off
    assert set(on) - set(off) == {AGREEMENT_SCHEDULE}


def test_the_scheduler_leaves_the_sweep_out_with_the_switch_off(agreements_off):
    scheduler = JobScheduler(store=object(), queue=object())
    assert AGREEMENT_SCHEDULE not in scheduler._jobs
    assert "document_lifecycle" in scheduler._jobs


def test_the_scheduler_runs_the_sweep_with_the_switch_on():
    scheduler = JobScheduler(store=object(), queue=object())
    assert AGREEMENT_SCHEDULE in scheduler._jobs


def test_a_queued_lifecycle_sweep_is_cancelled_with_a_reason_not_run(agreements_off, monkeypatch):
    ran = []
    monkeypatch.setattr("app.agreement_lifecycle.process_agreement_lifecycle", lambda db: ran.append(db))
    sweep = scheduled_jobs.scheduled_job(AGREEMENT_SCHEDULE)
    queue = InMemoryJobQueue()
    job, _ = queue.enqueue(NewJob(sweep.kind_name, idempotency_key(sweep.kind_name, sweep.name, "1")), sweep.kind)
    runner = JobRunner(
        queue,
        handlers=HandlerRegistry(scheduled_handlers([sweep])),
        pools=[JobPool("test", ("*",), 4, None)],
        worker_id="w-test",
        handle_factory=lambda: SimpleNamespace(release_connections=lambda this_thread_only=False: 0),
    )

    async def run() -> None:
        await runner.run_once()
        await runner.drain(5)

    asyncio.run(run())
    finished = queue.get(job.id)
    assert finished.state is JobState.CANCELLED
    assert finished.attempts == 1
    assert finished.last_error == OFF_REASON
    assert ran == []


def test_the_sweep_handler_refuses_with_the_switch_off(agreements_off):
    with pytest.raises(JobCancelledError, match="FEATURE_AGREEMENTS"):
        scheduled_jobs._agreement_lifecycle(object())


def test_the_agreement_steps_are_the_four_agreement_emails():
    assert sorted(step for step in STEPS if is_agreement_step(step)) == [
        "agreement.negotiation_email",
        "agreement.recall_email",
        "agreement.renewal_email",
        "agreement.usage_alert_email",
    ]


def test_only_agreement_steps_are_held_back_with_the_switch_off(agreements_off):
    assert follow_up_allowed("agreement.recall_email") is False
    assert follow_up_allowed("publish.webhooks") is True


def test_agreement_emails_are_not_queued_with_the_switch_off(agreements_off, monkeypatch):
    monkeypatch.setattr(notification_jobs, "_run_inline", False)
    for step in [s for s in STEPS if is_agreement_step(s)]:
        assert submit_follow_up(step, tenant_id=_TENANT, args={}) is None
    assert job_submit.job_queue().claim("test", [NOTIFY_FOLLOW_UP], limit=100, per_tenant=100) == []


def test_other_follow_ups_are_still_queued_with_the_switch_off(agreements_off, monkeypatch):
    monkeypatch.setattr(notification_jobs, "_run_inline", False)
    assert submit_follow_up("unpublish.webhooks", tenant_id=_TENANT, args={}) is not None


def test_a_queued_agreement_email_is_cancelled_with_a_reason_not_sent(agreements_off, monkeypatch):
    sent = []
    monkeypatch.setattr("app.agreement_recall_email.email_recall_notice", lambda db, **kw: sent.append(kw))
    context = JobContext(
        job_id="job-1",
        kind=NOTIFY_FOLLOW_UP.name,
        tenant_id=_TENANT,
        attempt=1,
        payload={"step": "agreement.recall_email", "event_id": "e1", "args": {"notice": {"id": "n1"}}},
    )
    with pytest.raises(JobCancelledError) as refused:
        run_follow_up_job(context)
    assert OFF_REASON in str(refused.value)
    assert sent == []


def test_the_inline_worker_records_a_refused_email_as_cancelled(agreements_off, monkeypatch):
    queue = job_submit.job_queue()
    job, _ = queue.enqueue(
        NewJob(
            NOTIFY_FOLLOW_UP.name,
            "agreement.recall_email:e9",
            {"step": "agreement.recall_email", "event_id": "e9", "args": {}},
            tenant_id=_TENANT,
        ),
        NOTIFY_FOLLOW_UP,
    )
    notification_jobs._play_worker()
    finished = queue.get(job.id)
    assert finished.state is JobState.CANCELLED
    assert OFF_REASON in finished.last_error


def test_agreement_emails_are_queued_and_sent_with_the_switch_on(monkeypatch):
    monkeypatch.setattr(notification_jobs, "_run_inline", False)
    assert submit_follow_up("agreement.recall_email", tenant_id=_TENANT, args={"notice": {}}) is not None


def test_the_memory_queue_keeps_a_cancel_reason():
    queue = InMemoryJobQueue()
    job, _ = queue.enqueue(NewJob(NOTIFY_FOLLOW_UP.name, "k1", {}), NOTIFY_FOLLOW_UP)
    (claimed,) = queue.claim("w", [NOTIFY_FOLLOW_UP], limit=1, per_tenant=1)
    assert queue.cancelled(claimed, "switched off").last_error == "switched off"
    job2, _ = queue.enqueue(NewJob(NOTIFY_FOLLOW_UP.name, "k2", {}), NOTIFY_FOLLOW_UP)
    (claimed2,) = queue.claim("w", [NOTIFY_FOLLOW_UP], limit=1, per_tenant=1)
    done = queue.cancelled(claimed2)
    assert done.state is JobState.CANCELLED and done.last_error is None


# ------------------------------------------------------------------------------------------ access


def test_the_agreements_permission_is_not_offered_with_the_switch_off(agreements_off):
    assert Resource.AGREEMENTS not in offered_resources(RESOURCES)
    assert offered_resources(RESOURCES) == set(RESOURCES) - {Resource.AGREEMENTS}


def test_the_agreements_permission_is_offered_with_the_switch_on():
    assert offered_resources(RESOURCES) == set(RESOURCES)


def test_a_new_role_is_not_given_agreements_with_the_switch_off(agreements_off):
    requested = [("projects", "view"), ("agreements", "view"), ("agreements", "edit")]
    assert role_pairs_to_store(requested) == [("projects", "view")]


def test_a_roles_existing_agreements_grants_are_kept_with_the_switch_off(agreements_off):
    existing = [("projects", "view"), ("agreements", "view")]
    requested = [("projects", "edit"), ("agreements", "delete")]
    assert role_pairs_to_store(requested, existing) == [("agreements", "view"), ("projects", "edit")]


def test_role_cells_are_stored_as_sent_with_the_switch_on():
    requested = [("agreements", "view"), ("projects", "view")]
    assert role_pairs_to_store(requested, [("agreements", "edit")]) == requested


def test_an_administrator_is_not_reported_the_agreements_permission_with_the_switch_off(agreements_off):
    from app import access_routes

    granted = access_routes._granted_everything()
    assert not [p for p in granted if p.startswith("agreements:")]
    assert "projects:view" in granted


def test_role_routes_apply_the_switch(agreements_off, monkeypatch):
    from unittest.mock import MagicMock

    from app import access_routes

    db = MagicMock()
    db.get_role.return_value = {"id": "r1", "name": "Custom", "is_builtin": False}
    db.update_role.return_value = {"id": "r1", "name": "Custom", "slug": "custom"}
    db.get_role_permissions.return_value = [{"resource": "agreements", "action": "view"}]
    monkeypatch.setattr(access_routes, "db", db)
    monkeypatch.setattr(access_routes, "enforce_permission", lambda *a, **k: "u1")
    request = access_routes.RoleWriteRequest(
        name="Custom",
        permissions=[
            access_routes.PermissionCell(resource="projects", action="view"),
            access_routes.PermissionCell(resource="agreements", action="edit"),
        ],
    )
    access_routes.update_role("acme", "r1", request, auth_data={"tenant_id": _TENANT, "user_id": "u1"})
    stored = db.set_role_permissions.call_args.args[1]
    assert sorted(stored) == [("agreements", "view"), ("projects", "view")]


def test_the_module_lists_its_public_names():
    for name in agreements_feature.__all__:
        assert hasattr(agreements_feature, name), name


def test_the_job_metrics_do_not_watch_the_sweep_with_the_switch_off(agreements_off):
    from app import job_metrics

    names = job_metrics.scheduled_names()
    assert AGREEMENT_SCHEDULE not in names
    assert "retention_jobs" in names


def test_the_job_metrics_watch_the_sweep_with_the_switch_on():
    from app import job_metrics

    assert AGREEMENT_SCHEDULE in job_metrics.scheduled_names()
