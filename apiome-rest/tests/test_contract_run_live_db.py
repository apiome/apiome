"""Contract live runs against a live Postgres — SCT-8.4 (#7421).

The run route with ``live`` over the real schema (apiome-db V478), inside one always-rolled-back
transaction. The target is an ``httpx.MockTransport``; resolving it is replaced, because the target
registry is tested with ECA-1.2.

* a live run is stored with where its requests went, and each case with both responses;
* it is kept apart: the status, the contract list's latest verdict, the project's verdicts, the
  verdict-changed event and the already-run check keep reading the runs of the stored cases;
* a target that never answers ends the run in ``error`` with ``live.outcome: could-not-connect``;
* a mutating case is refused without the opt-in, and never sent to production;
* a finished live run is immutable, ``live`` included; retention does not keep it as "the latest".

Skipped without a database or V478.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict

import httpx
import psycopg2
import pytest

from app import contract_run_jobs, contract_run_routes
from app.contract_run_live import LivePlan
from app.contract_run_store import pair_already_run, prune_contract_runs
from app.verification_target import ResolvedTarget, TargetAuthReference, TargetValidationError, VerificationPolicy
from tests.test_contract_runs_db import _backdate, _case, _contract, _run, _run_id, client, env, tx  # noqa: F401

pytestmark = pytest.mark.requires_db


def _target(environment: str = "staging", protocol: str = "http", mutating: bool = False) -> ResolvedTarget:
    return ResolvedTarget(
        target_id="11111111-1111-4111-8111-111111111111",
        slug="staging",
        name="Staging",
        environment=environment,
        network_class="public",
        base_url="https://staging.example.test",
        protocol=protocol,
        policy=VerificationPolicy(allow_mutating_methods=mutating, retry_attempts=0),
        auth=TargetAuthReference(kind="none"),
        resolved_at=datetime.now(timezone.utc),
    )


@pytest.fixture
def live(env: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:  # noqa: F811
    """The run route's live plan sends into ``state["handler"]`` and records the requests."""
    env["cursor"].execute(
        "SELECT 1 FROM information_schema.columns WHERE table_schema = 'apiome' AND table_name = 'contract_run' "
        "AND column_name = 'live'"
    )
    if not env["cursor"].fetchone():
        pytest.skip("V478 not applied")
    state: Dict[str, Any] = {
        "handler": lambda request: httpx.Response(200, json={"id": 1}),
        "requests": [],
        "target": _target(),
    }

    def handle(request: httpx.Request) -> httpx.Response:
        state["requests"].append(request)
        return state["handler"](request)

    def plan(tenant_id: str, option: Any, spec: Any, auth_data: Any, user_id: Any) -> LivePlan:
        contract_run_routes.refuse_live(state["target"], allow_mutating=option.allow_mutating)
        return LivePlan(
            target=state["target"],
            allow_mutating=option.allow_mutating,
            client=httpx.Client(transport=httpx.MockTransport(handle)),
        )

    def guarded(*args: Any, **kwargs: Any) -> LivePlan:
        try:
            return plan(*args, **kwargs)
        except contract_run_routes.LiveRefusedError as exc:
            raise contract_run_routes.HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc

    monkeypatch.setattr(contract_run_routes, "_live_plan", guarded)

    def rebuilt(tenant_id: str, target: Any, *, allow_mutating: bool, spec: Any) -> LivePlan:
        # The worker opens the plan again from the resolved target (JOB-1.18): same mock transport.
        return LivePlan(
            target=target, allow_mutating=allow_mutating, client=httpx.Client(transport=httpx.MockTransport(handle))
        )

    monkeypatch.setattr(contract_run_jobs, "build_live_plan", rebuilt)
    return state


def _live_run(env: Dict[str, Any], **live_option: Any) -> Any:  # noqa: F811
    return _run(env, live={"target": "staging", **live_option})


