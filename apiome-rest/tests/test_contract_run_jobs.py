"""Contract runs checked by the worker — JOB-1.18 (#8001).

``POST …/contracts/{slug}/runs`` checks a small stored run in the request; a larger one and every live
run are opened, then submitted as one ``contract.run`` job that a worker checks
(:func:`app.contract_run_jobs.run_contract_run_job`). The in-process ``RunJobs`` thread pool is gone.
Pinned here without a database:

* the route submits instead of checking (and answers ``202`` with the job, or ``201`` when the job
  finished within the wait); a small stored run is still checked in the request;
* the payload carries ids and the resolved target, never a credential;
* the handler is idempotent: a run that ended is not run again, one left part-way resumes without
  checking or recording a case twice, and a version that changed while the run was queued closes it;
* a cancel closes a queued run at once and stops a running one between chunks.

The database flows are in ``test_contract_runs_db.py`` and ``test_contract_run_live_db.py``.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Dict, Iterator, List

import pytest
from fastapi.testclient import TestClient

from app import contract_run_jobs as jobs
from app import contract_run_routes, contract_run_store, job_submit
from app import contract_run_service as service
from app.auth import validate_authentication
from app.config import settings
from app.contract_check_service import CheckSpec
from app.contract_run_service import RunCase, RunPlan
from app.job_contract import JobState
from app.job_handlers import JobContext, NonRetryableJobError, default_registry
from app.job_queue_memory import InMemoryJobQueue
from app.main import app
from app.verification_target import ResolvedTarget, TargetAuthReference, VerificationPolicy

TENANT = "00000000-0000-4000-8000-0000000000aa"
CONTRACT = "00000000-0000-4000-8000-0000000000c1"
RUN = "00000000-0000-4000-8000-0000000000d1"
BASE = "/v1/tenants/acme/contracts/checkout"
AUTH = {"tenant_id": TENANT, "auth_method": "session", "user_email": "ada@example.com"}


def _target() -> ResolvedTarget:
    """A resolved verification target with no credential material."""
    return ResolvedTarget(
        target_id="5f0c1c8e-3d0b-4a7e-9a55-0f6f1b7d2a10",
        slug="staging",
        name="Staging",
        environment="staging",
        network_class="public",
        base_url="https://staging.acme.dev",
        policy=VerificationPolicy(retry_attempts=0),
        auth=TargetAuthReference(kind="none"),
        resolved_at=datetime(2026, 12, 13, tzinfo=timezone.utc),
    )


def _run(**overrides: Any) -> Dict[str, Any]:
    """A stored run, as ``read_run`` returns it."""
    run: Dict[str, Any] = {
        "id": RUN,
        "number": 3,
        "state": "running",
        "verdict": None,
        "revision_number": 2,
        "version_id": "00000000-0000-4000-8000-0000000000e1",
        "version_label": "1.0.0",
        "spec_ref": "project/pets/latest-published",
        "spec_sha256": "a" * 64,
        "profile": "balanced",
        "mode": "provider",
        "trigger": "manual",
        "case_count": 3,
        "cases_done": 0,
    }
    run.update(overrides)
    return run


class _Db:
    """A database handle the faked store functions never use."""

    execute_query = None


@pytest.fixture
def queue(monkeypatch: pytest.MonkeyPatch) -> Iterator[InMemoryJobQueue]:
    """A fresh queue; no inline worker (the test plays it)."""
    monkeypatch.setattr(jobs, "_run_inline", False)
    memory = InMemoryJobQueue()
    job_submit.set_job_queue(memory)
    yield memory
    job_submit.set_job_queue(None)


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    """The run table, as a dict: ``read_run`` reads it, ``fail_run`` closes it."""
    state: Dict[str, Any] = {"run": _run(), "recorded": [], "failed": []}

    def read_run(_q: Any, tenant_id: str, contract_id: str, number: int) -> Dict[str, Any]:
        if state["run"] is None:
            raise contract_run_store.RunNotFoundError("gone")
        return dict(state["run"])

    def fail_run(_db: Any, tenant_id: str, run_id: str, error: str, **_: Any) -> None:
        state["failed"].append(error)
        if state["run"] and state["run"]["state"] == "running":
            state["run"].update(state="error", error=error)

    monkeypatch.setattr(contract_run_store, "read_run", read_run)
    monkeypatch.setattr(contract_run_store, "fail_run", fail_run)
    monkeypatch.setattr(contract_run_store, "list_run_cases", lambda *_a: list(state["recorded"]))
    return state


def _context(attempt: int = 1, **payload: Any) -> JobContext:
    """A ``contract.run`` job context for the stored run."""
    body = {
        "tenant_id": TENANT,
        "contract_id": CONTRACT,
        "run_id": RUN,
        "run_number": 3,
        "cases": None,
        "today": "2026-12-13",
        "live": None,
    }
    body.update(payload)
    return JobContext(
        job_id="j1", kind="contract.run", tenant_id=TENANT, attempt=attempt, payload=body, db=_Db()
    )


# --- The payload ---------------------------------------------------------------------------------


def test_the_payload_carries_ids_and_the_resolved_target_never_a_credential() -> None:
    fields = {"target": _target(), "allow_mutating": True, "auth_headers": {"Authorization": "x"}}
    live: Any = type("Live", (), fields)()
    payload = jobs.contract_run_payload(
        tenant_id=TENANT, contract_id=CONTRACT, run=_run(), cases=["Rex"], today=date(2026, 12, 13), live=live
    )
    assert payload["run_id"] == RUN and payload["run_number"] == 3 and payload["cases"] == ["Rex"]
    assert payload["today"] == "2026-12-13"
    assert ResolvedTarget.model_validate(payload["live"]["target"]) == _target()
    assert payload["live"]["allow_mutating"] is True
    assert "Authorization" not in repr(payload)


def test_one_run_is_one_job(queue: InMemoryJobQueue) -> None:
    payload = jobs.contract_run_payload(
        tenant_id=TENANT, contract_id=CONTRACT, run=_run(), cases=None, today=date(2026, 12, 13)
    )
    assert jobs.submit_contract_run(payload).id == jobs.submit_contract_run(payload).id


# --- The handler ---------------------------------------------------------------------------------


def test_a_run_that_ended_is_not_run_again(monkeypatch: pytest.MonkeyPatch, stored: Dict[str, Any]) -> None:
    stored["run"].update(state="complete", verdict="passed")
    monkeypatch.setattr(jobs, "_plan", lambda *_a: pytest.fail("planned a finished run"))
    result = jobs.run_contract_run_job(_context(attempt=2))
    assert result == {"runId": RUN, "number": 3, "state": "complete", "verdict": "passed", "skipped": True}


def test_a_run_the_retention_removed_is_skipped(stored: Dict[str, Any]) -> None:
    stored["run"] = None
    assert jobs.run_contract_run_job(_context())["skipped"] is True


def test_a_left_part_way_run_resumes_with_what_was_recorded(
    monkeypatch: pytest.MonkeyPatch, stored: Dict[str, Any]
) -> None:
    stored["recorded"] = [{"position": 0, "entry": {"verdict": "passed"}}]
    calls: List[Dict[str, Any]] = []

    def execute(db: Any, tenant_id: str, run_id: str, plan: Any, **kwargs: Any) -> None:
        calls.append({"plan": plan, **kwargs})
        stored["run"].update(state="complete", verdict="passed")

    monkeypatch.setattr(service, "execute_run", execute)
    monkeypatch.setattr(jobs, "_plan", lambda *_a: object.__new__(RunPlan))
    result = jobs.run_contract_run_job(_context(attempt=2))
    assert calls[0]["recorded"] == stored["recorded"]
    assert calls[0]["should_stop"]() is False
    assert result == {"runId": RUN, "number": 3, "state": "complete", "verdict": "passed", "resumed": True}


def test_a_run_that_can_no_longer_be_checked_is_closed_with_the_reason(
    monkeypatch: pytest.MonkeyPatch, stored: Dict[str, Any]
) -> None:
    monkeypatch.setattr(jobs, "_plan", lambda *_a: jobs.VERSION_CHANGED_MESSAGE)
    monkeypatch.setattr(service, "execute_run", lambda *_a, **_k: pytest.fail("checked a stale run"))
    result = jobs.run_contract_run_job(_context())
    assert stored["failed"] == [jobs.VERSION_CHANGED_MESSAGE]
    assert result["state"] == "error"


def test_a_job_cancelled_before_it_starts_closes_its_run(stored: Dict[str, Any]) -> None:
    context = _context()
    context.request_cancel()
    result = jobs.run_contract_run_job(context)
    assert stored["failed"] == [jobs.CANCELLED_MESSAGE] and result["state"] == "error"


def test_an_unexpected_planning_error_is_retried_then_closes_the_run(
    monkeypatch: pytest.MonkeyPatch, stored: Dict[str, Any]
) -> None:
    def broken(*_args: Any) -> Any:
        raise RuntimeError("database blip")

    monkeypatch.setattr(jobs, "_plan", broken)
    with pytest.raises(RuntimeError):
        jobs.run_contract_run_job(_context(attempt=1))
    assert stored["run"]["state"] == "running"
    result = jobs.run_contract_run_job(_context(attempt=jobs.CONTRACT_RUN.max_attempts))
    assert stored["failed"] == [jobs.UNEXPECTED_MESSAGE] and result["state"] == "error"


@pytest.mark.parametrize("missing", ["tenant_id", "contract_id", "run_id", "run_number"])
def test_a_payload_without_its_ids_fails_for_good(missing: str) -> None:
    with pytest.raises(NonRetryableJobError):
        jobs.run_contract_run_job(_context(**{missing: None}))


def test_the_plan_is_pinned_to_the_version_the_run_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: Dict[str, Any] = {}
    monkeypatch.setattr("app.contract_store.read_contract", lambda *_a, **_k: {"id": CONTRACT, "profile": "balanced"})
    monkeypatch.setattr("app.contract_store.read_revision", lambda *_a: {"cases": []})
    monkeypatch.setattr("app.contract_store.list_cases", lambda *_a: [])
    monkeypatch.setattr("app.contract_settings_service.workspace_ignore_rules", lambda *_a: [])
    monkeypatch.setattr(service, "select_cases", lambda *_a: ([], 0))

    def resolve(contract: Any, tenant_id: str, database: Any, *, version: Any = None, **_: Any) -> Any:
        seen["version"] = version
        spec = CheckSpec(ref="x", document={}, coordinates={})
        return spec, {"spec_sha256": seen.get("stamp", "a" * 64)}

    monkeypatch.setattr(service, "resolve_target", resolve)
    payload = _context().payload
    plan = jobs._plan(_Db(), TENANT, payload, _run())
    assert isinstance(plan, RunPlan)
    assert seen["version"] == _run()["version_id"]
    assert plan.target["spec_ref"] == _run()["spec_ref"] and plan.today == date(2026, 12, 13)
    seen["stamp"] = "b" * 64
    assert jobs._plan(_Db(), TENANT, payload, _run()) == jobs.VERSION_CHANGED_MESSAGE
    assert "deleted" in jobs._plan(_Db(), TENANT, payload, _run(version_id=None))


def test_the_worker_runs_the_kind_on_a_bounded_thread() -> None:
    handler = default_registry().get("contract.run")
    assert handler is not None and handler.mode == "thread" and handler.max_running == jobs.MAX_RUNNING
    assert handler.kind.max_attempts == 2


# --- execute_run: resume and stop ----------------------------------------------------------------


def _plan_of(count: int) -> RunPlan:
    cases = tuple(RunCase(position=i, index=i, case_id=None, name=f"c{i}", exchange={}) for i in range(count))
    return RunPlan(
        spec=CheckSpec(ref="x", document={}, coordinates={}),
        target={"spec_ref": "x"},
        policy=None,  # type: ignore[arg-type]
        policy_out={"mode": "provider"},
        cases=cases,
        disabled=0,
        workflows=lambda *_a: None,  # type: ignore[arg-type]
    )


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    """The run engine's collaborators, recorded instead of run."""
    seen: Dict[str, Any] = {"checked": [], "finished": None, "failed": None}

    def check(plan: Any, cases: Any, **_: Any) -> List[Dict[str, Any]]:
        seen["checked"].extend(case.position for case in cases)
        return [{"position": c.position, "entry": {"verdict": "passed", "index": c.position}} for c in cases]

    def finish(_db: Any, _t: str, _r: str, **kwargs: Any) -> None:
        seen["finished"] = kwargs

    def fail(_db: Any, _t: str, _r: str, error: str, **_: Any) -> None:
        seen["failed"] = error

    monkeypatch.setattr(service, "check_cases", check)
    monkeypatch.setattr(service, "record_run_cases", lambda *_a: 0)
    monkeypatch.setattr(service, "finish_run", finish)
    monkeypatch.setattr(service, "fail_run", fail)
    monkeypatch.setattr(service, "_result", lambda plan, entries: ("passed", {"passed": len(entries)}, {}))
    monkeypatch.setattr(service, "record_run_completed", lambda *_a: None)
    monkeypatch.setattr(service, "record_verdict_change", lambda *_a: None)
    monkeypatch.setattr(service, "declare_run_surface", lambda *_a: None)
    return seen


