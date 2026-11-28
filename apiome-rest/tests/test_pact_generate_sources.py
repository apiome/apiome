"""More sources for pact generation (PFX-9.5, #7323): past traffic and operations × mock scenarios.

Covers the pure scenario resolver (every reason a pair is disabled), the synthetic calls it builds,
the store for both sources (tenant-bound SQL, truncation said, the same report shape as a session),
and the three routes (RBAC, tenant isolation, every refusal).
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Sequence
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pact_generate_support import GOLDEN_DIR, call, load_json

from app.main import app
from app.pact_broker_auth import validate_broker_authentication
from app.pact_capture_store import CaptureNotFoundError
from app.pact_generate import GenerateOptions, generate_pact
from app.pact_generate_scenarios import (
    BUILTIN_SCENARIOS,
    DEFAULT_SCENARIO,
    example_value,
    pattern_example,
    resolve_cell,
    scenario_calls,
    scenario_definitions,
    scenario_matrix,
)
from app.pact_generate_sources_store import (
    CALLER_NONE,
    MAX_TRAFFIC_CALLS,
    TrafficFilter,
    traffic_calls,
    traffic_summary,
)
from app.pact_generate_spec import SpecView
from app.pact_generate_store import (
    CODE_SCENARIOS_SPEC_UNAVAILABLE,
    GenerateError,
    GenerateRequest,
    ScenarioSource,
    TrafficSource,
    run_generation,
)
from app.pact_publication import CODE_PACT_NOT_FOUND, PactPublicationError

client = TestClient(app)

TENANT = "11111111-1111-4111-8111-111111111111"
VERSION_ID = "33333333-3333-4333-8333-333333333333"
KEY = "44444444-4444-4444-8444-444444444444"
_AUTH = {"tenant_id": TENANT, "user_id": "u", "auth_type": "api_key"}
_GENERATE = "/v1/tenants/acme/pact-broker/pacts/generate"
_TRAFFIC = "/v1/tenants/acme/pact-broker/pacts/generate/traffic"
_SCENARIOS = "/v1/tenants/acme/pact-broker/pacts/generate/scenarios"

#: Stored scenarios covering every way a pair can be served or disabled.
SETTINGS: Dict[str, Any] = {
    "scenarios": {
        "validation-error": {
            "description": "Every create is refused.",
            "operations": {"POST /invoices": {"responses": [{"status": 400, "body": {"error": "bad"}}]}},
        },
        "busy": {
            "operations": {
                "GET /invoices/{id}": {
                    "responses": [
                        {"status": 200, "body": {"id": 1, "amount": 5, "currency": "EUR"}},
                        {"status": 404, "body": {"error": "gone"}},
                    ]
                },
                "GET /invoices": {"rules": [{"when": {"query": {"page": {"equals": "2"}}}, "responses": []}]},
                "GET /customers/{id}": {"responses": [{"status": 200, "body": {"name": "{{ request.path.id }}"}}]},
                "GET /orders/{orderId}": {"responses": [{"status": 418, "body": {}, "offSpec": True}]},
                "GET /reports/{name}": {"responses": [{"status": 409, "body": {}}]},
                "DELETE /invoices/{id}": {"status": 204},
            }
        },
    }
}


def spec() -> SpecView:
    """The billing spec the PFX-9.2 goldens use."""
    return SpecView(load_json(GOLDEN_DIR / "billing-invoices" / "spec.json"))


def _definitions() -> Dict[str, Dict[str, Any]]:
    return scenario_definitions(SETTINGS)[0]


# --- the resolver ----------------------------------------------------------------------------------


def test_the_built_ins_come_first_and_a_stored_definition_replaces_one_in_place() -> None:
    settings = {"scenarios": {"not-found": {"operations": {}}, "busy": {"operations": {}}}}
    definitions, problem = scenario_definitions(settings)
    assert list(definitions) == [*BUILTIN_SCENARIOS, "busy"] and problem is None
    assert definitions["not-found"] == {"operations": {}}


def test_unreadable_stored_scenarios_are_said_not_hidden() -> None:
    assert "could not be read" in str(scenario_definitions("{not json")[1])
    definitions, problem = scenario_definitions({"scenarios": {"ok": {}, "broken": "text"}})
    assert "ok" in definitions and "broken" not in definitions and "broken" in str(problem)


def test_the_default_answers_with_the_lowest_success_and_a_body_built_from_the_schema() -> None:
    cell = resolve_cell(spec(), _definitions(), "GET", "/invoices/{id}", DEFAULT_SCENARIO)
    assert cell.servable and cell.answer is not None
    assert cell.answer.status == 200 and cell.answer.media_type == "application/json"
    body = cell.answer.body
    assert body["id"] == 0 and body["currency"] == "EUR" and body["uid"].count("-") == 4
    assert body["lines"] == [{"sku": "SKU-0", "qty": 0}]  # the spec's pattern ^SKU-\d+$
    created = resolve_cell(spec(), _definitions(), "POST", "/invoices", DEFAULT_SCENARIO).answer
    assert created is not None and created.status == 201


def test_a_body_less_success_has_no_body() -> None:
    answer = resolve_cell(spec(), _definitions(), "DELETE", "/invoices/{id}", DEFAULT_SCENARIO).answer
    assert answer is not None and answer.status == 204 and answer.body is None and answer.media_type is None


def _loose_errors() -> SpecView:
    """The billing spec with an error schema the built-in bodies fit."""
    document = load_json(GOLDEN_DIR / "billing-invoices" / "spec.json")
    document["components"]["schemas"]["Error"] = {"type": "object"}
    return SpecView(document)


def test_a_wildcard_built_in_serves_only_where_the_spec_declares_its_status() -> None:
    served = resolve_cell(_loose_errors(), _definitions(), "GET", "/invoices/{id}", "not-found")
    assert served.servable and served.answer is not None and served.answer.status == 404
    assert served.answer.body == {"error": {"code": "not_found", "message": "Simulated not-found."}}
    disabled = resolve_cell(spec(), _definitions(), "GET", "/invoices", "not-found")
    assert not disabled.servable and "declares no 404 response for GET /invoices" in str(disabled.reason)
    assert "declares no 500" in str(resolve_cell(spec(), _definitions(), "GET", "/invoices", "server-error").reason)


@pytest.mark.parametrize(
    ("method", "template", "scenario", "expected"),
    [
        ("GET", "/invoices/{id}", "validation-error", "does not change GET /invoices/{id}"),
        ("GET", "/invoices/{id}", "slow", "only adds latency"),
        ("GET", "/invoices", "busy", "by rules over the request"),
        ("GET", "/customers/{id}", "busy", "is a template rendered from each request"),
        ("GET", "/orders/{orderId}", "busy", "marked off-spec"),
        ("GET", "/reports/{name}", "busy", "declares no 409 response"),
        ("GET", "/invoices/{id}", "nope", "no scenario named nope"),
        ("GET", "/invoices/{id}", "not-found", "does not fit the spec's 404 schema"),
    ],
)
def test_every_pair_the_mock_cannot_serve_says_why(method: str, template: str, scenario: str, expected: str) -> None:
    cell = resolve_cell(spec(), _definitions(), method, template, scenario)
    assert not cell.servable and cell.answer is None and expected in str(cell.reason)
    assert cell.as_dict()["reason"] == cell.reason and cell.as_dict()["servable"] is False


def test_a_sequence_uses_its_first_answer_and_says_so() -> None:
    cell = resolve_cell(spec(), _definitions(), "GET", "/invoices/{id}", "busy")
    assert cell.answer is not None and cell.answer.status == 200
    assert "sequence of 2 responses; the first (200) is used" in str(cell.answer.note)


def test_a_status_pin_answers_that_status_from_the_spec() -> None:
    cell = resolve_cell(spec(), _definitions(), "DELETE", "/invoices/{id}", "busy")
    assert cell.answer is not None and cell.answer.status == 204 and cell.answer.body is None


def test_an_operation_without_a_success_response_has_no_default() -> None:
    document = {"openapi": "3.0.3", "paths": {"/a": {"get": {"responses": {"404": {"description": "x"}}}}}}
    cell = resolve_cell(SpecView(document), _definitions(), "GET", "/a", DEFAULT_SCENARIO)
    assert not cell.servable and "no success response" in str(cell.reason)


def test_a_non_json_success_is_disabled_with_the_reason() -> None:
    document = {
        "openapi": "3.0.3",
        "paths": {"/a": {"get": {"responses": {"200": {"description": "x", "content": {"text/csv": {}}}}}}},
    }
    cell = resolve_cell(SpecView(document), _definitions(), "GET", "/a", DEFAULT_SCENARIO)
    assert not cell.servable and "text/csv, not JSON" in str(cell.reason)


def test_media_type_examples_win_over_built_bodies() -> None:
    document = {
        "openapi": "3.0.3",
        "paths": {
            "/a": {
                "get": {
                    "responses": {"200": {"description": "x", "content": {"application/json": {"example": {"k": 1}}}}}
                }
            },
            "/b": {
                "get": {
                    "responses": {
                        "200": {
                            "description": "x",
                            "content": {"application/json": {"examples": {"one": {"value": {"k": 2}}}}},
                        }
                    }
                }
            },
        },
    }
    view = SpecView(document)
    assert resolve_cell(view, _definitions(), "GET", "/a", DEFAULT_SCENARIO).answer.body == {"k": 1}  # type: ignore[union-attr]
    assert resolve_cell(view, _definitions(), "GET", "/b", DEFAULT_SCENARIO).answer.body == {"k": 2}  # type: ignore[union-attr]


def test_examples_follow_one_of_skip_the_other_direction_and_stop_at_depth() -> None:
    view = SpecView(
        {
            "components": {
                "schemas": {"Node": {"type": "object", "properties": {"next": {"$ref": "#/components/schemas/Node"}}}}
            }
        }
    )
    found, value = example_value(view, {"$ref": "#/components/schemas/Node"})
    depth = 0
    while isinstance(value, dict) and "next" in value:
        value, depth = value["next"], depth + 1
    assert found and depth <= 9
    assert example_value(view, {"oneOf": [{"type": "integer"}, {"type": "string"}]}) == (True, 0)
    schema = {
        "type": "object",
        "properties": {"id": {"type": "integer", "readOnly": True}, "secret": {"type": "string", "writeOnly": True}},
    }
    assert example_value(view, schema) == (True, {"id": 0})
    assert example_value(view, schema, skip="readOnly") == (True, {"secret": "string"})
    assert example_value(view, {}) == (False, None)


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        (r"^SKU-\d+$", "SKU-0"),
        (r"^[A-Z]{3}$", "AAA"),
        (r"^(foo|bar)-[a-z0-9]+$", "foo-a"),
        (r"^v[0-9]+\.[0-9]+$", "v0.0"),
        (r"(?=x)a", None),
        (r"^(a)\1$", None),
        ("[", None),
    ],
)
def test_a_pattern_gets_a_short_matching_example_or_none(pattern: str, expected: Any) -> None:
    assert pattern_example(pattern) == expected


def test_built_scalars_keep_within_their_bounds() -> None:
    view = SpecView({})
    assert example_value(view, {"type": "string", "minLength": 9}) == (True, "stringxxx")
    assert example_value(view, {"type": "string", "maxLength": 3}) == (True, "str")
    assert example_value(view, {"type": "integer", "minimum": 5}) == (True, 5)
    assert example_value(view, {"type": "integer", "exclusiveMinimum": 5}) == (True, 6)
    assert example_value(view, {"type": "integer", "maximum": -1}) == (True, -1)
    assert example_value(view, {"type": "string", "pattern": "(?=x)a"}) == (False, None)


def test_a_built_answer_or_request_that_does_not_fit_the_spec_is_disabled() -> None:
    clever = {"type": "string", "pattern": "^(?=x)x$"}
    document = {
        "openapi": "3.0.3",
        "paths": {
            "/a": {
                "get": {
                    "responses": {
                        "200": {
                            "description": "x",
                            "content": {
                                "application/json": {
                                    "schema": {"type": "object", "required": ["code"], "properties": {"code": clever}}
                                }
                            },
                        }
                    }
                },
                "post": {
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {"type": "object", "required": ["code"], "properties": {"code": clever}}
                            }
                        }
                    },
                    "responses": {"204": {"description": "x"}},
                },
            }
        },
    }
    view = SpecView(document)
    answer = resolve_cell(view, _definitions(), "GET", "/a", DEFAULT_SCENARIO)
    assert not answer.servable and "one built from its schema does not fit it" in str(answer.reason)
    request = resolve_cell(view, _definitions(), "POST", "/a", DEFAULT_SCENARIO)
    assert not request.servable and "no request example for POST /a" in str(request.reason)
    _calls, excluded, _notes = scenario_calls(view, None, [("POST /a", DEFAULT_SCENARIO)])
    assert "no request example" in excluded[0]["reason"]


def test_the_matrix_lists_every_operation_by_every_scenario() -> None:
    matrix = scenario_matrix(spec(), SETTINGS)
    names = [row["name"] for row in matrix["scenarios"]]
    assert names == [*BUILTIN_SCENARIOS, "validation-error", "busy"]
    assert matrix["default_scenario"] == DEFAULT_SCENARIO and matrix["operations_total"] == 8
    assert len(matrix["cells"]) == 8 * len(names) and matrix["truncated"] is False
    first = matrix["operations"][0]
    assert first == {"operation": "GET /invoices", "method": "GET", "path": "/invoices", "summary": None}
    stored = {row["name"]: (row["builtin"], row["stored"]) for row in matrix["scenarios"]}
    assert stored["happy-path"] == (True, False) and stored["busy"] == (False, True)
    cell = next(
        c for c in matrix["cells"] if c["operation"] == "POST /invoices" and c["scenario"] == "validation-error"
    )
    assert cell == {
        "operation": "POST /invoices",
        "scenario": "validation-error",
        "servable": True,
        "status": 400,
        "note": None,
        "reason": None,
    }


def test_the_matrix_of_an_unreadable_spec_is_empty_not_an_error() -> None:
    matrix = scenario_matrix(SpecView(None), None)
    assert matrix["operations"] == [] and matrix["cells"] == [] and len(matrix["scenarios"]) == 4


# --- pairs → calls → pact --------------------------------------------------------------------------


def test_ticked_pairs_become_interactions_whose_state_is_the_scenario() -> None:
    pairs = [
        ("GET /invoices/{id}", DEFAULT_SCENARIO),
        ("get /invoices/{id}", "not-found"),
        ("POST /invoices", "validation-error"),
        ("POST /invoices", DEFAULT_SCENARIO),
    ]
    view = _loose_errors()
    calls, excluded, notes = scenario_calls(view, SETTINGS, pairs)
    assert excluded == [] and notes == {} and len(calls) == 4
    assert calls[0]["path"] == "/invoices/0" and calls[0]["origin"] == "scenario"
    post = calls[3]
    assert post["request"]["body"] == {"amount": 0, "currency": "string"}
    assert post["request"]["mediaType"] == "application/json"
    generation = generate_pact(
        calls, spec=view, consumer="Orders UI", provider="Billing Service", options=GenerateOptions()
    )
    assert generation.pact is not None
    states = {(row["operation"], row["status"], row["state"]) for row in generation.interactions}
    assert states == {
        ("GET /invoices/{id}", 200, "happy-path"),
        ("GET /invoices/{id}", 404, "not-found"),
        ("POST /invoices", 400, "validation-error"),
        ("POST /invoices", 201, "happy-path"),
    }
    first = next(i for i in generation.pact["interactions"] if i["providerStates"][0]["name"] == "not-found")
    assert first["providerStates"][0]["params"] == {"id": "0"}


def test_pairs_that_cannot_be_served_are_excluded_with_the_reason_never_dropped() -> None:
    pairs = [
        ("GET /nowhere", DEFAULT_SCENARIO),
        ("GET /invoices", "not-found"),
        ("GET /invoices/{id}", DEFAULT_SCENARIO),
        ("GET /invoices/{id}", DEFAULT_SCENARIO),
        ("not an operation", DEFAULT_SCENARIO),
    ]
    calls, excluded, _notes = scenario_calls(spec(), SETTINGS, pairs)
    assert len(calls) == 1
    reasons = [(row["path"], row["scenario"], row["reason"]) for row in excluded]
    assert "is not an operation of the mocked spec" in reasons[0][2]
    assert reasons[1][:2] == ("/invoices", "not-found") and "declares no 404" in reasons[1][2]
    assert "Asked for twice" in reasons[2][2]
    assert "not an operation of the mocked spec" in reasons[3][2]
    assert all(row["origin"] == "scenario" and row["call_id"] is None for row in excluded)


def test_a_sequence_note_is_returned_for_the_interaction() -> None:
    _calls, _excluded, notes = scenario_calls(spec(), SETTINGS, [("GET /invoices/{id}", "busy")])
    assert "sequence of 2" in notes[("GET /invoices/{id}", "busy")]


def test_required_query_and_header_parameters_are_sent() -> None:
    document = {
        "openapi": "3.0.3",
        "paths": {
            "/s": {
                "get": {
                    "parameters": [
                        {"name": "q", "in": "query", "required": True, "schema": {"type": "string", "example": "pets"}},
                        {"name": "X-Key", "in": "header", "required": True, "schema": {"type": "string"}},
                        {"name": "page", "in": "query", "schema": {"type": "integer"}},
                    ],
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    calls, _excluded, _notes = scenario_calls(SpecView(document), None, [("GET /s", DEFAULT_SCENARIO)])
    assert calls[0]["request"]["query"] == [{"name": "q", "value": "pets"}]
    assert calls[0]["request"]["headers"] == {"X-Key": "string"}


# --- the store -------------------------------------------------------------------------------------


class _Doc:
    def __init__(self, document: Any) -> None:
        self._document = document

    def json(self) -> Any:
        return self._document


class _FakeDb:
    """Answers the store's own statements; records every one."""

    def __init__(self, calls: Sequence[Dict[str, Any]] = (), *, versions: bool = True, count: int = 0) -> None:
        self.calls = list(calls)
        self.versions = versions
        self.count = count
        self.statements: List[str] = []
        self.params: List[Sequence[Any]] = []

    def execute_query(self, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        self.statements.append(sql)
        self.params.append(params)
        if "FROM apiome.versions v" in sql:
            if not self.versions:
                return []
            return [{"version_id": VERSION_ID, "project_id": "p1", "mock_settings": copy.deepcopy(SETTINGS)}]
        if "FROM apiome.pacticipant" in sql:
            return [{"name": "Billing Service"}]
        if "SELECT COUNT(*) AS calls" in sql:
            return [{"calls": self.count, "sessions": 2, "first_call_at": None, "last_call_at": None}]
        if "SELECT c.api_key_id::text AS id" in sql:
            return [{"id": KEY, "name": "orders-ui-ci", "calls": 3}, {"id": None, "name": None, "calls": 1}]
        if "FROM apiome.mock_consumer_capture_call c" in sql and "ORDER BY c.id DESC" in sql:
            limit = params[-1]
            return [dict(row) for row in reversed(self.calls)][:limit]
        return []


@pytest.fixture
def rendered() -> Iterator[MagicMock]:
    document = load_json(GOLDEN_DIR / "billing-invoices" / "spec.json")
    with (
        patch("app.pact_generate_store.rendered_document", return_value=_Doc(document)) as render,
        patch(
            "app.pact_generate_store.get_latest_pact",
            side_effect=PactPublicationError(CODE_PACT_NOT_FOUND, "no pact"),
        ),
    ):
        yield render


TRAFFIC_CALLS = [
    {
        **call(1, "/invoices/1", 200, {"id": 1, "amount": 10, "currency": "EUR"}, template="/invoices/{id}"),
        "session_id": "s1",
    },
    {
        **call(2, "/invoices/2", 200, {"id": 2, "amount": 20, "currency": "EUR"}, template="/invoices/{id}"),
        "session_id": "s2",
    },
    {**call(3, "/health", 200, {}, template=None, origin="off-spec"), "session_id": "s2"},
]


def _traffic(**overrides: Any) -> GenerateRequest:
    values: Dict[str, Any] = {
        "project": "billing-api",
        "version": "2.7.0",
        "consumer": "Orders UI",
        "consumer_version": "3.4.0",
        "since": datetime(2026, 11, 27, tzinfo=timezone.utc),
        "caller": KEY,
    }
    values.update(overrides)
    return GenerateRequest(session_id=None, provider=None, options=GenerateOptions(), traffic=TrafficSource(**values))


def test_past_traffic_gives_the_same_report_shape_as_a_session(rendered: MagicMock) -> None:
    db = _FakeDb(TRAFFIC_CALLS)
    outcome = run_generation(db, TENANT, _traffic())
    pact, report = outcome["pact"], outcome["report"]
    assert pact is not None and pact["consumer"] == {"name": "Orders UI"}
    assert pact["metadata"]["apiome"]["generatedFrom"] == {
        "captureHistory": {"since": "2026-11-27T00:00:00+00:00", "until": None, "caller": KEY},
        "project": "billing-api",
        "version": "2.7.0",
        "matching": "type",
    }
    assert report["session"] is None and report["consumer_version"] == "3.4.0"
    assert report["source"] == {
        "kind": "traffic",
        "since": "2026-11-27T00:00:00+00:00",
        "until": None,
        "caller": KEY,
        "calls_in_range": 3,
        "calls_read": 3,
        "sessions": 2,
        "truncated": False,
        "reason": None,
    }
    assert report["summary"]["calls"] == 3 and report["summary"]["excluded"] == 1
    assert report["interactions"][0]["calls"] == 2
    # Every statement is bound to the caller's tenant, the version, the consumer and the filter.
    read = next(i for i, sql in enumerate(db.statements) if "ORDER BY c.id DESC" in sql)
    assert "c.tenant_id = %s::uuid" in db.statements[read] and "s.tenant_id = c.tenant_id" in db.statements[read]
    assert "c.expires_at > CURRENT_TIMESTAMP" in db.statements[read]
    assert db.params[read][:3] == (TENANT, VERSION_ID, "Orders UI") and KEY in db.params[read]
    assert db.params[0][0] == TENANT  # the version lookup


def test_a_range_holding_more_than_one_generation_reads_says_so(rendered: MagicMock) -> None:
    many = [
        {
            **call(i, f"/invoices/{i}", 200, {"id": i, "amount": 1, "currency": "EUR"}, template="/invoices/{id}"),
            "session_id": "s",
        }
        for i in range(1, MAX_TRAFFIC_CALLS + 3)
    ]
    db = _FakeDb(many, count=len(many))
    source = run_generation(db, TENANT, _traffic(caller=None))["report"]["source"]
    assert source["truncated"] is True and source["calls_read"] == MAX_TRAFFIC_CALLS
    assert source["calls_in_range"] == MAX_TRAFFIC_CALLS + 2 and "newest 5,000 of the 5,002" in source["reason"]


def test_an_empty_range_says_so(rendered: MagicMock) -> None:
    report = run_generation(_FakeDb([]), TENANT, _traffic())["report"]
    assert report["empty_reason"].startswith("No captured calls for this consumer in the range")


def test_traffic_on_another_workspaces_version_is_not_found(rendered: MagicMock) -> None:
    with pytest.raises(CaptureNotFoundError) as caught:
        run_generation(_FakeDb(versions=False), TENANT, _traffic())
    assert caught.value.code == "capture-version-not-found"


@pytest.mark.parametrize(
    ("caller", "fragment"),
    [(None, None), (CALLER_NONE, "c.api_key_id IS NULL"), (KEY, "c.api_key_id = %s::uuid")],
)
def test_the_caller_filter_narrows_the_read(caller: Any, fragment: Any) -> None:
    db = _FakeDb(TRAFFIC_CALLS)
    traffic_calls(db.execute_query, TENANT, TrafficFilter(VERSION_ID, "Orders UI", caller=caller))
    sql = db.statements[-1]
    if fragment:
        assert fragment in sql
    else:
        assert "api_key_id" not in sql.split("FROM", 1)[1]


def test_the_summary_lists_every_caller_whatever_the_filter() -> None:
    db = _FakeDb()
    with patch("app.pact_generate_sources_store.read_settings", return_value={"retention_days": 7}):
        summary = traffic_summary(db.execute_query, TENANT, TrafficFilter(VERSION_ID, "Orders UI", caller=KEY))
    assert summary["callers"] == [
        {"id": KEY, "name": "orders-ui-ci", "calls": 3},
        {"id": CALLER_NONE, "name": None, "calls": 1},
    ]
    assert summary["retention_days"] == 7 and summary["max_calls"] == MAX_TRAFFIC_CALLS
    callers_sql = next(sql for sql in db.statements if "api_keys k" in sql)
    assert "k.tenant_id = c.tenant_id" in callers_sql and "c.api_key_id = %s" not in callers_sql


def _scenarios(pairs: Sequence[Any]) -> GenerateRequest:
    return GenerateRequest(
        session_id=None,
        provider=None,
        options=GenerateOptions(),
        scenarios=ScenarioSource("billing-api", "2.7.0", "Orders UI", "3.4.0", tuple(pairs)),
    )


def test_scenarios_give_the_same_report_shape_and_exclude_what_cannot_be_served(rendered: MagicMock) -> None:
    pairs = [("GET /invoices/{id}", "busy"), ("POST /invoices", "validation-error"), ("GET /invoices", "not-found")]
    report = run_generation(_FakeDb(), TENANT, _scenarios(pairs))["report"]
    assert report["source"] == {"kind": "scenarios", "pairs": 3, "servable": 2}
    assert report["session"] is None and report["summary"]["calls"] == 3 and report["summary"]["excluded"] == 1
    assert report["excluded"][0]["scenario"] == "not-found" and "declares no 404" in report["excluded"][0]["reason"]
    busy = next(row for row in report["interactions"] if row["state"] == "busy")
    assert any("sequence of 2" in note for note in busy["notes"]) and busy["state_source"] == "scenario"
    assert report["spec_check"]["success"] is True


def test_scenarios_none_servable_says_why(rendered: MagicMock) -> None:
    report = run_generation(_FakeDb(), TENANT, _scenarios([("GET /invoices", "not-found")]))["report"]
    assert report["interactions"] == [] and "None of the ticked pairs" in report["empty_reason"]


def test_scenarios_need_the_spec() -> None:
    with patch("app.pact_generate_store.rendered_document", return_value=None):
        with pytest.raises(GenerateError) as caught:
            run_generation(_FakeDb(), TENANT, _scenarios([("GET /invoices", DEFAULT_SCENARIO)]))
    assert caught.value.code == CODE_SCENARIOS_SPEC_UNAVAILABLE


# --- the routes ------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _auth() -> Iterator[None]:
    app.dependency_overrides[validate_broker_authentication] = lambda: _AUTH
    yield
    app.dependency_overrides.clear()


@pytest.fixture
def allowed() -> Iterator[MagicMock]:
    with (
        patch("app.pact_generate_routes.enforce_permission", return_value="u") as enforce,
        patch("app.pact_generate_source_routes.enforce_permission", side_effect=enforce),
    ):
        yield enforce


_MOCK = {"project": "billing-api", "version": "2.7.0", "consumer": "Orders UI", "consumer_version": "3.4.0"}


def test_the_route_takes_traffic(allowed: MagicMock) -> None:
    body = {"traffic": {**_MOCK, "since": "2026-11-27T00:00:00Z", "caller": "none"}, "matching": "spec"}
    with patch("app.pact_generate_routes.run_generation", return_value={"pact": None, "report": {"bytes": 0}}) as run:
        assert client.post(_GENERATE, json=body).status_code == 200
    request: GenerateRequest = run.call_args.args[2]
    assert request.session_id is None and request.traffic is not None and request.traffic.caller == CALLER_NONE
    assert request.traffic.since == datetime(2026, 11, 27, tzinfo=timezone.utc)


def test_the_route_takes_scenarios(allowed: MagicMock) -> None:
    body = {"scenarios": {**_MOCK, "pairs": [{"operation": "GET /invoices/{id}", "scenario": "not-found"}]}}
    with patch("app.pact_generate_routes.run_generation", return_value={"pact": None, "report": {"bytes": 0}}) as run:
        assert client.post(_GENERATE, json=body).status_code == 200
    request: GenerateRequest = run.call_args.args[2]
    assert request.scenarios is not None and request.scenarios.pairs == (("GET /invoices/{id}", "not-found"),)
    assert request.scenarios.consumer_version == "3.4.0"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"session": "22222222-2222-4222-8222-222222222222", "traffic": _MOCK},
        {"traffic": {**_MOCK, "since": "2026-11-28T00:00:00Z", "until": "2026-11-27T00:00:00Z"}},
        {"traffic": {**_MOCK, "since": "2026-11-28T00:00:00"}},
        {"traffic": {**_MOCK, "caller": "orders-ui-ci"}},
        {"traffic": {**_MOCK, "consumer": " Orders UI"}},
        {"traffic": {**_MOCK, "environment": "production"}},
        {"scenarios": {**_MOCK, "pairs": []}},
        {"scenarios": {**_MOCK, "pairs": [{"operation": "GET /a", "scenario": "x", "extra": 1}]}},
        {"scenarios": {**_MOCK, "pairs": [{"operation": "GET /a", "scenario": "x"}] * 501}},
    ],
)
def test_an_invalid_source_is_refused_not_ignored(allowed: MagicMock, body: Dict[str, Any]) -> None:
    with patch("app.pact_generate_routes.run_generation") as run:
        assert client.post(_GENERATE, json=body).status_code == 422
    run.assert_not_called()