def test_a_live_run_stores_its_target_and_both_responses(env: Dict[str, Any], live: Dict[str, Any]) -> None:  # noqa: F811
    _contract(env, [_case("Rex")])
    live["handler"] = lambda request: httpx.Response(200, json={"id": 7})
    response = _live_run(env)
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["state"] == "complete" and run["verdict"] == "passed"
    assert run["live"] == {
        "target": {
            "id": "11111111-1111-4111-8111-111111111111",
            "slug": "staging",
            "name": "Staging",
            "environment": "staging",
            "protocol": "http",
            "base_url": "https://staging.example.test",
        },
        "allow_mutating": False,
        "outcome": None,
    }
    assert run["policy_target"] is None
    assert [str(request.url) for request in live["requests"]] == ["https://staging.example.test/pets/1"]
    assert env["audits"][-1]["detail"]["live_target"] == "staging"

    detail = client.get(f"{env['base']}/pets/runs/1").json()
    assert detail["report"]["live"]["target"]["slug"] == "staging"
    case = client.get(f"{env['base']}/pets/runs/1/cases/0").json()
    block = case["entry"]["live"]
    assert block["outcome"] == "answered" and block["status"] == 200
    assert block["response"]["body"]["json"] == {"id": 7}  # today's answer
    assert block["storedResponse"]["body"]["json"] == {"id": 1}  # what the case stores
    listed = client.get(f"{env['base']}/pets/runs").json()["items"][0]
    assert listed["live"]["target"]["slug"] == "staging"


def test_a_live_run_is_never_the_contracts_verdict(env: Dict[str, Any], live: Dict[str, Any]) -> None:  # noqa: F811
    _contract(env, [_case("Rex")])
    assert _run(env).json()["verdict"] == "passed"  # run 1: the stored case fits 1.0.0
    live["handler"] = lambda request: httpx.Response(200, json={"id": "seven"})
    failed = _live_run(env).json()  # run 2: the deployment answers a string
    assert failed["verdict"] == "failed" and failed["number"] == 2

    status = client.get(f"{env['base']}/pets/status").json()
    assert status["verdict"] == "passed" and status["targets"][0]["run"]["number"] == 1
    listed = client.get(env["base"]).json()["items"][0]
    assert listed["latest_verdict"] == "passed" and listed["latest_run"]["number"] == 1
    verdicts = client.get(f"{env['base']}/runs/by-version", params={"project": env["project_slug"]}).json()
    assert verdicts["contracts"] == 1 and verdicts["verdict"] == "passed"
    assert [version["verdict"] for version in verdicts["versions"]] == ["passed"]

    env["cursor"].execute(
        "SELECT event_type, payload->>'live_target' AS live_target FROM apiome.contract_event "
        "WHERE contract_id = (SELECT id FROM apiome.contract WHERE slug = 'pets' AND tenant_id = %s) "
        "ORDER BY created_at, event_type",
        (env["tenant"]["tenant"],),
    )
    events = [(row["event_type"], row["live_target"]) for row in env["cursor"].fetchall()]
    assert ("contract.run.completed", "staging") in events
    assert not [event for event in events if event[0] == "contract.verdict.changed"]

    # A run of the stored cases after it compares with run 1, not with the live run.
    assert _run(env).json()["verdict"] == "passed"
    env["cursor"].execute(
        "SELECT COUNT(*) AS n FROM apiome.contract_event WHERE event_type = 'contract.verdict.changed'"
    )
    assert env["cursor"].fetchone()["n"] == 0


def test_a_live_run_does_not_count_as_the_pair_already_run(env: Dict[str, Any], live: Dict[str, Any]) -> None:  # noqa: F811
    _contract(env, [_case("Rex")])
    run = _live_run(env).json()
    env["cursor"].execute("SELECT revision_id::text AS id FROM apiome.contract_run WHERE id = %s", (_run_id(env, 1),))
    revision = env["cursor"].fetchone()["id"]
    policy = {"profile": run["profile"], "mode": run["mode"], "ignore": []}
    args = (env["db"].execute_query, env["tenant"]["tenant"], revision, run["spec_sha256"])
    assert pair_already_run(*args, policy=policy, case_count=1) is False
    _run(env)
    assert pair_already_run(*args, policy=policy, case_count=1) is True


def _refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


def test_a_silent_target_ends_the_run_could_not_connect(env: Dict[str, Any], live: Dict[str, Any]) -> None:  # noqa: F811
    _contract(env, [_case("Rex"), _case("Tom", path="/pets/2")])
    live["handler"] = _refuse
    response = _live_run(env)
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["state"] == "error" and run["verdict"] is None  # could not run — not "failed"
    assert run["live"]["outcome"] == "could-not-connect"
    assert run["error"].startswith("Could not connect to target 'staging'")
    assert run["cases_done"] == 0 and len(live["requests"]) == 1
    assert client.get(f"{env['base']}/pets/status").json()["verdict"] == "never-run"
    assert [
        r["number"] for r in client.get(f"{env['base']}/pets/runs", params={"verdict": "error"}).json()["items"]
    ] == [1]


