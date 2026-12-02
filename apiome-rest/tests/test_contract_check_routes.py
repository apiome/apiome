"""``POST /v1/tenants/{t}/contracts/check`` over HTTP — SCT-2.5 (#7382).

The spec lookup is faked (``load_spec`` is patched to return an in-memory spec); what is asserted is
the route's own contract: the report in each ``Accept`` format, the permission check before anything
is read, the error envelope with ``detail.code`` for every refusal, the body limit, the per-workspace
budget, and the count (a check is counted, never audited).
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterator
from unittest.mock import MagicMock, patch
from xml.etree import ElementTree

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.config import settings
from app.contract_check_service import CheckError, CheckSpec
from app.contracts_limits import check_counts, reset_contract_check_state
from app.main import app
from app.permissions import Action, Resource

client = TestClient(app)

_URL = "/v1/tenants/acme/contracts/check"
_ROUTES = "app.contract_check_routes"
_AUTH = {"tenant_id": "11111111-1111-4111-8111-111111111111", "user_id": "u1", "auth_method": "api_key"}

SPEC = CheckSpec(
    ref="project/pets/1.0.0",
    document={
        "openapi": "3.1.0",
        "info": {"title": "Pets", "version": "1"},
        "paths": {
            "/pets/{petId}": {
                "get": {
                    "operationId": "getPet",
                    "parameters": [{"name": "petId", "in": "path", "required": True, "schema": {"type": "integer"}}],
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    },
    coordinates={"kind": "project", "versionLabel": "1.0.0"},
)

BODY: Dict[str, Any] = {
    "spec": "project/pets/1.0.0",
    "exchanges": [
        {"name": "ok", "request": {"method": "GET", "path": "/pets/1"}, "response": {"status": 200}},
        {"name": "bad id", "request": {"method": "GET", "path": "/pets/abc"}, "response": {"status": 200}},
    ],
}


@pytest.fixture(autouse=True)
def _no_workspace_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests have no database: the workspace has no Contracts settings (SCT-6.8)."""
    monkeypatch.setattr(
        "app.contract_settings_service._fetch_row", lambda *_args, **_kwargs: None
    )


@pytest.fixture(autouse=True)
def authenticated() -> Iterator[None]:
    """Every request is the test principal; counts and budgets start empty."""
    app.dependency_overrides[validate_authentication] = lambda: _AUTH
    reset_contract_check_state()
    yield
    app.dependency_overrides.clear()
    reset_contract_check_state()


@pytest.fixture
def allowed() -> Iterator[MagicMock]:
    """versions:view is granted; the spec lookup returns :data:`SPEC`."""
    with (
        patch(f"{_ROUTES}.enforce_permission", return_value="u1") as enforce,
        patch(f"{_ROUTES}.load_spec", return_value=SPEC) as load,
    ):
        enforce.load = load
        yield enforce


def test_json_report(allowed: MagicMock) -> None:
    """200 with the JSON report; the permission is versions:view and the spec is the body's."""
    response = client.post(_URL, json=BODY)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/json")
    report = response.json()
    assert report["verdict"] == "failed"
    assert [entry["verdict"] for entry in report["exchanges"]] == ["passed", "failed"]
    assert report["exchanges"][1]["findings"][0]["code"] == "request.path.schema"
    allowed.assert_called_once()
    assert allowed.call_args.args[2:] == (Resource.VERSIONS, Action.VIEW)
    assert allowed.load.call_args.args[0] == "project/pets/1.0.0"
    assert allowed.load.call_args.kwargs["tenant_id"] == _AUTH["tenant_id"]


@pytest.mark.parametrize(
    ("accept", "media"),
    [
        ("application/junit+xml", "application/junit+xml"),
        ("text/markdown", "text/markdown"),
        ("application/sarif+json", "application/sarif+json"),
    ],
)
def test_other_formats(allowed: MagicMock, accept: str, media: str) -> None:
    """Accept chooses JUnit, Markdown or SARIF; each says the same verdicts."""
    response = client.post(_URL, json=BODY, headers={"Accept": accept})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(media)
    if media == "application/junit+xml":
        root = ElementTree.fromstring(response.text.split("\n", 1)[1])
        assert root.get("failures") == "1"
    elif media == "text/markdown":
        assert response.text.startswith("## Contract check: failed")
    else:
        assert json.loads(response.text)["runs"][0]["results"][0]["ruleId"].endswith("request.path.schema")


