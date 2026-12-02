"""GraphQL calls checked against a GraphQL schema — SCT-8.2 (#7419).

* **Fixtures** (the acceptance criterion) — queries, mutations, fragments, variables and partial
  ``data`` with ``errors``: every call lands on its declared verdict and the report entries equal
  the golden (``pytest tests/test_contract_check_graphql.py --update-golden`` regenerates them).
* **What cannot be read is unchecked** — no schema, no document, a document that is too large.
* **The exchange** — its shape, the ``graphql`` source reader, the JSON Schemas.
* **Saved contracts** — a GraphQL case is stored, redacted, written to a contract file and run.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Dict, List

import contract_check_graphql_fixtures as fixtures
import pytest

from app.contract_check_findings import PROFILE_SEVERITIES, PROFILES, RULES
from app.contract_check_graphql import MAX_TOKENS, OUTCOME_NO_DOCUMENT, OUTCOME_NO_SCHEMA, graphql_checker
from app.contract_check_policy import CheckPolicy, parse_ignore_rules
from app.contract_check_resolve import OUTCOME_MATCHED
from app.contract_check_service import CheckSpec, check_exchanges, graphql_of_model, report_coverage
from app.contract_consumer_sync import surface_of_run
from app.contract_exchange import ExchangeParseError, normalize_exchange
from app.contract_exchange_graphql import graphql_exchange, parse_graphql_calls
from app.contract_exchange_schema import schema_errors as validate_exchange_document
from app.contract_exchange_sources import SOURCES, detect_source, parse_exchange_input
from app.contract_file import build_document, externalize_cases
from app.contract_file_schema import schema_errors as validate_contract_file
from app.contract_model import prepare_case
from app.contract_redaction import redact_case_exchange
from app.contract_run_service import _run_graphql, summary_of
from app.contract_service import BoundVersion, case_advice
from app.contract_trace import parse_trace
from app.graphql_normalizer import GraphQlNormalizer
from app.graphql_parser import build_graphql_schema

_REPORTS: Dict[str, Dict[str, Any]] = {area: fixtures.check_calls(fixtures.load_calls(area)) for area in fixtures.AREAS}


def _entry(call: Dict[str, Any], **options: Any) -> Dict[str, Any]:
    """The report entry of one loosely written call."""
    return fixtures.check_calls([call], **options)["exchanges"][0]


def _raw(request: Dict[str, Any], response: Any = None) -> Dict[str, Any]:
    """The report entry of one exchange whose sides are written out."""
    exchange: Dict[str, Any] = {"protocol": "graphql", "request": request}
    if response is not None:
        exchange["response"] = response
    spec = CheckSpec(ref="fixture", document={}, graphql=fixtures.SDL)
    return check_exchanges(spec, [normalize_exchange(exchange)])["exchanges"][0]


def _codes(entry: Dict[str, Any]) -> List[str]:
    """The finding codes of one report entry."""
    return [finding["code"] for finding in entry["findings"]]


# =============================================================================================
# Acceptance: fixtures
# =============================================================================================


@pytest.mark.parametrize("area", fixtures.AREAS)
def test_fixture_matches_its_golden(area: str, request: pytest.FixtureRequest) -> None:
    """Each call lands on its declared verdict, and the report entries equal the golden."""
    report = _REPORTS[area]
    for call, entry in zip(fixtures.load_calls(area), report["exchanges"], strict=True):
        assert entry["verdict"] == call["verdict"], f"{area}: {call['name']!r}: {entry['findings']}"
    text = fixtures.golden_text(area, report)
    path = fixtures.GOLDEN / f"{area}.json"
    if request.config.getoption("--update-golden"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert path.exists(), f"no golden for {area}; run with --update-golden"
    assert path.read_text(encoding="utf-8") == text, f"{area} drifted; regenerate with --update-golden"


def test_every_graphql_rule_code_is_produced_by_a_fixture() -> None:
    """No ``graphql.*`` code is registered without a fixture, and each has a severity per profile."""
    produced = {code for report in _REPORTS.values() for entry in report["exchanges"] for code in _codes(entry)}
    registered = {code for code in RULES if code.startswith("graphql.")}
    assert produced == registered
    assert all(set(PROFILE_SEVERITIES[code]) == set(PROFILES) for code in registered)


# =============================================================================================
# Unchecked, never guessed
# =============================================================================================


@pytest.mark.parametrize("expect", ["valid", "invalid"])
@pytest.mark.parametrize("sdl", [None, "type Query {", "type User { id: ID }"])
def test_a_version_without_a_usable_schema_leaves_calls_unchecked(expect: str, sdl: Any) -> None:
    """No schema, SDL that does not parse and SDL without a root type are all ``no-schema``."""
    entry = _entry({"query": "{ nope }", "expect": expect}, sdl=sdl)
    assert entry["verdict"] == "unchecked" and entry["resolution"]["outcome"] == OUTCOME_NO_SCHEMA


@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        (None, "no GraphQL document"),
        ({"json": {"extensions": {"persistedQuery": {"sha256Hash": "ab"}}}}, "persisted query"),
        ({"json": [{"query": "{ orders { id } }"}]}, "batch"),
        ({"json": {"query": "{ " + "orders " * MAX_TOKENS + "}"}}, "too large"),
        ({"json": {"query": "{ a" * 4000 + "}" * 4000}}, "too large"),
    ],
)
def test_a_request_without_a_readable_document_is_unchecked(body: Any, fragment: str) -> None:
    """A persisted query, a batch, an oversized and a deeply nested document are ``no-document``."""
    entry = _raw({"method": "POST", "path": "/graphql", **({"body": body} if body else {})})
    assert entry["verdict"] == "unchecked" and entry["resolution"]["outcome"] == OUTCOME_NO_DOCUMENT
    assert fragment in entry["reason"]


def test_a_document_that_repeats_fields_skips_only_the_merging_rule() -> None:
    """The quadratic rule is left out and said to be; the others still find the unknown field."""
    entry = _entry({"query": '{ user(id: "1") { ' + "id " * 1200 + "phone } }"})
    assert "graphql.field.unknown" in _codes(entry)
    assert any("merged" in item["reason"] for item in entry["unchecked"])


def test_a_response_that_is_not_json_or_has_no_body_is_unchecked() -> None:
    """A gateway's HTML page is not read as a GraphQL answer; the document is still checked."""
    request = {"body": {"json": {"query": "{ orders { id } }"}}}
    page = _raw(request, {"status": 502, "body": {"contentType": "text/html", "text": "<h1>Bad gateway</h1>"}})
    assert page["verdict"] == "passed" and "not JSON" in page["unchecked"][0]["reason"]
    assert "no body" in _raw(request, {"status": 204})["unchecked"][0]["reason"]