def test_a_resumed_run_checks_only_the_cases_not_yet_recorded(engine: Dict[str, Any]) -> None:
    recorded = [{"position": 0, "entry": {"verdict": "passed"}}, {"position": 1, "entry": {"verdict": "passed"}}]
    service.execute_run(object(), TENANT, RUN, _plan_of(4), recorded=recorded, chunk_size=1)
    assert engine["checked"] == [2, 3]
    assert engine["finished"]["counts"] == {"passed": 4}


def test_a_cancel_stops_the_run_before_its_next_chunk(engine: Dict[str, Any]) -> None:
    asked = iter([False, True])
    service.execute_run(object(), TENANT, RUN, _plan_of(4), chunk_size=2, should_stop=lambda: next(asked))
    assert engine["checked"] == [0, 1]
    assert engine["finished"] is None and "cancelled" in engine["failed"]


# --- Cancel --------------------------------------------------------------------------------------


def test_cancelling_a_queued_run_closes_it_at_once(queue: InMemoryJobQueue, stored: Dict[str, Any]) -> None:
    job = jobs.submit_contract_run(_context().payload)
    cancelled = jobs.cancel_contract_run(job.id, db=object())
    assert cancelled.state is JobState.CANCELLED
    assert stored["failed"] == [jobs.CANCELLED_MESSAGE]


