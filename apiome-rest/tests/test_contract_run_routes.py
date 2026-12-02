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
    ("GET", "/v1/tenants/acme/contracts/runs", ("contracts", "view"), None),
    ("GET", "/v1/tenants/acme/contracts/runs/by-version?project=payments", ("contracts", "view"), None),
]

_STORE = (
    "read_contract",
    "read_revision",
    "list_cases",
    "list_runs",
    "list_workspace_runs",
    "project_contract_verdicts",
    "resolve_project_id",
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


# ------------------------------------------------------------------- every run of the workspace (SCT-6.5)


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"verdict": "nope"},
        {"trigger": "nightly"},
        {"since": "yesterday"},
        {"contract": "x" * 129},
        {"cursor": "bm90LWEtY3Vyc29y"},
    ],
    ids=lambda v: str(v),
)
def test_the_workspace_list_refuses_bad_queries(granted: Set[Tuple[str, str]], params: Dict[str, Any]) -> None:
    granted.add(("contracts", "view"))
    assert client.get("/v1/tenants/acme/contracts/runs", params=params).status_code == 422


def test_the_workspace_list_is_not_read_as_a_contract(
    granted: Set[Tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """``…/contracts/runs`` reaches the workspace list, with every filter and a cursor that round-trips."""
    granted.add(("contracts", "view"))
    seen: Dict[str, Any] = {}
    row = {
        "id": "00000000-0000-4000-8000-0000000000c1",
        "number": 3,
        "state": "complete",
        "verdict": "failed",
        "revision_number": 2,
        "version_id": None,
        "version_label": "3.1.0",
        "spec_ref": "project/payments/3.1.0",
        "spec_sha256": "a" * 64,
        "trigger": "manual",
        "profile": "balanced",
        "mode": "provider",
        "counts": {"failed": 1},
        "case_count": 1,
        "cases_done": 1,
        "started_at": "2026-12-01T10:00:00+00:00",
        "contract_slug": "checkout",
        "contract_name": "Checkout",
        "project_id": "00000000-0000-4000-8000-0000000000d1",
        "project_name": "Payments",
    }

    def listed(_query: Any, tenant_id: str, **kwargs: Any) -> Any:
        seen.update(kwargs, tenant_id=tenant_id)
        return [row, dict(row, number=2)]

    monkeypatch.setattr(contract_run_routes, "list_workspace_runs", listed)
    monkeypatch.setattr(contract_run_routes, "resolve_project_id", lambda *_: "00000000-0000-4000-8000-0000000000d1")
    monkeypatch.setattr(contract_run_routes, "db", type("Db", (), {"execute_query": None})())
    response = client.get(
        "/v1/tenants/acme/contracts/runs",
        params={
            "limit": 1,
            "contract": "checkout",
            "project": "payments",
            "version": "3.1.0",
            "verdict": "failed",
            "trigger": "manual",
            "since": "2026-11-01T00:00:00Z",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["contract_slug"] for item in body["items"]] == ["checkout"]
    assert body["items"][0]["project_name"] == "Payments"
    assert seen["tenant_id"] == AUTH["tenant_id"] and seen["limit"] == 2 and seen["after"] is None
    assert (seen["contract"], seen["project_id"], seen["version"], seen["verdict"], seen["trigger"]) == (
        "checkout",
        "00000000-0000-4000-8000-0000000000d1",
        "3.1.0",
        "failed",
        "manual",
    )
    assert seen["since"].startswith("2026-11-01T00:00:00")
    assert contract_run_routes._decode_run_cursor(body["next_cursor"]) == (
        "2026-12-01T10:00:00+00:00",
        "00000000-0000-4000-8000-0000000000c1",
    )


def test_a_projects_verdicts_are_the_worst_per_version(
    granted: Set[Tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    granted.add(("contracts", "view"))
    url = "/v1/tenants/acme/contracts/runs/by-version"
    monkeypatch.setattr(contract_run_routes, "resolve_project_id", lambda *_: "p1")
    monkeypatch.setattr(contract_run_routes, "db", type("Db", (), {"execute_query": None})())
    counts = {"passed": 2, "never-run": 1}
    versions = [{"version_id": "v1", "version_label": "1.0.0", "counts": {"unchecked": 1, "passed": 1}}]
    monkeypatch.setattr(contract_run_routes, "project_contract_verdicts", lambda *_: (counts, versions))
    assert client.get(url, params={"project": "payments"}).json() == {
        "project_id": "p1",
        "contracts": 3,
        "verdict": "never-run",
        "versions": [{"version_id": "v1", "version_label": "1.0.0", "contracts": 2, "verdict": "unchecked"}],
    }
    assert client.get(url).status_code == 422

    def unknown(*_: Any) -> str:
        raise contract_run_routes.ContractInvalidError("no such project in this workspace", location="project")

    monkeypatch.setattr(contract_run_routes, "resolve_project_id", unknown)
    refused = client.get(url, params={"project": "nope"})
    assert refused.status_code == 404 and refused.json()["detail"]["code"] == "contracts-project-not-found"