def test_custom_scalars_are_an_unchecked_part_named_once() -> None:
    """The schema does not say what a ``DateTime`` holds, so its values are never called checked."""
    orders = [{"placedAt": "x"}, {"placedAt": 7}, {"placedAt": None}]
    entry = _entry({"query": "{ orders { placedAt } }", "response": {"data": {"orders": orders}}})
    assert entry["verdict"] == "passed"
    ((item),) = entry["unchecked"]
    assert item["exchangePointer"] == "/response/body/json/data/orders/0/placedAt" and "DateTime" in item["reason"]


# =============================================================================================
# Reading the request
# =============================================================================================


def test_a_get_request_and_a_raw_document_body_are_read_like_a_post() -> None:
    """The document comes from the query parameters or an ``application/graphql`` body too."""
    by_url = _raw({"method": "GET", "url": "https://shop.example.com/graphql?query=%7Buser(id:%221%22)%7Bphone%7D%7D"})
    assert [item["exchangePointer"] for item in by_url["findings"]] == ["/request/url"]
    query = [
        {"name": "query", "value": "query U($id: ID!) { user(id: $id) { id } }"},
        {"name": "variables", "value": '{"id": true}'},
    ]
    by_pairs = _raw({"method": "GET", "path": "/graphql", "query": query})
    assert _codes(by_pairs) == ["graphql.variable.type"]
    assert by_pairs["findings"][0]["exchangePointer"] == "/request/query/1/value"
    raw = _raw({"method": "POST", "path": "/g", "body": {"contentType": "application/graphql", "text": "{ nope }"}})
    assert raw["findings"][0]["exchangePointer"] == "/request/body/text"


def test_a_schema_without_mutations_rejects_one() -> None:
    """GraphQL's own validation is silent when the schema has no such root type; the check is not."""
    entry = _entry({"query": "mutation { placeOrder { id } }"}, sdl="type Query { me: ID }")
    assert entry["verdict"] == "failed" and "graphql.document.operation" in _codes(entry)


def test_a_document_of_fragments_only_names_no_operation() -> None:
    """There is nothing to run, so the call fails rather than staying unresolved."""
    entry = _entry({"query": "fragment F on User { id }"})
    assert entry["resolution"]["outcome"] == OUTCOME_MATCHED and "graphql.document.operation" in _codes(entry)


