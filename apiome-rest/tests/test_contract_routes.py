"""Saved-contract routes without a database — SCT-3.2 (#7386).

Permissions, request validation and the page limits are decided before the store is reached, so
these tests replace the store with one that fails when called: a refused request must never read or
write anything. The flows against the real store are in ``tests/test_contract_routes_db.py``.
"""

from __future__ import annotations

from typing import Any, Dict, Iterator, Set, Tuple

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import contract_routes
from app.auth import validate_authentication
from app.main import app

client = TestClient(app)

BASE = "/v1/tenants/acme/contracts"
CASE = "00000000-0000-4000-8000-000000000001"
AUTH = {"tenant_id": "00000000-0000-4000-8000-0000000000aa", "auth_method": "session", "user_email": "ada@example.com"}

#: Every route, the permission it needs and a valid body.
ROUTES = [
    ("GET", BASE, ("contracts", "view"), None),
    ("POST", BASE, ("contracts", "create"), {"slug": "checkout", "name": "Checkout", "project": "pets"}),
    ("GET", f"{BASE}/checkout", ("contracts", "view"), None),
    ("PATCH", f"{BASE}/checkout", ("contracts", "edit"), {"name": "Renamed"}),
    ("DELETE", f"{BASE}/checkout", ("contracts", "delete"), None),
    ("POST", f"{BASE}/checkout/restore", ("contracts", "delete"), None),
    ("GET", f"{BASE}/checkout/cases", ("contracts", "view"), None),
    ("POST", f"{BASE}/checkout/cases", ("contracts", "edit"), {"cases": [{"request": {"method": "GET", "path": "/"}}]}),
    ("POST", f"{BASE}/checkout/cases/reorder", ("contracts", "edit"), {"order": [CASE]}),
    ("PATCH", f"{BASE}/checkout/cases/{CASE}", ("contracts", "edit"), {"enabled": False}),
    ("DELETE", f"{BASE}/checkout/cases/{CASE}", ("contracts", "edit"), None),
    ("GET", f"{BASE}/checkout/revisions", ("contracts", "view"), None),
    ("GET", f"{BASE}/checkout/revisions/1", ("contracts", "view"), None),
]

_STORE = (
    "read_contract",
    "list_cases",
    "list_contracts",
    "list_revisions",
    "read_revision",
    "create_contract",
    "update_contract",
    "delete_contract",
    "restore_contract",
    "save_cases",
    "find_deleted_contract",
    "load_bound_version",
    "record_contract_audit",
)


@pytest.fixture
def granted(monkeypatch: pytest.MonkeyPatch) -> Iterator[Set[Tuple[str, str]]]:
    """The caller's grants (empty by default); the store fails when reached."""
    grants: Set[Tuple[str, str]] = set()

    def enforce(db: Any, auth_data: Dict[str, Any], resource: str, action: str, **_: Any) -> str:
        if (resource, action) not in grants:
            raise HTTPException(status_code=403, detail=f"Permission denied: {resource}:{action}")
        return "00000000-0000-4000-8000-0000000000bb"

    def unreachable(*_: Any, **__: Any) -> Any:
        raise AssertionError("the store was reached")

    monkeypatch.setattr(contract_routes, "enforce_permission", enforce)
    for name in _STORE:
        monkeypatch.setattr(contract_routes, name, unreachable)
    monkeypatch.setattr(contract_routes, "db", None)
    app.dependency_overrides[validate_authentication] = lambda: AUTH
    yield grants
    app.dependency_overrides.pop(validate_authentication, None)


@pytest.mark.parametrize(("method", "path", "permission", "body"), ROUTES, ids=lambda v: str(v))
def test_every_route_refuses_a_caller_without_its_permission(
    granted: Set[Tuple[str, str]], method: str, path: str, permission: Tuple[str, str], body: Any
) -> None:
    # Every other Contracts permission is granted: only the route's own one is missing.
    granted.update({("contracts", a) for a in ("view", "create", "edit", "delete")} - {permission})
    response = client.request(method, path, json=body)
    assert response.status_code == 403, response.text
    assert f"{permission[0]}:{permission[1]}" in response.text


