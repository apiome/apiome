"""Contracts settings against a live Postgres — SCT-6.8 (#7410).

``GET|PUT /v1/tenants/{t}/contracts/settings`` over the real schema (apiome-db V469, V472, V474), inside
one always-rolled-back transaction:

* a workspace with no row reads the defaults, and ``settings`` is never read as a contract handle;
* a saved row reads back, replaces on the next save, and another workspace never sees it;
* the database refuses a value outside the vocabularies (the CHECK constraints are the last line);
* a new contract left without a profile or mode takes the workspace's defaults; one that names them keeps them;
* a workspace ignore rule makes every contract's run skip that finding, with the rule's reason;
* the retention the run sweep reads is the saved one.

Fixtures are SCT-3.3's (:mod:`tests.test_contract_runs_db`). Skipped without a database or V474.
"""

from __future__ import annotations

from typing import Any, Dict

import psycopg2
import pytest
from fastapi.testclient import TestClient

from app import contract_settings_routes
from app.contract_run_store import run_settings
from app.main import app
from tests import test_contract_runs_db as runs_db
from tests.test_contract_runs_db import _case, _contract, _run

tx = runs_db.tx
_env = runs_db.env

pytestmark = pytest.mark.requires_db

client = TestClient(app)

RULE = {"code": "response.body.schema", "reason": "Ids are strings in the gateway.", "expires": "2099-01-01"}


@pytest.fixture
def env(_env: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    """SCT-3.3's environment with the settings routes on the same transaction."""
    cursor = _env["cursor"]
    cursor.execute(
        "SELECT 1 FROM information_schema.columns WHERE table_name = 'contract_settings' "
        "AND column_name = 'gate_policy'"
    )
    if not cursor.fetchone():
        pytest.skip("V474 not applied")
    monkeypatch.setattr(contract_settings_routes, "db", _env["db"])
    monkeypatch.setattr(contract_settings_routes, "enforce_permission", lambda *a, **k: _env["auth"]["user_id"])
    monkeypatch.setattr(contract_settings_routes, "has_permission", lambda *a, **k: True)
    monkeypatch.setattr(
        contract_settings_routes,
        "record_contract_audit",
        lambda db, auth, action, **kw: _env["audits"].append({"action": action, **kw}) or True,
    )
    return _env


def _body(**overrides: Any) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "default_profile": "balanced",
        "default_mode": "provider",
        "run_keep_count": 200,
        "run_keep_days": 180,
        "ignore": [],
        "agent_run_start": False,
        "gate_policy": "warn",
    }
    body.update(overrides)
    return body


def test_a_workspace_without_a_row_reads_the_defaults(env: Dict[str, Any]) -> None:
    response = client.get(f"{env['base']}/settings")
    assert response.status_code == 200, response.text
    settings = response.json()
    assert settings["configured"] is False and settings["can_edit"] is True and settings["updated_at"] is None
    assert (settings["default_profile"], settings["default_mode"], settings["gate_policy"]) == (
        "balanced",
        "provider",
        "warn",
    )
    assert (settings["run_keep_count"], settings["run_keep_days"], settings["ignore"]) == (200, 180, [])


def test_saved_settings_read_back_replace_and_stay_in_their_workspace(env: Dict[str, Any]) -> None:
    saved = client.put(
        f"{env['base']}/settings",
        json=_body(default_profile="strict", gate_policy="block", run_keep_count=20, ignore=[RULE]),
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["configured"] is True and saved.json()["updated_at"]
    assert client.get(f"{env['base']}/settings").json()["ignore"] == [RULE]
    assert env["audits"][-1]["action"] == "contracts.settings.update"
    assert env["audits"][-1]["detail"]["fields"] == ["default_profile", "gate_policy", "ignore", "run_keep_count"]

    again = client.put(f"{env['base']}/settings", json=_body(gate_policy="off"))
    assert again.status_code == 200 and again.json()["ignore"] == [] and again.json()["default_profile"] == "balanced"

    env["cursor"].execute(
        "SELECT count(*) AS n FROM apiome.contract_settings WHERE tenant_id = %s", (env["other"]["tenant"],)
    )
    assert env["cursor"].fetchone()["n"] == 0
    assert run_settings(env["db"].execute_query, env["other"]["tenant"]) == (200, 180)


def test_a_refused_rule_writes_nothing(env: Dict[str, Any]) -> None:
    response = client.put(f"{env['base']}/settings", json=_body(ignore=[{"code": "response.body.schema"}]))
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "contracts-settings-invalid"
    assert client.get(f"{env['base']}/settings").json()["configured"] is False


@pytest.mark.parametrize(
    "assignment",
    ["default_profile = 'loose'", "default_mode = 'both'", "gate_policy = 'ask'", "ignore_rules = '{}'::jsonb"],
)
def test_the_database_refuses_a_value_outside_the_vocabulary(env: Dict[str, Any], assignment: str) -> None:
    cursor = env["cursor"]
    cursor.execute("INSERT INTO apiome.contract_settings (tenant_id) VALUES (%s)", (env["tenant"]["tenant"],))
    cursor.execute("SAVEPOINT refused")
    with pytest.raises(psycopg2.errors.CheckViolation):
        cursor.execute(
            f"UPDATE apiome.contract_settings SET {assignment} WHERE tenant_id = %s", (env["tenant"]["tenant"],)
        )
    cursor.execute("ROLLBACK TO SAVEPOINT refused")


def test_a_new_contract_takes_the_workspace_defaults_unless_it_names_its_own(env: Dict[str, Any]) -> None:
    client.put(f"{env['base']}/settings", json=_body(default_profile="strict", default_mode="consumer"))
    inherited = _contract(env, [_case("Rex")], slug="inherits")
    assert (inherited["profile"], inherited["mode"]) == ("strict", "consumer")
    own = _contract(env, [_case("Rex")], slug="own", profile="lenient", mode="provider")
    assert (own["profile"], own["mode"]) == ("lenient", "provider")


def test_a_workspace_ignore_rule_skips_the_finding_in_every_contracts_run(env: Dict[str, Any]) -> None:
    _contract(env, [_case("Rex"), _case("Wrong id", pet_id="two")])
    assert _run(env).json()["counts"]["failed"] == 1
    client.put(f"{env['base']}/settings", json=_body(ignore=[RULE]))
    run = _run(env)
    assert run.status_code == 201, run.text
    assert run.json()["counts"]["failed"] == 0 and run.json()["verdict"] == "passed"
    case = client.get(f"{env['base']}/pets/runs/2/cases/1").json()
    ignored = [f for f in case["entry"]["findings"] if f.get("ignored")]
    assert ignored and ignored[0]["ignored"]["reason"] == "Ids are strings in the gateway."


def test_the_run_sweep_reads_the_saved_retention(env: Dict[str, Any]) -> None:
    client.put(f"{env['base']}/settings", json=_body(run_keep_count=7, run_keep_days=14))
    assert run_settings(env["db"].execute_query, env["tenant"]["tenant"]) == (7, 14)