def test_a_document_is_validated_once_per_batch() -> None:
    """The same document in many calls is parsed and validated once."""
    checker = graphql_checker(fixtures.SDL)
    assert checker is not None
    assert checker.document("{ orders { id } }") is checker.document("{ orders { id } }")


# =============================================================================================
# Reading the response
# =============================================================================================


def test_the_consumer_reading_checks_only_what_the_data_carries() -> None:
    """A selected field that is not there is no finding; one nobody selected, and a wrong type, are."""
    call = {"query": '{ user(id: "1") { id email } }', "response": {"data": {"user": {"id": "1"}}}}
    assert _entry(call, mode="consumer")["verdict"] == "passed"
    call["response"] = {"data": {"user": {"id": 1, "phone": "555"}}}
    assert _codes(_entry(call, mode="consumer")) == ["graphql.data.type", "graphql.data.undeclared"]


def test_a_condition_that_is_not_known_makes_a_field_optional() -> None:
    """``@include(if: $mail)`` with no value for ``$mail`` says nothing about the answer."""
    query = 'query U($mail: Boolean) { orders { id } user(id: "1") { id ...M @include(if: $mail) } } ' + (
        "fragment M on User { email }"
    )
    for user in ({"id": "1"}, {"id": "1", "email": "ada@example.com"}):
        entry = _entry({"query": query, "response": {"data": {"orders": [], "user": user}}})
        assert not [code for code in _codes(entry) if code.startswith("graphql.data.")]


def test_a_nested_selection_is_read_for_the_type_the_outer_value_has() -> None:
    """Without ``__typename``, both types stay possible and the nested keys still have to fit one."""
    sdl = "type Query { n: N } union N = A | B type A { x: X } type B { x: Y } type X { p: Int } type Y { q: Int }"
    query = "{ n { ... on A { x { p } } ... on B { x { q } } } }"
    assert _entry({"query": query, "response": {"data": {"n": {"x": {"q": 1}}}}}, sdl=sdl)["verdict"] == "passed"
    wrong = _entry({"query": query, "response": {"data": {"n": {"x": {"z": 1}}}}}, sdl=sdl)
    assert "graphql.data.undeclared" in _codes(wrong)


def test_scalars_are_held_to_the_contract_suites_types() -> None:
    """An ``Int`` is 32 bits, ``3.0`` is one, and ``true`` is no number."""
    for lines, fits in ((2**31 - 1, True), (2**31, False), (3.0, True), (True, False)):
        entry = _entry({"query": "{ orders { lines } }", "response": {"data": {"orders": [{"lines": lines}]}}})
        assert (entry["verdict"] == "passed") is fits, lines


def test_a_long_list_of_wrong_values_reports_a_bounded_number() -> None:
    """One response reports at most 100 findings about its data."""
    orders = [{"id": number} for number in range(300)]
    entry = _entry({"query": "{ orders { id } }", "response": {"data": {"orders": orders}}})
    assert entry["verdict"] == "failed" and len(entry["findings"]) == 100


# =============================================================================================
# The report
# =============================================================================================


def test_the_report_names_a_call_like_an_operation_and_coverage_counts_root_fields() -> None:
    """Every root field a call selects is covered; HTTP calls and GraphQL calls share a batch."""
    document = {"openapi": "3.1.0", "paths": {"/x": {"get": {"responses": {"200": {"description": "ok"}}}}}}
    call = graphql_exchange({"query": 'query Both { user(id: "1") { id } o: orders { id } }'})
    http = normalize_exchange({"request": {"method": "GET", "path": "/x"}})
    spec = CheckSpec(ref="fixture", document=document, graphql=fixtures.SDL)
    report = check_exchanges(spec, [call, http])
    first, second = report["exchanges"]
    assert first["protocol"] == "graphql" and first["resolution"]["operation"] == {
        "operationId": "Query.user",
        "method": "QUERY",
        "path": "user",
        "pointer": "/types/Query/fields/user",
        "protocol": "graphql",
        "fields": ["Query.user", "Query.orders"],
        "operationName": "Both",
    }
    assert second["resolution"]["operation"]["path"] == "/x"
    reached = {row["operationId"]: row["exchanges"] for row in report["coverage"]["operations"]}
    assert reached["Query.user"] == reached["Query.orders"] == 1 and reached["Mutation.placeOrder"] == 0
    assert report["coverage"]["total"] == 8 and report["coverage"]["touched"] == 3
    assert report_coverage(document, report["exchanges"], None, fixtures.SDL) == report["coverage"]
    assert "Query.user" in [row["operationId"] for row in summary_of(report["exchanges"])["byOperation"]]