def test_a_viewer_cannot_write(granted: Set[Tuple[str, str]]) -> None:
    granted.add(("contracts", "view"))
    for method, path, permission, body in ROUTES:
        if permission != ("contracts", "view"):
            assert client.request(method, path, json=body).status_code == 403, f"{method} {path}"


def test_a_credential_without_a_tenant_is_refused(granted: Set[Tuple[str, str]]) -> None:
    granted.add(("contracts", "view"))
    app.dependency_overrides[validate_authentication] = lambda: {"auth_method": "session"}
    assert client.get(BASE).status_code == 403


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", BASE, {"slug": "checkout", "name": "Checkout"}),  # no project
        ("POST", BASE, {"slug": "c", "name": "C", "project": "p", "unknown": 1}),
        ("POST", BASE, {"slug": "c", "name": "C", "project": "p", "cases": [], "input": "curl x"}),
        ("POST", BASE, {"slug": "c", "name": "C", "project": "p", "source": "har"}),
        ("POST", f"{BASE}/checkout/cases", {"cases": [{}], "position": -1}),
        ("POST", f"{BASE}/checkout/cases/reorder", {}),
        ("PATCH", f"{BASE}/checkout/cases/{CASE}", {"expect": "maybe"}),
        ("PATCH", f"{BASE}/checkout/cases/{CASE}", {"id": "x"}),
        ("PATCH", f"{BASE}/checkout", {"slug": "renamed"}),
    ],
)
def test_malformed_bodies_are_refused_before_the_store(
    granted: Set[Tuple[str, str]], method: str, path: str, body: Any
) -> None:
    granted.update({("contracts", a) for a in ("view", "create", "edit", "delete")})
    assert client.request(method, path, json=body).status_code == 422


def test_an_empty_patch_is_refused(granted: Set[Tuple[str, str]]) -> None:
    granted.add(("contracts", "edit"))
    response = client.patch(f"{BASE}/checkout", json={})
    assert response.status_code == 422 and response.json()["detail"]["location"] == "body"


def test_adding_no_cases_is_refused(granted: Set[Tuple[str, str]]) -> None:
    granted.add(("contracts", "edit"))
    response = client.post(f"{BASE}/checkout/cases", json={"cases": []})
    assert response.status_code == 422 and response.json()["detail"]["location"] == "cases"


@pytest.mark.parametrize(
    ("path", "params"),
    [
        (BASE, {"limit": 101}),
        (BASE, {"limit": 0}),
        (BASE, {"verdict": "great"}),
        (BASE, {"state": "archived"}),
        (BASE, {"cursor": "not-a-cursor"}),
        (f"{BASE}/checkout/revisions", {"limit": 201}),
        (f"{BASE}/checkout/revisions", {"before": 0}),
    ],
)
def test_page_limits_and_filters_are_bounded(granted: Set[Tuple[str, str]], path: str, params: Dict[str, Any]) -> None:
    granted.add(("contracts", "view"))
    assert client.get(path, params=params).status_code == 422


def test_a_revision_number_is_a_positive_integer(granted: Set[Tuple[str, str]]) -> None:
    granted.add(("contracts", "view"))
    assert client.get(f"{BASE}/checkout/revisions/0").status_code == 422
    assert client.get(f"{BASE}/checkout/revisions/latest").status_code == 422


def test_a_verdict_no_contract_has_yet_lists_nothing(granted: Set[Tuple[str, str]]) -> None:
    """Runs arrive with SCT-3.3: every contract is never-run, so other verdicts match none."""
    granted.add(("contracts", "view"))
    response = client.get(BASE, params={"verdict": "failed"})
    assert response.status_code == 200 and response.json() == {"items": [], "next_cursor": None}


def test_the_cursor_round_trips() -> None:
    contract = {"slug": "checkout", "id": "00000000-0000-4000-8000-000000000009"}
    assert contract_routes._decode_cursor(contract_routes._encode_cursor(contract)) == (
        contract["slug"],
        contract["id"],
    )
