"""Contract file routes against a live Postgres — SCT-3.5 (#7389).

``GET`` / ``PUT …/contracts/{slug}/file`` over the real store, inside one always-rolled-back
transaction (the ``env`` fixture of ``tests/test_contract_routes_db.py``):

* import → export → import is byte-stable, and importing an export adds no revision and no audit;
* an import replaces the settings and the cases in one revision whose message names the commit;
* secrets are redacted on import and the redacted export imports again unchanged;
* a zip export imports back to the same contract;
* a stale ``If-Match`` is ``412``; a file naming an unknown project is ``422`` with ``/project``.

Skipped when no database is reachable or V468 is not applied.
"""

from __future__ import annotations

from typing import Any, Dict, Iterator

import pytest
from fastapi.testclient import TestClient

from app import contract_file_routes
from app.contract_service import BoundVersion
from app.main import app
from tests.test_contract_routes_db import DOCUMENT, _create, env, tx  # noqa: F401 - fixtures

pytestmark = pytest.mark.requires_db

client = TestClient(app)


@pytest.fixture
def fenv(env: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Iterator[Dict[str, Any]]:  # noqa: F811
    """``env`` with the file routes on the same transaction and bound version."""
    monkeypatch.setattr(contract_file_routes, "db", env["db"])
    monkeypatch.setattr(contract_file_routes, "enforce_permission", lambda *a, **k: env["auth"]["user_id"])
    monkeypatch.setattr(
        contract_file_routes,
        "load_bound_version",
        lambda contract, tenant_id, database: BoundVersion(
            reference=f"project/{env['project_slug']}/latest-published",
            document=DOCUMENT,
            version={"revision_id": None, "version_label": "1.0.0"},
        ),
    )
    monkeypatch.setattr(contract_file_routes, "_entropy", lambda tenant_id: True)
    monkeypatch.setattr(
        contract_file_routes,
        "record_contract_audit",
        lambda db, auth, action, **kw: env["audits"].append({"action": action, **kw}) or True,
    )
    yield env


def _export(fenv: Dict[str, Any], fmt: str = "yaml", slug: str = "checkout") -> bytes:
    response = client.get(f"{fenv['base']}/{slug}/file", params={"format": fmt})
    assert response.status_code == 200, response.text
    return response.content


def _import(fenv: Dict[str, Any], body: bytes, status: int = 200, **params: Any) -> Dict[str, Any]:
    headers = {"If-Match": params.pop("if_match")} if "if_match" in params else {}
    response = client.put(f"{fenv['base']}/checkout/file", content=body, params=params, headers=headers)
    assert response.status_code == status, response.text
    return response.json()


def _file(fenv: Dict[str, Any], *cases: str, extra: str = "") -> bytes:
    head = f"format: apiome.contract/v1\nname: Checkout flow\nproject: {fenv['project_slug']}\n{extra}cases:\n"
    return (head + "".join(cases)).encode()


GET_PET = "  - name: Get pet\n    request: {method: GET, path: /pets/1}\n    response: {status: 200}\n"
ADD_PET = "  - name: Add pet\n    expect: invalid\n    tags: [neg]\n    request: {method: POST, path: /pets}\n"


def test_import_export_import_is_byte_stable(fenv: Dict[str, Any]) -> None:
    _create(fenv)
    written = _import(fenv, _file(fenv, GET_PET, ADD_PET, extra="labels: [web]\nowner: payments\n"))
    assert written["revision_created"] is True
    first = _export(fenv)
    audits = len(fenv["audits"])
    again = _import(fenv, first)
    assert again["revision_created"] is False
    assert len(fenv["audits"]) == audits, "an import that changes nothing is not audited"
    assert _export(fenv) == first


def test_import_replaces_settings_and_cases_in_one_revision_naming_the_commit(fenv: Dict[str, Any]) -> None:
    created = _create(fenv, labels=["old"], description="Old text")
    kept_id = created["cases"][0]["id"]
    body = _file(fenv, GET_PET, ADD_PET, extra="versionPolicy: every-version\nprofile: strict\nowner: payments\n")
    written = _import(fenv, body, commit="3F2A9C1D", message="Sync from repo")
    contract = written["contract"]
    assert contract["revision"]["number"] == 2 and written["revision_created"] is True
    assert (contract["version_policy"], contract["profile"]) == ("every-version", "strict")
    assert contract["labels"] == [] and contract["description"] is None, "what the file leaves out is cleared"
    assert contract["owner_team"]["id"] == fenv["team"]
    assert [case["name"] for case in written["cases"]] == ["Get pet", "Add pet"]
    assert written["cases"][0]["id"] == kept_id, "a case keeps its id when its name matches"
    assert written["cases"][1]["expect"] == "invalid" and written["cases"][1]["tags"] == ["neg"]
    revision = client.get(f"{fenv['base']}/checkout/revisions/2").json()
    assert revision["message"] == "Sync from repo (commit 3f2a9c1d)"
    audit = fenv["audits"][-1]
    assert audit["action"] == "contracts.contract.update"
    assert audit["detail"]["change"] == "file-import" and audit["detail"]["revision_id"] == "2"


def test_secrets_are_redacted_and_the_redacted_export_imports_unchanged(fenv: Dict[str, Any]) -> None:
    _create(fenv)
    secret = (
        "  - name: Get pet\n    request:\n      method: GET\n      path: /pets/1\n"
        "      headers: [{name: Authorization, value: Bearer s3cret-token-value}]\n    response: {status: 200}\n"
    )
    written = _import(fenv, _file(fenv, secret))
    assert "s3cret" not in str(written["cases"])
    exported = _export(fenv)
    assert b"s3cret" not in exported and b"Bearer" in exported
    assert _import(fenv, exported)["revision_created"] is False


def test_a_zip_export_imports_back_unchanged(fenv: Dict[str, Any]) -> None:
    _create(fenv)
    _import(fenv, _file(fenv, GET_PET, ADD_PET))
    archive = _export(fenv, "zip")
    assert archive[:4] == b"PK\x03\x04" and _export(fenv, "zip") == archive
    assert _import(fenv, archive)["revision_created"] is False
    json_text = _export(fenv, "json")
    assert _import(fenv, json_text)["revision_created"] is False


def test_export_names_the_file_and_answers_the_etag(fenv: Dict[str, Any]) -> None:
    created = _create(fenv)
    response = client.get(f"{fenv['base']}/checkout/file")
    assert response.headers["content-type"].startswith("application/yaml")
    assert response.headers["content-disposition"] == 'attachment; filename="checkout.contract.yaml"'
    assert response.headers["etag"] == f'"{created["contract"]["revision"]["content_hash"]}"'


def test_a_stale_if_match_is_412(fenv: Dict[str, Any]) -> None:
    _create(fenv)
    body = _file(fenv, GET_PET, ADD_PET)
    detail = _import(fenv, body, status=412, if_match='"' + "0" * 64 + '"')["detail"]
    assert detail["code"] == "contracts-contract-precondition-failed"
    _import(fenv, body, if_match=detail["current_hash"])


def test_an_unknown_project_is_422_with_its_pointer(fenv: Dict[str, Any]) -> None:
    _create(fenv)
    body = b"format: apiome.contract/v1\nname: C\nproject: no-such-project\n"
    detail = _import(fenv, body, status=422)["detail"]
    assert detail["pointer"] == "/project"


def test_an_unknown_contract_is_404(fenv: Dict[str, Any]) -> None:
    response = client.put(f"{fenv['base']}/missing/file", content=_file(fenv, GET_PET))
    assert response.status_code == 404
    assert client.get(f"{fenv['base']}/missing/file").status_code == 404


# ------------------------------------------------------------------------- dry run (SCT-6.3)


def _revision_number(fenv: Dict[str, Any], slug: str = "checkout") -> int:
    return client.get(f"{fenv['base']}/{slug}").json()["revision"]["number"]


def test_a_dry_run_of_an_export_plans_no_change_and_writes_nothing(fenv: Dict[str, Any]) -> None:
    _create(fenv)
    exported = _export(fenv)
    audits = len(fenv["audits"])
    plan = _import(fenv, exported, dry_run="true")
    assert plan["dry_run"] is True and plan["outcome"] == "no-change"
    assert plan["settings"] == [] and plan["cases"] == [] and plan["revision_created"] is False
    assert plan["contract"]["slug"] == "checkout" and plan["create"] is None
    assert len(fenv["audits"]) == audits


def test_a_dry_run_lists_setting_and_case_changes_without_saving_them(fenv: Dict[str, Any]) -> None:
    _create(fenv, labels=["web"])
    _import(fenv, _file(fenv, GET_PET, ADD_PET, extra="labels: [web]\n"))
    before = _revision_number(fenv)
    edited_get = GET_PET.replace("status: 200", "status: 404")
    other = "  - name: List pets\n    request: {method: GET, path: /pets}\n"
    body = _file(fenv, other, edited_get, extra="profile: strict\n")
    plan = _import(fenv, body, dry_run="true")
    assert plan["outcome"] == "change" and plan["revision_created"] is True
    assert plan["settings"] == [
        {"key": "profile", "saved": "balanced", "file": "strict"},
        {"key": "labels", "saved": ["web"], "file": None},
    ]
    assert plan["cases"] == [
        {"change": "added", "name": "List pets"},
        {"change": "changed", "name": "Get pet"},
        {"change": "removed", "name": "Add pet"},
    ]
    assert plan["case_count"] == 2
    assert _revision_number(fenv) == before, "a dry run saves nothing"
    assert client.get(f"{fenv['base']}/checkout").json()["profile"] == "balanced"


def test_a_dry_run_reports_a_reorder(fenv: Dict[str, Any]) -> None:
    _create(fenv)
    _import(fenv, _file(fenv, GET_PET, ADD_PET))
    plan = _import(fenv, _file(fenv, ADD_PET, GET_PET), dry_run="true")
    assert plan["cases"] == [] and plan["reordered"] is True and plan["revision_created"] is True


def test_a_dry_run_for_a_free_handle_plans_a_create_whose_body_creates_it(fenv: Dict[str, Any]) -> None:
    body = _file(fenv, GET_PET, ADD_PET, extra="owner: payments\nlabels: [web]\n")
    response = client.put(f"{fenv['base']}/fresh/file", content=body, params={"dry_run": "true"})
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["outcome"] == "create" and plan["contract"] is None
    assert plan["cases"] == [{"change": "added", "name": "Get pet"}, {"change": "added", "name": "Add pet"}]
    create = plan["create"]
    assert create["slug"] == "fresh" and create["name"] == "Checkout flow"
    assert create["project"] == fenv["tenant"]["project"] and create["owner_team"] == fenv["team"]
    assert create["labels"] == ["web"] and "cases" not in create
    created = client.post(fenv["base"], json=create)
    assert created.status_code == 201, created.text
    imported = client.put(f"{fenv['base']}/fresh/file", content=body)
    assert imported.status_code == 200, imported.text
    assert [case["name"] for case in imported.json()["cases"]] == ["Get pet", "Add pet"]


def test_a_dry_run_refuses_what_the_import_refuses(fenv: Dict[str, Any]) -> None:
    unknown = b"format: apiome.contract/v1\nname: C\nproject: no-such-project\n"
    response = client.put(f"{fenv['base']}/fresh/file", content=unknown, params={"dry_run": "true"})
    assert response.status_code == 422 and response.json()["detail"]["pointer"] == "/project"
    reserved = client.put(f"{fenv['base']}/check/file", content=_file(fenv, GET_PET), params={"dry_run": "true"})
    assert reserved.status_code == 422 and "reserved" in reserved.json()["detail"]["message"]
    _create(fenv)
    stale = _import(fenv, _file(fenv, GET_PET), status=412, dry_run="true", if_match='"' + "0" * 64 + '"')
    assert stale["detail"]["code"] == "contracts-contract-precondition-failed"