def test_the_scenarios_spec_failure_is_a_422(allowed: MagicMock) -> None:
    body = {"scenarios": {**_MOCK, "pairs": [{"operation": "GET /a", "scenario": "x"}]}}
    with patch(
        "app.pact_generate_routes.run_generation",
        side_effect=GenerateError(CODE_SCENARIOS_SPEC_UNAVAILABLE, "no spec"),
    ):
        response = client.post(_GENERATE, json=body)
    assert response.status_code == 422 and response.json()["detail"]["code"] == CODE_SCENARIOS_SPEC_UNAVAILABLE


def test_the_traffic_route_counts_and_lists_callers(allowed: MagicMock) -> None:
    db = _FakeDb()
    with (
        patch("app.pact_generate_source_routes.db", db),
        patch("app.pact_generate_sources_store.read_settings", return_value={"retention_days": 7}),
    ):
        response = client.get(
            _TRAFFIC,
            params={
                "project": "billing-api",
                "version": "2.7.0",
                "consumer": "Orders UI",
                "since": "2026-11-27T00:00:00Z",
            },
        )
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["calls"] == 0 and answer["sessions"] == 2 and answer["retention_days"] == 7
    assert [row["id"] for row in answer["callers"]] == [KEY, CALLER_NONE]
    assert [c.args[2:] for c in allowed.call_args_list] == [("pacts", "view"), ("versions", "view")]
    assert all(params[0] == TENANT for params in db.params[:-1])


