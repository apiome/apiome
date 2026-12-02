"""``POST …/contracts/{slug}/cases/from`` without a database — SCT-3.6 (#7390).

The store is replaced with one fixture contract bound to the fixture spec, and every function that
could write is replaced with one that fails when called: the route answers a review and saves
nothing.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterator, List

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import contract_seed_routes, contract_store
from app.auth import validate_authentication
from app.config import settings
from app.contract_check_service import CheckSpec
from app.contract_service import BoundVersion
from app.contracts_limits import check_counts, reset_contract_check_state
from app.main import app
from app.pact_capture_store import CaptureNotFoundError

client = TestClient(app)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "contract_seed"
GOLDEN = Path(__file__).resolve().parent / "golden" / "contract_seed"
DOCUMENT: Dict[str, Any] = json.loads((FIXTURES / "spec.json").read_text(encoding="utf-8"))
HAR = (FIXTURES / "browser.har").read_bytes()
CAPTURE: Dict[str, Any] = json.loads((FIXTURES / "capture.json").read_text(encoding="utf-8"))
TRYIT = (FIXTURES / "tryit.json").read_bytes()

URL = "/v1/tenants/acme/contracts/checkout/cases/from"
AUTH = {"tenant_id": "00000000-0000-4000-8000-0000000000aa", "auth_method": "session", "user_email": "ada@example.com"}
SESSION = CAPTURE["session"]["id"]

CONTRACT: Dict[str, Any] = {
    "id": "00000000-0000-4000-8000-0000000000c1",
    "slug": "checkout",
    "project": {"id": "p1", "slug": "petstore", "deleted": False},
    "version_policy": "latest-published",
    "profile": "balanced",
    "mode": "provider",
    "ignore": [],
    "revision": {"number": 1, "content_hash": "a" * 64, "case_count": 0},
}

BOUND = BoundVersion(
    reference="project/petstore/latest-published",
    document=DOCUMENT,
    version={"revision_id": "r1", "version_label": "1.0.0"},
    spec=CheckSpec(ref="project/petstore/latest-published", document=DOCUMENT),
)


@pytest.fixture(autouse=True)
def _no_workspace_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests have no database: the workspace has no Contracts settings (SCT-6.8)."""
    monkeypatch.setattr(
        "app.contract_settings_service._fetch_row", lambda *_args, **_kwargs: None
    )


class _Policy:
    entropy_detection = True


@pytest.fixture
def seeded(monkeypatch: pytest.MonkeyPatch) -> Iterator[Dict[str, Any]]:
    """A caller who may edit contracts, one contract, one capture session — and no way to write."""
    state: Dict[str, Any] = {
        "grants": {("contracts", "edit"), ("pacts", "view")},
        "bound": BOUND,
        "cases": [],
        "contract": CONTRACT,
    }

    def enforce(db: Any, auth_data: Dict[str, Any], resource: str, action: str, **_: Any) -> str:
        if (resource, action) not in state["grants"]:
            raise HTTPException(status_code=403, detail=f"Permission denied: {resource}:{action}")
        return "00000000-0000-4000-8000-0000000000bb"

    def read_contract(execute_query: Any, tenant_id: str, *, slug: str) -> Dict[str, Any]:
        if slug != "checkout":
            raise contract_store.ContractNotFoundError(f"No contract '{slug}' in this workspace.")
        return state["contract"]

    def read_session(execute_query: Any, tenant_id: str, session_id: str) -> Dict[str, Any]:
        if session_id != SESSION:
            raise CaptureNotFoundError("capture-session-not-found", f"No capture session {session_id}.")
        return CAPTURE["session"]

    def writes(*_: Any, **__: Any) -> Any:
        raise AssertionError("cases/from must not write")

    monkeypatch.setattr(contract_seed_routes, "enforce_permission", enforce)
    monkeypatch.setattr(contract_seed_routes, "read_contract", read_contract)
    monkeypatch.setattr(contract_seed_routes, "load_bound_version", lambda contract, tenant_id, db: state["bound"])
    monkeypatch.setattr(contract_seed_routes, "list_cases", lambda *args, **kwargs: state["cases"])
    monkeypatch.setattr(contract_seed_routes, "load_tenant_scrub_policy", lambda tenant_id: _Policy())
    monkeypatch.setattr(contract_seed_routes, "read_session", read_session)
    monkeypatch.setattr(contract_seed_routes, "list_calls", lambda *args, **kwargs: CAPTURE["calls"])
    monkeypatch.setattr(contract_seed_routes, "list_field_usage", lambda *args, **kwargs: CAPTURE["field_usage"])
    # Nothing is saved without an explicit commit call: every writer fails when reached.
    for name in ("save_cases", "create_contract", "update_contract", "import_contract"):
        monkeypatch.setattr(contract_store, name, writes)

    class _Db:
        execute_query = None

        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"cases/from touched db.{name}")

    monkeypatch.setattr(contract_seed_routes, "db", _Db())
    reset_contract_check_state()
    app.dependency_overrides[validate_authentication] = lambda: AUTH
    yield state
    app.dependency_overrides.pop(validate_authentication, None)
    reset_contract_check_state()


