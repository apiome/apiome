"""Contract notifications, webhooks and badges against a live Postgres — SCT-7.3 (#7414).

Over the real schema (apiome-db V475), inside one always-rolled-back transaction:

* a breaking publish reaches the owner team as one inbox row, is emailed, and queues both webhook
  events once; a run whose verdict did not change notifies nobody;
* each owner fallback with real rows: the contract's team, its consumer's owner, its project's owner,
  then Unowned findings under the contract;
* two changes within the hour are both told (no throttle);
* an event is claimed by one worker at a time, retried after its lease, and given up in the end;
* a badge follows the latest published version, and a run of some cases does not count.

Skipped without a database or V475.
"""

# ruff: noqa: F811 - the imported fixtures are used as parameters
from __future__ import annotations

from typing import Any, Dict, List

import pytest

from app import contract_badge_routes
from app.contract_badge import badge_token, read_badge_status
from app.contract_events import CLAIM_SECONDS, MAX_ATTEMPTS, process_contract_events
from tests.test_contract_automation_db import (
    _drain,
    _publish,
    auto,  # noqa: F401 - the SCT-3.4 fixture, reused
)
from tests.test_contract_runs_db import (
    _case,
    _contract,
    client,
    env,  # noqa: F401 - the SCT-3.3 fixture, reused
)
from tests.test_usage_index_db import tx  # noqa: F401 - the transaction fixture

pytestmark = pytest.mark.requires_db


@pytest.fixture
def told(auto: Dict[str, Any]) -> Dict[str, Any]:
    """The automation environment with a webhook subscription and no waiting event."""
    cursor, tenant = auto["cursor"], auto["tenant"]["tenant"]
    cursor.execute(
        "SELECT 1 FROM information_schema.columns WHERE table_schema = 'apiome' "
        "AND table_name = 'contract_event' AND column_name = 'claimed_at'"
    )
    if not cursor.fetchone():
        pytest.skip("V475 not applied")
    cursor.execute("UPDATE apiome.contract_event SET delivered_at = now() WHERE delivered_at IS NULL")
    auto["db"].create_push_webhook_subscription(
        tenant, "https://hooks.example.com/a", "https://hooks.example.com/a", "s" * 16
    )
    auto["mails"] = []
    return auto


def _process(env: Dict[str, Any]) -> int:
    return process_contract_events(env["db"], send=lambda to, subject, *_: env["mails"].append(subject) or True)


def _rows(env: Dict[str, Any], sql: str, *params: Any) -> List[Dict[str, Any]]:
    env["cursor"].execute(sql, params)
    return [dict(row) for row in env["cursor"].fetchall()]


def _team(env: Dict[str, Any], slug: str) -> Dict[str, str]:
    """A team with one member of its own."""
    tenant = env["tenant"]["tenant"]
    (user,) = _rows(
        env,
        "INSERT INTO apiome.users (name, email, password) VALUES (%s, %s, 'x') RETURNING id::text AS id",
        slug,
        f"{slug}-sct73@example.com",
    )
    (team,) = _rows(
        env,
        "INSERT INTO apiome.teams (tenant_id, slug, name) VALUES (%s, %s, %s) RETURNING id::text AS id",
        tenant,
        slug,
        slug.title(),
    )
    env["cursor"].execute("INSERT INTO apiome.tenant_users (tenant_id, user_id) VALUES (%s, %s)", (tenant, user["id"]))
    env["cursor"].execute(
        "INSERT INTO apiome.team_members (team_id, user_id, role) VALUES (%s, %s, 'lead')", (team["id"], user["id"])
    )
    return {"team": team["id"], "user": user["id"]}


def _own(env: Dict[str, Any], kind: str, entity_id: str, team: str) -> None:
    env["cursor"].execute(
        """INSERT INTO apiome.entity_owners (tenant_id, entity_kind, entity_id, team_id, status, source, confirmed_at)
           VALUES (%s, %s, %s, %s, 'confirmed', 'manual', now())""",
        (env["tenant"]["tenant"], kind, entity_id, team),
    )


