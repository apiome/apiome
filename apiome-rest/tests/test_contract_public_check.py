"""``POST /v1/browse/…/versions/{v}/check`` — SCT-7.5 (#7416).

The route runs over HTTP with the public lookup and the rendered document faked. Asserted: only a
published, public version answers, the project's switch is honoured, the anonymous document is the
one checked, every abuse limit refuses (address, project, body, batch, depth, time), and the answer
carries nothing but the exchange's own result.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, Iterator, Optional
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app import contract_public_check_routes
from app.bounded_validation import ValidationBudget, ValidationBudgetError, bounded_validation
from app.config import settings
from app.contracts_limits import check_counts, reset_contract_check_state
from app.database import Database
from app.main import app
from app.rendered_documents import KIND_OPENAPI
from app.schema_instance_validation import validate_json_instance

client = TestClient(app)

URL = "/v1/browse/tenants/acme/projects/pets/versions/1.0.0/check"

#: A pattern whose matching blows up on a long text that almost matches.
BACKTRACKING = r"^(\w|\w\w|[a-z]+)+\1$"

DOCUMENT: Dict[str, Any] = {
    "openapi": "3.1.0",
    "info": {"title": "Pets", "version": "1"},
    "paths": {
        "/pets": {
            "post": {
                "operationId": "addPet",
                "requestBody": {
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "required": ["name"],
                                "properties": {
                                    "name": {"type": "string"},
                                    "slug": {"type": "string", "pattern": BACKTRACKING},
                                },
                            }
                        }
                    }
                },
                "responses": {"201": {"description": "created"}},
            }
        }
    },
}

ROW: Dict[str, Any] = {
    "id": "project-id",
    "tenant_id": "tenant-id",
    "version_record_id": "revision-id",
    "project_slug": "pets",
    "version_label": "1.0.0",
    "public_payload_check": True,
    "source_format": "openapi",
}

#: The published document with named schemas; the second one has nothing to call.
SCHEMAS: Dict[str, Any] = {
    "Pet": {
        "type": "object",
        "required": ["name"],
        "properties": {"name": {"type": "string"}, "slug": {"type": "string", "pattern": BACKTRACKING}},
    }
}
TYPES_ONLY: Dict[str, Any] = {
    "openapi": "3.1.0",
    "info": {"title": "T", "version": "1"},
    "components": {"schemas": SCHEMAS},
}


def exchange(body: Any) -> Dict[str, Any]:
    """A request body for ``addPet``."""
    return {
        "exchange": {
            "operation": {"method": "POST", "path": "/pets"},
            "request": {
                "method": "POST",
                "path": "/pets",
                "headers": [{"name": "Content-Type", "value": "application/json"}],
                "body": {"contentType": "application/json", "json": body},
            },
        }
    }


def payload(json_body: Any, schema: str = "Pet", **extra: Any) -> Dict[str, Any]:
    """A request body for one payload against a schema."""
    return {"payload": {"schema": schema, "body": {"json": json_body}, **extra}}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Budgets and counts start empty; rate limiting is on."""
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_public_per_minute", 100_000)
    reset_contract_check_state()
    yield
    reset_contract_check_state()


@pytest.fixture
def lookup() -> Iterator[MagicMock]:
    """The public lookup answers :data:`ROW`; the published document is :data:`DOCUMENT`."""
    rendered = MagicMock()
    rendered.json.return_value = DOCUMENT
    database = MagicMock()
    database.get_public_version_source_projection.return_value = dict(ROW)
    with (
        patch.object(contract_public_check_routes, "db", database),
        patch("app.contract_public_check.rendered_document", return_value=rendered) as render,
    ):
        database.render = render
        yield database


def code_of(response: Any) -> str:
    """The stable code of a refusal."""
    return response.json()["detail"]["code"]