def _golden(source: str) -> Dict[str, Any]:
    return json.loads((GOLDEN / f"{source}.review.json").read_text(encoding="utf-8"))


def _post(source: str, **options: Any) -> Any:
    content = options.pop("content", b"")
    return client.post(URL, params={"source": source, **options}, content=content)


# ---------------------------------------------------------------------------------------------
# Each source answers its review and saves nothing.
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "options"),
    [
        ("examples", {}),
        ("har", {"content": HAR}),
        ("capture", {"session": SESSION}),
        ("tryit", {"content": TRYIT}),
    ],
)
def test_each_source_answers_its_review(seeded: Dict[str, Any], source: str, options: Dict[str, Any]) -> None:
    response = _post(source, **options)
    assert response.status_code == 200, response.text
    body = response.json()
    expected = _golden(source)
    assert body["candidates"] == expected["candidates"]
    assert body["summary"] == expected["summary"]
    assert body["source"] == source and body["format"] == "apiome.contract.cases-from/v1"
    assert body["reference"] == "project/petstore/latest-published"
    assert body["version"] == {"revision_id": "r1", "version_label": "1.0.0"}
    # The hash to send as If-Match with the explicit save.
    assert body["revision_hash"] == "a" * 64
    assert check_counts() == {"cases-from": {"ok": 1}}


def test_the_capture_review_names_the_session_and_the_reading(seeded: Dict[str, Any]) -> None:
    body = _post("capture", session=SESSION).json()
    assert body["notes"][0] == "Calls of orders-ui@3.4.0 to the mock of petstore 1.0.0."
    assert body["reading"] == {"mode": "consumer", "contract_mode": "provider", "from_field_usage": True}


def test_har_filters_come_from_the_query(seeded: Dict[str, Any]) -> None:
    response = client.post(
        URL, params=[("source", "har"), ("url", "*/v1/pets*"), ("method", "get"), ("status", "2xx")], content=HAR
    )
    body = response.json()
    assert [candidate["case"]["name"] for candidate in body["candidates"]] == [
        "GET /pets · 200",
        "GET /pets/{petId} · 200",
    ]
    assert {row["reason"]: row["count"] for row in body["summary"]["skipped"]} == {"filtered": 6, "duplicate": 2}


def test_a_candidate_already_in_the_contract_is_flagged(seeded: Dict[str, Any]) -> None:
    case = _golden("tryit")["candidates"][0]["case"]
    seeded["cases"] = [{"exchange": {key: case[key] for key in ("protocol", "request", "response")}}]
    assert _post("tryit", content=TRYIT).json()["candidates"][0]["in_contract"] is True


# ---------------------------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------------------------


def test_it_needs_contracts_edit(seeded: Dict[str, Any]) -> None:
    seeded["grants"].clear()
    seeded["grants"].add(("contracts", "view"))
    assert _post("examples").status_code == 403
    assert check_counts() == {}


def test_a_capture_also_needs_to_read_capture_sessions(seeded: Dict[str, Any]) -> None:
    """Editing a contract is not a permission to read what a consumer sent to the mock."""
    seeded["grants"].discard(("pacts", "view"))
    assert _post("capture", session=SESSION).status_code == 403
    assert _post("examples").status_code == 200


def test_an_unknown_source_is_422(seeded: Dict[str, Any]) -> None:
    assert client.post(URL).status_code == 422
    assert _post("postman").status_code == 422


def test_an_unknown_contract_is_404(seeded: Dict[str, Any]) -> None:
    response = client.post(URL.replace("checkout", "nope"), params={"source": "examples"})
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "contracts-contract-not-found"


