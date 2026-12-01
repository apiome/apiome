"""Contract run routes without a database — SCT-3.3 (#7387).

Permissions, request validation and page limits are decided before the store is reached, so the store
is replaced with one that fails when called. The flows are in ``tests/test_contract_runs_db.py``.
"""

from __future__ import annotations

from typing import Any, Dict, Iterator, Set, Tuple

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import contract_run_routes
from app.auth import validate_authentication
from app.main import app

client = TestClient(app)

BASE = "/v1/tenants/acme/contracts/checkout"
AUTH = {"tenant_id": "00000000-0000-4000-8000-0000000000aa", "auth_method": "session", "user_email": "ada@example.com"}

ROUTES = [
    ("POST", f"{BASE}/runs", ("contracts", "create"), {}),
    ("GET", f"{BASE}/runs", ("contracts", "view"), None),
    ("GET", f"{BASE}/runs/1", ("contracts", "view"), None),
    ("GET", f"{BASE}/runs/1/cases/0", ("contracts", "view"), None),
    ("GET", f"{BASE}/status", ("contracts", "view"), None),
]

_STORE = (
    "read_contract",
    "read_revision",
    "list_cases",
    "list_runs",
    "read_run",
    "read_run_case",
    "list_run_cases",
    "latest_runs_by_version",
    "start_run",
    "execute_run",
    "resolve_target",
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

    monkeypatch.setattr(contract_run_routes, "enforce_permission", enforce)
    for name in _STORE:
        monkeypatch.setattr(contract_run_routes, name, unreachable)
    monkeypatch.setattr(contract_run_routes, "db", None)
    app.dependency_overrides[validate_authentication] = lambda: AUTH
    yield grants
    app.dependency_overrides.pop(validate_authentication, None)


@pytest.mark.parametrize(("method", "path", "permission", "body"), ROUTES, ids=lambda v: str(v))
def test_every_route_refuses_a_caller_without_its_permission(
    granted: Set[Tuple[str, str]], method: str, path: str, permission: Tuple[str, str], body: Any
) -> None:
    granted.update({("contracts", a) for a in ("view", "create", "edit", "delete")} - {permission})
    response = client.request(method, path, json=body)
    assert response.status_code == 403, response.text
    assert f"{permission[0]}:{permission[1]}" in response.text


def test_a_viewer_cannot_start_a_run(granted: Set[Tuple[str, str]]) -> None:
    granted.add(("contracts", "view"))
    assert client.post(f"{BASE}/runs", json={}).status_code == 403


@pytest.mark.parametrize(
    "body",
    [
        {"trigger": "schedule"},  # only the scheduler and publish hooks start those
        {"profile": "loose"},
        {"version": ""},
        {"cases": "Rex"},
        {"unknown": 1},
        {"message": "x" * 1001},
    ],
)
def test_malformed_run_bodies_are_refused(granted: Set[Tuple[str, str]], body: Dict[str, Any]) -> None:
    granted.add(("contracts", "create"))
    assert client.post(f"{BASE}/runs", json=body).status_code == 422


@pytest.mark.parametrize(
    ("path", "params"),
    [
        (f"{BASE}/runs", {"limit": 101}),
        (f"{BASE}/runs", {"limit": 0}),
        (f"{BASE}/runs", {"before": 0}),
        (f"{BASE}/runs", {"verdict": "great"}),
        (f"{BASE}/runs", {"trigger": "cron"}),
        (f"{BASE}/runs/0", {}),
        (f"{BASE}/runs/latest", {}),
        (f"{BASE}/runs/1/cases/-1", {}),
        (f"{BASE}/runs/1/cases/500", {}),
    ],
)
def test_page_limits_and_numbers_are_bounded(granted: Set[Tuple[str, str]], path: str, params: Dict[str, Any]) -> None:
    granted.add(("contracts", "view"))
    assert client.get(path, params=params).status_code == 422


def test_status_combines_targets() -> None:
    combine = contract_run_routes._combine
    assert combine([]) == "never-run" and combine(["never-run"]) == "never-run"
    assert combine(["passed", "failed"]) == "failed"
    assert combine(["passed", "passed"]) == "passed"
    assert combine(["passed", "never-run"]) == "never-run"
    assert combine(["passed", "unchecked", "never-run"]) == "unchecked"
