"""Saved-contract routes against a live Postgres — SCT-3.2 (#7386).

The routes over the real store (apiome-db V468), inside one always-rolled-back transaction:

* create, read, list (search, project, owner, label, verdict, paging), update, delete and restore;
* cases added (as objects or raw input, at a position), edited, enabled / disabled, reordered and
  deleted — each a new revision, every earlier one still readable;
* **optimistic concurrency**: a stale ``If-Match`` is ``412``, the right one succeeds;
* **limits**: over 500 cases is ``413``, a handle taken is ``409``;
* **soft delete**: a deleted contract leaves the list, is listed with ``state=deleted`` and restores
  with its cases and revisions;
* advice flags a case that resolves to no operation without refusing it; secrets never reach a
  stored case; every write is audited.

The bound version is a fixed document (loading a real one is :mod:`app.contract_check_service`'s
job, tested there). Skipped when no database is reachable or V468 is not applied.
"""

from __future__ import annotations

from typing import Any, Dict, Iterator, List, Tuple

import pytest
from fastapi.testclient import TestClient

from app import contract_routes
from app.auth import validate_authentication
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
        "/pets/{id}": {"get": {"operationId": "getPet", "responses": {"200": {"description": "A pet"}}}},
        "/pets": {"post": {"operationId": "addPet", "responses": {"201": {"description": "Added"}}}},
    },
}


def _case(name: str, path: str = "/pets/1", method: str = "GET") -> Dict[str, Any]:
    return {
        "name": name,
        "request": {"method": method, "path": path, "headers": [{"name": "Authorization", "value": "Bearer s3cret"}]},
        "response": {"status": 200},
    }


@pytest.fixture
def env(tx: Tuple[Any, Any], monkeypatch: pytest.MonkeyPatch) -> Iterator[Dict[str, Any]]:
    """A tenant with a project and a team; the routes on the test's transaction."""
    db, cursor = tx
    cursor.execute("SELECT to_regclass('apiome.contract_revision') AS t")
    if not cursor.fetchone()["t"]:
        pytest.skip("V468 not applied")
    tenant = index_db._tenant(cursor)
    other = index_db._tenant(cursor)
    cursor.execute("SELECT id::text AS id FROM apiome.users LIMIT 1")
    user = cursor.fetchone()["id"]
    cursor.execute("SELECT slug FROM apiome.projects WHERE id = %s", (tenant["project"],))
    project_slug = cursor.fetchone()["slug"]
    cursor.execute(
        "INSERT INTO apiome.teams (tenant_id, name, slug) VALUES (%s, 'Payments', 'payments') RETURNING id::text AS id",
        (tenant["tenant"],),
    )
    team = cursor.fetchone()["id"]
    audits: List[Dict[str, Any]] = []
    monkeypatch.setattr(contract_routes, "db", db)
    monkeypatch.setattr(contract_routes, "enforce_permission", lambda *a, **k: user)
    monkeypatch.setattr(
        contract_routes,
        "load_bound_version",
        lambda contract, tenant_id, database: BoundVersion(
            reference=f"project/{project_slug}/latest-published",
            document=DOCUMENT,
            version={"revision_id": None, "version_label": "1.0.0"},
        ),
    )
    monkeypatch.setattr(contract_routes, "_entropy", lambda tenant_id: True)
    monkeypatch.setattr(
        contract_routes,
        "record_contract_audit",
        lambda db, auth, action, **kw: audits.append({"action": action, **kw}) or True,
    )
    auth = {"tenant_id": tenant["tenant"], "auth_method": "session", "user_id": user, "user_email": "ada@example.com"}
    app.dependency_overrides[validate_authentication] = lambda: auth
    base = "/v1/tenants/acme/contracts"
    yield {
        "db": db,
        "cursor": cursor,
        "tenant": tenant,
        "other": other,
        "project_slug": project_slug,
        "team": team,
        "audits": audits,
        "auth": auth,
        "base": base,
    }
    app.dependency_overrides.pop(validate_authentication, None)


