"""Every run of the workspace against a live Postgres — SCT-6.5 (#7407).

``GET /v1/tenants/{t}/contracts/runs`` over the real schema (apiome-db V469 + V473), inside one
always-rolled-back transaction:

* the runs of every live contract, newest first, each with its contract and project, and the literal
  ``runs`` is never read as a contract handle (it is reserved);
* the contract, project, version, verdict, trigger and date filters, alone and together;
* keyset pages that neither skip nor repeat a run; a cursor from elsewhere is refused;
* a deleted contract's runs and another workspace's runs are left out;
* the page query uses ``idx_contract_run_workspace`` at 100,000 runs.

The fixtures (a tenant, a project, versions 1.0.0 published and 2.0.0 draft, a fixed document) are
SCT-3.3's (:mod:`tests.test_contract_runs_db`). Skipped without a database or V469.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests import test_contract_runs_db as runs_db
from tests.test_contract_runs_db import _case, _contract, _run

#: SCT-3.3's fixtures: the transaction, and the tenant with its project, versions and routes.
tx = runs_db.tx
env = runs_db.env

pytestmark = pytest.mark.requires_db

client = TestClient(app)


def _runs(env: Dict[str, Any], **query: Any) -> Dict[str, Any]:
    """``GET …/contracts/runs`` with ``query``; asserts a 200."""
    response = client.get(f"{env['base']}/runs", params=query)
    assert response.status_code == 200, response.text
    return response.json()


def _labels(page: Dict[str, Any]) -> List[str]:
    """Each run of a page as ``slug#number``."""
    return [f"{item['contract_slug']}#{item['number']}" for item in page["items"]]


def _ran(env: Dict[str, Any], slug: str, **body: Any) -> None:
    """Run ``slug``, then move every earlier run a minute back, so start times follow the order of runs.

    A test is one transaction, where ``now()`` never moves; the immutability trigger is paused for the
    shift inside that (rolled-back) transaction.
    """
    response = _run(env, slug=slug, **body)
    assert response.status_code == 201, response.text
    env["cursor"].execute(
        """
        ALTER TABLE apiome.contract_run DISABLE TRIGGER trg_contract_run_immutable;
        UPDATE apiome.contract_run SET started_at = started_at - interval '1 minute'
        WHERE tenant_id = %s AND NOT (contract_id = (SELECT id FROM apiome.contract WHERE tenant_id = %s
            AND slug = %s AND deleted_at IS NULL) AND number = %s);
        ALTER TABLE apiome.contract_run ENABLE TRIGGER trg_contract_run_immutable;
        """,
        (env["tenant"]["tenant"], env["tenant"]["tenant"], slug, response.json()["number"]),
    )


