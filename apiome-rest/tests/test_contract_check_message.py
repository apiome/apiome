"""Event messages checked against AsyncAPI — SCT-8.1 (#7418).

The acceptance criteria, and what else a ``protocol: message`` exchange touches:

* **Fixtures** — ``tests/fixtures/contract_check_message/`` holds a Kafka, an AMQP and a WebSocket
  AsyncAPI document, each with a JSON Schema, an Avro and a Protobuf payload; every message lands
  on its declared verdict and the report entries equal the golden
  (``pytest tests/test_contract_check_message.py --update-golden`` regenerates them).
* **Unresolved is unchecked** — a message that lands on no single message of the spec is
  ``unchecked`` with its reason: never passed, never failed, whatever it expects.
* **Resolution** — channel id or address template, message id, correlation id, payload.
* **The exchange** — the ``message`` shape, the ``message`` source reader, the JSON Schemas.
* **Saved contracts** — a message case is stored, redacted, written to a contract file and run.
"""

from __future__ import annotations

import base64
import copy
import json
from typing import Any, Dict, List

import contract_check_message_fixtures as fixtures
import pytest

from app.contract_check_findings import PROFILE_SEVERITIES, PROFILES, RULES
from app.contract_check_message import (
    OUTCOME_NO_CHANNEL,
    OUTCOME_NO_MESSAGE,
    MessageChecker,
    is_asyncapi_document,
)
from app.contract_check_payload_formats import (
    PayloadUnusableError,
    check_avro_payload,
    check_protobuf_payload,
    compile_proto_text,
)
from app.contract_check_policy import CheckPolicy, parse_ignore_rules
from app.contract_check_service import CheckSpec, asyncapi_of_model, check_exchanges, report_coverage
from app.contract_exchange import ExchangeParseError, normalize_exchange, parse_exchange_json
from app.contract_exchange_message import looks_like_messages, message_exchange, parse_messages
from app.contract_exchange_schema import schema_errors as validate_exchange_document
from app.contract_exchange_sources import SOURCES, detect_source, parse_exchange_input
from app.contract_file import build_document, externalize_cases
from app.contract_file_schema import schema_errors as validate_contract_file
from app.contract_model import prepare_case
from app.contract_redaction import redact_case_exchange
from app.contract_run_service import summary_of
from app.contract_service import BoundVersion, case_advice

FIXTURES = [fixtures.load_fixture(binding) for binding in fixtures.BINDINGS]
KAFKA = FIXTURES[0]

_REPORTS: Dict[str, Dict[str, Any]] = {}


def _report(fixture: fixtures.MessageFixture) -> Dict[str, Any]:
    """The fixture's provider-mode report, computed once per session."""
    if fixture.binding not in _REPORTS:
        _REPORTS[fixture.binding] = fixtures.check_fixture(fixture)
    return _REPORTS[fixture.binding]


def _check(
    messages: List[Dict[str, Any]], *, fixture: fixtures.MessageFixture = KAFKA, **options: Any
) -> Dict[str, Any]:
    """Check loosely written messages against a fixture's spec."""
    spec = CheckSpec(ref="fixture", document={}, asyncapi=fixture.spec)
    exchanges = parse_messages(json.dumps(messages))["exchanges"]
    options.setdefault("proto_compiler", fixtures.fake_proto_compiler)
    return check_exchanges(spec, exchanges, today=fixtures.FIXTURE_DAY, **options)


def _codes(entry: Dict[str, Any]) -> List[str]:
    """The finding codes of one report entry."""
    return [finding["code"] for finding in entry["findings"]]


# =============================================================================================
# Acceptance: fixtures for JSON Schema, Avro and Protobuf on Kafka, AMQP and WebSocket
# =============================================================================================