def test_profiles_and_ignore_rules_apply_to_calls() -> None:
    """An ignore rule names a call by its coordinate or by ``QUERY <field>``."""
    call = {"query": '{ user(id: "1") { phone } }'}
    for operation in ("Query.user", "QUERY user"):
        rules = parse_ignore_rules([{"code": "graphql.field.*", "operation": operation, "reason": "Ships soon"}])
        assert _entry(call, policy=CheckPolicy(ignore=rules))["verdict"] == "passed"
    other = parse_ignore_rules([{"code": "graphql.field.*", "operation": "Query.orders", "reason": "Ships soon"}])
    assert _entry(call, policy=CheckPolicy(ignore=other))["verdict"] == "failed"


# =============================================================================================
# The exchange and the source
# =============================================================================================


def test_a_graphql_exchange_is_an_http_exchange_with_a_default_method() -> None:
    """``method`` is ``POST`` when the request names no method, URL and path."""
    body = {"json": {"query": "{ me }"}}
    exchange = normalize_exchange({"protocol": "graphql", "request": {"body": body}})
    assert exchange["request"] == {"method": "POST", "headers": [], "body": body}
    with_url = {"protocol": "graphql", "request": {"method": "GET", "url": "https://x.example/graphql"}}
    assert normalize_exchange(with_url)["request"]["method"] == "GET"


@pytest.mark.parametrize(
    ("exchange", "fragment"),
    [
        ({"response": {"status": 200}}, "needs a `request`"),
        ({"request": {"body": {"json": {}}}, "operation": {"operationId": "x"}}, "no `operation`"),
        ({"request": {"path": "/graphql"}}, "needs a `method`"),
        ({"request": {"body": {"json": {}}}, "message": {"channel": "x"}}, "`message` needs"),
    ],
)
def test_a_malformed_graphql_exchange_is_refused_by_the_reader_and_the_schema(
    exchange: Dict[str, Any], fragment: str
) -> None:
    """The reader and the published JSON Schema refuse the same exchanges."""
    exchange = {"protocol": "graphql", **exchange}
    with pytest.raises(ExchangeParseError, match=fragment):
        normalize_exchange(exchange)
    assert validate_exchange_document({"format": "apiome.contract.exchange/v1", "exchanges": [exchange]})


def test_the_graphql_source_is_detected_and_can_be_named() -> None:
    """Calls written plainly are told from exchange JSON and from event messages."""
    assert "graphql" in SOURCES
    loose = json.dumps([{"query": "{ me }"}])
    assert detect_source(loose) == detect_source(json.dumps({"query": "{ me }"})) == "graphql"
    assert parse_exchange_input(loose) == parse_exchange_input(loose.encode(), source="graphql")
    assert detect_source(json.dumps({"protocol": "graphql", "request": {"body": {"json": {}}}})) == "json"
    assert detect_source(json.dumps({"channel": "orders", "payload": {}})) == "message"
    assert detect_source("[]") == detect_source("{") == "json"


@pytest.mark.parametrize(
    ("text", "fragment", "code"),
    [
        ("{", "not valid JSON", "INPUT_MALFORMED"),
        ("7", "object or an array", "FORMAT_MISMATCH"),
        ("[]", "no GraphQL calls", "INPUT_MALFORMED"),
        ("[7]", r"calls\[0\]: a GraphQL call must be", "INPUT_MALFORMED"),
        ('{"query": " "}', "needs its document", "INPUT_MALFORMED"),
        ('{"query": "{ me }", "status": 200}', "the call has none", "INPUT_MALFORMED"),
        ('{"query": "{ me }", "data": {}}', "unknown field `data`", "INPUT_MALFORMED"),
    ],
)
def test_unreadable_calls_are_refused_naming_the_problem(text: str, fragment: str, code: str) -> None:
    """Every refusal names the call and the field."""
    with pytest.raises(ExchangeParseError, match=fragment) as caught:
        parse_graphql_calls(text)
    assert caught.value.code == code


def test_a_trace_step_is_an_http_call() -> None:
    """A workflow trace holds HTTP calls only; a GraphQL step is refused, not checked as HTTP."""
    step = {"protocol": "graphql", "request": {"body": {"json": {"query": "{ me }"}}}}
    with pytest.raises(ExchangeParseError, match="HTTP call"):
        parse_trace({"format": "apiome.contract.trace/v1", "workflow": "buy", "steps": [step]})


# =============================================================================================
# Saved contracts
# =============================================================================================

