"""Contracts for the MCP tools — SCT-5.6 (#7401).

``POST /v1/internal/mcp/contracts/{check,check-trace,check-schema,list,get,run-get,run-start}`` without a database:

* every route is fail-closed behind ``X-Internal-Service-Token`` and refuses unknown body fields;
* the key is re-read and acts as its owner: an unknown, revoked or ownerless key is refused with its code,
  and the owner's RBAC is what the REST handlers enforce;
* the checks reuse ``POST …/contracts/check`` / ``check-trace`` and answer a bounded report — failures
  first, the verdict and summary still from every entry;
* ``run-start`` is refused (and the refusal audited) unless the workspace switch is on, and a run that
  starts is a ``manual`` run whose message says an agent started it.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient

from app import mcp_contract_routes as routes
from app.config import settings
from app.main import app
from app.permissions import Action, Resource

client = TestClient(app)

TENANT = "11111111-1111-4111-8111-111111111111"
KEY = "22222222-2222-4222-8222-222222222222"
OWNER = "33333333-3333-4333-8333-333333333333"
TOKEN = "internal-token-0123456789"
HEADERS = {"X-Internal-Service-Token": TOKEN}
BASE = "/v1/internal/mcp/contracts"
_AUTH = {"tenant_id": TENANT, "user_id": OWNER, "auth_method": "api_key", "user_name": "MCP key agent"}
_IDS = {"tenantId": TENANT, "keyId": KEY}

_BODIES: Dict[str, Dict[str, Any]] = {
    "check": {"check": {"spec": "project/pets/1.0.0", "exchanges": []}},
    "check-trace": {"check": {"workflow": "project/flows/1.0.0"}},
    "check-schema": {"schemaRef": "project/pets/1.0.0/Pet", "check": {"instance": {"id": 1}}},
    "list": {},
    "get": {"contract": "orders"},
    "run-get": {"contract": "orders", "run": 3},
    "run-start": {"contract": "orders"},
}


def _entry(index: int, verdict: str) -> Dict[str, Any]:
    return {"index": index, "verdict": verdict, "findings": []}


def _report(count: int = 6) -> Dict[str, Any]:
    verdicts = ["passed", "unchecked", "failed"]
    return {
        "verdict": "failed",
        "summary": {"exchanges": count},
        "coverage": {
            "total": 3,
            "touched": 1,
            "ratio": 0.3333,
            "operations": [
                {"method": "GET", "path": "/a", "exchanges": 2},
                {"method": "GET", "path": "/b", "exchanges": 0},
                {"method": "POST", "path": "/b", "exchanges": 0},
            ],
        },
        "exchanges": [_entry(i, verdicts[i % 3]) for i in range(count)],
    }


@pytest.fixture(autouse=True)
def _token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "internal_service_token", TOKEN)


@pytest.fixture
def mocks() -> Iterator[Dict[str, MagicMock]]:
    json_report = Response(content=json.dumps(_report()), media_type="application/json")
    with (
        patch.object(routes, "key_auth_data", return_value=dict(_AUTH)) as key,
        patch.object(routes.contract_check_routes, "_run", return_value=json_report) as check,
        patch.object(routes.contract_trace_routes, "_run", return_value=json_report) as trace,
        patch.object(routes.contract_routes, "list_saved_contracts", return_value={"items": [], "next_cursor": None})
        as listing,
        patch.object(routes.contract_routes, "read_saved_contract", return_value={"slug": "orders"}) as read,
        patch.object(
            routes.contract_routes,
            "list_contract_cases",
            return_value={"items": [{"id": "c1", "position": 1, "name": "n", "exchange": {"secret": 1}}]},
        ) as cases,
        patch.object(
            routes.contract_run_routes,
            "read_contract_run",
            return_value=Response(content=json.dumps({"run": {"number": 3}, "report": _report()})),
        ) as run_get,
        patch.object(routes.contract_run_routes, "start_contract_run", return_value={"number": 4}) as start,
        patch.object(routes, "agents_may_start_runs", return_value=True) as switch,
        patch.object(routes, "record_contract_audit", return_value=True) as audit,
    ):
        yield {
            "key": key,
            "check": check,
            "trace": trace,
            "list": listing,
            "read": read,
            "cases": cases,
            "run_get": run_get,
            "start": start,
            "switch": switch,
            "audit": audit,
        }


@pytest.mark.parametrize("path", sorted(_BODIES))
def test_every_route_needs_the_internal_token(path: str) -> None:
    assert client.post(f"{BASE}/{path}", json={**_IDS, **_BODIES[path]}).status_code in (401, 403)


def test_without_a_configured_token_the_routes_are_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "internal_service_token", "")
    assert client.post(f"{BASE}/list", json=_IDS, headers=HEADERS).status_code in (401, 403, 503)


@pytest.mark.parametrize("path", sorted(_BODIES))
def test_unknown_body_fields_are_refused_not_ignored(path: str, mocks: Dict[str, MagicMock]) -> None:
    response = client.post(f"{BASE}/{path}", json={**_IDS, **_BODIES[path], "surprise": 1}, headers=HEADERS)
    assert response.status_code == 422


def test_the_key_acts_as_its_owner() -> None:
    with patch.object(routes.db, "execute_query", return_value=[{"created_by": OWNER, "label": "agent"}]):
        auth = routes.key_auth_data(TENANT, KEY)
    assert auth == {"tenant_id": TENANT, "user_id": OWNER, "auth_method": "api_key", "user_name": "MCP key agent"}


def test_an_unknown_revoked_or_malformed_key_is_refused() -> None:
    with patch.object(routes.db, "execute_query", return_value=[]):
        with pytest.raises(HTTPException) as caught:
            routes.key_auth_data(TENANT, KEY)
    assert caught.value.detail["code"] == routes.CODE_KEY_UNKNOWN
    with pytest.raises(HTTPException) as malformed:
        routes.key_auth_data("not-a-uuid", KEY)
    assert malformed.value.detail["code"] == routes.CODE_KEY_UNKNOWN


def test_a_key_without_an_owner_is_refused() -> None:
    with patch.object(routes.db, "execute_query", return_value=[{"created_by": None, "label": "x"}]):
        with pytest.raises(HTTPException) as caught:
            routes.key_auth_data(TENANT, KEY)
    assert caught.value.status_code == 403 and caught.value.detail["code"] == routes.CODE_KEY_NO_OWNER
    assert "pact" not in caught.value.detail["message"].lower()


def test_bound_report_puts_failures_first_and_says_what_it_cut() -> None:
    bounded = routes.bound_report(_report(9), "exchanges", 4)
    assert [entry["verdict"] for entry in bounded["exchanges"]] == ["failed"] * 3 + ["unchecked"]
    assert bounded["entriesTotal"] == 9 and bounded["entriesTruncated"] is True
    assert bounded["verdict"] == "failed" and bounded["summary"] == {"exchanges": 9}


def test_bound_report_lists_only_unreached_operations() -> None:
    coverage = routes.bound_report(_report(), "exchanges", 1)["coverage"]
    assert coverage["total"] == 3 and coverage["touched"] == 1
    assert [op["path"] for op in coverage["unreachedOperations"]] == ["/b"]
    assert coverage["unreachedTruncated"] is True and "operations" not in coverage


def test_bound_report_leaves_a_small_report_whole() -> None:
    bounded = routes.bound_report({"steps": [_entry(0, "passed")]}, "steps", 10)
    assert bounded["entriesTruncated"] is False and len(bounded["steps"]) == 1 and "coverage" not in bounded


def test_check_sends_the_body_as_the_key_owner_and_bounds_the_answer(mocks: Dict[str, MagicMock]) -> None:
    body = {**_IDS, "check": {"spec": "project/pets/1.0.0", "exchanges": [], "profile": "strict"}, "maxEntries": 2}
    answer = client.post(f"{BASE}/check", json=body, headers=HEADERS)
    assert answer.status_code == 200
    payload, auth, fmt = mocks["check"].call_args.args
    assert json.loads(payload) == body["check"] and auth["user_id"] == OWNER and fmt == "json"
    data = answer.json()
    assert len(data["exchanges"]) == 2 and data["entriesTotal"] == 6 and data["entriesTruncated"] is True


def test_check_refusals_pass_through_with_their_code(mocks: Dict[str, MagicMock]) -> None:
    mocks["check"].side_effect = HTTPException(403, detail="forbidden")
    assert client.post(f"{BASE}/check", json={**_IDS, **_BODIES["check"]}, headers=HEADERS).status_code == 403


def test_max_entries_is_bounded(mocks: Dict[str, MagicMock]) -> None:
    for value in (0, routes.MAX_ENTRIES + 1):
        body = {**_IDS, **_BODIES["check"], "maxEntries": value}
        assert client.post(f"{BASE}/check", json=body, headers=HEADERS).status_code == 422


def test_trace_check_bounds_steps(mocks: Dict[str, MagicMock]) -> None:
    mocks["trace"].return_value = Response(
        content=json.dumps({"verdict": "passed", "steps": [_entry(i, "passed") for i in range(5)]})
    )
    data = client.post(f"{BASE}/check-trace", json={**_IDS, **_BODIES["check-trace"], "maxEntries": 3}, headers=HEADERS)
    assert len(data.json()["steps"]) == 3 and data.json()["entriesTruncated"] is True


def test_list_passes_filters_to_the_rest_handler(mocks: Dict[str, MagicMock]) -> None:
    body = {**_IDS, "q": "orders", "verdict": "failed", "limit": 10}
    assert client.post(f"{BASE}/list", json=body, headers=HEADERS).status_code == 200
    kwargs = mocks["list"].call_args.kwargs
    assert kwargs["q"] == "orders" and kwargs["verdict"] == "failed" and kwargs["limit"] == 10
    assert kwargs["auth_data"]["user_id"] == OWNER and kwargs["state"] == "live"


def test_list_refuses_an_unknown_verdict(mocks: Dict[str, MagicMock]) -> None:
    assert client.post(f"{BASE}/list", json={**_IDS, "verdict": "great"}, headers=HEADERS).status_code == 422


def test_get_summarises_cases_without_their_payload(mocks: Dict[str, MagicMock]) -> None:
    data = client.post(f"{BASE}/get", json={**_IDS, "contract": "orders"}, headers=HEADERS).json()
    assert data["slug"] == "orders"
    assert data["cases"] == [
        {"id": "c1", "position": 1, "kind": None, "name": "n", "expect": None, "operation": None, "tags": None,
         "enabled": None}
    ]
    assert "secret" not in json.dumps(data)


def test_run_get_bounds_the_report(mocks: Dict[str, MagicMock]) -> None:
    body = {**_IDS, "contract": "orders", "run": 3, "maxEntries": 2}
    data = client.post(f"{BASE}/run-get", json=body, headers=HEADERS)
    assert data.status_code == 200
    assert data.json()["run"] == {"number": 3} and len(data.json()["report"]["exchanges"]) == 2
    assert mocks["run_get"].call_args.args[:3] == ("", "orders", 3)


def test_run_start_is_refused_and_audited_when_the_switch_is_off(mocks: Dict[str, MagicMock]) -> None:
    mocks["switch"].return_value = False
    answer = client.post(f"{BASE}/run-start", json={**_IDS, **_BODIES["run-start"]}, headers=HEADERS)
    assert answer.status_code == 403
    assert answer.json()["detail"]["code"] == routes.CODE_AGENT_ACTION_OFF
    assert "pact" not in answer.text.lower()
    mocks["start"].assert_not_called()
    action = mocks["audit"].call_args
    assert action.args[2] == "contracts.agent.refused"
    assert action.kwargs["detail"] == {"route": "contract_run_start", "reason": routes.CODE_AGENT_ACTION_OFF}


def test_run_start_when_allowed_starts_a_manual_run_that_says_an_agent_did(mocks: Dict[str, MagicMock]) -> None:
    body = {**_IDS, "contract": "orders", "version": "2.0.0", "profile": "strict", "cases": ["Get one"]}
    answer = client.post(f"{BASE}/run-start", json=body, headers=HEADERS)
    assert answer.status_code == 201 and answer.json() == {"number": 4}
    args = mocks["start"].call_args.args
    run_body = args[3]
    assert run_body.trigger == "manual" and run_body.version == "2.0.0" and run_body.cases == ["Get one"]
    assert "agent" in run_body.message and "MCP key agent" in run_body.message
    assert args[4]["user_id"] == OWNER
    mocks["audit"].assert_not_called()  # the REST handler audits contracts.run.create itself


def test_the_switch_is_off_without_a_settings_row() -> None:
    with patch.object(routes.db, "execute_query", return_value=[]):
        assert routes.agents_may_start_runs(TENANT) is False
    with patch.object(routes.db, "execute_query", return_value=[{"agent_run_start": False}]):
        assert routes.agents_may_start_runs(TENANT) is False
    with patch.object(routes.db, "execute_query", return_value=[{"agent_run_start": True}]):
        assert routes.agents_may_start_runs(TENANT) is True


# ------------------------------------------------------------------------------- the schema check


def _schema_answer(errors: int = 3) -> Response:
    findings = [{"code": "payload.undeclared", "severity": "info", "ignored": None}]
    findings += [{"code": "payload.schema", "severity": "error", "ignored": {"reason": "known"}}]
    findings += [{"code": "payload.schema", "severity": "error", "ignored": None, "n": n} for n in range(errors)]
    counts = {"errors": errors}
    report = {"kind": "schema", "verdict": "failed", "findings": findings, "unchecked": [], "counts": counts}
    plain = {"valid": False, "findings": [{}] * 9, "total_findings": 9, "truncated": False}
    return Response(content=json.dumps({"ok": True, **plain, "report": report}))


def _check_schema(route: AsyncMock, **body: Any) -> Any:
    with patch.object(routes.schema_validation_routes, "validate_instance_against_schema", route):
        return client.post(
            f"{BASE}/check-schema", json={**_IDS, **_BODIES["check-schema"], **body}, headers=HEADERS
        )


def test_the_schema_check_calls_the_validate_route_as_the_key_owner(mocks: Dict[str, MagicMock]) -> None:
    """It always asks for the Contracts report; plain JSON Schema findings are not sent twice."""
    route = AsyncMock(return_value=_schema_answer())
    answer = _check_schema(route, maxFindings=2)
    assert answer.status_code == 200, answer.text
    _, reference, request, auth, accept = route.call_args.args
    assert reference == "project/pets/1.0.0/Pet" and auth["user_id"] == OWNER and accept is None
    assert request.instance == {"id": 1} and request.profile == "balanced"
    data = answer.json()
    assert data["valid"] is False and "findings" not in data and "total_findings" not in data
    report = data["report"]
    assert [finding.get("n") for finding in report["findings"]] == [0, 1]
    assert (report["findingsTotal"], report["findingsTruncated"]) == (5, True)
    assert report["counts"] == {"errors": 3} and report["uncheckedTruncated"] is False


def test_the_schema_check_keeps_the_options_and_a_null_payload(mocks: Dict[str, MagicMock]) -> None:
    route = AsyncMock(return_value=_schema_answer())
    assert _check_schema(route, check={"instance": None, "mode": "consumer"}).status_code == 200
    request = route.call_args.args[2]
    assert request.mode == "consumer" and request.profile is None and "instance" in request.model_fields_set
    _check_schema(route, check={"instance": None})
    assert "instance" in route.call_args.args[2].model_fields_set


def test_the_schema_check_enforces_the_validate_routes_permission() -> None:
    """The real handler runs, so an owner without ``types:view`` is refused before anything is read."""
    with (
        patch.object(routes, "key_auth_data", return_value=dict(_AUTH)),
        patch.object(
            routes.schema_validation_routes, "enforce_permission", side_effect=HTTPException(403, detail="no")
        ) as enforce,
    ):
        answer = client.post(f"{BASE}/check-schema", json={**_IDS, **_BODIES["check-schema"]}, headers=HEADERS)
    assert answer.status_code == 403
    assert enforce.call_args.args[2:4] == (Resource.TYPES, Action.VIEW)


def test_the_schema_check_bounds_max_findings(mocks: Dict[str, MagicMock]) -> None:
    for value in (0, routes.MAX_ENTRIES + 1):
        assert _check_schema(AsyncMock(), maxFindings=value).status_code == 422