def _create(env: Dict[str, Any], slug: str = "checkout", **extra: Any) -> Dict[str, Any]:
    body = {"slug": slug, "name": "Checkout", "project": env["project_slug"], "cases": [_case("Get pet")], **extra}
    response = client.post(env["base"], json=body)
    assert response.status_code == 201, response.text
    return response.json()


# ----------------------------------------------------------------------------- contracts


def test_create_saves_revision_one_redacted_and_advised(env: Dict[str, Any]) -> None:
    created = _create(env, cases=[_case("Get pet"), _case("Orders", "/orders")], labels=["web"], owner_team="payments")
    contract = created["contract"]
    assert contract["slug"] == "checkout" and contract["project"]["slug"] == env["project_slug"]
    assert contract["owner_team"]["id"] == env["team"] and contract["labels"] == ["web"]
    assert contract["revision"]["number"] == 1 and contract["revision"]["case_count"] == 2
    assert contract["latest_verdict"] == "never-run"
    assert created["revision_created"] is True
    assert "s3cret" not in str(created["cases"])
    assert "/request/headers/0/value" in created["cases"][0]["redactions"]
    # Advice flags the case with no operation, and the case is saved anyway.
    advice = created["advice"]
    assert advice["status"] == "resolved" and advice["unresolved"] == 1
    assert [entry["resolved"] for entry in advice["cases"]] == [True, False]
    assert env["audits"][-1]["action"] == "contracts.contract.create"
    assert env["audits"][-1]["detail"]["case_count"] == 2


def test_create_from_raw_input(env: Dict[str, Any]) -> None:
    created = _create(env, cases=None, input="curl -X POST https://api.example.com/pets -H 'X-Api-Key: abc123secret'")
    [case] = created["cases"]
    assert case["exchange"]["request"]["method"] == "POST"
    assert "abc123secret" not in str(case)
    assert created["advice"]["cases"][0]["operation"]["operationId"] == "addPet"


def test_create_refuses_a_taken_handle_a_reserved_one_and_too_many_cases(env: Dict[str, Any]) -> None:
    _create(env)
    taken = client.post(env["base"], json={"slug": "checkout", "name": "X", "project": env["project_slug"]})
    assert taken.status_code == 409 and taken.json()["detail"]["code"] == "contracts-contract-conflict"
    reserved = client.post(env["base"], json={"slug": "settings", "name": "X", "project": env["project_slug"]})
    assert reserved.status_code == 422 and reserved.json()["detail"]["location"] == "slug"
    many = client.post(
        env["base"],
        json={
            "slug": "big",
            "name": "Big",
            "project": env["project_slug"],
            "cases": [_case(f"c{i}") for i in range(501)],
        },
    )
    assert many.status_code == 413 and many.json()["detail"]["code"] == "contracts-contract-too-large"
    labels = client.post(
        env["base"],
        json={"slug": "lbl", "name": "L", "project": env["project_slug"], "labels": [f"l{i}" for i in range(51)]},
    )
    assert labels.status_code == 422 and labels.json()["detail"]["location"] == "labels"


def test_create_refuses_another_workspaces_project(env: Dict[str, Any]) -> None:
    response = client.post(env["base"], json={"slug": "x", "name": "X", "project": env["other"]["project"]})
    assert response.status_code == 422 and response.json()["detail"]["location"] == "project"
    unknown = client.post(env["base"], json={"slug": "x", "name": "X", "project": "no-such-project"})
    assert unknown.status_code == 422 and unknown.json()["detail"]["location"] == "project"


def test_read_answers_the_revision_hash_as_etag(env: Dict[str, Any]) -> None:
    created = _create(env)
    response = client.get(f"{env['base']}/checkout")
    assert response.status_code == 200
    assert response.headers["ETag"] == f'"{created["contract"]["revision"]["content_hash"]}"'
    assert client.get(f"{env['base']}/missing").status_code == 404