def test_cancelling_a_running_run_asks_it_to_stop(queue: InMemoryJobQueue, stored: Dict[str, Any]) -> None:
    job = jobs.submit_contract_run(_context().payload)
    queue.claim("w", [jobs.CONTRACT_RUN], limit=1)
    asked = jobs.cancel_contract_run(job.id, db=object())
    assert asked.state is JobState.RUNNING and asked.cancel_requested
    assert stored["failed"] == []  # the handler closes it before its next chunk


# --- The route -----------------------------------------------------------------------------------


@pytest.fixture
def route(monkeypatch: pytest.MonkeyPatch, queue: InMemoryJobQueue) -> Iterator[Dict[str, Any]]:
    """The run route with its store faked: a contract of three cases; nothing checked unless asked."""
    seen: Dict[str, Any] = {"executed": []}
    monkeypatch.setattr(contract_run_routes, "enforce_permission", lambda *_a, **_k: "u1")
    monkeypatch.setattr(contract_run_routes, "db", type("Db", (), {"execute_query": None})())
    contract = {"id": CONTRACT, "slug": "checkout", "revision": {"number": 2}, "version_policy": "latest-published"}
    monkeypatch.setattr(contract_run_routes, "read_contract", lambda *_a, **_k: contract)
    monkeypatch.setattr(contract_run_routes, "read_revision", lambda *_a: {"id": "rev", "number": 2, "cases": []})
    monkeypatch.setattr(contract_run_routes, "list_cases", lambda *_a: [])
    cases = [RunCase(position=i, index=i, case_id=None, name=f"c{i}", exchange={}) for i in range(3)]
    monkeypatch.setattr(contract_run_routes, "select_cases", lambda *_a: (cases, 0))
    monkeypatch.setattr(contract_run_routes, "workspace_ignore_rules", lambda *_a: [])
    policy_out = {"profile": "balanced", "mode": "provider", "ignore": []}
    monkeypatch.setattr(contract_run_routes, "build_policy", lambda *_a, **_k: (None, policy_out))
    spec = CheckSpec(ref="x", document={}, coordinates={})
    target = {
        "version_id": "v1",
        "version_label": "1.0.0",
        "spec_ref": "project/pets/latest-published",
        "spec_sha256": "a" * 64,
    }
    monkeypatch.setattr(contract_run_routes, "resolve_target", lambda *_a, **_k: (spec, target))
    monkeypatch.setattr(contract_run_routes, "start_run", lambda *_a, **_k: _run())
    monkeypatch.setattr(contract_run_routes, "record_contract_audit", lambda *_a, **_k: None)
    monkeypatch.setattr(contract_run_routes, "policy_target_key", lambda *_a, **_k: "latest-published")
    monkeypatch.setattr(contract_run_routes, "read_run", lambda *_a: _run(**seen.get("run", {})))
    monkeypatch.setattr(contract_run_routes, "execute_run", lambda *a, **_k: seen["executed"].append(a[2]))
    monkeypatch.setattr(jobs, "_run_inline", False)
    app.dependency_overrides[validate_authentication] = lambda: AUTH
    seen["queue"] = queue
    yield seen
    app.dependency_overrides.pop(validate_authentication, None)