def test_every_run_of_the_workspace_newest_first_with_its_contract(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex")], slug="pets")
    _contract(env, [_case("Wrong id", pet_id="two")], slug="owners")
    _ran(env, "pets")
    _ran(env, "owners")
    _ran(env, "pets", version="2.0.0", trigger="cli")
    page = _runs(env)
    assert _labels(page) == ["pets#2", "owners#1", "pets#1"]
    assert page["next_cursor"] is None
    newest = page["items"][0]
    assert newest["contract_name"] == "Pets" and newest["project_id"] == env["tenant"]["project"]
    assert newest["project_name"] and newest["version_label"] == "2.0.0" and newest["trigger"] == "cli"
    assert newest["verdict"] == "failed" and newest["state"] == "complete" and len(newest["spec_sha256"]) == 64


def test_runs_is_a_reserved_handle(env: Dict[str, Any]) -> None:
    body = {"slug": "runs", "name": "Runs", "project": env["project_slug"], "cases": []}
    response = client.post(env["base"], json=body)
    assert response.status_code == 422, response.text
    assert "reserved" in response.text


def test_each_filter_alone_and_together(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex")], slug="pets")
    _contract(env, [_case("Wrong id", pet_id="two")], slug="owners")
    _ran(env, "pets")  # passed against 1.0.0, manual
    _ran(env, "owners", trigger="cli")  # failed against 1.0.0, cli
    _ran(env, "pets", version="2.0.0")  # failed against 2.0.0, manual
    assert _labels(_runs(env, contract="pets")) == ["pets#2", "pets#1"]
    assert _labels(_runs(env, verdict="failed")) == ["pets#2", "owners#1"]
    assert _labels(_runs(env, verdict="passed")) == ["pets#1"]
    assert _labels(_runs(env, trigger="cli")) == ["owners#1"]
    assert _labels(_runs(env, version="2.0.0")) == ["pets#2"]
    assert _labels(_runs(env, version=env["versions"]["1.0.0"])) == ["owners#1", "pets#1"]
    assert _labels(_runs(env, project=env["project_slug"])) == ["pets#2", "owners#1", "pets#1"]
    assert _labels(_runs(env, project=env["tenant"]["project"], contract="pets", verdict="failed")) == ["pets#2"]
    assert _runs(env, project="no-such-project")["items"] == []
    assert _runs(env, verdict="running")["items"] == []
    env["cursor"].execute(
        "SELECT to_char((now() - interval '90 seconds') AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"') AS t"
    )
    since = env["cursor"].fetchone()["t"]
    assert _labels(_runs(env, since=since)) == ["pets#2", "owners#1"]
    assert client.get(f"{env['base']}/runs", params={"verdict": "nope"}).status_code == 422


def test_pages_neither_skip_nor_repeat_a_run(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex")], slug="pets")
    for _ in range(5):
        _ran(env, "pets")
    seen: List[str] = []
    cursor = None
    for _ in range(5):
        page = _runs(env, limit=2, **({"cursor": cursor} if cursor else {}))
        seen += _labels(page)
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert seen == ["pets#5", "pets#4", "pets#3", "pets#2", "pets#1"]
    refused = client.get(f"{env['base']}/runs", params={"cursor": "bm90LWEtY3Vyc29y"})
    assert refused.status_code == 422 and refused.json()["detail"]["location"] == "cursor"
    assert client.get(f"{env['base']}/runs", params={"limit": 101}).status_code == 422


def test_deleted_contracts_and_other_workspaces_are_left_out(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex")], slug="pets")
    _contract(env, [_case("Rex")], slug="owners")
    _run(env, slug="pets")
    _run(env, slug="owners")
    assert client.delete(f"{env['base']}/owners").status_code in (200, 204)
    assert _labels(_runs(env)) == ["pets#1"]
    env["auth"]["tenant_id"] = env["other"]["tenant"]
    try:
        assert _runs(env)["items"] == []
    finally:
        env["auth"]["tenant_id"] = env["tenant"]["tenant"]


def test_the_workspace_query_uses_its_index_at_100000_runs(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex")])
    _run(env)
    cursor, tenant = env["cursor"], env["tenant"]["tenant"]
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
            spec_sha256, profile, mode, state, verdict, case_count, started_at)
        SELECT c.tenant_id, c.id, g + 1, rv.id, 1, 'project/x/1', repeat('b', 64), 'balanced', 'provider',
               'complete', CASE WHEN g %% 7 = 0 THEN 'failed' ELSE 'passed' END, 0,
               now() - (g * interval '1 minute')
        FROM apiome.contract c
        JOIN apiome.contract_revision rv ON rv.contract_id = c.id
        CROSS JOIN generate_series(1, 1020) g
        WHERE c.tenant_id = %s
        """,
        (tenant,),
    )
    cursor.execute("SELECT count(*) AS n FROM apiome.contract_run WHERE tenant_id = %s", (tenant,))
    assert cursor.fetchone()["n"] >= 100_000
    cursor.execute("ANALYZE apiome.contract_run")
    cursor.execute("ANALYZE apiome.contract")
    cursor.execute(
        """
        EXPLAIN (FORMAT JSON)
        SELECT r.number FROM apiome.contract_run r
        INNER JOIN apiome.contract c ON c.id = r.contract_id AND c.tenant_id = r.tenant_id AND c.deleted_at IS NULL
        WHERE r.tenant_id = %s::uuid AND (r.started_at, r.id) < (now(), '00000000-0000-4000-8000-000000000000'::uuid)
          AND r.verdict = 'failed'
        ORDER BY r.started_at DESC, r.id DESC LIMIT 51
        """,
        (tenant,),
    )
    plan = json.dumps(cursor.fetchone()["QUERY PLAN"])
    assert "idx_contract_run_workspace" in plan, plan
    assert '"Node Type": "Sort"' not in plan, plan
    # A full page through the route answers from the same rows.
    page = _runs(env, verdict="failed", limit=50)
    assert len(page["items"]) == 50 and page["next_cursor"]
