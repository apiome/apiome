"""The data-sharing routes without a database — CAG-2.1 (#6981).

The store is replaced by fakes, so these tests pin the HTTP contract: permissions, that
``shareable-schemas`` is not read as an agreement id, status codes and error shapes, ``ETag`` /
``If-Match``, paging, the spec download and the audit rows. ``test_agreement_data_sharing_store_db.py``
runs the real store.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app import agreement_data_sharing_routes as routes
from app.agreement_data_sharing_store import (
    CODE_DATA_SHARING_EXISTS,
    CODE_UNKNOWN_CLASS_SCHEMA,
    AgreementDataSharingError,
)
from app.agreement_store import AgreementConflictError, AgreementNotFoundError, AgreementPreconditionError
from app.auth import validate_authentication
from app.main import app
from app.permissions import Action, Resource

AUTH = {"tenant_id": "tenant-1", "auth_method": "jwt", "user_email": "ada@example.com", "user_id": "user-1"}
ID = "00000000-0000-4000-8000-000000000001"
CS = "c5000000-0000-4000-8000-000000000001"
ROOT = "/v1/tenants/acme/agreements"
BASE = f"{ROOT}/{ID}/data-sharing"
BODY = {"elements": [{"class_schema_id": CS, "included_properties": ["id"], "access_level": "read"}]}


def _element() -> Dict[str, Any]:
    """An element as the store answers it."""
    return {
        "class_schema_id": CS,
        "project_slug": "crm",
        "version_label": "1.0.0",
        "class_name": "Customer",
        "included_properties": ["id"],
        "access_level": "read",
        "handling_requirements": {"encryption_at_rest": True, "no_export": False, "retention_days": None},
        "available": True,
        "schema_id": "https://apiome.dev/acme/crm/1.0.0/Customer.json",
        "properties": [{"name": "id", "type": "string", "description": None, "required": True}],
        "unknown_properties": [],
    }


def _definition(version: int = 3, **extra: Any) -> Dict[str, Any]:
    """A definition as the store answers it."""
    return {
        "agreement_id": ID,
        "version": version,
        "status": "draft",
        "editable": True,
        "elements": [_element()],
        **extra,
    }


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Dict[str, List[Any]]:
    """Grant every permission, stub the database and record permission and audit calls."""
    record: Dict[str, List[Any]] = {"permissions": [], "audit": []}

    def grant(_db: Any, _auth: Any, resource: str, action: str) -> str:
        record["permissions"].append((resource, action))
        return "user-1"

    def audit(_db: Any, _auth: Any, action: str, **kwargs: Any) -> bool:
        record["audit"].append((action, kwargs))
        return True

    def no_sql(*_args: Any) -> Any:
        raise AssertionError("a route test must not reach the database")

    monkeypatch.setattr(routes, "enforce_permission", grant)
    monkeypatch.setattr(routes, "record_agreement_audit", audit)
    monkeypatch.setattr(routes, "db", SimpleNamespace(execute_query=no_sql))
    app.dependency_overrides[validate_authentication] = lambda: dict(AUTH)
    yield record
    app.dependency_overrides.pop(validate_authentication, None)


client = TestClient(app)


# ------------------------------------------------------------------------------ shareable schemas


def _shareable(name: str) -> Dict[str, Any]:
    return {
        "class_schema_id": CS,
        "project_slug": "crm",
        "project_name": "CRM",
        "version_label": "1.0.0",
        "published": True,
        "published_at": None,
        "class_name": name,
        "class_description": None,
        "properties": [],
    }


def test_shareable_schemas_is_not_read_as_an_agreement(monkeypatch: pytest.MonkeyPatch, calls: Dict[str, Any]) -> None:
    seen: Dict[str, Any] = {}

    def fake(_query: Any, tenant_id: str, **kwargs: Any) -> List[Dict[str, Any]]:
        seen.update(kwargs, tenant_id=tenant_id)
        return [_shareable("Account"), _shareable("Customer")]

    monkeypatch.setattr(routes, "list_shareable_schemas", fake)
    response = client.get(f"{ROOT}/shareable-schemas", params={"q": "cust", "project": "crm", "limit": 1})
    assert response.status_code == 200
    page = response.json()
    assert [item["class_name"] for item in page["items"]] == ["Account"]
    assert page["next_cursor"]
    assert seen == {"tenant_id": "tenant-1", "q": "cust", "project": "crm", "limit": 2, "after": None}
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.VIEW)]

    monkeypatch.setattr(routes, "list_shareable_schemas", lambda *_a, **kw: seen.update(after=kw["after"]) or [])
    assert client.get(f"{ROOT}/shareable-schemas", params={"cursor": page["next_cursor"]}).status_code == 200
    assert seen["after"] == ["crm", "1.0.0", "Account", CS]


def test_a_bad_cursor_is_400(calls: Dict[str, Any]) -> None:
    assert client.get(f"{ROOT}/shareable-schemas", params={"cursor": "nope"}).status_code == 400


# ----------------------------------------------------------------------------------------- read


def test_read_answers_the_definition_with_an_etag(monkeypatch: pytest.MonkeyPatch, calls: Dict[str, Any]) -> None:
    monkeypatch.setattr(routes, "read_data_sharing", lambda _q, tenant, agreement: _definition())
    response = client.get(BASE)
    assert response.status_code == 200
    assert response.headers["ETag"] == '"v3"'
    assert response.json()["elements"][0]["class_name"] == "Customer"
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.VIEW)]


def test_read_of_an_unknown_agreement_is_404(monkeypatch: pytest.MonkeyPatch, calls: Dict[str, Any]) -> None:
    def missing(*_args: Any) -> Any:
        raise AgreementNotFoundError()

    monkeypatch.setattr(routes, "read_data_sharing", missing)
    response = client.get(BASE)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "agreement_not_found"


# ---------------------------------------------------------------------------------------- writes


def _fake_save(seen: Dict[str, Any], result: Dict[str, Any]) -> Any:
    def save(_db: Any, tenant_id: str, agreement_id: str, body: Any, **kwargs: Any) -> Dict[str, Any]:
        seen.update(kwargs, tenant_id=tenant_id, agreement_id=agreement_id, body=body)
        return result

    return save


def test_post_defines_and_audits(monkeypatch: pytest.MonkeyPatch, calls: Dict[str, Any]) -> None:
    seen: Dict[str, Any] = {}
    monkeypatch.setattr(routes, "save_data_sharing", _fake_save(seen, _definition(4, changed=True)))
    response = client.post(BASE, json=BODY, headers={"If-Match": '"v3"'})
    assert response.status_code == 201
    assert response.headers["ETag"] == '"v4"'
    assert seen["define"] is True and seen["expected_version"] == 3
    assert seen["body"].elements[0].class_schema_id == CS
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.EDIT)]
    assert calls["audit"] == [("agreements.data_sharing.define", {"agreement_id": ID, "version": 4})]


def test_put_replaces_and_audits_as_an_update(monkeypatch: pytest.MonkeyPatch, calls: Dict[str, Any]) -> None:
    seen: Dict[str, Any] = {}
    monkeypatch.setattr(routes, "save_data_sharing", _fake_save(seen, _definition(5, changed=True)))
    response = client.put(BASE, json={"elements": []})
    assert response.status_code == 200
    assert seen["define"] is False and seen["expected_version"] is None
    assert calls["audit"] == [("agreements.data_sharing.update", {"agreement_id": ID, "version": 5})]


def test_an_unchanged_definition_is_not_audited(monkeypatch: pytest.MonkeyPatch, calls: Dict[str, Any]) -> None:
    monkeypatch.setattr(routes, "save_data_sharing", _fake_save({}, _definition(3, changed=False)))
    response = client.put(BASE, json=BODY)
    assert response.status_code == 200
    assert response.json()["changed"] is False
    assert calls["audit"] == []


@pytest.mark.parametrize(
    "error, status, code",
    [
        (AgreementConflictError("x", code="agreement_not_a_draft", status="active"), 409, "agreement_not_a_draft"),
        (AgreementConflictError("x", code=CODE_DATA_SHARING_EXISTS, status="draft"), 409, CODE_DATA_SHARING_EXISTS),
        (AgreementPreconditionError(7), 412, "precondition_failed"),
        (
            AgreementDataSharingError("x", code=CODE_UNKNOWN_CLASS_SCHEMA, details={"ids": [CS]}),
            422,
            CODE_UNKNOWN_CLASS_SCHEMA,
        ),
    ],
)
def test_store_errors_answer_their_status(
    monkeypatch: pytest.MonkeyPatch, calls: Dict[str, Any], error: Exception, status: int, code: str
) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(routes, "save_data_sharing", fail)
    response = client.post(BASE, json=BODY)
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code
    if code == CODE_UNKNOWN_CLASS_SCHEMA:
        assert response.json()["detail"]["ids"] == [CS]
    assert calls["audit"] == []


def test_a_malformed_if_match_is_422(calls: Dict[str, Any]) -> None:
    response = client.put(BASE, json=BODY, headers={"If-Match": "three"})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_if_match"


def test_a_bad_body_is_422_before_the_store(calls: Dict[str, Any]) -> None:
    bad = {"elements": [{"class_schema_id": CS, "included_properties": ["id"], "access_level": "delete"}]}
    assert client.post(BASE, json=bad).status_code == 422
    assert calls["permissions"] == []


# ----------------------------------------------------------------------------------------- spec


def test_the_spec_downloads_as_json(monkeypatch: pytest.MonkeyPatch, calls: Dict[str, Any]) -> None:
    spec = {"format": "apiome.agreement-data-sharing/v1", "agreement": {"id": ID, "version": 3}, "shares": []}
    monkeypatch.setattr(routes, "read_data_sharing_spec", lambda *_args: spec)
    response = client.get(f"{BASE}/spec")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["content-disposition"] == f'attachment; filename="agreement-{ID}-data-sharing.json"'
    assert response.headers["ETag"] == '"v3"'
    assert json.loads(response.text) == spec
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.VIEW)]
