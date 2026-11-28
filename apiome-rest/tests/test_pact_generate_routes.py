"""The store and the route of pact generation (PFX-9.2, #7320): tenant isolation, RBAC, failure paths."""

from __future__ import annotations

from typing import Any, Dict, Iterator, List, Optional, Sequence
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pact_generate_support import GOLDEN_DIR, call, load_json

from app.main import app
from app.pact_broker_auth import validate_broker_authentication
from app.pact_capture_store import CaptureNotFoundError
from app.pact_generate import GenerateOptions
from app.pact_generate_spec import SpecView
from app.pact_generate_store import CODE_PROVIDER_UNKNOWN, GenerateError, GenerateRequest, run_generation
from app.pact_publication import CODE_PACT_NOT_FOUND, PactPublicationError, PactRecord

client = TestClient(app)

TENANT = "11111111-1111-4111-8111-111111111111"
SESSION = "22222222-2222-4222-8222-222222222222"
_URL = "/v1/tenants/acme/pact-broker/pacts/generate"
_AUTH = {"tenant_id": TENANT, "user_id": "u", "auth_type": "api_key"}

_SESSION_ROW = {
    "id": SESSION,
    "project": "billing-api",
    "version": "2.7.0",
    "consumer": "Orders UI",
    "consumer_version": "3.4.0",
    "first_call_at": None,
    "last_call_at": None,
    "call_count": 3,
    "refused_count": 1,
    "refused": {"session-full": 1},
    "expires_at": None,
}

CALLS = [
    call(1, "/invoices/1", 200, {"id": 1, "amount": 10, "currency": "EUR"}, template="/invoices/{id}"),
    call(2, "/invoices/2", 200, {"id": 2, "amount": 20, "currency": "EUR"}, template="/invoices/{id}"),
    call(3, "/health", 200, {}, template=None, origin="off-spec"),
]


def spec_document() -> Dict[str, Any]:
    """The mocked spec revision the store fixture renders."""
    return load_json(GOLDEN_DIR / "billing-invoices" / "spec.json")


class _Doc:
    def __init__(self, document: Any) -> None:
        self._document = document

    def json(self) -> Any:
        return self._document