def _inbox(env: Dict[str, Any], user: str) -> List[Dict[str, Any]]:
    rows = _rows(
        env, "SELECT payload FROM apiome.notifications WHERE user_id = %s AND type = 'owner_verification_drift'", user
    )
    return [row["payload"] for row in rows]


def _deliveries(env: Dict[str, Any]) -> List[str]:
    rows = _rows(
        env,
        "SELECT event_type FROM apiome.push_webhook_delivery_events "
        "WHERE tenant_id = %s AND subscription_id IS NOT NULL",
        env["tenant"]["tenant"],
    )
    return sorted(row["event_type"] for row in rows)


def _break(env: Dict[str, Any]) -> None:
    """Pass on 1.0.0, then publish the version that breaks the contract."""
    for label in ("1.0.0", "2.0.0"):
        _publish(env, label)
        assert set(_drain(env)) == {"done"}


def test_a_breaking_publish_tells_the_owner_team_once(told: Dict[str, Any]) -> None:
    env = told
    team = _team(env, "mobile")
    _contract(env, [_case("Rex")], slug="pets", owner_team=team["team"])
    _publish(env, "1.0.0")
    _drain(env)
    assert _process(env) == 1  # the first run: completed, nothing to differ from
    assert _inbox(env, team["user"]) == [] and env["mails"] == [] and _deliveries(env) == ["contract.run.completed"]

    _publish(env, "2.0.0")
    _drain(env)
    assert _process(env) == 2 and _process(env) == 0
    (payload,) = _inbox(env, team["user"])
    assert payload["entity_kind"] == "contract" and payload["ownerSource"] == "contract"
    assert payload["versionLabel"] == "2.0.0" and payload["link"] == "/ade/dashboard/contracts/runs/pets/2"
    assert (
        payload["failingCases"] and payload["failingCases"][0]["name"] == "Rex" and payload["failingCases"][0]["code"]
    )
    assert len(env["mails"]) == 1 and "now fails" in env["mails"][0]
    assert _deliveries(env) == ["contract.run.completed"] * 2 + ["contract.verdict.changed"]


def test_an_unchanged_verdict_tells_nobody_and_a_second_change_is_not_throttled(told: Dict[str, Any]) -> None:
    env = told
    team = _team(env, "mobile")
    _contract(env, [_case("Rex")], slug="pets", owner_team=team["team"])
    _break(env)
    _process(env)
    assert len(_inbox(env, team["user"])) == 1
    for _ in range(2):  # the same verdict again, for the same target
        # A manual run resolves the policy's version; the fixture reads `latest-published` as 1.0.0.
        assert client.post(f"{env['base']}/pets/runs", json={}).json()["verdict"] == "passed"
    _process(env)
    assert [p["verdict"] for p in _inbox(env, team["user"])].count("passed") == 1
    assert len(_inbox(env, team["user"])) == 2, "failed, then passed minutes later: both told, the repeat not"