def test_report_holds_the_findings_and_nothing_internal(lookup: MagicMock) -> None:
    """No credential needed; the entry has the findings; ids, coverage and summary are left out."""
    response = client.post(URL, json=exchange({"name": 7}))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    report = response.json()
    assert report["verdict"] == "failed"
    assert [finding["code"] for finding in report["exchanges"][0]["findings"]] == ["request.body.schema"]
    assert set(report) == {"format", "spec", "profile", "mode", "verdict", "exchanges"}
    assert report["spec"] == {
        "ref": "project/pets/1.0.0",
        "kind": "project",
        "tenantSlug": "acme",
        "artifactSlug": "pets",
        "versionLabel": "1.0.0",
    }
    for internal in ("project-id", "tenant-id", "revision-id"):
        assert internal not in response.text
    assert client.post(URL, json=exchange({"name": "Rex"})).json()["verdict"] == "passed"
    assert check_counts() == {"public-check": {"ok": 2}}


def test_reads_the_anonymous_document(lookup: MagicMock) -> None:
    """The document is the public one (no ``x-private`` operations), of the resolved revision."""
    client.post(URL, json=exchange({"name": "Rex"}))
    lookup.get_public_version_source_projection.assert_called_once_with("acme", "pets", "1.0.0")
    assert lookup.render.call_args.args == ("revision-id", KIND_OPENAPI)
    assert lookup.render.call_args.kwargs["tenant_id"] == "tenant-id"


def test_hidden_versions_are_one_404_and_never_rendered(lookup: MagicMock) -> None:
    """Private, draft, deleted and unknown versions all look the same, even with a bad body."""
    lookup.get_public_version_source_projection.return_value = None
    good = client.post(URL, json=exchange({"name": "Rex"}))
    bad = client.post(URL, content=b"not json")
    assert good.status_code == bad.status_code == 404
    assert good.json()["detail"] == bad.json()["detail"]
    assert code_of(good) == "contracts-check-reference-not-found"
    lookup.render.assert_not_called()


def test_the_public_lookup_is_gated() -> None:
    """The lookup itself only matches published, public, undeleted rows and reads the switch."""
    database = Database.__new__(Database)
    with patch.object(Database, "execute_query", return_value=[]) as query:
        assert database.get_public_version_source_projection("acme", "pets", "1.0.0") is None
    sql = query.call_args.args[0]
    for gate in (
        "v.published IS TRUE",
        "v.visibility = 'public'",
        "v.deleted_at IS NULL",
        "p.deleted_at IS NULL",
        "t.deleted_at IS NULL",
        "p.public_payload_check",
    ):
        assert gate in sql


@pytest.mark.parametrize("switch", [False, None])
def test_the_switch_is_honoured(lookup: MagicMock, switch: Optional[bool]) -> None:
    """Off (or not known to be on) is 403, before anything is rendered."""
    lookup.get_public_version_source_projection.return_value = {**ROW, "public_payload_check": switch}
    response = client.post(URL, json=exchange({"name": "Rex"}))
    assert response.status_code == 403
    assert code_of(response) == "contracts-public-check-disabled"
    lookup.render.assert_not_called()