_CASE = {
    "name": "Place an order",
    "protocol": "graphql",
    "request": {
        "headers": [{"name": "Authorization", "value": "Bearer FIXTURE-BEARER-7419"}],
        "body": {"json": {"query": "mutation P { x }", "operationName": "P", "variables": {"password": "hunter2"}}},
    },
}


def test_a_graphql_case_is_stored_redacted_and_given_back_as_an_exchange() -> None:
    """Headers and variables are redacted like any request; the protocol survives."""

    def redact(exchange: Dict[str, Any]) -> Any:
        result = redact_case_exchange(exchange, document={})
        return result.exchange, result.pointers

    stored = prepare_case(_CASE, redact=redact)
    again = stored.as_exchange()
    assert again["protocol"] == "graphql" and again["request"]["body"]["json"]["query"] == "mutation P { x }"
    assert "FIXTURE-BEARER-7419" not in json.dumps(again) and "hunter2" not in json.dumps(again)
    assert "/request/body/json/variables/password" in stored.redactions
    unnamed = {key: value for key, value in _CASE.items() if key != "name"}
    assert prepare_case(unnamed, redact=lambda e: (e, [])).name == "GRAPHQL P"
    del unnamed["request"]
    anonymous = {**unnamed, "request": {"body": {"json": {"query": "{ me }"}}}}
    assert prepare_case(anonymous, redact=lambda e: (e, []), index=2).name == "Case 3"


def test_a_graphql_case_round_trips_through_a_contract_file() -> None:
    """The file keeps ``protocol: graphql``, validates, and writes the case out on its own."""
    stored = prepare_case(_CASE, redact=lambda exchange: (exchange, []))
    document = build_document(
        {"name": "Shop", "project": "shop"}, [{"name": stored.name, "expect": "valid", "exchange": stored.exchange}]
    )
    assert document["cases"][0]["protocol"] == "graphql" and validate_contract_file(document) == []
    without_request = {**document, "cases": [{"name": "x", "protocol": "graphql", "response": {"status": 200}}]}
    assert validate_contract_file(without_request)
    _, files = externalize_cases(document)
    ((_, text),) = files.items()
    assert json.loads(text)["exchanges"][0]["protocol"] == "graphql"


def test_saving_a_graphql_case_says_whether_it_lands_on_the_schema() -> None:
    """The save advice resolves a case against the bound version's schema."""
    cases = [{"id": "c1", "position": 0, "name": "ok", "exchange": graphql_exchange({"query": "{ orders { id } }"})}]
    spec = CheckSpec(ref="x", document={}, graphql=fixtures.SDL)
    advice = case_advice(BoundVersion(reference="x", document={}, spec=spec), cases)
    assert advice["cases"][0]["resolved"] and advice["cases"][0]["operation"]["operationId"] == "Query.orders"
    without = case_advice(BoundVersion(reference="x", document={}, spec=CheckSpec(ref="x", document={})), cases)
    assert without["cases"][0]["outcome"] == OUTCOME_NO_SCHEMA


def test_a_run_reads_the_schema_for_coverage_only_when_it_checked_a_call() -> None:
    """Coverage of a run without GraphQL cases never loads the schema."""
    plan = SimpleNamespace(spec=CheckSpec(ref="x", document={}, graphql=fixtures.SDL))
    assert _run_graphql(plan, [{"protocol": "graphql"}]) == fixtures.SDL
    assert _run_graphql(plan, [{"verdict": "passed"}]) is None


def test_a_graphql_case_is_no_part_of_the_http_surface_a_consumer_declares() -> None:
    """It declares no operation, and is not reported as one that could not be placed."""
    exchange = graphql_exchange({"query": "{ orders { id } }"})
    case = SimpleNamespace(exchange=exchange, kind="exchange", case_id="c1")
    surface, unresolved = surface_of_run({"paths": {}}, [case], [{"verdict": "passed"}], mode="consumer")
    assert not surface.operations and not unresolved


# =============================================================================================
# The version's schema
# =============================================================================================


def test_the_imported_schema_is_what_a_call_is_checked_against() -> None:
    """The SDL the importer keeps on the model builds again; any other model has none."""
    model = GraphQlNormalizer().normalize(build_graphql_schema(fixtures.SDL))
    sdl = graphql_of_model(model)
    assert fixtures.check_calls(fixtures.load_calls("queries"), sdl=sdl)["summary"] == _REPORTS["queries"]["summary"]
    assert graphql_of_model(SimpleNamespace(raw={"openapi": "3.1.0"})) is None
    assert graphql_of_model(SimpleNamespace(raw=None)) is None