def test_the_fallbacks_to_the_consumer_the_project_and_unowned_findings(told: Dict[str, Any]) -> None:
    env = told
    tenant, project = env["tenant"]["tenant"], env["tenant"]["project"]
    consumer_team, project_team = _team(env, "app-team"), _team(env, "api-team")
    (consumer,) = _rows(
        env,
        "INSERT INTO apiome.consumer (tenant_id, project_id, slug, name) VALUES (%s, %s, 'app', 'App') "
        "RETURNING id::text AS id",
        tenant,
        project,
    )
    _contract(env, [_case("Rex")], slug="pets", consumer=consumer["id"])
    _break(env)
    assert _process(env) == 3
    (unowned,) = _rows(
        env,
        "SELECT entity_kind, finding_type, payload FROM apiome.unowned_findings WHERE tenant_id = %s",
        tenant,
    )
    assert (unowned["entity_kind"], unowned["finding_type"]) == ("contract", "owner_verification_drift")
    assert unowned["payload"]["contract"] == "pets" and env["mails"] == []

    def again() -> None:
        env["cursor"].execute(
            "UPDATE apiome.contract_event SET delivered_at = NULL, claimed_at = NULL "
            "WHERE tenant_id = %s AND event_type = 'contract.verdict.changed'",
            (tenant,),
        )
        assert _process(env) == 1

    _own(env, "project", project, project_team["team"])
    again()
    assert [p["ownerSource"] for p in _inbox(env, project_team["user"])] == ["project"]
    assert _rows(env, "SELECT 1 FROM apiome.unowned_findings WHERE tenant_id = %s", tenant) == []
    _own(env, "consumer", consumer["id"], consumer_team["team"])
    again()
    assert [p["ownerSource"] for p in _inbox(env, consumer_team["user"])] == ["consumer"]
    assert len(_inbox(env, project_team["user"])) == 1


def test_an_event_is_claimed_once_retried_after_its_lease_and_given_up(
    told: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    env = told
    _contract(env, [_case("Rex")], slug="pets")
    _publish(env, "1.0.0")
    _drain(env)

    def broken(*_: Any, **__: Any) -> bool:
        raise RuntimeError("no")

    monkeypatch.setattr("app.contract_events.handle_event", broken)
    for attempt in range(1, MAX_ATTEMPTS + 2):
        assert _process(env) == 0
        (row,) = _rows(
            env,
            "SELECT attempts, delivered_at FROM apiome.contract_event WHERE tenant_id = %s",
            env["tenant"]["tenant"],
        )
        assert row["attempts"] == min(attempt, MAX_ATTEMPTS) and row["delivered_at"] is None
        env["cursor"].execute(
            "UPDATE apiome.contract_event SET claimed_at = now() - make_interval(secs => %s) WHERE tenant_id = %s",
            (CLAIM_SECONDS + 1, env["tenant"]["tenant"]),
        )


def test_the_badge_follows_the_latest_published_version(told: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    env = told
    db, tenant = env["db"], env["tenant"]["tenant"]
    contract = _contract(env, [_case("Rex"), _case("Bad", pet_id="two")], slug="pets")
    (slugs,) = _rows(env, "SELECT slug FROM apiome.tenants WHERE id = %s", tenant)
    token = badge_token(tenant, contract["id"])

    def status(with_token: str = token) -> Any:
        return read_badge_status(db, slugs["slug"], env["project_slug"], "pets", with_token)

    env["cursor"].execute(
        "UPDATE apiome.versions SET visibility = 'private' WHERE project_id = %s", (env["tenant"]["project"],)
    )
    assert status() == "unknown" and status("") is None
    first = client.get(f"{env['base']}/pets/cases").json()["items"][0]["id"]
    partial = client.post(f"{env['base']}/pets/runs", json={"cases": [first]})
    assert partial.status_code == 201 and partial.json()["verdict"] == "passed"
    assert status() == "unknown", "a run of some cases does not count"
    assert client.post(f"{env['base']}/pets/runs", json={}).json()["verdict"] == "failed"
    assert status() == "failed"

    env["cursor"].execute("UPDATE apiome.versions SET visibility = 'public' WHERE id = %s", (env["versions"]["1.0.0"],))
    assert status("") == "failed"
    _publish(env, "2.0.0")  # newer, private, and not run yet
    assert status() == "unknown" and status("") == "failed", "an anonymous reader learns nothing of a private version"

    monkeypatch.setattr(contract_badge_routes, "db", db)
    monkeypatch.setattr(contract_badge_routes, "enforce_permission", lambda *a, **k: "user")
    body = client.get(f"/v1/tenants/{slugs['slug']}/contracts/pets/badge").json()
    assert body["public"] is True and body["status"] == "failed"
    assert client.delete(f"{env['base']}/pets").status_code in (200, 204)
    assert status() is None