def test_a_bound_version_that_cannot_be_read_is_409(seeded: Dict[str, Any]) -> None:
    seeded["bound"] = BoundVersion(reference="project/petstore/latest-published", problem="No published version yet.")
    response = _post("examples")
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "contracts-cases-from-version-unavailable"
    assert "No published version yet." in detail["message"]
    assert detail["reference"] == "project/petstore/latest-published"
    assert check_counts() == {"cases-from": {"invalid": 1}}


@pytest.mark.parametrize("source", ["har", "tryit"])
def test_a_source_that_needs_a_body_refuses_an_empty_one(seeded: Dict[str, Any], source: str) -> None:
    response = _post(source)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "contracts-cases-from-invalid"
    assert response.json()["detail"]["location"] == "body"


def test_an_unreadable_har_is_422_with_its_line(seeded: Dict[str, Any]) -> None:
    response = _post("har", content=b'{"log": {"entries": [\n{"request": ')
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "contracts-cases-from-input-unreadable" and detail["line"] == 2


def test_a_bad_status_filter_is_422(seeded: Dict[str, Any]) -> None:
    response = _post("har", status="ok", content=HAR)
    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "OPTION_INVALID"


def test_filters_and_session_belong_to_their_source(seeded: Dict[str, Any]) -> None:
    assert _post("examples", url="*pets*").json()["detail"]["location"] == "source"
    assert _post("examples", session=SESSION).json()["detail"]["location"] == "session"


def test_capture_needs_a_session_of_the_same_project(seeded: Dict[str, Any]) -> None:
    assert _post("capture").json()["detail"]["location"] == "session"
    missing = _post("capture", session="00000000-0000-4000-8000-00000000dead")
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "contracts-cases-from-session-not-found"
    seeded["contract"] = {**CONTRACT, "project": {"id": "p2", "slug": "orders", "deleted": False}}
    other = _post("capture", session=SESSION)
    assert other.status_code == 422
    assert "bound to 'orders'" in other.json()["detail"]["message"]


def test_the_time_budget_refuses_the_review_whole(seeded: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "contracts_check_time_budget_seconds", -1.0)
    response = _post("har", content=HAR)
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "contracts-check-over-time-budget"
    assert check_counts() == {"cases-from": {"too-large": 1}}


# ---------------------------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------------------------


def test_a_har_may_be_larger_than_a_check_body(seeded: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """The capture has its own limit; every other source keeps the check's."""
    monkeypatch.setattr(settings, "contracts_check_max_bytes", 64)
    assert _post("har", content=HAR).status_code == 200
    too_large = _post("tryit", content=TRYIT)
    assert too_large.status_code == 413
    assert too_large.json()["detail"]["code"] == "contracts-check-too-large"
    monkeypatch.setattr(settings, "contracts_cases_from_max_bytes", 64)
    assert _post("har", content=HAR).status_code == 413


def test_an_unauthenticated_caller_is_refused_before_the_body_is_read(
    seeded: Dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 64 MiB capture is not read for a caller who is then refused."""

    def refuse() -> Dict[str, Any]:
        raise HTTPException(status_code=401, detail="Not authenticated")

    async def never(request: Any) -> bytes:
        raise AssertionError("the body was read before authentication")

    app.dependency_overrides[validate_authentication] = refuse
    app.dependency_overrides[contract_seed_routes.read_contract_cases_body] = never
    try:
        assert _post("har", content=HAR).status_code == 401
    finally:
        app.dependency_overrides.pop(contract_seed_routes.read_contract_cases_body, None)


def test_it_spends_the_workspace_check_budget(seeded: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "contracts_check_rate_limit_per_minute", 2)
    assert [_post("examples").status_code for _ in range(3)] == [200, 200, 429]
    assert check_counts()["cases-from"] == {"ok": 2, "rate-limited": 1}


def test_the_route_is_in_the_openapi_document() -> None:
    operation = app.openapi()["paths"]["/v1/tenants/{tenant_slug}/contracts/{contract_slug}/cases/from"]["post"]
    names: List[str] = [parameter["name"] for parameter in operation["parameters"]]
    assert {"source", "url", "method", "status", "session"} <= set(names)
    assert "CasesFromOut" in json.dumps(operation["responses"]["200"])