@pytest.mark.parametrize(
    ("params", "pointer"),
    [
        ({"consumer": " x"}, "consumer"),
        ({"since": "2026-11-28T00:00:00"}, "since"),
        ({"since": "2026-11-28T00:00:00Z", "until": "2026-11-27T00:00:00Z"}, "since"),
        ({"caller": "orders-ui-ci"}, "caller"),
    ],
)
def test_the_traffic_route_refuses_a_bad_query(allowed: MagicMock, params: Dict[str, str], pointer: str) -> None:
    query = {"project": "billing-api", "version": "2.7.0", "consumer": "Orders UI", **params}
    with patch("app.pact_generate_source_routes.db", _FakeDb()):
        response = client.get(_TRAFFIC, params=query)
    assert response.status_code == 422 and response.json()["detail"]["pointer"] == pointer


def test_the_source_routes_hide_another_workspaces_version(allowed: MagicMock) -> None:
    with patch("app.pact_generate_source_routes.db", _FakeDb(versions=False)):
        traffic = client.get(_TRAFFIC, params={"project": "p", "version": "v", "consumer": "c"})
        scenarios = client.get(_SCENARIOS, params={"project": "p", "version": "v"})
    for response in (traffic, scenarios):
        assert response.status_code == 404 and response.json()["detail"]["code"] == "capture-version-not-found"


