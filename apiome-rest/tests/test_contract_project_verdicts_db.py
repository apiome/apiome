"""A project's contract count and latest verdicts against a live Postgres — SCT-6.7 (#7409).

``GET /v1/tenants/{t}/contracts/runs/by-version`` over the real schema, with SCT-3.3's fixtures
(:mod:`tests.test_contract_runs_db`). Skipped without a database or V469.
"""

from __future__ import annotations

from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests import test_contract_runs_db as runs_db
from tests.test_contract_runs_db import _case, _contract, _run

tx = runs_db.tx
env = runs_db.env

pytestmark = pytest.mark.requires_db

client = TestClient(app)


def _verdicts(env: Dict[str, Any], project: str = "") -> Dict[str, Any]:
    """The route's answer for a project (the fixture's by default)."""
    response = client.get(f"{env['base']}/runs/by-version", params={"project": project or env["project_slug"]})
    assert response.status_code == 200, response.text
    return response.json()


def test_the_newest_run_per_contract_and_version_counts(env: Dict[str, Any]) -> None:
    assert (_verdicts(env)["contracts"], _verdicts(env)["verdict"]) == (0, "never-run")
    _contract(env, [_case("Rex")], slug="pets")
    _contract(env, [_case("Rex")], slug="owners")
    for slug in ("pets", "owners"):
        assert _run(env, slug=slug, version="1.0.0").json()["verdict"] == "passed"
    assert _run(env, slug="pets", version="2.0.0").json()["verdict"] == "failed"
    answer = _verdicts(env, env["tenant"]["project"])
    assert answer["project_id"] == env["tenant"]["project"]
    assert (answer["contracts"], answer["verdict"]) == (2, "failed")
    by_label = {item["version_label"]: item for item in answer["versions"]}
    assert {label: (item["contracts"], item["verdict"]) for label, item in by_label.items()} == {
        "1.0.0": (2, "passed"),
        "2.0.0": (1, "failed"),
    }
    assert by_label["1.0.0"]["version_id"] == env["versions"]["1.0.0"]
    # A newer passing run replaces the project's verdict, not the one against 2.0.0.
    _run(env, slug="pets", version="1.0.0")
    newer = _verdicts(env)
    assert newer["verdict"] == "passed"
    assert {item["version_label"]: item["verdict"] for item in newer["versions"]}["2.0.0"] == "failed"


def test_never_run_deleted_and_other_workspaces(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex")], slug="pets")
    _contract(env, [_case("Wrong id", pet_id="two")], slug="owners")
    _run(env, slug="pets")
    _run(env, slug="owners")
    _contract(env, [_case("Rex")], slug="idle")
    assert client.delete(f"{env['base']}/owners").status_code in (200, 204)
    answer = _verdicts(env)
    assert (answer["contracts"], answer["verdict"]) == (2, "never-run")
    assert [(item["contracts"], item["verdict"]) for item in answer["versions"]] == [(1, "passed")]
    env["auth"]["tenant_id"] = env["other"]["tenant"]
    try:
        foreign = _verdicts(env, env["tenant"]["project"])
        assert (foreign["contracts"], foreign["versions"]) == (0, [])
        response = client.get(f"{env['base']}/runs/by-version", params={"project": "no-such-project"})
        assert response.status_code == 404
    finally:
        env["auth"]["tenant_id"] = env["tenant"]["tenant"]
