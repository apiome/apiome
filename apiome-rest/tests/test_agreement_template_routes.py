"""The agreement template routes without a database — CAG-1.3 (#6977).

The stores are replaced by fakes, so these tests pin the HTTP contract: permissions, status codes,
error shapes, the ETag of a created draft and the audit calls. ``test_agreement_template_store_db.py``
runs the real store.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app import agreement_template_routes as routes
from app.agreement_store import AgreementNotFoundError
from app.agreement_template_store import CODE_NAME_TAKEN, TemplateConflictError, TemplateNotFoundError
from app.auth import validate_authentication
from app.main import app
from app.permissions import Action, Resource

AUTH = {"tenant_id": "tenant-1", "auth_method": "jwt", "user_email": "dev@example.com", "user_id": "user-1"}
TEMPLATE_ID = "c4a90000-0000-4000-8000-000000000001"
AGREEMENT_ID = "00000000-0000-4000-8000-000000000001"
BASE = "/v1/tenants/acme/agreement-templates"
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)

TERM = {
    "type": "uptime",
    "metric": "uptime_percent",
    "target": 99.9,
    "window": "monthly",
    "breach_consequence": {"type": "notification"},
}


def _template(**overrides: Any) -> Dict[str, Any]:
    """A template as the store answers it."""
    row = {
        "id": TEMPLATE_ID,
        "builtin": True,
        "name": "Standard API Agreement",
        "category": "api",
        "summary": "A provider offers an API.",
        "title": "{{provider_name}} ↔ {{consumer_name}} API Agreement",
        "description": None,
        "parties": [
            {"name": "{{provider_name}}", "role": "provider"},
            {"name": "{{consumer_name}}", "role": "consumer"},
        ],
        "terms": [TERM],
        "legal_text": "1. {{provider_name}} serves {{consumer_name}}.",
        "placeholders": [
            {"name": "provider_name", "label": "Provider name"},
            {"name": "consumer_name", "label": "Consumer name"},
        ],
        "source_agreement_id": None,
        "created_by": None,
        "created_at": NOW,
        "updated_at": NOW,
    }
    row.update(overrides)
    return row


def _agreement(**overrides: Any) -> Dict[str, Any]:
    """An agreement as the agreement store answers it."""
    row = {
        "id": AGREEMENT_ID,
        "title": "Acme ↔ Globex API Agreement",
        "description": None,
        "status": "draft",
        "parties": [{"name": "Acme", "role": "provider"}, {"name": "Globex", "role": "consumer"}],
        "terms": [TERM],
        "legal_text": "1. Acme serves Globex.",
        "version": 1,
        "created_at": NOW,
        "updated_at": NOW,
    }
    row.update(overrides)
    return row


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
    app.dependency_overrides[validate_authentication] = lambda: AUTH
    yield record
    app.dependency_overrides.pop(validate_authentication, None)


client = TestClient(app)


def test_list_answers_the_store_s_templates_with_a_category_filter(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def fake_list(_query: Any, tenant_id: str, *, category: Any = None) -> List[Dict[str, Any]]:
        seen.update(tenant_id=tenant_id, category=category)
        return [_template()]

    monkeypatch.setattr(routes, "list_templates", fake_list)
    response = client.get(BASE, params={"category": "api"})
    assert response.status_code == 200
    assert response.json()["items"][0]["name"] == "Standard API Agreement"
    assert response.json()["items"][0]["placeholders"][0]["name"] == "provider_name"
    assert seen == {"tenant_id": "tenant-1", "category": "api"}
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.VIEW)]


def test_list_refuses_an_unknown_category(calls) -> None:
    assert client.get(BASE, params={"category": "legal"}).status_code == 422


def test_read_answers_404_with_the_code(calls, monkeypatch) -> None:
    def missing(*_args: Any) -> Any:
        raise TemplateNotFoundError()

    monkeypatch.setattr(routes, "read_template", missing)
    response = client.get(f"{BASE}/{TEMPLATE_ID}")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "agreement_template_not_found"


def test_create_from_content_saves_and_audits(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}

    def fake_create(_db: Any, tenant_id: str, **kwargs: Any) -> Dict[str, Any]:
        seen.update(kwargs, tenant_id=tenant_id)
        return _template(id="t-2", builtin=False, name=kwargs["name"])

    monkeypatch.setattr(routes, "create_template", fake_create)
    body = {
        "name": "Our API terms",
        "category": "api",
        "content": {
            "title": "{{provider_name}} terms",
            "parties": [{"name": "{{provider_name}}", "role": "provider"}, {"name": "Us", "role": "consumer"}],
            "terms": [TERM],
        },
    }
    response = client.post(BASE, json=body)
    assert response.status_code == 201
    assert response.json()["builtin"] is False
    assert seen["tenant_id"] == "tenant-1" and seen["name"] == "Our API terms"
    assert seen["content"].title == "{{provider_name}} terms"
    assert seen["source_agreement_id"] is None
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.CREATE)]
    assert calls["audit"] == [("agreements.template.create", {"template_id": "t-2", "agreement_id": None})]


def test_save_as_template_copies_the_agreement(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}
    monkeypatch.setattr(routes, "read_agreement", lambda _q, _t, agreement_id: _agreement(id=agreement_id))

    def fake_create(_db: Any, _tenant: str, **kwargs: Any) -> Dict[str, Any]:
        seen.update(kwargs)
        return _template(id="t-3", builtin=False)

    monkeypatch.setattr(routes, "create_template", fake_create)
    body = {"name": "From Acme", "source_agreement_id": AGREEMENT_ID, "replace_party_names": True}
    response = client.post(BASE, json=body)
    assert response.status_code == 201
    assert seen["content"].legal_text == "1. {{provider_name}} serves {{consumer_name}}."
    assert seen["source_agreement_id"] == AGREEMENT_ID
    assert calls["audit"][0][1] == {"template_id": "t-3", "agreement_id": AGREEMENT_ID}


def test_save_as_template_of_a_missing_agreement_is_404(calls, monkeypatch) -> None:
    def missing(*_args: Any) -> Any:
        raise AgreementNotFoundError()

    monkeypatch.setattr(routes, "read_agreement", missing)
    response = client.post(BASE, json={"name": "X", "source_agreement_id": AGREEMENT_ID})
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "agreement_not_found"
    assert calls["audit"] == []


def test_a_taken_name_is_409(calls, monkeypatch) -> None:
    monkeypatch.setattr(routes, "read_agreement", lambda *_a: _agreement())

    def taken(*_args: Any, **_kwargs: Any) -> Any:
        raise TemplateConflictError("taken", code=CODE_NAME_TAKEN)

    monkeypatch.setattr(routes, "create_template", taken)
    response = client.post(BASE, json={"name": "X", "source_agreement_id": AGREEMENT_ID})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "template_name_taken"


def test_create_needs_one_source(calls) -> None:
    assert client.post(BASE, json={"name": "X"}).status_code == 422


def test_instantiate_creates_a_filled_draft_with_an_etag(calls, monkeypatch) -> None:
    seen: Dict[str, Any] = {}
    monkeypatch.setattr(routes, "read_template", lambda _q, _t, _id: _template())

    def fake_create(_db: Any, tenant_id: str, content: Any, *, actor: Any, reason: str) -> Dict[str, Any]:
        seen.update(content=content, reason=reason, tenant_id=tenant_id)
        return _agreement(title=content.title)

    monkeypatch.setattr(routes, "create_agreement", fake_create)
    response = client.post(
        f"{BASE}/{TEMPLATE_ID}/instantiate",
        json={"variables": {"provider_name": "Acme", "consumer_name": "Globex"}, "effective_start": "2027-01-01"},
    )
    assert response.status_code == 201
    assert response.headers["ETag"] == '"v1"'
    assert response.json()["title"] == "Acme ↔ Globex API Agreement"
    assert seen["content"].legal_text == "1. Acme serves Globex."
    assert str(seen["content"].effective_start) == "2027-01-01"
    assert seen["reason"] == "Created from the template 'Standard API Agreement'"
    assert calls["permissions"] == [(Resource.AGREEMENTS, Action.CREATE)]
    assert calls["audit"] == [
        (
            "agreements.agreement.create",
            {"agreement_id": AGREEMENT_ID, "template_id": TEMPLATE_ID, "version": 1},
        )
    ]


def test_instantiate_names_missing_variables(calls, monkeypatch) -> None:
    monkeypatch.setattr(routes, "read_template", lambda *_a: _template())
    response = client.post(f"{BASE}/{TEMPLATE_ID}/instantiate", json={"variables": {"provider_name": "Acme"}})
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "missing_variables"
    assert detail["names"] == ["consumer_name"]
    assert calls["audit"] == []


def test_instantiate_without_a_body_reports_every_required_variable(calls, monkeypatch) -> None:
    monkeypatch.setattr(routes, "read_template", lambda *_a: _template())
    response = client.post(f"{BASE}/{TEMPLATE_ID}/instantiate")
    assert response.status_code == 422
    assert response.json()["detail"]["names"] == ["provider_name", "consumer_name"]


def test_instantiate_of_a_template_another_workspace_owns_is_404(calls, monkeypatch) -> None:
    def missing(*_args: Any) -> Any:
        raise TemplateNotFoundError()

    monkeypatch.setattr(routes, "read_template", missing)
    response = client.post(f"{BASE}/{TEMPLATE_ID}/instantiate", json={"variables": {}})
    assert response.status_code == 404


def test_instantiate_that_yields_an_invalid_agreement_is_422(calls, monkeypatch) -> None:
    monkeypatch.setattr(routes, "read_template", lambda *_a: _template())
    response = client.post(
        f"{BASE}/{TEMPLATE_ID}/instantiate",
        json={"variables": {"provider_name": "Same", "consumer_name": "Same"}},
    )
    assert response.status_code == 422
