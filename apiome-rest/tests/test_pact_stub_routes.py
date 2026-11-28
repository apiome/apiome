"""``/v1/tenants/{t}/pact-stubs`` — serve pacts as a mock (PFX-9.7, #7325).

The routes with the store stubbed out: permissions are checked first (``pacts:view`` / ``create`` /
``delete``), each refusal path answers its code, the tenant is the credential's and never the URL's,
and a saved stub is answered with its report. ``tests/test_pact_stub_db.py`` runs the store against a
migrated database.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Iterator, get_args
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.main import app
from app.pact_capture_store import CaptureNotFoundError
from app.pact_recording_store import MockVersion
from app.pact_stub import FALLBACKS, StubSource
from app.pact_stub_routes import Fallback
from app.pact_stub_store import StubNotFoundError
from app.pacticipant import PacticipantRecord, PacticipantValidationError
from app.permissions import Action

TENANT = "11111111-1111-4111-8111-111111111111"
_AUTH = {"tenant_id": TENANT, "user_id": None, "auth_method": "api_key", "tenant_slug": "acme"}
PROVIDER = PacticipantRecord(id="p-1", tenant_id=TENANT, slug="billing-service", name="Billing Service")
MOCK = MockVersion("v-1", "pr-1", "billing-api", "2.7.0")
NOW = datetime(2026, 11, 28, tzinfo=timezone.utc)
_URL = "/v1/tenants/other-workspace/pact-stubs/billing-service/main"
REPORT = {"pacts": [], "interactions": [], "skipped": [], "notes": [], "scenarios": []}

client = TestClient(app, raise_server_exceptions=False)


def _stored(**overrides: Any) -> Dict[str, Any]:
    return {
        "id": "s-1",
        "provider": "Billing Service",
        "provider_slug": "billing-service",
        "name": "main",
        "sources": [{"kind": "main"}],
        "source_tokens": ["main"],
        "source_labels": ["All consumers · latest on main"],
        "fallback": "spec",
        "fallback_mock": {"project": "billing-api", "version": "2.7.0"},
        "path": "/acme/~pacts/billing-service/main",
        "url": "http://mock.test/acme/~pacts/billing-service/main",
        "created_at": NOW,
        "updated_at": NOW,
        "updated_by_label": "ci",
        **overrides,
    }


@pytest.fixture(autouse=True)
def _auth() -> Iterator[None]:
    app.dependency_overrides[validate_authentication] = lambda: _AUTH
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def store() -> Iterator[Dict[str, MagicMock]]:
    with (
        patch("app.pact_stub_routes.enforce_permission", return_value="u") as enforce,
        patch("app.pact_stub_routes.get_pacticipant", return_value=PROVIDER) as provider,
        patch("app.pact_stub_routes.mock_version", return_value=MOCK) as mock,
        patch("app.pact_stub_routes.save_stub", return_value=(_stored(), True)) as save,
        patch("app.pact_stub_routes.read_stub", return_value=_stored()) as read,
        patch("app.pact_stub_routes.list_stubs", return_value=[_stored()]) as listed,
        patch("app.pact_stub_routes.delete_stub") as delete,
        patch("app.pact_stub_routes.stub_report", return_value=REPORT) as report,
    ):
        yield {
            "enforce": enforce,
            "provider": provider,
            "mock": mock,
            "save": save,
            "read": read,
            "list": listed,
            "delete": delete,
            "report": report,
        }


def _refused(*_: Any, **__: Any) -> None:
    raise HTTPException(status_code=403, detail="Missing permission")


BODY = {
    "sources": [{"kind": "main"}],
    "fallback": "spec",
    "fallback_mock": {"project": "billing-api", "version": "2.7.0"},
}


def test_the_fallback_type_names_every_fallback() -> None:
    assert get_args(Fallback) == FALLBACKS


@pytest.mark.parametrize(
    ("method", "url", "action"),
    [
        ("GET", "/v1/tenants/acme/pact-stubs", Action.VIEW),
        ("GET", _URL, Action.VIEW),
        ("PUT", _URL, Action.CREATE),
        ("DELETE", _URL, Action.DELETE),
    ],
)
def test_each_route_checks_its_permission_before_anything_else(method: str, url: str, action: Action) -> None:
    with (
        patch("app.pact_stub_routes.enforce_permission", side_effect=_refused) as enforce,
        patch("app.pact_stub_routes.get_pacticipant") as provider,
        patch("app.pact_stub_routes.save_stub") as save,
        patch("app.pact_stub_routes.delete_stub") as delete,
    ):
        assert client.request(method, url, json=BODY if method == "PUT" else None).status_code == 403
    assert enforce.call_args.args[3] == action
    provider.assert_not_called()
    save.assert_not_called()
    delete.assert_not_called()


def test_save_creates_a_stub_in_the_credentials_tenant(store: Dict[str, MagicMock]) -> None:
    answer = client.put(_URL, json=BODY)
    assert answer.status_code == 200
    body = answer.json()
    assert body["created"] is True and body["report"] == REPORT
    assert body["url"].endswith("/acme/~pacts/billing-service/main")
    assert store["provider"].call_args.args[1:] == (TENANT, "billing-service")
    assert store["mock"].call_args.args[1:] == (TENANT, "billing-api", "2.7.0")
    args = store["save"].call_args.args
    assert args[1:7] == (TENANT, PROVIDER, "main", [StubSource("main")], "spec", MOCK)


def test_save_without_a_spec_mock_is_refused(store: Dict[str, MagicMock]) -> None:
    answer = client.put(_URL, json={"sources": [{"kind": "main"}]})
    assert answer.status_code == 422
    assert answer.json()["detail"]["code"] == "pact-stub-fallback-mock-required"
    store["save"].assert_not_called()
    assert client.put(_URL, json={"sources": [{"kind": "main"}], "fallback": "not-implemented"}).status_code == 200


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({**BODY, "sources": [{"kind": "version", "consumer": "Orders UI"}]}, "pact-stub-source-invalid"),
        ({**BODY, "sources": [{"kind": "main"}, {"kind": "main"}]}, "pact-stub-source-invalid"),
        ({**BODY, "sources": [{"kind": "main", "environment": "prod"}]}, "pact-stub-source-invalid"),
    ],
)
def test_a_bad_source_is_refused_with_its_number(store: Dict[str, MagicMock], body: Dict[str, Any], code: str) -> None:
    answer = client.put(_URL, json=body)
    assert answer.status_code == 422
    assert answer.json()["detail"]["code"] == code
    assert answer.json()["detail"]["message"].startswith("Source ")
    store["save"].assert_not_called()


@pytest.mark.parametrize(
    "body",
    [
        {**BODY, "sources": []},
        {**BODY, "sources": [{"kind": "main"}] * 11},
        {**BODY, "sources": [{"kind": "tag"}]},
        {**BODY, "fallback": "proxy"},
        {**BODY, "extra": 1},
    ],
)
def test_a_body_outside_the_schema_is_refused(store: Dict[str, MagicMock], body: Dict[str, Any]) -> None:
    assert client.put(_URL, json=body).status_code == 422
    store["save"].assert_not_called()


def test_a_bad_name_is_refused(store: Dict[str, MagicMock]) -> None:
    answer = client.put("/v1/tenants/acme/pact-stubs/billing-service/Main_Branch", json=BODY)
    assert answer.status_code == 422
    assert answer.json()["detail"]["code"] == "pact-stub-name-invalid"


def test_an_unknown_provider_or_mock_is_a_404(store: Dict[str, MagicMock]) -> None:
    store["provider"].side_effect = PacticipantValidationError("pacticipant-not-found", "No pacticipant 'x'.")
    assert client.put(_URL, json=BODY).status_code == 404
    assert client.get(_URL).status_code == 404
    store["provider"].side_effect = None
    store["mock"].side_effect = CaptureNotFoundError("capture-version-not-found", "No version.")
    answer = client.put(_URL, json=BODY)
    assert answer.status_code == 404
    assert answer.json()["detail"]["code"] == "capture-version-not-found"
    store["save"].assert_not_called()


def test_read_answers_the_stub_and_its_report(store: Dict[str, MagicMock]) -> None:
    answer = client.get(_URL)
    assert answer.status_code == 200
    assert answer.json()["report"] == REPORT
    assert store["read"].call_args.args[1:] == (TENANT, "p-1", "main")
    assert store["report"].call_args.args[2] == [StubSource("main")]
    store["read"].side_effect = StubNotFoundError("No stub 'main'.")
    missing = client.get(_URL)
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "pact-stub-not-found"


def test_list_narrows_to_a_provider(store: Dict[str, MagicMock]) -> None:
    assert client.get("/v1/tenants/acme/pact-stubs").json()["stubs"][0]["name"] == "main"
    assert store["list"].call_args.args[1:] == (TENANT, None)
    client.get("/v1/tenants/acme/pact-stubs", params={"provider": "Billing Service"})
    assert store["list"].call_args.args[1:] == (TENANT, "p-1")


def test_delete_answers_204_or_404(store: Dict[str, MagicMock]) -> None:
    assert client.delete(_URL).status_code == 204
    assert store["delete"].call_args.args[1:4] == (TENANT, PROVIDER, "main")
    store["delete"].side_effect = StubNotFoundError("No stub 'main'.")
    assert client.delete(_URL).status_code == 404


def test_without_a_tenant_the_routes_refuse(store: Dict[str, MagicMock]) -> None:
    app.dependency_overrides[validate_authentication] = lambda: {"tenant_id": None}
    assert client.get(_URL).status_code == 403
    assert client.put(_URL, json=BODY).status_code == 403