def test_another_workspace_never_sees_the_contract(env: Dict[str, Any]) -> None:
    _create(env)
    env["auth"]["tenant_id"] = env["other"]["tenant"]
    assert client.get(f"{env['base']}/checkout").status_code == 404
    assert client.get(env["base"]).json()["items"] == []
    assert client.patch(f"{env['base']}/checkout", json={"name": "Mine"}).status_code == 404
    assert client.post(f"{env['base']}/checkout/cases", json={"cases": [_case("x")]}).status_code == 404


def test_list_filters_and_pages(env: Dict[str, Any]) -> None:
    for slug in ("alpha", "bravo", "charlie"):
        _create(env, slug=slug, labels=["web"] if slug != "bravo" else [], description=f"The {slug} flow")
    client.patch(f"{env['base']}/charlie", json={"owner_team": env["team"]})
    names = lambda params: [item["slug"] for item in client.get(env["base"], params=params).json()["items"]]  # noqa: E731
    assert names({}) == ["alpha", "bravo", "charlie"]
    assert names({"q": "BRAV"}) == ["bravo"]
    assert names({"q": "charlie flow"}) == ["charlie"]
    assert names({"q": "%"}) == []
    assert names({"label": "web"}) == ["alpha", "charlie"]
    assert names({"owner": "payments"}) == ["charlie"]
    assert names({"project": env["project_slug"]}) == ["alpha", "bravo", "charlie"]
    assert names({"project": "nope"}) == []
    assert names({"verdict": "never-run"}) == ["alpha", "bravo", "charlie"]
    first = client.get(env["base"], params={"limit": 2}).json()
    assert [item["slug"] for item in first["items"]] == ["alpha", "bravo"] and first["next_cursor"]
    second = client.get(env["base"], params={"limit": 2, "cursor": first["next_cursor"]}).json()
    assert [item["slug"] for item in second["items"]] == ["charlie"] and second["next_cursor"] is None


def test_update_changes_settings_and_advises_on_a_new_binding(env: Dict[str, Any]) -> None:
    created = _create(env)
    response = client.patch(f"{env['base']}/checkout", json={"name": "Renamed", "labels": ["a", "a", "b"]})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["contract"]["name"] == "Renamed" and body["contract"]["labels"] == ["a", "b"]
    assert body["advice"] is None and body["revision_created"] is False
    assert body["contract"]["revision"] == created["contract"]["revision"]
    assert env["audits"][-1]["detail"]["fields"] == ["labels", "name"]
    policy = client.patch(f"{env['base']}/checkout", json={"version_policy": "pinned:1.0.0"}).json()
    assert policy["contract"]["version_policy"] == "pinned:1.0.0" and policy["advice"]["status"] == "resolved"
    bad = client.patch(f"{env['base']}/checkout", json={"version_policy": "sometimes"})
    assert bad.status_code == 422 and bad.json()["detail"]["location"] == "version_policy"
    cleared = client.patch(f"{env['base']}/checkout", json={"owner_team": "payments"}).json()
    assert cleared["contract"]["owner_team"]["slug"] == "payments"
    assert client.patch(f"{env['base']}/checkout", json={"owner_team": None}).json()["contract"]["owner_team"] is None