def test_a_large_run_is_submitted_not_checked(monkeypatch: pytest.MonkeyPatch, route: Dict[str, Any]) -> None:
    monkeypatch.setattr(settings, "contracts_run_inline_max_cases", 2)
    response = TestClient(app).post(f"{BASE}/runs", json={})
    assert response.status_code == 202, response.text
    assert route["executed"] == []
    body = response.json()
    assert body["state"] == "running" and body["job_id"]
    assert response.headers["Link"] == f'</v1/jobs/{body["job_id"]}>; rel="job"'
    claimed = route["queue"].claim("w", [jobs.CONTRACT_RUN], limit=1)
    assert claimed[0].job.payload["run_id"] == RUN


def test_a_run_the_worker_finished_within_the_wait_answers_201(
    monkeypatch: pytest.MonkeyPatch, route: Dict[str, Any]
) -> None:
    monkeypatch.setattr(settings, "contracts_run_inline_max_cases", 2)
    route["run"] = {"state": "complete", "verdict": "passed"}
    response = TestClient(app).post(f"{BASE}/runs", json={})
    assert response.status_code == 201 and response.json()["verdict"] == "passed"


def test_a_live_run_always_goes_to_the_worker(monkeypatch: pytest.MonkeyPatch, route: Dict[str, Any]) -> None:
    from app.contract_run_live import LivePlan

    monkeypatch.setattr(
        contract_run_routes, "_live_plan", lambda *_a: LivePlan(target=_target(), allow_mutating=False)
    )
    response = TestClient(app).post(f"{BASE}/runs", json={"live": {"target": "staging"}})
    assert response.status_code == 202, response.text
    assert route["executed"] == []
    claimed = route["queue"].claim("w", [jobs.CONTRACT_RUN], limit=1)
    assert claimed[0].job.payload["live"]["target"]["slug"] == "staging"


def test_a_run_that_cannot_be_queued_is_closed(monkeypatch: pytest.MonkeyPatch, route: Dict[str, Any]) -> None:
    failed: List[str] = []

    def queue_down(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("queue table gone")

    monkeypatch.setattr(settings, "contracts_run_inline_max_cases", 2)
    monkeypatch.setattr(contract_run_routes, "submit_contract_run", queue_down)
    monkeypatch.setattr(contract_run_routes, "fail_run", lambda _db, _t, run_id, error: failed.append(run_id))
    response = TestClient(app, raise_server_exceptions=False).post(f"{BASE}/runs", json={})
    assert response.status_code == 500
    assert failed == [RUN]


def test_a_small_stored_run_is_still_checked_in_the_request(route: Dict[str, Any]) -> None:
    response = TestClient(app).post(f"{BASE}/runs", json={})
    assert response.status_code == 201, response.text
    assert route["executed"] == [RUN]
    assert route["queue"].claim("w", [jobs.CONTRACT_RUN], limit=1) == []