def test_mutating_cases_need_the_opt_in_and_never_reach_production(
    env: Dict[str, Any],  # noqa: F811
    live: Dict[str, Any],
) -> None:
    document_case = {"name": "Rex", "request": {"method": "GET", "path": "/pets/1"}}
    delete = {
        "name": "Remove",
        "operation": {"method": "GET", "path": "/pets/{id}"},
        "request": {"method": "DELETE", "path": "/pets/1"},
    }
    _contract(env, [document_case, delete])
    live["target"] = _target(mutating=True)
    run = _live_run(env).json()
    assert run["counts"]["unchecked"] == 1 and run["counts"]["passed"] == 1
    assert [request.method for request in live["requests"]] == ["GET"]
    refused = client.get(f"{env['base']}/pets/runs/1/cases/1").json()
    assert refused["verdict"] == "unchecked" and refused["entry"]["live"]["outcome"] == "mutating-refused"

    live["target"] = _target(environment="production", mutating=True)
    response = _live_run(env, allow_mutating=True)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "contracts-run-live-mutating-production"
    assert len(client.get(f"{env['base']}/pets/runs").json()["items"]) == 1  # no run was opened


def test_a_finished_live_run_cannot_change_its_target(env: Dict[str, Any], live: Dict[str, Any]) -> None:  # noqa: F811
    _contract(env, [_case("Rex")])
    _live_run(env)
    cursor = env["cursor"]
    cursor.execute("SAVEPOINT immutable")
    with pytest.raises(psycopg2.errors.RestrictViolation):
        cursor.execute(
            "UPDATE apiome.contract_run SET live = live || '{\"allow_mutating\": true}'::jsonb WHERE id = %s",
            (_run_id(env, 1),),
        )
    cursor.execute("ROLLBACK TO SAVEPOINT immutable")
    # A value that names no target is refused by the column's check, on any run.
    cursor.execute("SAVEPOINT shape")
    with pytest.raises(psycopg2.errors.CheckViolation):
        cursor.execute(
            "INSERT INTO apiome.contract_run (tenant_id, contract_id, number, revision_id, revision_number, spec_ref, "
            "spec_sha256, profile, mode, case_count, live) "
            "SELECT tenant_id, contract_id, 99, revision_id, revision_number, spec_ref, spec_sha256, profile, mode, 0, "
            "'{\"allow_mutating\": false}'::jsonb FROM apiome.contract_run WHERE id = %s",
            (_run_id(env, 1),),
        )
    cursor.execute("ROLLBACK TO SAVEPOINT shape")


def test_retention_keeps_the_latest_stored_case_run_not_a_live_one(env: Dict[str, Any], live: Dict[str, Any]) -> None:  # noqa: F811
    _contract(env, [_case("Rex")])
    _run(env)  # 1: the newest run of the stored cases against 1.0.0
    _live_run(env)  # 2: live, newer
    _live_run(env)  # 3: live, newest of all
    _backdate(env, [1, 2, 3], days=400)
    assert prune_contract_runs(env["db"]) >= 1
    kept = [run["number"] for run in client.get(f"{env['base']}/pets/runs").json()["items"]]
    assert 1 in kept  # a live run after it is no reason to let it go
    assert 2 not in kept  # and an old live run is not "the latest per version"


def test_the_real_live_plan_maps_target_faults(env: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    _contract(env, [_case("Rex")])

    def missing(tenant_id: str, ref: str, **_: Any) -> ResolvedTarget:
        raise TargetValidationError("target-not-found", f"no verification target '{ref}' in this tenant")

    monkeypatch.setattr(contract_run_routes, "resolve_live_target", missing)
    response = _run(env, live={"target": "nowhere"})
    assert response.status_code == 404
    assert response.json()["detail"] == {
        "code": "target-not-found",
        "message": "no verification target 'nowhere' in this tenant",
        "location": "live.target",
    }
    monkeypatch.setattr(contract_run_routes, "resolve_live_target", lambda *a, **k: _target(protocol="grpc"))
    response = _run(env, live={"target": "rpc"})
    assert response.status_code == 422 and response.json()["detail"]["code"] == "contracts-run-live-protocol"
    assert client.get(f"{env['base']}/pets/runs").json()["items"] == []