def test_delete_is_soft_and_restore_brings_everything_back(env: Dict[str, Any]) -> None:
    created = _create(env)
    client.post(f"{env['base']}/checkout/cases", json={"cases": [_case("Second")]})
    deleted = client.delete(f"{env['base']}/checkout", params={"reason": "replaced"})
    assert deleted.status_code == 200 and deleted.json()["delete_reason"] == "replaced"
    assert env["audits"][-1]["action"] == "contracts.contract.delete"
    assert client.get(f"{env['base']}/checkout").status_code == 404
    assert client.get(env["base"]).json()["items"] == []
    gone = client.get(env["base"], params={"state": "deleted"}).json()["items"]
    assert [item["id"] for item in gone] == [created["contract"]["id"]] and gone[0]["deleted_at"]
    assert client.delete(f"{env['base']}/checkout").status_code == 404

    restored = client.post(f"{env['base']}/checkout/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["revision"]["number"] == 2 and restored.json()["deleted_at"] is None
    assert env["audits"][-1]["action"] == "contracts.contract.update"
    assert env["audits"][-1]["detail"]["change"] == "restore"
    assert len(client.get(f"{env['base']}/checkout/cases").json()["items"]) == 2
    assert client.post(f"{env['base']}/checkout/restore").status_code == 404


def test_restore_by_id_and_a_taken_handle(env: Dict[str, Any]) -> None:
    first = _create(env)["contract"]
    client.delete(f"{env['base']}/checkout")
    _create(env)  # the handle is free again
    blocked = client.post(f"{env['base']}/{first['id']}/restore")
    assert blocked.status_code == 409
    client.delete(f"{env['base']}/checkout")
    assert client.post(f"{env['base']}/{first['id']}/restore").json()["id"] == first["id"]


# ------------------------------------------------------------------------------------- cases


def test_cases_add_edit_reorder_and_delete_are_revisions(env: Dict[str, Any]) -> None:
    _create(env)
    added = client.post(
        f"{env['base']}/checkout/cases", json={"cases": [_case("First"), _case("Orders", "/orders")], "position": 0}
    )
    assert added.status_code == 201, added.text
    body = added.json()
    assert [case["name"] for case in body["cases"]] == ["First", "Orders"]
    assert body["contract"]["revision"]["number"] == 2 and body["advice"]["unresolved"] == 1
    assert env["audits"][-1]["detail"]["change"] == "cases-add"

    listed = client.get(f"{env['base']}/checkout/cases")
    ids = [case["id"] for case in listed.json()["items"]]
    assert [case["name"] for case in listed.json()["items"]] == ["First", "Orders", "Get pet"]

    disabled = client.patch(f"{env['base']}/checkout/cases/{ids[1]}", json={"enabled": False})
    assert disabled.status_code == 200 and disabled.json()["cases"][0]["enabled"] is False
    assert env["audits"][-1]["detail"]["change"] == "case-enable"
    edited = client.patch(
        f"{env['base']}/checkout/cases/{ids[1]}",
        json={"request": {"method": "GET", "path": "/pets/7"}, "message": "point at a pet"},
    ).json()
    assert edited["cases"][0]["exchange"]["request"]["path"] == "/pets/7" and edited["advice"]["unresolved"] == 0

    reordered = client.post(f"{env['base']}/checkout/cases/reorder", json={"order": [ids[2], ids[0], ids[1]]}).json()
    assert [case["id"] for case in reordered["cases"]] == [ids[2], ids[0], ids[1]]
    removed = client.delete(f"{env['base']}/checkout/cases/{ids[0]}").json()
    assert [case["id"] for case in removed["cases"]] == [ids[2], ids[1]]
    assert removed["contract"]["revision"]["number"] == 6

    revisions = client.get(f"{env['base']}/checkout/revisions").json()
    assert [rev["number"] for rev in revisions["items"]] == [6, 5, 4, 3, 2, 1]
    assert revisions["items"][2]["message"] == "point at a pet"
    page = client.get(f"{env['base']}/checkout/revisions", params={"limit": 4}).json()
    assert [rev["number"] for rev in page["items"]] == [6, 5, 4, 3] and page["next_before"] == 3
    rest = client.get(f"{env['base']}/checkout/revisions", params={"limit": 4, "before": 3}).json()
    assert [rev["number"] for rev in rest["items"]] == [2, 1] and rest["next_before"] is None
    first = client.get(f"{env['base']}/checkout/revisions/1").json()
    assert [case["name"] for case in first["cases"]] == ["Get pet"]
    assert client.get(f"{env['base']}/checkout/revisions/99").status_code == 404


def test_a_reorder_keeps_each_cases_stored_redactions(env: Dict[str, Any]) -> None:
    _create(env, cases=[_case("A"), _case("B")])
    before = {case["id"]: case for case in client.get(f"{env['base']}/checkout/cases").json()["items"]}
    order = list(before)[::-1]
    after = client.post(f"{env['base']}/checkout/cases/reorder", json={"order": order}).json()["cases"]
    for case in after:
        assert case["redactions"] == before[case["id"]]["redactions"]
        assert case["exchange"] == before[case["id"]]["exchange"]


def test_saving_the_same_cases_adds_no_revision(env: Dict[str, Any]) -> None:
    created = _create(env)
    [case] = created["cases"]
    response = client.post(f"{env['base']}/checkout/cases/reorder", json={"order": [case["id"]]})
    assert response.status_code == 200 and response.json()["revision_created"] is False
    assert response.json()["contract"]["revision"]["number"] == 1


def test_a_stale_if_match_is_412_and_the_current_one_succeeds(env: Dict[str, Any]) -> None:
    created = _create(env)
    stale = client.get(f"{env['base']}/checkout").headers["ETag"]
    client.post(f"{env['base']}/checkout/cases", json={"cases": [_case("Someone else's")]})
    refused = client.post(f"{env['base']}/checkout/cases", json={"cases": [_case("Mine")]}, headers={"If-Match": stale})
    assert refused.status_code == 412
    detail = refused.json()["detail"]
    assert detail["code"] == "contracts-contract-precondition-failed"
    assert detail["current_hash"] != created["contract"]["revision"]["content_hash"]
    current = client.get(f"{env['base']}/checkout/cases").headers["ETag"]
    ok = client.post(f"{env['base']}/checkout/cases", json={"cases": [_case("Mine")]}, headers={"If-Match": current})
    assert ok.status_code == 201 and ok.headers["ETag"] != current
    for method, path, body in (
        ("PATCH", f"/cases/{created['cases'][0]['id']}", {"enabled": False}),
        ("DELETE", f"/cases/{created['cases'][0]['id']}", None),
        ("POST", "/cases/reorder", {"order": [created["cases"][0]["id"]]}),
    ):
        response = client.request(method, f"{env['base']}/checkout{path}", json=body, headers={"If-Match": current})
        assert response.status_code == 412, f"{method} {path}"
    assert (
        client.post(
            f"{env['base']}/checkout/cases", json={"cases": [_case("Any")]}, headers={"If-Match": "*"}
        ).status_code
        == 201
    )


def test_case_limits_and_unknown_cases(env: Dict[str, Any]) -> None:
    _create(env)
    over = client.post(f"{env['base']}/checkout/cases", json={"cases": [_case(f"c{i}") for i in range(500)]})
    assert over.status_code == 413 and over.json()["detail"]["location"] == "cases"
    missing = "00000000-0000-4000-8000-000000000099"
    assert client.patch(f"{env['base']}/checkout/cases/{missing}", json={"enabled": False}).status_code == 404
    assert client.delete(f"{env['base']}/checkout/cases/{missing}").status_code == 404
    bad_order = client.post(f"{env['base']}/checkout/cases/reorder", json={"order": [missing]})
    assert bad_order.status_code == 422 and bad_order.json()["detail"]["location"] == "order"
    unreadable = client.post(f"{env['base']}/checkout/cases", json={"input": "{not json", "source": "json"})
    assert unreadable.status_code == 422 and unreadable.json()["detail"]["location"] == "input"
    not_an_exchange = client.post(f"{env['base']}/checkout/cases", json={"cases": [{"request": {"method": 7}}]})
    assert not_an_exchange.status_code == 422


def test_case_writes_on_a_deleted_contract_are_404(env: Dict[str, Any]) -> None:
    _create(env)
    client.delete(f"{env['base']}/checkout")
    assert client.post(f"{env['base']}/checkout/cases", json={"cases": [_case("x")]}).status_code == 404
    assert client.get(f"{env['base']}/checkout/cases").status_code == 404
    assert client.get(f"{env['base']}/checkout/revisions").status_code == 404
