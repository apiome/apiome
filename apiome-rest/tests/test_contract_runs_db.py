"""Contract runs against a live Postgres — SCT-3.3 (#7387).

The run routes over the real schema (apiome-db V469), inside one always-rolled-back transaction:

* a run names the exact revision and the spec stamp, and is stored with its verdict, counts and
  every checked case; the same revision against the same stamp gives the same verdicts and findings;
* overrides (version, profile, a case filter), disabled cases, a large run started as a job;
* history pages and filters, one run and one case, exports, status per policy, and the contract list's
  ``latest_verdict``;
* finished runs are immutable (the database refuses changes) except a gate's stamp;
* retention keeps the newest finished run per version and every gate-referenced run;
* the history query uses its index at 100,000 runs.

The version read is a fixed document (loading a real one is :mod:`app.contract_check_service`'s job,
tested there); the version rows it names are real. Skipped without a database or V469.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterator, List, Tuple

import psycopg2
import pytest
from fastapi.testclient import TestClient

from app import contract_routes, contract_run_jobs, contract_run_routes
from app.auth import validate_authentication
from app.config import settings
from app.contract_check_service import CheckError, CheckSpec
from app.contract_run_store import mark_gate_referenced, prune_contract_runs, reset_prune_cursor
from app.contract_service import BoundVersion
from app.main import app
from tests import test_usage_index_db as index_db

tx = index_db.tx

pytestmark = pytest.mark.requires_db

client = TestClient(app)

DOCUMENT: Dict[str, Any] = {
    "openapi": "3.0.3",
    "info": {"title": "Pets", "version": "1.0.0"},
    "paths": {
        "/pets/{id}": {
            "get": {
                "operationId": "getPet",
                "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}],
                "responses": {
                    "200": {
                        "description": "A pet",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["id"],
                                    "properties": {"id": {"type": "integer"}},
                                }
                            }
                        },
                    }
                },
            }
        }
    },
}


def _case(name: str, pet_id: Any = 1, path: str = "/pets/1") -> Dict[str, Any]:
    return {
        "name": name,
        "request": {"method": "GET", "path": path},
        "response": {"status": 200, "body": {"contentType": "application/json", "json": {"id": pet_id}}},
    }


@pytest.fixture
def env(tx: Tuple[Any, Any], monkeypatch: pytest.MonkeyPatch) -> Iterator[Dict[str, Any]]:
    """A tenant with a project and two versions (1.0.0 published, 2.0.0 draft); the routes on the transaction."""
    db, cursor = tx
    cursor.execute("SELECT to_regclass('apiome.contract_run') AS t")
    if not cursor.fetchone()["t"]:
        pytest.skip("V469 not applied")
    tenant = index_db._tenant(cursor)
    other = index_db._tenant(cursor)
    cursor.execute("SELECT id::text AS id FROM apiome.users LIMIT 1")
    user = cursor.fetchone()["id"]
    cursor.execute("SELECT slug FROM apiome.projects WHERE id = %s", (tenant["project"],))
    project_slug = cursor.fetchone()["slug"]
    versions: Dict[str, str] = {}
    for label, published in (("1.0.0", True), ("2.0.0", False)):
        cursor.execute(
            """INSERT INTO apiome.versions (project_id, creator_id, version_id, published, published_at)
               VALUES (%s, %s, %s, %s, CASE WHEN %s THEN now() END) RETURNING id::text AS id""",
            (tenant["project"], user, label, published, published),
        )
        versions[label] = cursor.fetchone()["id"]

    def load_spec(ref: str, **_: Any) -> CheckSpec:
        token = ref.rsplit("/", 1)[-1]
        label = {"latest-published": "1.0.0", "latest": "2.0.0"}.get(token, token)
        # A worker pins the version by its revision id (JOB-1.18).
        label = {revision: name for name, revision in versions.items()}.get(label, label)
        if label not in versions:
            raise CheckError(404, "contracts-check-reference-not-found", f"Version {token!r} was not found.")
        document = json.loads(json.dumps(DOCUMENT))
        if label == "2.0.0":  # 2.0.0 makes the id a string: integer ids now fail
            schema = document["paths"]["/pets/{id}"]["get"]["responses"]["200"]["content"]["application/json"]
            schema["schema"]["properties"]["id"] = {"type": "string"}
        return CheckSpec(ref=ref, document=document, coordinates={"revisionId": versions[label], "versionLabel": label})

    audits: List[Dict[str, Any]] = []
    for module in (contract_routes, contract_run_routes):
        monkeypatch.setattr(module, "db", db)
        monkeypatch.setattr(module, "enforce_permission", lambda *a, **k: user)
        monkeypatch.setattr(
            module,
            "record_contract_audit",
            lambda db, auth, action, **kw: audits.append({"action": action, **kw}) or True,
        )
    monkeypatch.setattr("app.contract_run_service.load_spec", load_spec)
    monkeypatch.setattr(
        contract_routes,
        "load_bound_version",
        lambda contract, tenant_id, database: BoundVersion(reference="x", document=DOCUMENT),
    )
    monkeypatch.setattr(contract_routes, "_entropy", lambda tenant_id: True)
    auth = {"tenant_id": tenant["tenant"], "auth_method": "session", "user_id": user, "user_email": "ada@example.com"}
    app.dependency_overrides[validate_authentication] = lambda: auth
    reset_prune_cursor()
    yield {
        "db": db,
        "cursor": cursor,
        "tenant": tenant,
        "other": other,
        "project_slug": project_slug,
        "versions": versions,
        "audits": audits,
        "auth": auth,
        "base": "/v1/tenants/acme/contracts",
    }
    app.dependency_overrides.pop(validate_authentication, None)


def _contract(env: Dict[str, Any], cases: List[Dict[str, Any]], slug: str = "pets", **extra: Any) -> Dict[str, Any]:
    body = {"slug": slug, "name": "Pets", "project": env["project_slug"], "cases": cases, **extra}
    response = client.post(env["base"], json=body)
    assert response.status_code == 201, response.text
    return response.json()["contract"]


def _run(env: Dict[str, Any], slug: str = "pets", **body: Any) -> Any:
    return client.post(f"{env['base']}/{slug}/runs", json=body)


# ---------------------------------------------------------------------------------------- runs


def test_a_run_names_its_revision_and_stamp_and_stores_every_case(env: Dict[str, Any]) -> None:
    contract = _contract(env, [_case("Rex"), _case("Wrong id", pet_id="two"), _case("Owners", path="/owners/1")])
    response = _run(env)
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["number"] == 1 and run["state"] == "complete" and run["verdict"] == "failed"
    assert run["revision_number"] == contract["revision"]["number"] == 1
    assert run["version_id"] == env["versions"]["1.0.0"] and run["version_label"] == "1.0.0"
    assert len(run["spec_sha256"]) == 64 and run["spec_ref"] == f"project/{env['project_slug']}/latest-published"
    assert run["counts"] == {"passed": 1, "failed": 1, "unchecked": 1, "disabled": 0}
    assert run["case_count"] == run["cases_done"] == 3 and run["duration_ms"] >= 0
    assert response.headers["Location"].endswith("/contracts/pets/runs/1")
    assert env["audits"][-1]["action"] == "contracts.run.create" and env["audits"][-1]["run_id"]

    detail = client.get(f"{env['base']}/pets/runs/1").json()
    assert detail["run"]["number"] == 1
    assert [entry["verdict"] for entry in detail["report"]["exchanges"]] == ["passed", "failed", "unchecked"]
    case = client.get(f"{env['base']}/pets/runs/1/cases/1").json()
    assert case["name"] == "Wrong id" and case["verdict"] == "failed"
    assert case["entry"]["findings"][0]["code"] == "response.body.schema"
    assert case["operation"]["operationId"] == "getPet"
    assert client.get(f"{env['base']}/pets/runs/1/cases/9").status_code == 404


def test_the_same_revision_and_stamp_give_the_same_result(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex"), _case("Wrong id", pet_id="two")])
    first, second = _run(env).json(), _run(env).json()
    assert (first["number"], second["number"]) == (1, 2)
    assert first["spec_sha256"] == second["spec_sha256"] and first["revision_number"] == second["revision_number"]
    assert (first["verdict"], first["counts"]) == (second["verdict"], second["counts"])
    one = client.get(f"{env['base']}/pets/runs/1").json()["report"]
    two = client.get(f"{env['base']}/pets/runs/2").json()["report"]
    assert one["exchanges"] == two["exchanges"] and one["summary"] == two["summary"]


def test_overrides_filters_and_disabled_cases(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex"), _case("Wrong id", pet_id="two"), _case("Off")])
    cases = client.get(f"{env['base']}/pets/cases").json()["items"]
    client.patch(f"{env['base']}/pets/cases/{cases[2]['id']}", json={"enabled": False})
    run = _run(env).json()
    assert run["counts"]["disabled"] == 1 and run["case_count"] == 2 and run["revision_number"] == 2
    draft = _run(env, version="2.0.0", profile="strict", trigger="cli", message="PR #12").json()
    assert draft["version_label"] == "2.0.0" and draft["profile"] == "strict" and draft["trigger"] == "cli"
    assert draft["counts"]["failed"] == 1 and draft["counts"]["passed"] == 1  # the ids flip under 2.0.0
    only = _run(env, cases=["Rex", cases[1]["id"]]).json()
    assert only["case_count"] == 2
    named = _run(env, cases=["Rex"]).json()
    assert named["case_count"] == 1 and named["verdict"] == "passed"
    assert _run(env, cases=["nope"]).status_code == 422
    assert _run(env, version="9.9.9").status_code == 404
    assert _run(env, profile="loose").status_code == 422
    assert client.post(f"{env['base']}/missing/runs", json={}).status_code == 404


def test_a_large_run_starts_as_a_job(env: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    _contract(env, [_case(f"Pet {i}", pet_id=i) for i in range(1, 6)])
    monkeypatch.setattr(settings, "contracts_run_inline_max_cases", 2)
    # The worker is played by the test: the job waits in the queue until it is claimed (JOB-1.18).
    monkeypatch.setattr(contract_run_jobs, "_run_inline", False)
    response = _run(env)
    assert response.status_code == 202
    assert response.json()["state"] == "running" and response.json()["cases_done"] == 0
    assert response.json()["job_id"] and "/v1/jobs/" in response.headers["Link"]
    assert client.get(f"{env['base']}/pets/runs/1", headers={"Accept": "text/markdown"}).status_code == 409
    contract_run_jobs._play_worker(env["db"])
    run = client.get(f"{env['base']}/pets/runs/1").json()["run"]
    assert run["state"] == "complete" and run["cases_done"] == 5 and run["verdict"] == "passed"


def test_a_queued_run_cancelled_through_the_job_ends_in_error(
    env: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _contract(env, [_case("A"), _case("B")])
    monkeypatch.setattr(settings, "contracts_run_inline_max_cases", 1)
    monkeypatch.setattr(contract_run_jobs, "_run_inline", False)
    response = _run(env)
    contract_run_jobs.cancel_contract_run(response.json()["job_id"], db=env["db"])
    run = client.get(f"{env['base']}/pets/runs/1").json()["run"]
    assert run["state"] == "error" and "cancelled" in run["error"]


def test_a_deleted_project_refuses_a_run(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex")])
    env["cursor"].execute("UPDATE apiome.projects SET deleted_at = now() WHERE id = %s", (env["tenant"]["project"],))
    response = _run(env)
    assert response.status_code == 409 and response.json()["detail"]["code"] == "contracts-run-project-deleted"


# ----------------------------------------------------------------------------- history and status


def test_history_pages_and_filters(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex")])
    for body in ({}, {"version": "2.0.0"}, {"trigger": "cli"}, {}):
        _run(env, **body)

    def numbers(params: Dict[str, Any]) -> List[int]:
        return [r["number"] for r in client.get(f"{env['base']}/pets/runs", params=params).json()["items"]]

    assert numbers({}) == [4, 3, 2, 1]
    assert numbers({"verdict": "failed"}) == [2] and numbers({"verdict": "passed"}) == [4, 3, 1]
    assert numbers({"trigger": "cli"}) == [3]
    assert numbers({"version": "2.0.0"}) == [2] and numbers({"version": env["versions"]["1.0.0"]}) == [4, 3, 1]
    page = client.get(f"{env['base']}/pets/runs", params={"limit": 3}).json()
    assert [r["number"] for r in page["items"]] == [4, 3, 2] and page["next_before"] == 2
    rest = client.get(f"{env['base']}/pets/runs", params={"limit": 3, "before": 2}).json()
    assert [r["number"] for r in rest["items"]] == [1] and rest["next_before"] is None


def test_status_per_policy_and_the_contract_list(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex")])
    status = client.get(f"{env['base']}/pets/status").json()
    assert status["verdict"] == "never-run" and status["targets"][0]["version_id"] == env["versions"]["1.0.0"]
    assert client.get(env["base"]).json()["items"][0]["latest_verdict"] == "never-run"
    _run(env)  # 1.0.0 passes
    _run(env, version="2.0.0")  # 2.0.0 fails
    status = client.get(f"{env['base']}/pets/status").json()
    assert status["verdict"] == "passed" and len(status["targets"]) == 1
    assert status["targets"][0]["run"]["number"] == 1
    listed = client.get(env["base"]).json()["items"][0]
    assert listed["latest_verdict"] == "failed" and listed["latest_run"]["number"] == 2
    assert [c["slug"] for c in client.get(env["base"], params={"verdict": "failed"}).json()["items"]] == ["pets"]
    assert client.get(env["base"], params={"verdict": "never-run"}).json()["items"] == []

    client.patch(f"{env['base']}/pets", json={"version_policy": "every-version"})
    every = client.get(f"{env['base']}/pets/status").json()
    assert every["verdict"] == "failed" and {t["version_label"] for t in every["targets"]} == {"1.0.0", "2.0.0"}
    client.patch(f"{env['base']}/pets", json={"version_policy": "pinned:2.0.0"})
    pinned = client.get(f"{env['base']}/pets/status").json()
    assert pinned["verdict"] == "failed" and pinned["targets"][0]["run"]["number"] == 2


def test_exports_render_each_format(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex"), _case("Wrong id", pet_id="two")])
    _run(env)
    for accept, media, marker in (
        ("application/junit+xml", "application/junit+xml", "<testsuites"),
        ("text/markdown", "text/markdown", "## Contract check: failed"),
        ("application/sarif+json", "application/sarif+json", '"version": "2.1.0"'),
    ):
        response = client.get(f"{env['base']}/pets/runs/1", headers={"Accept": accept})
        assert response.status_code == 200 and response.headers["content-type"].startswith(media)
        assert marker in response.text.replace('"version":"2.1.0"', '"version": "2.1.0"')
        assert "pets-run-1." in response.headers["content-disposition"]


def test_another_workspace_never_sees_a_run(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex")])
    _run(env)
    env["auth"]["tenant_id"] = env["other"]["tenant"]
    assert client.get(f"{env['base']}/pets/runs").status_code == 404
    assert client.get(f"{env['base']}/pets/runs/1").status_code == 404
    assert client.get(f"{env['base']}/pets/status").status_code == 404


# ------------------------------------------------------------------------- immutability, retention


def _run_id(env: Dict[str, Any], number: int) -> str:
    env["cursor"].execute(
        "SELECT id::text AS id FROM apiome.contract_run WHERE tenant_id = %s AND number = %s",
        (env["tenant"]["tenant"], number),
    )
    return env["cursor"].fetchone()["id"]


def test_finished_runs_are_immutable_except_a_gate_stamp(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex")])
    _run(env)
    run_id, cursor = _run_id(env, 1), env["cursor"]
    for statement in (
        "UPDATE apiome.contract_run SET verdict = 'failed' WHERE id = %s",
        "UPDATE apiome.contract_run_case SET verdict = 'failed' WHERE run_id = %s",
    ):
        cursor.execute("SAVEPOINT refused")
        with pytest.raises(psycopg2.errors.RestrictViolation):
            cursor.execute(statement, (run_id,))
        cursor.execute("ROLLBACK TO SAVEPOINT refused")
    assert mark_gate_referenced(env["db"], env["tenant"]["tenant"], run_id)
    run = client.get(f"{env['base']}/pets/runs/1").json()["run"]
    assert run["gate_referenced_at"] and run["verdict"] == "passed"


def _backdate(env: Dict[str, Any], numbers: List[int], days: int) -> None:
    """Make finished runs older (the immutability trigger is paused inside the test's transaction)."""
    cursor = env["cursor"]
    cursor.execute("ALTER TABLE apiome.contract_run DISABLE TRIGGER trg_contract_run_immutable")
    cursor.execute(
        "UPDATE apiome.contract_run SET created_at = now() - make_interval(days => %s) "
        "WHERE tenant_id = %s AND number = ANY(%s)",
        (days, env["tenant"]["tenant"], numbers),
    )
    cursor.execute("ALTER TABLE apiome.contract_run ENABLE TRIGGER trg_contract_run_immutable")


def test_retention_keeps_the_latest_per_version_and_gate_referenced_runs(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex")])
    for body in ({"version": "2.0.0"}, {}, {}, {}, {}, {}):
        _run(env, **body)  # 1: 2.0.0; 2-6: 1.0.0
    tenant = env["tenant"]["tenant"]
    env["cursor"].execute(
        "INSERT INTO apiome.contract_settings (tenant_id, run_keep_count, run_keep_days) VALUES (%s, 2, 180)",
        (tenant,),
    )
    mark_gate_referenced(env["db"], tenant, _run_id(env, 3))
    deleted = prune_contract_runs(env["db"])
    numbers = [r["number"] for r in client.get(f"{env['base']}/pets/runs").json()["items"]]
    # Newest 2 (6, 5), the newest against 2.0.0 (1) and the gate-referenced one (3) stay.
    assert numbers == [6, 5, 3, 1] and deleted == 2
    pruned = client.get(f"{env['base']}/pets/runs/2")
    assert pruned.status_code == 404 and pruned.json()["detail"]["code"] == "contracts-run-pruned"
    assert "keep 2 runs, 180 days" in pruned.json()["detail"]["message"]
    assert client.get(f"{env['base']}/pets/runs/99").json()["detail"]["code"] == "contracts-run-not-found"
    # Age: runs older than the window go too, the latest per version still stays.
    env["cursor"].execute(
        "UPDATE apiome.contract_settings SET run_keep_count = 100, run_keep_days = 1 WHERE tenant_id = %s", (tenant,)
    )
    _backdate(env, [1, 3, 5], days=5)
    reset_prune_cursor()
    prune_contract_runs(env["db"])
    numbers = [r["number"] for r in client.get(f"{env['base']}/pets/runs").json()["items"]]
    assert numbers == [6, 3, 1]  # 5 is old and not the latest against 1.0.0; 3 is gate-referenced


def test_a_stale_running_run_is_closed(env: Dict[str, Any]) -> None:
    from app.contract_run_store import fail_stale_runs

    _contract(env, [_case("Rex")])
    _run(env)
    env["cursor"].execute(
        """INSERT INTO apiome.contract_run (tenant_id, contract_id, number, revision_id, revision_number, spec_ref,
               spec_sha256, profile, mode, case_count, started_at)
           SELECT tenant_id, contract_id, 2, revision_id, revision_number, spec_ref, spec_sha256, profile, mode, 1,
                  now() - interval '2 hours'
           FROM apiome.contract_run WHERE tenant_id = %s AND number = 1""",
        (env["tenant"]["tenant"],),
    )
    assert fail_stale_runs(env["db"], stale_minutes=30) == 1
    run = client.get(f"{env['base']}/pets/runs/2").json()["run"]
    assert run["state"] == "error" and "stopped" in run["error"] and run["verdict"] is None


# ------------------------------------------------------------------------------------ the index


def test_the_history_query_uses_its_index_at_100000_runs(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex")])
    _run(env)
    cursor, tenant = env["cursor"], env["tenant"]["tenant"]
    # Over 100,000 runs: 1,020 for each of 99 more contracts of the workspace.
    cursor.execute(
        """
        INSERT INTO apiome.contract (tenant_id, slug, name, project_id)
        SELECT %s, 'bulk-' || g, 'Bulk', %s FROM generate_series(1, 99) g
        """,
        (tenant, env["tenant"]["project"]),
    )
    cursor.execute(
        """
        INSERT INTO apiome.contract_revision (tenant_id, contract_id, number, cases, case_count, content_hash)
        SELECT tenant_id, id, 1, '[]'::jsonb, 0, repeat('a', 64) FROM apiome.contract
        WHERE tenant_id = %s AND slug LIKE 'bulk-%%'
        """,
        (tenant,),
    )
    cursor.execute(
        """
        INSERT INTO apiome.contract_run (tenant_id, contract_id, number, revision_id, revision_number, spec_ref,
            spec_sha256, profile, mode, state, verdict, case_count)
        SELECT c.tenant_id, c.id, g + 1, rv.id, 1, 'project/x/1', repeat('b', 64), 'balanced', 'provider',
               'complete', 'passed', 0
        FROM apiome.contract c
        JOIN apiome.contract_revision rv ON rv.contract_id = c.id
        CROSS JOIN generate_series(1, 1020) g
        WHERE c.tenant_id = %s
        """,
        (tenant,),
    )
    cursor.execute("SELECT count(*) AS n FROM apiome.contract_run WHERE tenant_id = %s", (tenant,))
    assert cursor.fetchone()["n"] >= 100_000
    cursor.execute("SELECT id::text AS c FROM apiome.contract WHERE tenant_id = %s AND slug = 'bulk-50'", (tenant,))
    row = cursor.fetchone()
    cursor.execute("ANALYZE apiome.contract_run")
    cursor.execute(
        """
        EXPLAIN (FORMAT JSON)
        SELECT r.number FROM apiome.contract_run r
        WHERE r.tenant_id = %s::uuid AND r.contract_id = %s::uuid AND r.number < %s
        ORDER BY r.number DESC LIMIT 51
        """,
        (tenant, row["c"], 500),
    )
    plan = json.dumps(cursor.fetchone()["QUERY PLAN"])
    assert "idx_contract_run_history" in plan, plan
    assert "Seq Scan" not in plan, plan
