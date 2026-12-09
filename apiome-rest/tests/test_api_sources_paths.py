"""API Sources path aliases (ENF-1.3, #7989).

The feature formerly called Connectors is served under ``/v1/tenants/{t}/api-sources…``. The original
``/connectors…`` paths stay as deprecated aliases of the same handlers, so existing clients keep
working. These tests pin that both path families exist for every endpoint, answer the same way, and
that OpenAPI marks only the old family deprecated.
"""

from __future__ import annotations

import base64
import json
import os
from typing import Any, Dict, List
from unittest.mock import patch

import pytest
from catalog_connector_fakes import FakeConnectorStore, restore_builtin_sources
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.config import settings
from app.database import db
from app.main import app

client = TestClient(app)

_TENANT = "11111111-1111-4111-8111-111111111111"
_ACTOR = "33333333-3333-4333-8333-333333333333"
_MOCK_AUTH = {"tenant_id": _TENANT, "user_id": _ACTOR, "auth_method": "jwt", "user_email": "name@example.com"}
_NEW = "/v1/tenants/acme/api-sources"
_OLD = "/v1/tenants/acme/connectors"


@pytest.fixture(autouse=True)
def _auth():
    """Authenticate every request as one member of the test tenant."""
    app.dependency_overrides[validate_authentication] = lambda: _MOCK_AUTH
    yield
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    """Give the credential sealer a key and keep the SSRF guard on, as in the route tests."""
    key = base64.b64encode(os.urandom(32)).decode()
    monkeypatch.setattr(settings, "mcp_credential_encryption_keys", json.dumps({"1": key}))
    monkeypatch.setattr(settings, "mcp_credential_active_key_version", None)
    monkeypatch.setattr(settings, "ssrf_allow_private", False)
    monkeypatch.setattr(settings, "connector_private_network_allowlist", "")
    yield
    restore_builtin_sources()


@pytest.fixture
def store(monkeypatch) -> FakeConnectorStore:
    """An in-memory connector store in place of the database."""
    return FakeConnectorStore().install(monkeypatch)


@pytest.fixture
def audits(monkeypatch) -> List[Dict[str, Any]]:
    """Capture workflow-audit rows instead of writing them."""
    rows: List[Dict[str, Any]] = []

    def _capture(tenant_id, project_id, version_id, action, outcome, actor_id, detail=None):
        rows.append({"tenant_id": tenant_id, "action": action, "outcome": outcome})

    monkeypatch.setattr(db, "insert_workflow_audit", _capture)
    monkeypatch.setattr(db, "increment_repository_quota_window", lambda **kwargs: None)
    return rows


def _routes(fragment: str) -> Dict[tuple, APIRoute]:
    """The app's routes whose path contains ``fragment``, keyed by (path suffix, method)."""
    out: Dict[tuple, APIRoute] = {}
    for route in app.routes:
        if isinstance(route, APIRoute) and fragment in route.path:
            suffix = route.path.split(fragment, 1)[1]
            for method in route.methods:
                out[(suffix, method)] = route
    return out


def test_every_connectors_route_has_an_api_sources_twin_with_the_same_handler():
    old = _routes("/connectors")
    new = _routes("/api-sources")
    assert old, "the deprecated /connectors paths are still served"
    assert set(old) == set(new)
    for key, route in old.items():
        assert new[key].endpoint is route.endpoint, key


def test_openapi_deprecates_only_the_connectors_paths():
    spec = app.openapi()
    for path, operations in spec["paths"].items():
        if "/{tenant_slug}/connectors" in path:
            assert all(op.get("deprecated") is True for op in operations.values()), path
        if "/{tenant_slug}/api-sources" in path:
            assert all(not op.get("deprecated") for op in operations.values()), path
            assert all(op["tags"] == ["api-sources"] for op in operations.values()), path


@pytest.mark.parametrize("base", [_NEW, _OLD])
def test_both_paths_create_and_list_the_same_source(store, audits, base):
    with patch("app.catalog_connector_routes.enforce_permission", return_value=_ACTOR):
        created = client.post(base, json={"kind": "kong-admin", "name": "Prod gateway", "scope": {"workspace": "default"}})
        assert created.status_code == 201, created.text
        source_id = created.json()["id"]
        listed_new = client.get(_NEW).json()
        listed_old = client.get(_OLD).json()
        one_new = client.get(f"{_NEW}/{source_id}")
        one_old = client.get(f"{_OLD}/{source_id}")
    assert listed_new == listed_old
    assert [c["id"] for c in listed_new["connectors"]] == [source_id]
    assert one_new.status_code == one_old.status_code == 200
    assert one_new.json() == one_old.json()