def test_each_address_has_a_budget(lookup: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    """Over the address's budget is 429 with ``Retry-After``; a forged forwarded address does not help."""
    monkeypatch.setattr(settings, "contracts_public_check_rate_limit_per_minute", 2)
    for _ in range(2):
        assert client.post(URL, json=exchange({"name": "Rex"})).status_code == 200
    response = client.post(URL, json=exchange({"name": "Rex"}), headers={"X-Forwarded-For": "203.0.113.9"})
    assert response.status_code == 429
    assert code_of(response) == "contracts-check-rate-limited"
    assert int(response.headers["retry-after"]) >= 1
    assert response.headers["access-control-expose-headers"] == "Retry-After"
    assert lookup.get_public_version_source_projection.call_count == 2


def test_each_project_has_a_budget(lookup: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    """Many addresses share the project's budget; another project is not affected."""
    monkeypatch.setattr(settings, "contracts_public_check_project_rate_limit_per_minute", 1)
    assert client.post(URL, json=exchange({"name": "Rex"})).status_code == 200
    assert code_of(client.post(URL, json=exchange({"name": "Rex"}))) == "contracts-check-rate-limited"
    lookup.get_public_version_source_projection.return_value = {**ROW, "id": "other-project"}
    assert client.post(URL, json=exchange({"name": "Rex"})).status_code == 200


def test_large_bodies_are_refused_before_the_lookup(lookup: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    """The public body limit is smaller than the members' and applies to a streamed body too."""
    assert settings.contracts_public_check_max_bytes < settings.contracts_check_max_bytes
    monkeypatch.setattr(settings, "contracts_public_check_max_bytes", 200)
    declared = client.post(URL, json=exchange({"name": "x" * 400}))
    streamed = client.post(URL, content=iter([b"x" * 150, b"x" * 150]))
    assert declared.status_code == streamed.status_code == 413
    assert code_of(declared) == code_of(streamed) == "contracts-check-too-large"
    lookup.get_public_version_source_projection.assert_not_called()
    assert check_counts() == {"public-check": {"too-large": 2}}


@pytest.mark.parametrize(
    "body",
    [
        [exchange({})["exchange"]],
        {"exchanges": [exchange({})["exchange"]]},
        {**exchange({}), "spec": "project/other/1.0.0"},
        {**exchange({}), "spec_document": {"name": "a", "content": "b"}},
        {**exchange({}), "ignore": [{"code": "request.body.schema", "reason": "x"}]},
        {"input": "curl https://example.com", "source": "curl"},
        {"exchange": {"format": "apiome.contract.exchange/v1", "exchanges": [exchange({})["exchange"]] * 2}},
        {"exchange": {"log": {"entries": []}}},
        {"exchange": {}},
    ],
)
def test_one_exchange_only(lookup: MagicMock, body: Any) -> None:
    """No batch, other spec, upload, ignore rules or raw text."""
    response = client.post(URL, json=body)
    assert response.status_code == 422, response.text
    assert code_of(response) in {"contracts-check-request-invalid", "contracts-check-input-unreadable"}


def test_deep_nesting_is_a_422(lookup: MagicMock) -> None:
    """A nesting bomb is refused, not a 500."""
    nested = b"[" * 60_000 + b"]" * 60_000
    payload = json.dumps(exchange("@@")).encode().replace(b'"@@"', nested)
    assert client.post(URL, content=payload).status_code == 422
    assert client.post(URL, content=b"\xff\xfe").status_code == 422


def test_a_backtracking_pattern_is_refused_in_time(lookup: MagicMock) -> None:
    """A payload that makes a published pattern backtrack is stopped, and nothing is answered in part."""
    started = time.monotonic()
    response = client.post(URL, json=exchange({"name": "Rex", "slug": "a" * 5_000 + "!"}))
    assert time.monotonic() - started < 10
    assert response.status_code == 413
    assert code_of(response) == "contracts-check-over-time-budget"


def test_out_of_time_is_refused_whole(lookup: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    """When the budget runs out inside the schema validation the answer is 413, not ``unchecked``."""
    monkeypatch.setattr(settings, "contracts_public_check_time_budget_seconds", 1e-9)
    response = client.post(URL, json=exchange({"name": "Rex"}))
    assert response.status_code == 413
    assert code_of(response) == "contracts-check-over-time-budget"


def test_a_version_without_operations_is_unreadable(lookup: MagicMock) -> None:
    """Nothing to check against is 422."""
    lookup.render.return_value.json.return_value = {"openapi": "3.1.0", "paths": {}}
    assert code_of(client.post(URL, json=exchange({}))) == "contracts-check-spec-unreadable"


# --- a payload against a schema (SCT-9.11) -------------------------------------------------------


@pytest.mark.parametrize("document", [{**DOCUMENT, "components": {"schemas": SCHEMAS}}, TYPES_ONLY])
def test_a_payload_is_checked_against_a_published_schema(lookup: MagicMock, document: Dict[str, Any]) -> None:
    """By name or pointer, with or without operations; the report is the exchange's, and has no id."""
    lookup.render.return_value.json.return_value = document
    response = client.post(URL, json=payload({"name": 7}))
    assert response.status_code == 200, response.text
    report = response.json()
    assert set(report) == {"format", "spec", "profile", "mode", "verdict", "exchanges"}
    assert (report["verdict"], report["profile"], report["mode"]) == ("failed", "balanced", "provider")
    [entry] = report["exchanges"]
    assert entry["kind"] == "schema" and entry["target"] == {"name": "Pet", "pointer": "/components/schemas/Pet"}
    assert [(f["code"], f["exchangePointer"]) for f in entry["findings"]] == [("payload.schema", "/name")]
    assert "revision-id" not in response.text and "tenant-id" not in response.text
    by_pointer = client.post(URL, json=payload({"name": "Rex"}, "/components/schemas/Pet"))
    assert by_pointer.json()["verdict"] == "passed"
    assert lookup.render.call_args.args[1] == KIND_OPENAPI
    assert check_counts() == {"public-check": {"ok": 2}}


def test_an_unknown_public_schema_fails_and_a_body_that_is_not_json_is_unchecked(lookup: MagicMock) -> None:
    lookup.render.return_value.json.return_value = TYPES_ONLY
    unknown = client.post(URL, json=payload({}, "Pat")).json()["exchanges"][0]
    assert unknown["verdict"] == "failed" and unknown["findings"][0]["code"] == "payload.target"
    text = client.post(URL, json={"payload": {"schema": "Pet", "body": {"text": "<pet/>"}}})
    assert text.json()["verdict"] == "unchecked"


def test_a_version_of_another_format_takes_no_payload(lookup: MagicMock) -> None:
    """Its document can drop what the author wrote, so nothing may read as passed there."""
    lookup.render.return_value.json.return_value = TYPES_ONLY
    lookup.get_public_version_source_projection.return_value = {**ROW, "source_format": "avro"}
    response = client.post(URL, json=payload({"name": "Rex"}))
    assert response.status_code == 422 and code_of(response) == "contracts-check-spec-unreadable"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {**exchange({}), **payload({})},
        {"payload": [payload({})["payload"]]},
        {"payloads": [payload({})["payload"]]},
        {"payload": {"schema": "Pet"}},
        {"payload": {"body": {"json": {}}}},
        {**payload({}), "ignore": [{"code": "payload.schema", "reason": "x"}]},
        {**payload({}), "profile": "lenient"},
    ],
)
def test_one_payload_only(lookup: MagicMock, body: Any) -> None:
    """No batch, options or second input."""
    response = client.post(URL, json=body)
    assert response.status_code == 422, response.text
    assert code_of(response) in {"contracts-check-request-invalid", "contracts-check-input-unreadable"}


@pytest.mark.parametrize("switch", [False, None])
def test_the_switch_covers_payloads(lookup: MagicMock, switch: Optional[bool]) -> None:
    lookup.get_public_version_source_projection.return_value = {**ROW, "public_payload_check": switch}
    assert code_of(client.post(URL, json=payload({}))) == "contracts-public-check-disabled"
    lookup.render.assert_not_called()


def test_payloads_and_exchanges_spend_the_same_budgets(lookup: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    """The address's and the project's budgets, and the body limit, hold for payloads."""
    lookup.render.return_value.json.return_value = {**DOCUMENT, "components": {"schemas": SCHEMAS}}
    monkeypatch.setattr(settings, "contracts_public_check_rate_limit_per_minute", 2)
    assert client.post(URL, json=exchange({"name": "Rex"})).status_code == 200
    assert client.post(URL, json=payload({"name": "Rex"})).status_code == 200
    limited = client.post(URL, json=payload({"name": "Rex"}))
    assert code_of(limited) == "contracts-check-rate-limited" and int(limited.headers["retry-after"]) >= 1

    reset_contract_check_state()
    monkeypatch.setattr(settings, "contracts_public_check_rate_limit_per_minute", 100)
    monkeypatch.setattr(settings, "contracts_public_check_project_rate_limit_per_minute", 1)
    assert client.post(URL, json=payload({"name": "Rex"})).status_code == 200
    assert code_of(client.post(URL, json=payload({"name": "Rex"}))) == "contracts-check-rate-limited"
    assert code_of(client.post(URL, json=exchange({"name": "Rex"}))) == "contracts-check-rate-limited"

    monkeypatch.setattr(settings, "contracts_public_check_max_bytes", 100)
    assert code_of(client.post(URL, json=payload({"name": "x" * 200}))) == "contracts-check-too-large"


def test_a_payload_has_the_time_budget(lookup: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    """A backtracking pattern, reading the schemas and a nesting bomb are all bounded."""
    lookup.render.return_value.json.return_value = TYPES_ONLY
    started = time.monotonic()
    response = client.post(URL, json=payload({"name": "Rex", "slug": "a" * 5_000 + "!"}))
    assert time.monotonic() - started < 10
    assert response.status_code == 413 and code_of(response) == "contracts-check-over-time-budget"
    nested = "[" * 60_000 + "]" * 60_000
    assert client.post(URL, json={"payload": {"schema": "Pet", "body": {"text": nested}}}).status_code in (200, 422)
    monkeypatch.setattr(settings, "contracts_public_check_time_budget_seconds", 1e-9)
    assert code_of(client.post(URL, json=payload({"name": "Rex"}))) == "contracts-check-over-time-budget"


# --- bounded validation -----------------------------------------------------------------------


def test_bounded_validation_agrees_with_the_usual_validator() -> None:
    """The bounded keywords find what ``jsonschema`` finds."""
    cases = [
        ({"type": "string", "pattern": "^a+$"}, ["aaa", "b"]),
        ({"uniqueItems": True}, [[1, 2], [1, 1.0], [1, True], [{"a": 1, "b": 2}, {"b": 2, "a": 1}], ["1", 1]]),
        (
            {"patternProperties": {"^x-": {"type": "integer"}}, "additionalProperties": False},
            [{"x-a": 1}, {"x-a": "1"}, {"y": 1}],
        ),
        ({"oneOf": [{"type": "integer"}, {"type": "number"}], "minimum": 2}, [1, 1.5, 3.5]),
    ]
    for schema, instances in cases:
        for instance in instances:
            usual = validate_json_instance(schema, instance)
            with bounded_validation(5) as budget:
                bounded = validate_json_instance(schema, instance)
            assert bounded.findings == usual.findings, (schema, instance)
            assert not budget.expired


def test_one_match_has_a_timeout() -> None:
    """A pattern that backtracks is stopped and marks the budget expired."""
    budget = ValidationBudget(30)
    started = time.monotonic()
    with pytest.raises(ValidationBudgetError):
        budget.search(BACKTRACKING, "a" * 5_000 + "!")
    assert time.monotonic() - started < 5
    assert budget.expired


def test_mixed_unique_items_are_linear() -> None:
    """A long list of types that do not sort together is compared in time."""
    items = [value for number in range(20_000) for value in (number, str(number))]
    with bounded_validation(10) as budget:
        assert validate_json_instance({"uniqueItems": True}, items).valid
    assert not budget.expired


def test_the_budget_ends_with_the_block() -> None:
    """Outside the block validation is unbounded again."""
    with bounded_validation(1e-9):
        with pytest.raises(ValidationBudgetError):
            validate_json_instance({"type": "string"}, "a")
    assert validate_json_instance({"type": "string"}, "a").valid