class _FakeDb:
    """Answers the two queries the store runs itself, recording every statement."""

    def __init__(self, bound: Sequence[str] = ("Billing Service",)) -> None:
        self.bound = list(bound)
        self.statements: List[str] = []
        self.params: List[Sequence[Any]] = []

    def execute_query(self, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        self.statements.append(sql)
        self.params.append(params)
        if "FROM apiome.mock_consumer_capture_session s" in sql and "version_id::text" in sql:
            return [{"version_id": "v1", "project_id": "p1"}]
        if "FROM apiome.pacticipant" in sql:
            return [{"name": name} for name in self.bound]
        return []


def _request(**overrides: Any) -> GenerateRequest:
    values: Dict[str, Any] = {
        "session_id": SESSION,
        "provider": None,
        "options": GenerateOptions(),
        "previous": "latest",
    }
    values.update(overrides)
    return GenerateRequest(**values)


def _previous(content: Dict[str, Any]) -> PactRecord:
    return PactRecord(
        consumer_slug="orders-ui",
        consumer_name="Orders UI",
        provider_slug="billing-service",
        provider_name="Billing Service",
        consumer_version="3.3.0",
        sha="0" * 64,
        content=content,
    )


@pytest.fixture
def store() -> Iterator[Dict[str, MagicMock]]:
    spec = load_json(GOLDEN_DIR / "billing-invoices" / "spec.json")
    with (
        patch("app.pact_generate_store.read_session", return_value=dict(_SESSION_ROW)) as read_session,
        patch("app.pact_generate_store.list_calls", side_effect=lambda *a, **k: list(CALLS)) as list_calls,
        patch("app.pact_generate_store.rendered_document", return_value=_Doc(spec)) as rendered,
        patch(
            "app.pact_generate_store.get_latest_pact",
            side_effect=PactPublicationError(CODE_PACT_NOT_FOUND, "no pact between consumer and provider"),
        ) as latest,
        patch("app.pact_generate_store.get_pact") as by_version,
    ):
        yield {
            "read_session": read_session,
            "list_calls": list_calls,
            "rendered": rendered,
            "latest": latest,
            "get_pact": by_version,
        }


# --- the store --------------------------------------------------------------------------------------


def test_the_store_generates_from_the_session_and_reports_everything(store: Dict[str, MagicMock]) -> None:
    db = _FakeDb()
    outcome = run_generation(db, TENANT, _request())
    pact, report = outcome["pact"], outcome["report"]
    assert pact["consumer"] == {"name": "Orders UI"} and pact["provider"] == {"name": "Billing Service"}
    assert pact["metadata"]["apiome"]["generatedFrom"] == {
        "captureSession": SESSION,
        "project": "billing-api",
        "version": "2.7.0",
        "matching": "type",
    }
    assert report["summary"] == {
        "calls": 3,
        "included": 2,
        "excluded": 1,
        "left_out": 0,
        "refused_at_capture": 1,
        "interactions": 1,
        "overrides_applied": 0,
        "overrides_not_applied": 0,
        "left_out_interactions": 0,
    }
    assert report["left_out_interactions"] == []
    usage = report["spec_usage"]
    assert usage["operations_used"] == 1 and usage["operations_total"] == len(SpecView(spec_document()).operations())
    assert 0 < usage["response_fields_used"] <= usage["response_fields_total"]
    assert report["spec_check"]["success"] is True
    assert report["previous"]["compared"] is False and "No previous pact" in report["previous"]["reason"]
    assert len(report["sha"]) == 64 and report["bytes"] > 0


def test_an_interaction_left_out_is_reported_and_leaves_the_pact(store: Dict[str, MagicMock]) -> None:
    name = "GET /invoices/{id} returns 200"
    request = _request(options=GenerateOptions(leave_out=(name, "GET /nowhere returns 200")))
    outcome = run_generation(_FakeDb(), TENANT, request)
    report = outcome["report"]
    # The only interaction is left out: no pact, and the reason says why rather than blaming the spec.
    assert outcome["pact"] is None and "left out" in report["empty_reason"]
    assert report["spec_usage"] is None and report["spec_check"] is None
    assert report["summary"]["left_out"] == 2 and report["summary"]["left_out_interactions"] == 1
    rows = {row["description"]: row for row in report["left_out_interactions"]}
    assert rows[name]["calls"] == 2 and rows[name]["reason"] == "Left out by request."
    assert rows["GET /nowhere returns 200"]["calls"] == 0
    assert "No interaction by this name" in rows["GET /nowhere returns 200"]["reason"]


def test_spec_usage_is_absent_when_the_spec_cannot_be_read(store: Dict[str, MagicMock]) -> None:
    store["rendered"].return_value = None
    assert run_generation(_FakeDb(), TENANT, _request())["report"]["spec_usage"] is None


def test_every_statement_is_bound_to_the_callers_tenant(store: Dict[str, MagicMock]) -> None:
    db = _FakeDb()
    run_generation(db, TENANT, _request())
    for sql, params in zip(db.statements, db.params):
        assert sql.strip().upper().startswith("SELECT")
        assert "tenant_id" in sql and TENANT in params
    assert store["read_session"].call_args.args[1:] == (TENANT, SESSION)
    assert store["list_calls"].call_args.args[1:3] == (TENANT, SESSION)
    assert store["rendered"].call_args.kwargs["tenant_id"] == TENANT
    assert store["latest"].call_args.args[1:] == (TENANT, "Billing Service", "Orders UI")


def test_another_workspaces_session_is_not_found(store: Dict[str, MagicMock]) -> None:
    store["read_session"].side_effect = CaptureNotFoundError("capture-session-not-found", "No capture session.")
    with pytest.raises(CaptureNotFoundError):
        run_generation(_FakeDb(), TENANT, _request())
    store["list_calls"].assert_not_called()


@pytest.mark.parametrize("bound, words", [((), "No pacticipant is bound"), (("A", "B"), "Several pacticipants")])
def test_the_provider_must_be_told_when_the_project_does_not_name_one(
    store: Dict[str, MagicMock], bound: Sequence[str], words: str
) -> None:
    with pytest.raises(GenerateError) as raised:
        run_generation(_FakeDb(bound), TENANT, _request())
    assert raised.value.code == CODE_PROVIDER_UNKNOWN and words in str(raised.value)
    outcome = run_generation(_FakeDb(bound), TENANT, _request(provider="Named"))
    assert outcome["report"]["provider"] == "Named"


def test_a_spec_that_cannot_be_rendered_is_reported_not_assumed(store: Dict[str, MagicMock]) -> None:
    store["rendered"].return_value = None
    report = run_generation(_FakeDb(), TENANT, _request())["report"]
    assert report["spec_reason"] == "The mocked spec revision could not be rendered."
    assert report["spec_check"] == {"verdict": None, "success": None, "failures": [], "reason": report["spec_reason"]}
    store["rendered"].side_effect = RuntimeError("boom")
    assert "RuntimeError" in run_generation(_FakeDb(), TENANT, _request())["report"]["spec_reason"]


def test_the_previous_pact_is_diffed(store: Dict[str, MagicMock]) -> None:
    store["latest"].side_effect = None
    store["latest"].return_value = _previous(
        {
            "interactions": [
                {
                    "request": {"method": "GET", "path": "/invoices/9"},
                    "response": {"status": 200, "body": {"id": 1, "amount": 2, "currency": "EUR", "memo": "x"}},
                }
            ]
        }
    )
    previous = run_generation(_FakeDb(), TENANT, _request())["report"]["previous"]
    assert previous["compared"] is True and previous["consumer_version"] == "3.3.0" and previous["same"] is False
    assert previous["changed"][0]["fields_removed"] == ["$.memo"] and previous["looser"] is True


def test_previous_none_and_a_named_version(store: Dict[str, MagicMock]) -> None:
    assert run_generation(_FakeDb(), TENANT, _request(previous="none"))["report"]["previous"] == {
        "compared": False,
        "reason": "Not asked for.",
    }
    store["get_pact"].return_value = _previous({"interactions": []})
    previous = run_generation(_FakeDb(), TENANT, _request(previous="3.3.0"))["report"]["previous"]
    assert store["get_pact"].call_args.args[1:] == (TENANT, "Billing Service", "Orders UI", "3.3.0")
    assert previous["added"] == ["GET /invoices/{id} returns 200"]


def test_a_session_with_nothing_usable_has_no_pact_and_no_checks(store: Dict[str, MagicMock]) -> None:
    store["list_calls"].side_effect = lambda *a, **k: [CALLS[2]]
    outcome = run_generation(_FakeDb(), TENANT, _request())
    assert outcome["pact"] is None
    assert outcome["report"]["empty_reason"].startswith("Nothing here matches the spec")
    assert outcome["report"]["spec_check"] is None and outcome["report"]["previous"] is None
    assert outcome["report"]["excluded"][0]["call_id"] == "3"


def test_calls_are_read_a_page_at_a_time(store: Dict[str, MagicMock]) -> None:
    pages: List[List[Dict[str, Any]]] = [
        [
            call(i, f"/invoices/{i}", 200, {"id": i, "amount": 1, "currency": "EUR"}, template="/invoices/{id}")
            for i in range(1, 502)
        ],
        [call(600, "/invoices/600", 200, {"id": 600, "amount": 1, "currency": "EUR"}, template="/invoices/{id}")],
    ]
    seen: List[Optional[Sequence[Any]]] = []

    def page(*_args: Any, limit: int, cursor: Any = None) -> List[Dict[str, Any]]:
        seen.append(cursor)
        return pages[len(seen) - 1]

    store["list_calls"].side_effect = page
    report = run_generation(_FakeDb(), TENANT, _request())["report"]
    assert report["summary"]["calls"] == 501 and seen[0] is None and seen[1] is not None


# --- field usage and other protocols (PFX-9.8) ------------------------------------------------------

_USAGE_ROW = {
    "session_id": SESSION,
    "operation": "GET /invoices/{id}",
    "paths": ["$.id"],
    "reports": 3,
    "source": "sdk",
    "last_reported_at": None,
}


def test_fields_read_without_any_report_is_refused(store: Dict[str, MagicMock]) -> None:
    with pytest.raises(GenerateError) as raised:
        run_generation(_FakeDb(), TENANT, _request(options=GenerateOptions(fields="read")))
    assert raised.value.code == "pact-generate-field-usage-unavailable"
    assert "fieldUsage" in str(raised.value)


def test_fields_read_keeps_what_the_reports_say_and_summarises_them(store: Dict[str, MagicMock]) -> None:
    with patch("app.pact_generate_store.list_field_usage", return_value=[dict(_USAGE_ROW)]) as usage:
        outcome = run_generation(_FakeDb(), TENANT, _request(options=GenerateOptions(fields="read")))
    assert usage.call_args.args[1:] == (TENANT, [SESSION])
    report = outcome["report"]
    assert report["fields"] == "read"
    assert report["field_usage"] == {
        "available": True,
        "operations": 1,
        "reports": 3,
        "sources": ["sdk"],
        "unmatched": [],
    }
    assert report["interactions"][0]["fields"] == "read"
    assert outcome["pact"]["interactions"][0]["response"]["body"]["content"] == {"id": 1}
    assert outcome["pact"]["metadata"]["apiome"]["generatedFrom"]["fields"] == "read"


def test_usage_for_an_operation_the_pact_lacks_is_reported_unmatched(store: Dict[str, MagicMock]) -> None:
    row = {**_USAGE_ROW, "operation": "GET /elsewhere"}
    with patch("app.pact_generate_store.list_field_usage", return_value=[row]):
        report = run_generation(_FakeDb(), TENANT, _request())["report"]
    assert report["fields"] == "all"
    assert report["field_usage"]["unmatched"] == ["GET /elsewhere"]


def test_usage_rows_of_several_sessions_are_merged() -> None:
    from app.pact_generate_store import _field_usage, _Loaded

    loaded = _Loaded([], "c", "1", "v", "p", "proj", "1", None, {}, {}, session_ids=["s1", "s2"])
    rows = [
        {**_USAGE_ROW, "session_id": "s1", "paths": ["$.id"]},
        {**_USAGE_ROW, "session_id": "s2", "paths": ["$.amount"], "source": "browser"},
    ]
    with patch("app.pact_generate_store.list_field_usage", return_value=rows):
        usage, summary = _field_usage(MagicMock(), TENANT, loaded)
    assert usage == {"GET /invoices/{id}": frozenset({("id",), ("amount",)})}
    assert summary["reports"] == 6 and summary["sources"] == ["browser", "sdk"]


def test_message_pacts_are_checked_against_the_asyncapi_form(store: Dict[str, MagicMock]) -> None:
    from app.pact_generate_store import _spec_check

    pact = {
        "consumer": {"name": "c"},
        "provider": {"name": "p"},
        "interactions": [
            {
                "type": "Asynchronous/Messages",
                "description": "message invoice-created",
                "contents": {"content": {"id": 1}, "contentType": "application/json", "encoded": False},
                "metadata": {"contentType": "application/json", "channel": "invoice-created"},
            }
        ],
        "metadata": {"pactSpecification": {"version": "4.0"}},
    }
    asyncapi = {
        "asyncapi": "2.6.0",
        "info": {"title": "t", "version": "1"},
        "channels": {
            "invoice-created": {
                "subscribe": {"message": {"payload": {"type": "object", "properties": {"id": {"type": "integer"}}}}}
            }
        },
    }
    checked = _spec_check(pact, None, None, protocols=frozenset({"message"}), asyncapi=asyncapi)
    assert checked["success"] is True
    missing = _spec_check(pact, None, None, protocols=frozenset({"message"}), asyncapi_reason="no model")
    assert missing == {"verdict": None, "success": None, "failures": [], "reason": "no model"}
    replay = _spec_check(pact, spec_document(), None, protocols=frozenset({"grpc"}))
    assert replay["verdict"] is None and "replaying" in replay["reason"]


def test_grpc_calls_read_the_model_and_a_model_that_fails_degrades(store: Dict[str, MagicMock]) -> None:
    grpc_call = {**CALLS[0], "protocol": "grpc", "operation_key": "grpc /a.B/C", "path_template": "/a.B/C"}
    store["list_calls"].side_effect = lambda *a, **k: [grpc_call]
    db = _FakeDb()
    db.load_canonical_api = MagicMock(side_effect=RuntimeError("boom"))  # type: ignore[attr-defined]
    outcome = run_generation(db, TENANT, _request())
    assert outcome["pact"] is None
    assert "descriptors could not be built" in outcome["report"]["excluded"][0]["reason"]


# --- the route --------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _auth() -> Iterator[None]:
    app.dependency_overrides[validate_broker_authentication] = lambda: _AUTH
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def allowed() -> Iterator[MagicMock]:
    with patch("app.pact_generate_routes.enforce_permission", return_value="u") as enforce:
        yield enforce


def _outcome(bytes_: int = 10) -> Dict[str, Any]:
    return {"pact": {"interactions": []}, "report": {"bytes": bytes_}}


def test_the_route_answers_the_pact_and_report_and_needs_both_permissions(allowed: MagicMock) -> None:
    with patch("app.pact_generate_routes.run_generation", return_value=_outcome()) as run:
        response = client.post(
            _URL,
            json={
                "session": SESSION,
                "matching": "spec",
                "previous": "none",
                "overrides": [{"interaction": "POST /invoices", "path": "$.id", "match": "uuid"}],
                "leave_out": ["GET /health returns 200"],
            },
        )
    assert response.status_code == 200, response.text
    assert response.json() == {"pact": {"interactions": []}, "report": {"bytes": 10, "publish_problem": None}}
    assert [c.args[2:] for c in allowed.call_args_list] == [("pacts", "view"), ("versions", "view")]
    request: GenerateRequest = run.call_args.args[2]
    assert run.call_args.args[1] == TENANT
    assert request.options.matching == "spec" and request.previous == "none"
    assert request.options.overrides[0].match == "uuid"
    assert request.options.leave_out == ("GET /health returns 200",)


@pytest.mark.parametrize("denied", ["pacts", "versions"])
def test_the_route_refuses_without_either_permission(allowed: MagicMock, denied: str) -> None:
    def guard(_db: Any, _auth: Any, resource: str, action: str) -> str:
        if resource == denied:
            raise HTTPException(status_code=403, detail="no")
        return "u"

    allowed.side_effect = guard
    with patch("app.pact_generate_routes.run_generation") as run:
        response = client.post(_URL, json={"session": SESSION})
    assert response.status_code == 403
    run.assert_not_called()


def test_fields_read_without_usage_is_refused_with_the_reason(allowed: MagicMock) -> None:
    refusal = GenerateError("pact-generate-field-usage-unavailable", "needs field-usage reports from the SDK")
    with patch("app.pact_generate_routes.run_generation", side_effect=refusal):
        response = client.post(_URL, json={"session": SESSION, "fields": "read"})
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "pact-generate-field-usage-unavailable"
    assert "field-usage reports" in detail["message"]
    assert detail["pointer"] == "/fields"


def test_fields_read_is_passed_to_the_engine(allowed: MagicMock) -> None:
    with patch(
        "app.pact_generate_routes.run_generation", return_value={"pact": None, "report": {"bytes": 0}}
    ) as run:
        response = client.post(_URL, json={"session": SESSION, "fields": "read"})
    assert response.status_code == 200
    assert run.call_args.args[2].options.fields == "read"


@pytest.mark.parametrize(
    "body",
    [
        {"session": SESSION, "dryRun": True},
        {"session": SESSION, "matching": "loose"},
        {"session": SESSION, "leave_out": [""]},
        {"session": SESSION, "leave_out": "GET /a returns 200"},
        {"session": SESSION, "overrides": [{"interaction": "GET /a", "path": "$.a", "match": "fancy"}]},
        {"session": SESSION, "overrides": [{"interaction": "GET /a", "path": "$.a", "match": "type", "extra": 1}]},
        {},
    ],
)
def test_an_invalid_body_is_refused_not_ignored(allowed: MagicMock, body: Dict[str, Any]) -> None:
    assert client.post(_URL, json=body).status_code == 422


def test_store_failures_become_404_and_422(allowed: MagicMock) -> None:
    with patch(
        "app.pact_generate_routes.run_generation",
        side_effect=CaptureNotFoundError("capture-session-not-found", "gone (kept 7 days)"),
    ):
        missing = client.post(_URL, json={"session": SESSION})
    assert missing.status_code == 404 and missing.json()["detail"]["code"] == "capture-session-not-found"
    with patch("app.pact_generate_routes.run_generation", side_effect=GenerateError(CODE_PROVIDER_UNKNOWN, "name it")):
        unknown = client.post(_URL, json={"session": SESSION})
    assert unknown.status_code == 422 and unknown.json()["detail"]["code"] == CODE_PROVIDER_UNKNOWN


def test_a_pact_over_the_publish_limit_says_so(allowed: MagicMock) -> None:
    from app import pact_generate_routes

    with (
        patch.object(pact_generate_routes.settings, "pact_max_bytes", 100),
        patch("app.pact_generate_routes.run_generation", return_value=_outcome(500)),
    ):
        response = client.post(_URL, json={"session": SESSION})
    assert "over the publish limit of 100" in response.json()["report"]["publish_problem"]


def test_generations_are_budgeted(allowed: MagicMock) -> None:
    from app import pact_generate_routes

    with (
        patch.object(pact_generate_routes.settings, "rate_limit_enabled", True),
        patch.object(pact_generate_routes.settings, "pact_check_rate_limit_per_minute", 1),
        patch.object(pact_generate_routes, "_limiter", pact_generate_routes.FixedWindowRateLimiter()),
        patch("app.pact_generate_routes.run_generation", return_value=_outcome()),
    ):
        first = client.post(_URL, json={"session": SESSION})
        second = client.post(_URL, json={"session": SESSION})
    assert first.status_code == 200
    assert second.status_code == 429 and second.json()["detail"]["code"] == "pact-generate-rate-limited"
    assert "Retry-After" in second.headers