@pytest.mark.parametrize("fixture", FIXTURES, ids=fixtures.BINDINGS)
def test_fixture_matches_its_golden(fixture: fixtures.MessageFixture, request: pytest.FixtureRequest) -> None:
    """Each message lands on its declared verdict, and the report entries equal the golden."""
    report = _report(fixture)
    for case, entry in zip(fixture.cases, report["exchanges"]):
        assert entry["verdict"] == case["verdict"], (
            f"{fixture.binding}: {case['name']!r} is {entry['verdict']}, the fixture says {case['verdict']}:\n"
            + json.dumps(entry.get("findings"), indent=1)
        )
    text = fixtures.dump_golden(fixtures.golden_document(fixture, report))
    path = fixture.golden_path
    if request.config.getoption("--update-golden"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert path.exists(), f"no golden for {fixture.binding}; run with --update-golden"
    assert path.read_text(encoding="utf-8") == text, f"{fixture.binding} drifted; regenerate with --update-golden"


@pytest.mark.parametrize("fixture", FIXTURES, ids=fixtures.BINDINGS)
def test_fixture_declares_its_binding_and_the_three_payload_languages(fixture: fixtures.MessageFixture) -> None:
    """A fixture is an AsyncAPI document on its binding with a JSON Schema, an Avro and a Protobuf payload."""
    assert fixture.data.get("description")
    assert is_asyncapi_document(fixture.spec)
    protocols = {server["protocol"] for server in fixture.spec["servers"].values()}
    assert protocols == {{"kafka": "kafka", "amqp": "amqp", "websocket": "wss"}[fixture.binding]}
    text = json.dumps(fixture.spec)
    assert "application/vnd.apache.avro" in text and "application/vnd.google.protobuf" in text
    assert "#/components/schemas/Order" in text  # the JSON Schema payload
    binding_key = {"kafka": "kafka", "amqp": "amqp", "websocket": "ws"}[fixture.binding]
    assert f'"bindings": {{"{binding_key}"' in text
    names = [case["name"] for case in fixture.cases]
    assert len(names) == len(set(names))
    assert {case["verdict"] for case in fixture.cases} == {"passed", "failed", "unchecked"}


@pytest.mark.parametrize("fixture", FIXTURES, ids=fixtures.BINDINGS)
def test_each_payload_language_passes_and_fails_on_every_binding(fixture: fixtures.MessageFixture) -> None:
    """JSON Schema, Avro and Protobuf each have a passing and a failing message that was really checked."""
    seen: Dict[str, set] = {}
    for entry in _report(fixture)["exchanges"]:
        operation = entry["resolution"].get("operation")
        if operation is None or "payload" in entry["name"].lower() and entry["verdict"] == "unchecked":
            continue
        seen.setdefault(operation["message"], set()).add(entry["verdict"])
    for message in ("OrderCreated", "OrderShipped", "OrderCancelled"):
        assert {"passed", "failed"} <= seen[message], (fixture.binding, message, seen)


def test_every_message_rule_code_is_produced_by_a_fixture() -> None:
    """Each ``message.*`` rule is reported by at least one fixture, and has a severity in every profile."""
    produced = {code for fixture in FIXTURES for entry in _report(fixture)["exchanges"] for code in _codes(entry)}
    registered = {code for code in RULES if code.startswith("message.")}
    assert registered and produced == registered
    for code in registered:
        assert set(PROFILE_SEVERITIES[code]) == set(PROFILES)


def test_goldens_are_stable_across_two_runs() -> None:
    """Two fresh runs of a fixture give byte-identical goldens."""
    first = fixtures.dump_golden(fixtures.golden_document(KAFKA, fixtures.check_fixture(KAFKA)))
    second = fixtures.dump_golden(fixtures.golden_document(KAFKA, fixtures.check_fixture(KAFKA)))
    assert first == second


def test_buf_compiles_the_fixture_schema_to_the_same_findings() -> None:
    """Where ``buf`` is installed, the real compiler gives the entries the hand-built descriptors give."""
    proto = KAFKA.spec["components"]["messages"]["OrderCancelled"]["payload"]["schema"]
    try:
        compile_proto_text(proto)
    except PayloadUnusableError as exc:
        pytest.skip(f"buf is not usable here: {exc}")
    real = fixtures.check_fixture(KAFKA, proto_compiler=None)
    assert real["exchanges"] == _report(KAFKA)["exchanges"]


# =============================================================================================
# Acceptance: unresolved messages are unchecked
# =============================================================================================


@pytest.mark.parametrize("expect", ["valid", "invalid"])
@pytest.mark.parametrize(
    ("message", "outcome"),
    [
        ({"channel": "nowhere", "payload": {}}, OUTCOME_NO_CHANNEL),
        ({"channel": "orders.shipped", "messageId": "Nope", "payload": {}}, OUTCOME_NO_MESSAGE),
        ({"messageId": "Nope", "payload": {}}, OUTCOME_NO_MESSAGE),
        ({"channel": "orders.updates", "payload": {"neither": True}}, "ambiguous"),
        ({"channel": "orders.updates"}, "ambiguous"),
    ],
)
def test_an_unresolved_message_is_unchecked_whatever_it_expects(
    message: Dict[str, Any], outcome: str, expect: str
) -> None:
    """No single message of the spec → ``unchecked`` with the reason; never passed, never failed."""
    entry = _check([{**message, "expect": expect}])["exchanges"][0]
    assert entry["verdict"] == "unchecked"
    assert entry["resolution"]["outcome"] == outcome
    assert entry["resolution"]["verdict"] == "unchecked" and "operation" not in entry["resolution"]
    assert entry["reason"] and entry["findings"] == []


def test_a_batch_of_unresolved_messages_is_unchecked_and_counts_as_unresolved() -> None:
    """The batch verdict is ``unchecked`` and the summary counts the messages as unresolved."""
    report = _check([{"channel": "nowhere", "payload": {}}, {"channel": "orders.updates", "payload": {"x": 1}}])
    assert report["verdict"] == "unchecked"
    assert report["summary"]["byVerdict"] == {"passed": 0, "failed": 0, "unchecked": 2}
    assert report["summary"]["unresolved"] == 2 and report["summary"]["byOperation"] == []
    assert report["coverage"]["touched"] == 0 and report["coverage"]["total"] == 5


def test_an_ambiguous_message_lists_its_candidates() -> None:
    """``ambiguous`` names the messages that are left, so the user can pick one with ``messageId``."""
    resolution = _check([{"channel": "orders.updates", "payload": {"x": 1}}])["exchanges"][0]["resolution"]
    assert [candidate["message"] for candidate in resolution["candidates"]] == ["OrderPaid", "OrderRefunded"]
    assert "messageId" in resolution["reason"]


def test_a_message_against_a_version_without_channels_is_unchecked() -> None:
    """An OpenAPI-only version has nothing to check a message against."""
    spec = CheckSpec(ref="x", document={"openapi": "3.1.0", "paths": {"/pets": {"get": {"responses": {}}}}})
    exchanges = parse_messages(json.dumps({"channel": "orders", "payload": {}}))["exchanges"]
    entry = check_exchanges(spec, exchanges)["exchanges"][0]
    assert entry["verdict"] == "unchecked" and entry["resolution"]["outcome"] == OUTCOME_NO_CHANNEL


def test_a_payload_whose_schema_cannot_be_used_is_unchecked_not_passed() -> None:
    """An unreadable Avro schema, an unknown schema language and a .proto that does not compile."""
    spec = copy.deepcopy(KAFKA.spec)
    messages = spec["components"]["messages"]
    messages["OrderShipped"]["payload"]["schema"] = {"type": "record", "fields": []}  # no name
    messages["OrderPaid"]["payload"] = {"schemaFormat": "application/raml+yaml;version=1.0", "schema": "#%RAML 1.0"}

    def broken_compiler(text: str) -> bytes:
        raise PayloadUnusableError("the payload's .proto schema could not be compiled (syntax error)")

    report = check_exchanges(
        CheckSpec(ref="x", document={}, asyncapi=spec),
        parse_messages(
            json.dumps(
                [
                    {"channel": "orders.shipped", "payload": {"orderId": 1}},
                    {"channel": "orders.updates", "messageId": "OrderPaid", "payload": {"orderId": 1}},
                    {"channel": "orders.cancelled", "payload": {"orderId": 1}},
                ]
            )
        )["exchanges"],
        proto_compiler=broken_compiler,
    )
    for entry, fragment in zip(report["exchanges"], ("Avro schema is not valid", "raml", "could not be compiled")):
        assert entry["verdict"] == "unchecked", entry
        assert entry["findings"] == [] and fragment in entry["unchecked"][0]["reason"]


# =============================================================================================
# Resolution
# =============================================================================================


def test_a_channel_is_named_by_its_id_or_by_an_address_that_fits_its_template() -> None:
    """``orderCreated`` (the id) and ``orders.us.created`` (the template) are the same channel."""
    checker = MessageChecker(KAFKA.spec)
    for channel in ("orderCreated", "orders.us.created", "orders.{region}.created"):
        resolution = checker.resolve({"message": {"channel": channel, "headers": []}})
        assert resolution.resolved, channel
        assert resolution.operation.to_dict() == {
            "operationId": "OrderCreated",
            "method": "MESSAGE",
            "path": "orders.{region}.created",
            "pointer": "/channels/orderCreated/messages/OrderCreated",
            "protocol": "message",
            "channel": "orderCreated",
            "message": "OrderCreated",
            "action": "send",
        }
    assert not checker.resolve({"message": {"channel": "orders.eu.created.extra", "headers": []}}).resolved


def test_a_message_id_is_matched_on_key_name_message_id_and_title_ignoring_case() -> None:
    """``Order created`` is the title, ``ordercreated`` the name in another case."""
    checker = MessageChecker(KAFKA.spec)
    for wanted in ("OrderCreated", "ordercreated", "Order created"):
        resolution = checker.resolve({"message": {"messageId": wanted, "headers": []}})
        assert resolution.resolved and resolution.source == "hint", wanted
        assert resolution.operation.operation_id == "OrderCreated"


def test_correlation_tells_messages_apart_before_the_payload_does() -> None:
    """A value at a message's declared correlation location picks it; a named id must be that value."""
    checker = MessageChecker(KAFKA.spec)
    payload = {"json": {"orderId": 1, "refundId": "r-1"}}
    base = {"channel": "orders.updates", "headers": [], "payload": payload}
    found = checker.resolve({"message": base})
    assert found.operation.operation_id == "OrderRefunded" and "correlation id" in found.reason
    other = checker.resolve({"message": {**base, "correlationId": "r-2"}})
    # The named id is not the one carried, so correlation narrows nothing; the payload still does.
    assert other.operation.operation_id == "OrderRefunded" and "payload" in other.reason


def test_the_amqp_one_of_and_the_websocket_channel_resolve_by_payload() -> None:
    """A ``oneOf`` of messages (AsyncAPI 2) and a socket's single channel are told apart by the payload."""
    amqp = _check([{"channel": "orders/updates", "payload": {"orderId": 1, "amount": 2}}], fixture=FIXTURES[1])
    assert amqp["exchanges"][0]["resolution"]["operation"]["message"] == "OrderPaid"
    socket = _check([{"channel": "/orders/a", "payload": {"orderId": "7", "reason": "late"}}], fixture=FIXTURES[2])
    assert socket["exchanges"][0]["resolution"]["operation"]["message"] == "OrderCancelled"


# =============================================================================================
# The check
# =============================================================================================


def test_headers_key_and_content_type_findings_point_into_the_exchange_and_the_spec() -> None:
    """Each finding carries the exchange pointer of what was sent and the spec pointer of the rule."""
    entry = _check(
        [
            {
                "channel": "orders.eu.created",
                "key": "0",
                "headers": {"retries": "many", "x-extra": "1"},
                "contentType": "text/plain",
                "payload": {"orderId": 42, "status": "new"},
            }
        ]
    )["exchanges"][0]
    found = {finding["code"]: finding for finding in entry["findings"]}
    assert found["message.header.schema"]["exchangePointer"] == "/message/headers/0/value"
    assert found["message.header.schema"]["specPointer"].endswith("/headers/properties/retries/type")
    assert found["message.header.undeclared"]["severity"] == "warning"
    assert found["message.header.required"]["expected"] == ["correlation-id"]
    assert found["message.key.schema"]["exchangePointer"] == "/message/key"
    assert found["message.key.schema"]["specPointer"].endswith("/bindings/kafka/key/minimum")
    assert found["message.content-type.undeclared"]["expected"] == "application/json"
    assert found["message.correlation-id.missing"]["specPointer"].endswith("/OrderCreated/correlationId")
    assert entry["verdict"] == "failed"


def test_a_text_header_is_read_as_the_number_its_schema_asks_for() -> None:
    """A transport carries ``retries`` as text; ``"2"`` satisfies ``type: integer``."""
    message = {
        "channel": "orders.eu.created",
        "headers": [{"name": "correlation-id", "value": "c-1234"}, {"name": "retries", "value": "2"}],
        "payload": {"orderId": 1, "status": "new"},
    }
    entry = _check([message])["exchanges"][0]
    assert entry["verdict"] == "passed" and entry["findings"] == []


def test_the_consumer_reading_checks_only_what_the_message_carries() -> None:
    """Consumer mode: a missing required header or field is not a finding; a wrong value still is."""
    partial = [
        {"channel": "orders.eu.created", "payload": {"orderId": 42}},
        {"channel": "orders.shipped", "payload": {"orderId": 42}},
        {"channel": "orders.eu.created", "payload": {"orderId": "42"}},
        {"channel": "orders.shipped", "payload": {"orderId": "42"}},
    ]
    provider = _check(partial, mode="provider")["exchanges"]
    consumer = _check(partial, mode="consumer")["exchanges"]
    assert [entry["verdict"] for entry in provider] == ["failed", "failed", "failed", "failed"]
    assert [entry["verdict"] for entry in consumer] == ["passed", "passed", "failed", "failed"]
    assert "message.header.required" in _codes(provider[0])
    assert "message.header.required" not in _codes(consumer[0])


def test_profiles_and_ignore_rules_apply_to_messages() -> None:
    """``strict`` raises an undeclared header to an error; an ignore rule names the message like an operation."""
    message = {
        "channel": "orders.eu.created",
        "headers": {"correlation-id": "c-1234", "x-extra": "1"},
        "payload": {"orderId": 1, "status": "new"},
    }
    assert _check([message])["exchanges"][0]["verdict"] == "passed"
    assert _check([message], policy=CheckPolicy(profile="strict"))["exchanges"][0]["verdict"] == "failed"
    for selector in ("OrderCreated", "MESSAGE orders.{region}.created"):
        rules = parse_ignore_rules(
            [{"code": "message.header.undeclared", "operation": selector, "reason": "The gateway adds it."}]
        )
        entry = _check([message], policy=CheckPolicy(profile="strict", ignore=rules))["exchanges"][0]
        assert entry["verdict"] == "passed" and entry["findings"][0]["ignored"]["reason"] == "The gateway adds it."


def test_the_report_names_a_message_like_an_operation() -> None:
    """Entries, the summary and coverage read a message as ``MESSAGE <address>``; two messages of one
    channel stay two rows."""
    report = _check(
        [
            {"channel": "orders.updates", "payload": {"orderId": 1, "amount": 2}},
            {"channel": "orders.updates", "payload": {"orderId": 1, "refundId": "r"}},
        ]
    )
    entry = report["exchanges"][0]
    assert entry["protocol"] == "message"
    assert entry["request"] == {"method": "MESSAGE", "target": "orders.updates"}
    rows = report["summary"]["byOperation"]
    assert [(row["method"], row["path"], row["operationId"]) for row in rows] == [
        ("MESSAGE", "orders.updates", "OrderPaid"),
        ("MESSAGE", "orders.updates", "OrderRefunded"),
    ]
    coverage = report["coverage"]
    assert (coverage["total"], coverage["touched"]) == (5, 2)
    assert {row["operationId"] for row in coverage["operations"] if row["exchanges"]} == {"OrderPaid", "OrderRefunded"}
    assert summary_of(report["exchanges"])["byOperation"] == rows
    again = report_coverage({}, report["exchanges"], KAFKA.spec)
    assert again == coverage


def test_http_exchanges_and_messages_share_a_batch() -> None:
    """One batch may hold both: each is resolved by its own rules, in input order."""
    spec = CheckSpec(
        ref="x",
        document={"openapi": "3.1.0", "paths": {"/pets": {"get": {"responses": {"200": {"description": "ok"}}}}}},
        asyncapi=KAFKA.spec,
    )
    exchanges = [
        normalize_exchange({"request": {"method": "GET", "path": "/pets"}, "response": {"status": 200}}),
        message_exchange({"channel": "orders.shipped", "payload": {"orderId": 1, "carrier": "DHL", "parcels": []}}),
        normalize_exchange({"request": {"method": "GET", "path": "/nope"}}),
    ]
    report = check_exchanges(spec, exchanges)
    assert [entry["verdict"] for entry in report["exchanges"]] == ["passed", "passed", "unchecked"]
    assert [entry["resolution"]["outcome"] for entry in report["exchanges"]] == ["matched", "matched", "no-path"]
    assert report["coverage"]["total"] == 1 + 5 and report["coverage"]["touched"] == 2


# =============================================================================================
# Avro and Protobuf payloads
# =============================================================================================

_AVRO = {
    "type": "record",
    "name": "Reading",
    "fields": [
        {"name": "id", "type": "long"},
        {"name": "level", "type": "int"},
        {"name": "unit", "type": {"type": "enum", "name": "Unit", "symbols": ["C", "F"]}},
        {"name": "tags", "type": {"type": "map", "values": "string"}, "default": {}},
        {"name": "note", "type": ["null", "string"], "default": None},
        {"name": "origin", "type": ["null", "string", "long"], "default": None},
        {"name": "next", "type": ["null", "Reading"], "default": None},
    ],
}


def test_an_avro_payload_is_checked_field_by_field() -> None:
    """Types, integer width, enum symbols, maps, unions, named-type references and undeclared fields."""
    good = {
        "id": 1,
        "level": 3,
        "unit": "C",
        "tags": {"a": "b"},
        "note": "x",
        "next": {"id": 2, "level": 1, "unit": "F"},
    }
    assert check_avro_payload(_AVRO, {"json": good}) == []
    assert check_avro_payload(json.dumps(_AVRO), {"text": json.dumps(good)}) == []
    bad = {"id": 1.5, "level": 2**40, "unit": "K", "tags": {"a": 1}, "note": 7, "origin": True, "extra": 1}
    problems = {problem.pointer: problem for problem in check_avro_payload(_AVRO, {"json": bad})}
    assert problems["/id"].keyword == "type" and "Avro long" in problems["/id"].message
    assert problems["/level"].keyword == "maximum"
    assert problems["/unit"].keyword == "enum" and problems["/unit"].expected == ["C", "F"]
    assert problems["/tags/a"].keyword == "type"
    assert problems["/note"].keyword == "type"  # a nullable type: the one real branch says what is wrong
    assert problems["/origin"].keyword == "anyOf"
    assert problems["/extra"].keyword == "additionalProperties"
    assert problems["/id"].schema_pointer == "/fields/0/type"


def test_an_avro_record_requires_fields_without_a_default_in_the_provider_reading_only() -> None:
    """``complete`` is the provider reading; the consumer reading checks what is there."""
    missing = check_avro_payload(_AVRO, {"json": {"id": 1}})
    assert [problem.keyword for problem in missing] == ["required"] and missing[0].expected == ["level", "unit"]
    assert check_avro_payload(_AVRO, {"json": {"id": 1}}, complete=False) == []
    assert check_avro_payload(_AVRO, {"json": [1]})[0].keyword == "type"


def test_an_avro_payload_that_cannot_be_judged_says_why() -> None:
    """A schema that is not Avro, and text that is not JSON."""
    with pytest.raises(PayloadUnusableError, match="Avro schema is not valid"):
        check_avro_payload({"type": "record"}, {"json": {}})
    with pytest.raises(PayloadUnusableError, match="not JSON"):
        check_avro_payload(_AVRO, {"text": "id=1"})


_PROTO = 'syntax = "proto3";\npackage orders.v1;\nmessage OrderCancelled { int64 order_id = 1; }\n'


def test_a_protobuf_payload_is_parsed_into_the_message_type() -> None:
    """proto3 JSON and the wire format, with the hand-built descriptors."""
    check = lambda body: check_protobuf_payload(  # noqa: E731
        _PROTO, ("ordercancelled",), body, compiler=fixtures.fake_proto_compiler
    )
    assert check({"json": {"orderId": "42", "itemIds": ["a"]}}) == []
    assert check({"text": '{"order_id": 42}'}) == []
    assert check({"base64": "CCoSBGxhdGUaAWEaAWI="}) == []
    assert check({"json": {"orderId": "x"}})[0].keyword == "type"
    assert "orders.v1.OrderCancelled" in check({"json": {"nope": 1}})[0].message
    assert check({"base64": "CCoSBGxhdGUaAWEaAWJIAQ=="})[0].keyword == "additionalProperties"
    assert check({"base64": base64.b64encode(b"\x0a\xff\xff").decode()})[0].keyword == "encoding"


def test_a_protobuf_payload_that_cannot_be_judged_says_why() -> None:
    """Not ``.proto`` text, text that is not JSON, and a file whose message type cannot be told."""
    with pytest.raises(PayloadUnusableError, match="not .proto text"):
        check_protobuf_payload({"type": "object"}, (), {"json": {}})
    with pytest.raises(PayloadUnusableError, match="not JSON"):
        check_protobuf_payload(_PROTO, (), {"text": "x=1"}, compiler=fixtures.fake_proto_compiler)

    def two_types(text: str) -> bytes:
        from google.protobuf import descriptor_pb2

        file_proto = descriptor_pb2.FileDescriptorProto(name="payload.proto", syntax="proto3")
        file_proto.message_type.add(name="A")
        file_proto.message_type.add(name="B")
        return descriptor_pb2.FileDescriptorSet(file=[file_proto]).SerializeToString()

    with pytest.raises(PayloadUnusableError, match="declares 2 message types"):
        check_protobuf_payload(_PROTO, ("order",), {"json": {}}, compiler=two_types)
    assert check_protobuf_payload(_PROTO, ("b",), {"json": {}}, compiler=two_types) == []


# =============================================================================================
# The exchange and the `message` source
# =============================================================================================


def test_a_message_exchange_is_normalized() -> None:
    """Defaults filled, keys in order, headers always present; header names are free text."""
    exchange = normalize_exchange(
        {
            "protocol": "message",
            "message": {"channel": "orders", "headers": [{"name": "trace id", "value": "a"}], "payload": {"json": 1}},
        }
    )
    assert list(exchange) == ["protocol", "expect", "message"]
    assert exchange["expect"] == "valid" and exchange["message"]["headers"][0]["name"] == "trace id"
    assert normalize_exchange({"protocol": "message", "message": {"messageId": "M"}})["message"]["headers"] == []
    assert parse_exchange_json(json.dumps(exchange))["exchanges"] == [exchange]


@pytest.mark.parametrize(
    ("exchange", "fragment"),
    [
        ({"protocol": "message"}, "needs a `message`"),
        ({"protocol": "message", "message": {}}, "a `channel`, a `messageId` or both"),
        ({"protocol": "message", "message": {"channel": "c"}, "request": {"method": "GET"}}, "has no `request`"),
        ({"protocol": "message", "message": {"channel": "c"}, "operation": {"operationId": "x"}}, "has no `operation`"),
        ({"protocol": "message", "message": {"channel": "c", "topic": "t"}}, "unknown field `topic`"),
        ({"protocol": "message", "message": {"channel": "c", "key": 42}}, "message.key"),
        ({"protocol": "message", "message": {"channel": "c", "headers": {"a": "b"}}}, "list of {name, value} pairs"),
        ({"protocol": "message", "message": {"channel": "c", "payload": {"json": 1, "text": "x"}}}, "exactly one of"),
        ({"message": {"channel": "c"}, "request": {"method": "GET", "path": "/"}}, "needs `protocol: message`"),
        ({"protocol": "grpc", "request": {"method": "GET", "path": "/"}}, "one of http, message"),
    ],
)
def test_a_malformed_message_exchange_is_refused_naming_the_field(exchange: Dict[str, Any], fragment: str) -> None:
    """Every refusal names what to fix."""
    with pytest.raises(ExchangeParseError) as caught:
        normalize_exchange(exchange)
    assert fragment in str(caught.value)


def test_messages_are_read_the_way_people_write_them() -> None:
    """A headers map, scalar header values, a JSON payload, text, bytes, and ``{"messages": […]}``."""
    document = parse_messages(
        json.dumps(
            {
                "messages": [
                    {"name": "a", "channel": "c", "headers": {"n": 2, "ok": True, "t": "x"}, "payload": {"id": 1}},
                    {"channel": "c", "contentType": "application/json", "payload": '{"id": 1}'},
                    {"channel": "c", "contentType": "text/plain", "payload": "hello"},
                    {"messageId": "M", "expect": "invalid", "payloadBase64": "AAE="},
                    {"channel": "c"},
                ]
            }
        )
    )
    first, as_json, as_text, as_bytes, bare = (exchange["message"] for exchange in document["exchanges"])
    assert first["headers"] == [
        {"name": "n", "value": "2"},
        {"name": "ok", "value": "true"},
        {"name": "t", "value": "x"},
    ]
    assert first["payload"] == {"json": {"id": 1}}
    assert as_json["payload"] == {"contentType": "application/json", "json": {"id": 1}}
    assert as_text["payload"] == {"contentType": "text/plain", "text": "hello"}
    assert as_bytes["payload"] == {"base64": "AAE="} and document["exchanges"][3]["expect"] == "invalid"
    assert "payload" not in bare
    assert document["exchanges"][0]["name"] == "a"
    assert all(exchange["protocol"] == "message" for exchange in document["exchanges"])


@pytest.mark.parametrize(
    ("text", "fragment", "code"),
    [
        ("{", "not valid JSON", "INPUT_MALFORMED"),
        ("7", "JSON object or an array", "FORMAT_MISMATCH"),
        ("[]", "holds no messages", "INPUT_MALFORMED"),
        ('[{"channel": "c", "partition": 3}]', "messages[0]: unknown field `partition`", "INPUT_MALFORMED"),
        ('[{"channel": "c", "topic": "t"}]', "not both", "INPUT_MALFORMED"),
        ('[{"channel": "c"}, {"payload": 1}]', "messages[1].message", "INPUT_MALFORMED"),
        ('{"channel": "c", "payload": 1, "payloadBase64": "AA=="}', "not both", "INPUT_MALFORMED"),
        ('{"channel": "c", "contentType": "text/plain"}', "has none", "INPUT_MALFORMED"),
        ('{"channel": "c", "headers": {"a": [1]}}', "a string, a number or a boolean", "INPUT_MALFORMED"),
        ('{"channel": "c", "headers": "a=b"}', "map of header names", "INPUT_MALFORMED"),
    ],
)
def test_unreadable_messages_are_refused_naming_the_problem(text: str, fragment: str, code: str) -> None:
    """The reader says which message and which field."""
    with pytest.raises(ExchangeParseError) as caught:
        parse_messages(text)
    assert fragment in str(caught.value) and caught.value.code == code


def test_the_message_source_is_detected_and_can_be_named() -> None:
    """``message`` is a source; JSON that is messages is detected as it, exchange JSON stays ``json``."""
    assert SOURCES[-1] == "message"
    loose = json.dumps([{"channel": "orders", "payload": {"id": 1}}])
    assert looks_like_messages(loose) and detect_source(loose) == "message"
    assert detect_source(json.dumps({"messages": []})) == "message"
    by_topic = parse_messages(json.dumps({"topic": "orders", "payload": 1}))["exchanges"][0]
    assert by_topic["message"]["channel"] == "orders" and detect_source(json.dumps({"topic": "orders"})) == "message"
    canonical = json.dumps({"protocol": "message", "message": {"channel": "orders"}})
    assert not looks_like_messages(canonical) and detect_source(canonical) == "json"
    assert detect_source(json.dumps({"request": {"method": "GET", "path": "/"}})) == "json"
    assert not looks_like_messages("{") and not looks_like_messages(b"\xff")
    assert parse_exchange_input(loose)["exchanges"] == parse_exchange_input(loose, source="message")["exchanges"]
    assert parse_exchange_input(canonical)["exchanges"][0]["protocol"] == "message"


def test_the_published_schemas_accept_a_message_and_refuse_a_mixed_exchange() -> None:
    """The exchange schema and the contract file schema know ``protocol: message``."""
    message = {"protocol": "message", "message": {"channel": "orders", "payload": {"json": {"id": 1}}}}
    assert validate_exchange_document({"format": "apiome.contract.exchange/v1", "exchanges": [message]}) == []
    mixed = {**message, "request": {"method": "GET", "path": "/"}}
    assert validate_exchange_document({"format": "apiome.contract.exchange/v1", "exchanges": [mixed]})
    no_protocol = {"message": {"channel": "orders"}}
    assert validate_exchange_document({"format": "apiome.contract.exchange/v1", "exchanges": [no_protocol]})
    contract = {
        "format": "apiome.contract/v1",
        "name": "Orders events",
        "project": "orders",
        "cases": [{"name": "Order created", **message}],
    }
    assert validate_contract_file(contract) == []


# =============================================================================================
# Saved contracts: a message case
# =============================================================================================

_CASE = {
    "name": "Order created",
    "protocol": "message",
    "tags": ["events"],
    "message": {
        "channel": "orders.eu.created",
        "key": "42",
        "headers": [
            {"name": "correlation-id", "value": "c-7781"},
            {"name": "Authorization", "value": "Bearer FIXTURE-BEARER-7418"},
        ],
        "payload": {"contentType": "application/json", "json": {"orderId": 42, "status": "new", "password": "hunter2"}},
    },
}


def _redactor(exchange: Dict[str, Any]) -> Any:
    """The SCT-3.7 redactor as :func:`prepare_case` calls it."""
    result = redact_case_exchange(exchange, document={})
    return result.exchange, result.pointers


def test_a_message_case_is_stored_with_its_message_and_given_back_as_an_exchange() -> None:
    """``message`` is kept in the stored exchange; the engine reads the case back as it was saved."""
    stored = prepare_case(_CASE, redact=lambda exchange: (exchange, []))
    assert stored.exchange["protocol"] == "message" and stored.exchange["message"]["channel"] == "orders.eu.created"
    assert stored.tags == ("events",) and stored.operation is None
    again = stored.as_exchange()
    assert (
        again["protocol"] == "message"
        and again["message"]
        == normalize_exchange({key: value for key, value in _CASE.items() if key != "tags"})["message"]
    )
    unnamed = prepare_case({key: value for key, value in _CASE.items() if key != "name"}, redact=lambda e: (e, []))
    assert unnamed.name == "MESSAGE orders.eu.created"


def test_a_message_case_is_redacted_before_it_is_stored() -> None:
    """A credential header and a credential field of the payload are replaced; pointers say where."""
    stored = prepare_case(_CASE, redact=_redactor)
    headers = stored.exchange["message"]["headers"]
    assert headers[0]["value"] == "c-7781"
    assert "FIXTURE-BEARER-7418" not in headers[1]["value"]
    assert stored.exchange["message"]["payload"]["json"]["password"] != "hunter2"
    assert stored.exchange["message"]["payload"]["json"]["orderId"] == 42
    assert "/message/headers/1/value" in stored.redactions
    assert "/message/payload/json/password" in stored.redactions
    assert all(pointer.startswith("/message/") for pointer in stored.redactions)


def test_a_message_case_round_trips_through_a_contract_file() -> None:
    """The file keeps ``protocol: message`` and the message; a zip keeps the message in its case file."""
    stored = prepare_case(_CASE, redact=lambda exchange: (exchange, []))
    document = build_document(
        {"name": "Orders events", "project": "orders"},
        [{"name": stored.name, "expect": "valid", "tags": ["events"], "exchange": stored.exchange}],
    )
    case = document["cases"][0]
    assert case["protocol"] == "message" and case["message"]["key"] == "42"
    assert validate_contract_file(document) == []
    external, files = externalize_cases(document)
    ((path, text),) = files.items()
    assert external["cases"][0]["$file"] == path
    assert json.loads(text)["exchanges"][0]["message"]["channel"] == "orders.eu.created"


def test_saving_a_message_case_says_whether_it_lands_on_a_message() -> None:
    """The save advice resolves a message case against the bound version's AsyncAPI document."""
    cases = [
        {
            "id": "c1",
            "position": 0,
            "name": "ok",
            "exchange": {"protocol": "message", "message": {"channel": "orders.shipped"}},
        },
        {
            "id": "c2",
            "position": 1,
            "name": "no",
            "exchange": {"protocol": "message", "message": {"channel": "nowhere"}},
        },
    ]
    bound = BoundVersion(
        reference="project/orders/latest",
        document={},
        version={"revision_id": "r1", "version_label": "1.0.0"},
        spec=CheckSpec(ref="project/orders/latest", document={}, asyncapi=KAFKA.spec),
    )
    advice = case_advice(bound, cases)
    assert advice["unresolved"] == 1
    assert advice["cases"][0]["resolved"] and advice["cases"][0]["operation"]["message"] == "OrderShipped"
    assert advice["cases"][1]["outcome"] == OUTCOME_NO_CHANNEL
    without = BoundVersion(reference="x", document={}, spec=CheckSpec(ref="x", document={}))
    assert case_advice(without, cases[:1])["cases"][0]["outcome"] == OUTCOME_NO_CHANNEL


# =============================================================================================
# The version's AsyncAPI document
# =============================================================================================


class _Model:
    """A stand-in canonical model."""

    def __init__(self, raw: Any = None, channels: Any = ()) -> None:
        self.raw = raw
        self.channels = list(channels)


def test_the_imported_asyncapi_document_is_what_a_message_is_checked_against() -> None:
    """The document the user wrote is used as it is; a model without channels has none."""
    assert asyncapi_of_model(_Model(raw=KAFKA.spec)) == KAFKA.spec
    assert asyncapi_of_model(_Model(raw={"openapi": "3.1.0"})) is None
    assert asyncapi_of_model(_Model(raw=None)) is None
    assert not is_asyncapi_document({"asyncapi": "1.2.0"}) and not is_asyncapi_document(None)