def test_raw_input(allowed: MagicMock) -> None:
    """``input`` + ``source`` reads raw text."""
    response = client.post(
        _URL, json={"spec": "project/pets/1.0.0", "input": "curl https://x/pets/1", "source": "curl"}
    )
    assert response.status_code == 200
    assert response.json()["exchanges"][0]["resolution"]["outcome"] == "matched"


def test_permission_is_checked_before_anything_is_read() -> None:
    """403 without versions:view; the spec is never loaded and nothing is counted as ok."""
    with (
        patch(f"{_ROUTES}.enforce_permission", side_effect=HTTPException(status_code=403, detail="denied")),
        patch(f"{_ROUTES}.load_spec") as load,
    ):
        response = client.post(_URL, json=BODY)
    assert response.status_code == 403
    load.assert_not_called()
    assert check_counts() == {}


def test_refusals_use_the_error_envelope_with_a_code(allowed: MagicMock) -> None:
    """A request error is 422 with detail.code; a spec error keeps its status and code."""
    response = client.post(_URL, json={"spec": "project/pets/1.0.0"})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "contracts-check-request-invalid"
    allowed.load.side_effect = CheckError(404, "contracts-check-reference-not-found", "No project 'pets'.")
    response = client.post(_URL, json=BODY)
    assert response.status_code == 404
    assert response.json()["detail"] == {"code": "contracts-check-reference-not-found", "message": "No project 'pets'."}
    assert check_counts() == {"check": {"invalid": 2}}


def test_unreadable_input_says_where(allowed: MagicMock) -> None:
    """422 with the reader's reason and the exchange index."""
    body = {"spec": "project/pets/1.0.0", "exchanges": [{"request": {"method": "GET", "path": "/"}, "nope": 1}]}
    response = client.post(_URL, json=body)
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "contracts-check-input-unreadable" and detail["index"] == 0


def test_over_5000_exchanges_is_413(allowed: MagicMock) -> None:
    """The exchange limit refuses the whole batch."""
    body = {"spec": "project/pets/1.0.0", "exchanges": [BODY["exchanges"][0]] * 5001}
    response = client.post(_URL, json=body)
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "contracts-check-limit-exceeded"
    assert check_counts() == {"check": {"too-large": 1}}


def test_a_body_over_the_byte_limit_is_413() -> None:
    """The body limit applies before anything else."""
    with patch.object(settings, "contracts_check_max_bytes", 100):
        response = client.post(_URL, json=BODY)
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "contracts-check-too-large"


def test_over_the_time_budget_is_413_and_answers_nothing(allowed: MagicMock) -> None:
    """A zero budget refuses the batch whole."""
    with patch.object(settings, "contracts_check_time_budget_seconds", -1):
        response = client.post(_URL, json=BODY)
    assert response.status_code == 413
    detail = response.json()["detail"]
    assert detail["code"] == "contracts-check-over-time-budget" and "exchanges" not in response.json()


def test_the_workspace_budget(allowed: MagicMock) -> None:
    """Once the budget is spent the next check is 429 with Retry-After."""
    with (
        patch.object(settings, "rate_limit_enabled", True),
        patch.object(settings, "contracts_check_rate_limit_per_minute", 1),
    ):
        assert client.post(_URL, json=BODY).status_code == 200
        response = client.post(_URL, json=BODY)
    assert response.status_code == 429
    assert response.json()["detail"]["code"] == "contracts-check-rate-limited"
    assert "Retry-After" in response.headers


def test_a_check_is_counted_not_audited(allowed: MagicMock) -> None:
    """One ok count per check; no audit row is written."""
    with patch("app.contracts_audit.record_contract_audit") as audit:
        assert client.post(_URL, json=BODY).status_code == 200
    audit.assert_not_called()
    assert check_counts() == {"check": {"ok": 1}}


def test_the_route_is_documented() -> None:
    """The OpenAPI document has the route, its request schema and every report media type."""
    operation = app.openapi()["paths"]["/v1/tenants/{tenant_slug}/contracts/check"]["post"]
    assert set(operation["responses"]["200"]["content"]) == {
        "application/json",
        "application/junit+xml",
        "text/markdown",
        "application/sarif+json",
    }
    schema = operation["requestBody"]["content"]["application/json"]["schema"]
    assert {"spec", "exchanges", "input", "source", "profile", "mode", "ignore", "base_path"} <= set(
        schema["properties"]
    )