@pytest.mark.parametrize("denied", ["pacts", "versions"])
def test_the_source_routes_need_both_permissions(allowed: MagicMock, denied: str) -> None:
    def guard(_db: Any, _auth: Any, resource: str, action: str) -> str:
        if resource == denied:
            raise HTTPException(status_code=403, detail="no")
        return "u"

    allowed.side_effect = guard
    with patch("app.pact_generate_source_routes.db", _FakeDb()):
        assert client.get(_SCENARIOS, params={"project": "p", "version": "v"}).status_code == 403
        assert client.get(_TRAFFIC, params={"project": "p", "version": "v", "consumer": "c"}).status_code == 403


def test_the_scenarios_route_answers_the_matrix(allowed: MagicMock, rendered: MagicMock) -> None:
    with patch("app.pact_generate_source_routes.db", _FakeDb()):
        response = client.get(_SCENARIOS, params={"project": "billing-api", "version": "2.7.0"})
    assert response.status_code == 200, response.text
    answer = response.json()
    assert answer["project"] == "billing-api" and answer["spec_reason"] is None
    assert answer["default_scenario"] == "happy-path" and len(answer["operations"]) == 8
    assert rendered.call_args.args[0] == VERSION_ID and rendered.call_args.kwargs["tenant_id"] == TENANT
