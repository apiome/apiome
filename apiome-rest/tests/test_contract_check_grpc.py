"""gRPC calls checked against protobuf descriptors — SCT-8.3 (#7420).

* **Fixtures** (the acceptance criterion) — unary calls with their messages as proto3 JSON and as wire
  bytes: every call lands on its declared verdict and the report entries equal the golden
  (``pytest tests/test_contract_check_grpc.py --update-golden`` regenerates them).
* **What cannot be read is unchecked** (the other one) — descriptors that cannot be built, a version
  that is not protobuf, an unknown method; a streaming method is ``unsupported``.
* **The exchange** — its shape, the ``grpc`` source reader, the JSON Schemas.
* **Saved contracts** — a gRPC case is stored, redacted, written to a contract file and run.
"""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace
from typing import Any, Dict, List

import contract_check_grpc_fixtures as fixtures
import pytest
from google.protobuf import descriptor_pb2

from app.contract_check_findings import PROFILE_SEVERITIES, PROFILES, RULES
from app.contract_check_grpc import (
    NO_GRPC_DESCRIPTORS,
    OUTCOME_NO_DESCRIPTORS,
    OUTCOME_NO_SERVICE,
    OUTCOME_UNSUPPORTED,
    GrpcSource,
    grpc_checker,
    grpc_source_of_model,
)
from app.contract_check_policy import CheckPolicy, parse_ignore_rules
from app.contract_check_resolve import OUTCOME_AMBIGUOUS, OUTCOME_NO_METHOD
from app.contract_check_service import CheckSpec, check_exchanges, report_coverage
from app.contract_consumer_sync import surface_of_run
from app.contract_exchange import GRPC_STATUSES, ExchangeParseError, normalize_exchange
from app.contract_exchange_grpc import grpc_exchange, parse_grpc_calls
from app.contract_exchange_schema import schema_errors as validate_exchange_document
from app.contract_exchange_sources import SOURCES, detect_source, parse_exchange_input
from app.contract_file import build_document, externalize_cases, resolve_cases
from app.contract_file_schema import schema_errors as validate_contract_file
from app.contract_model import prepare_case
from app.contract_redaction import redact_case_exchange
from app.contract_run_service import _run_grpc, summary_of
from app.contract_service import BoundVersion, case_advice
from app.proto_descriptor import ProtoCompileError

_REPORTS: Dict[str, Dict[str, Any]] = {
    encoding: fixtures.check_calls(fixtures.load_calls(encoding)) for encoding in fixtures.ENCODINGS
}

_GET = {"method": "GetOrder", "request": {"orderId": "42"}}


def _entry(call: Dict[str, Any], **options: Any) -> Dict[str, Any]:
    """The report entry of one loosely written call."""
    return fixtures.check_calls([call], **options)["exchanges"][0]


def _codes(entry: Dict[str, Any]) -> List[str]:
    """The finding codes of one report entry."""
    return [finding["code"] for finding in entry["findings"]]


def _bytes(data: bytes) -> str:
    """Bytes as base64 text."""
    return base64.b64encode(data).decode("ascii")


# =============================================================================================
# Acceptance: fixtures for unary methods in both encodings
# =============================================================================================


@pytest.mark.parametrize("encoding", fixtures.ENCODINGS)
def test_fixture_matches_its_golden(encoding: str, request: pytest.FixtureRequest) -> None:
    """Each call lands on its declared verdict, and the report entries equal the golden."""
    report = _REPORTS[encoding]
    for call, entry in zip(fixtures.load_calls(encoding), report["exchanges"], strict=True):
        assert entry["verdict"] == call["verdict"], f"{encoding}: {call['name']!r}: {entry['findings']}"
    text = fixtures.golden_text(encoding, report)
    path = fixtures.GOLDEN / f"{encoding}.json"
    if request.config.getoption("--update-golden"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert path.exists(), f"no golden for {encoding}; run with --update-golden"
    assert path.read_text(encoding="utf-8") == text, f"{encoding} drifted; regenerate with --update-golden"


def test_every_grpc_rule_code_is_produced_by_a_fixture() -> None:
    """No ``grpc.*`` code is registered without a fixture, and each has a severity per profile."""
    produced = {code for report in _REPORTS.values() for entry in report["exchanges"] for code in _codes(entry)}
    registered = {code for code in RULES if code.startswith("grpc.")}
    assert produced == registered
    assert all(set(PROFILE_SEVERITIES[code]) == set(PROFILES) for code in registered)


def test_the_compiled_fixture_is_what_buf_makes_of_the_proto_file() -> None:
    """Where ``buf`` is installed, ``orders.proto`` compiles to descriptors that give the same report."""
    try:
        compiled = fixtures.compile_fixture()
    except ProtoCompileError as exc:
        pytest.skip(f"buf is not usable here: {exc}")
    source = grpc_source_of_model(fixtures.model(compiled))
    for encoding in fixtures.ENCODINGS:
        assert fixtures.check_calls(fixtures.load_calls(encoding), source=source) == _REPORTS[encoding]


# =============================================================================================
# Unchecked, never guessed
# =============================================================================================


def _broken_set() -> descriptor_pb2.FileDescriptorSet:
    """Descriptors whose service takes a message no file declares."""
    descriptors = descriptor_pb2.FileDescriptorSet()
    item = descriptors.file.add(name="broken.proto", package="a", syntax="proto3")
    service = item.service.add(name="S")
    service.method.add(name="M", input_type=".a.Missing", output_type=".a.Missing")
    return descriptors


@pytest.mark.parametrize("expect", ["valid", "invalid"])
@pytest.mark.parametrize(
    ("source", "fragment"),
    [
        (None, NO_GRPC_DESCRIPTORS),
        (GrpcSource(reason="its protobuf descriptors cannot be built (buf: syntax error)"), "syntax error"),
        (GrpcSource(descriptor_set=_broken_set()), "do not load"),
        (GrpcSource(), "no protobuf descriptors"),
    ],
)
def test_descriptors_that_cannot_be_built_leave_calls_unchecked(source: Any, fragment: str, expect: str) -> None:
    """The acceptance criterion: never passed, never failed, always with the reason."""
    entry = _entry({**_GET, "expect": expect}, source=source)
    assert entry["verdict"] == "unchecked" and entry["resolution"]["outcome"] == OUTCOME_NO_DESCRIPTORS
    assert fragment in entry["reason"] and not entry["findings"]


@pytest.mark.parametrize(
    ("method", "kind"), [("WatchOrders", "server"), ("UploadOrders", "client"), ("SyncOrders", "bidirectional")]
)
def test_a_streaming_method_is_unsupported_with_the_reason(method: str, kind: str) -> None:
    """Every kind of streaming method is named as such."""
    entry = _entry({"method": method, "request": {"orderId": "42"}})
    assert entry["verdict"] == "unchecked" and entry["resolution"]["outcome"] == OUTCOME_UNSUPPORTED
    assert entry["reason"].startswith("unsupported: streaming") and f"{kind}-streaming" in entry["reason"]


def test_an_unknown_service_or_method_is_unchecked_and_names_what_there_is() -> None:
    """The reason helps to find the name that was meant."""
    entry = _entry({**_GET, "service": "acme.Nope"})
    assert entry["resolution"]["outcome"] == OUTCOME_NO_SERVICE and "acme.orders.v1.Orders" in entry["reason"]
    entry = _entry({**_GET, "method": "DropOrder"})
    assert entry["verdict"] == "unchecked" and entry["resolution"]["outcome"] == OUTCOME_NO_METHOD
    assert "acme.orders.v1.Orders.GetOrder" in [item["operationId"] for item in entry["resolution"]["candidates"]]


def test_a_short_service_name_is_enough_when_only_one_has_it() -> None:
    """``Orders`` finds ``acme.orders.v1.Orders``; two services of that name are ambiguous."""
    assert _entry({**_GET, "service": "Orders"})["verdict"] == "passed"
    two = descriptor_pb2.FileDescriptorSet()
    for package in ("a", "b"):
        item = two.file.add(name=f"{package}.proto", package=package, syntax="proto3")
        item.message_type.add(name="M")
        item.service.add(name="Orders").method.add(name="Get", input_type=f".{package}.M", output_type=f".{package}.M")
    entry = _entry({**_GET, "service": "Orders"}, source=GrpcSource(descriptor_set=two))
    assert entry["resolution"]["outcome"] == OUTCOME_AMBIGUOUS and "a.Orders, b.Orders" in entry["reason"]


def test_files_are_loaded_after_the_files_they_import() -> None:
    """A descriptor set in any order loads."""
    assert fixtures.SOURCE.descriptor_set is not None
    turned = descriptor_pb2.FileDescriptorSet(file=list(reversed(fixtures.SOURCE.descriptor_set.file)))
    assert grpc_checker(GrpcSource(descriptor_set=turned))[0] is not None


@pytest.mark.parametrize(
    ("call", "fragment"),
    [
        ({"metadata": {"x-tenant": "acme"}}, "not recorded"),
        ({"requestBase64": _bytes(b"\x01\x00\x00\x00\x02ab")}, "compressed gRPC frame"),
        ({"reply": {}, "status": "NOT_FOUND"}, "no reply message to check"),
    ],
)
def test_a_side_without_a_readable_message_is_an_unchecked_part(call: Dict[str, Any], fragment: str) -> None:
    """Nothing was checked, so the call is unchecked; the part says why."""
    entry = _entry({"method": "GetOrder", **call})
    assert entry["verdict"] == "unchecked" and not entry["findings"]
    assert fragment in " ".join(part["reason"] for part in entry["unchecked"])


def test_a_text_body_is_read_as_json_or_left_unchecked() -> None:
    """A message kept as text (a log line) is proto3 JSON, or no message at all."""

    def check(text: str) -> Dict[str, Any]:
        operation = {"service": "Orders", "method": "GetOrder"}
        exchange = {"protocol": "grpc", "operation": operation, "request": {"body": {"text": text}}}
        spec = CheckSpec(ref="x", document={}, grpc=fixtures.SOURCE)
        return check_exchanges(spec, [normalize_exchange(exchange)])["exchanges"][0]

    failed = check('{"orderId": 42}')
    assert _codes(failed) == ["grpc.field.type"] and failed["findings"][0]["exchangePointer"] == "/request/body/text"
    assert check("order 42")["verdict"] == "unchecked"


# =============================================================================================
# Reading messages
# =============================================================================================


@pytest.mark.parametrize(
    ("reply", "codes"),
    [
        ("a string", ["grpc.field.type"]),
        (None, ["grpc.field.type"]),
        ({"id": None, "lines": None, "parent": None}, []),
        ({"id": "1", "channel": 5}, ["grpc.field.type"]),  # A closed enum takes no other number in JSON.
        ({"totalCents": "12", "total_cents": 12}, ["grpc.field.type"]),
        ({"totalCents": str(2**63)}, ["grpc.field.type"]),
        ({"lines": [None]}, ["grpc.field.type"]),
        ({"lines": {"sku": "A"}}, ["grpc.field.type"]),
        ({"stock": [1]}, ["grpc.field.type"]),
        ({"byRow": {"1": {"sku": "A", "x": 1}}}, ["grpc.field.unknown"]),
        ({"history": ["STATUS_NEW", "STATUS_LOST"]}, ["grpc.field.type"]),
        ({"detail": {}}, []),
        ({"detail": {"sku": "A"}}, ["grpc.field.type"]),
        ({"detail": {"@type": "x/google.protobuf.Timestamp", "value": "2026-12-02T10:00:00Z"}}, []),
        ({"detail": {"@type": "x/google.protobuf.Timestamp", "value": "soon"}}, ["grpc.field.type"]),
        ({"[acme.orders.v1.nope]": 1}, ["grpc.field.unknown"]),
        ({"lines": [{"sku": "A", "a/b": 1}]}, ["grpc.field.unknown"]),
    ],
)
def test_json_messages_are_read_as_the_proto3_mapping_reads_them(reply: Any, codes: List[str]) -> None:
    """The edges of the mapping: null, both spellings, 64-bit numbers, Any, extensions."""
    entry = _entry({"method": "GetOrder", "reply": reply})
    assert _codes(entry) == codes and entry["verdict"] == ("failed" if codes else "passed")


def test_deep_and_large_messages_are_bounded() -> None:
    """Nesting stops at protobuf's own limit, and one message reports at most 100 findings."""
    deep: Dict[str, Any] = {}
    for _ in range(150):
        deep = {"parent": deep}
    assert _codes(_entry({"method": "GetOrder", "reply": deep})) == ["grpc.field.type"]
    many = {f"field{number}": 1 for number in range(500)}
    assert len(_entry({"method": "GetOrder", "reply": many})["findings"]) == 100


def test_a_consumer_relies_only_on_what_the_reply_carries() -> None:
    """The consumer reading drops completeness from the reply, never from the request."""
    call = {"method": "GetOrder", "status": "OK"}
    assert _codes(_entry(call)) == ["grpc.message.missing"] and not _codes(_entry(call, mode="consumer"))
    lines = {"method": "GetOrder", "reply": {"lines": [{"quantity": 1}]}}
    assert _codes(_entry(lines)) == ["grpc.field.expected"] and not _codes(_entry(lines, mode="consumer"))
    assert _codes(_entry({"method": "GetOrder", "request": {}}, mode="consumer")) == ["grpc.field.required"]


@pytest.mark.parametrize(("profile", "verdict"), [("strict", "failed"), ("balanced", "passed"), ("lenient", "passed")])
def test_the_profile_decides_what_a_field_required_by_convention_is(profile: str, verdict: str) -> None:
    """An error under ``strict``, a warning under ``balanced``, a note under ``lenient``."""
    call = {"method": "PlaceOrder", "request": {"guestEmail": "ada@example.com"}}
    entry = _entry(call, policy=CheckPolicy(profile=profile))
    assert _codes(entry) == ["grpc.field.expected"] and entry["verdict"] == verdict


# =============================================================================================
# The report
# =============================================================================================


def test_a_batch_holds_calls_and_http_exchanges_and_coverage_lists_both() -> None:
    """A gRPC call is named by its method, streaming methods are not part of coverage."""
    document = {"openapi": "3.1.0", "paths": {"/x": {"get": {"operationId": "getX", "responses": {"200": {}}}}}}
    spec = CheckSpec(ref="x", document=document, grpc=fixtures.SOURCE)
    http = normalize_exchange({"request": {"method": "GET", "path": "/x"}})
    call = grpc_exchange({"service": "acme.orders.v1.Orders", **_GET})
    report = check_exchanges(spec, [call, http])
    first, second = report["exchanges"]
    assert first["request"] == {"method": "GRPC", "target": "/acme.orders.v1.Orders/GetOrder"}
    assert first["protocol"] == "grpc" and second["resolution"]["operation"]["path"] == "/x"
    assert first["resolution"]["operation"] == {
        "operationId": "acme.orders.v1.Orders.GetOrder",
        "method": "GRPC",
        "path": "/acme.orders.v1.Orders/GetOrder",
        "pointer": "/services/acme.orders.v1.Orders/methods/GetOrder",
        "protocol": "grpc",
        "service": "acme.orders.v1.Orders",
        "rpc": "GetOrder",
    }
    assert report["coverage"]["total"] == 4 and report["coverage"]["touched"] == 2
    assert report_coverage(document, report["exchanges"], None, None, fixtures.SOURCE) == report["coverage"]
    assert "acme.orders.v1.Orders.GetOrder" in [
        row["operationId"] for row in summary_of(report["exchanges"])["byOperation"]
    ]


def test_ignore_rules_name_a_call_by_its_method_or_its_path() -> None:
    """An ignore rule names the fully-qualified method or ``GRPC <procedure path>``."""
    call = {**_GET, "reply": {"nope": 1}}
    for operation in ("acme.orders.v1.Orders.GetOrder", "GRPC /acme.orders.v1.Orders/GetOrder"):
        rules = parse_ignore_rules([{"code": "grpc.field.*", "operation": operation, "reason": "Ships soon"}])
        assert _entry(call, policy=CheckPolicy(ignore=rules))["verdict"] == "passed"
    assert _entry(call)["verdict"] == "failed"


# =============================================================================================
# The exchange and the source
# =============================================================================================

_OPERATION = {"service": "a.S", "method": "M"}


def test_a_grpc_exchange_has_metadata_messages_and_a_grpc_status() -> None:
    """A status number is written as its name; headers are always there."""
    body = {"base64": ""}
    for number, name in enumerate(GRPC_STATUSES):
        response = {"status": number, "body": body}
        exchange = normalize_exchange({"protocol": "grpc", "operation": _OPERATION, "response": response})
        assert exchange["response"] == {"status": name, "headers": [], "body": body}
        assert normalize_exchange(exchange) == exchange
        assert not validate_exchange_document({"format": "apiome.contract.exchange/v1", "exchanges": [exchange]})


@pytest.mark.parametrize(
    ("exchange", "fragment"),
    [
        ({"operation": _OPERATION}, "needs a `request`"),
        ({"request": {}}, "needs an `operation`"),
        ({"request": {}, "operation": {"operationId": "x"}}, "needs an `operation`"),
        ({"request": {}, "operation": {"service": "", "method": "M"}}, "non-empty"),
        ({"request": {"method": "POST", "path": "/a.S/M"}, "operation": _OPERATION}, "unknown field `method`"),
        ({"response": {"status": 200}, "operation": _OPERATION}, "gRPC status"),
        ({"response": {}, "operation": _OPERATION}, "gRPC status"),
        ({"response": {"status": "ok"}, "operation": _OPERATION}, "gRPC status"),
        ({"request": {"body": {"base64": "?"}}, "operation": _OPERATION}, "not valid base64"),
        ({"request": {}, "operation": _OPERATION, "message": {"channel": "x"}}, "`message` needs"),
    ],
)
def test_a_malformed_grpc_exchange_is_refused_by_the_reader_and_the_schema(
    exchange: Dict[str, Any], fragment: str
) -> None:
    """The reader and the published JSON Schema refuse the same exchanges."""
    exchange = {"protocol": "grpc", **exchange}
    with pytest.raises(ExchangeParseError, match=fragment):
        normalize_exchange(exchange)
    assert validate_exchange_document({"format": "apiome.contract.exchange/v1", "exchanges": [exchange]})


@pytest.mark.parametrize("protocol", ["http", "graphql"])
def test_a_service_and_method_name_only_a_grpc_call(protocol: str) -> None:
    """The gRPC form of ``operation`` is refused on another protocol."""
    exchange = {"protocol": protocol, "operation": _OPERATION, "request": {"method": "POST", "path": "/x"}}
    with pytest.raises(ExchangeParseError):
        normalize_exchange(exchange)
    assert validate_exchange_document({"format": "apiome.contract.exchange/v1", "exchanges": [exchange]})


def test_the_grpc_source_is_detected_and_can_be_named() -> None:
    """Calls written plainly are told from exchange JSON, messages and GraphQL calls."""
    assert "grpc" in SOURCES
    loose = json.dumps([{"service": "a.S", "method": "M", "request": {}}])
    assert detect_source(loose) == "grpc"
    assert parse_exchange_input(loose) == parse_exchange_input(loose.encode(), source="grpc")
    assert detect_source(json.dumps({"protocol": "grpc", "operation": _OPERATION, "request": {}})) == "json"
    assert detect_source(json.dumps({"query": "{ me }"})) == "graphql"
    assert detect_source(json.dumps({"channel": "orders", "payload": {}})) == "message"
    assert detect_source("[]") == detect_source("{") == "json"


@pytest.mark.parametrize(
    ("text", "fragment", "code"),
    [
        ("{", "not valid JSON", "INPUT_MALFORMED"),
        ("7", "object or an array", "FORMAT_MISMATCH"),
        ("[]", "no gRPC calls", "INPUT_MALFORMED"),
        ("[7]", r"calls\[0\]: a gRPC call must be", "INPUT_MALFORMED"),
        ('{"service": "a.S", "request": {}}', "a `service` and a `method`", "INPUT_MALFORMED"),
        ('{"service": "a.S", "method": "M"}', "needs a `request`", "INPUT_MALFORMED"),
        ('{"service": "a.S", "method": "M", "request": {}, "requestBase64": ""}', "not both", "INPUT_MALFORMED"),
        ('{"service": "a.S", "method": "M", "request": {}, "metadata": 7}', "must be a map", "INPUT_MALFORMED"),
        ('{"service": "a.S", "method": "M", "request": {}, "metadata": {"a": 7}}', "a string", "INPUT_MALFORMED"),
        ('{"service": "a.S", "method": "M", "request": {}, "replyMetadata": {}}', "has none", "INPUT_MALFORMED"),
        ('{"service": "a.S", "method": "M", "status": "LOST"}', "gRPC status", "INPUT_MALFORMED"),
        ('{"service": "a.S", "method": "M", "body": {}}', "unknown field `body`", "INPUT_MALFORMED"),
    ],
)
def test_unreadable_calls_are_refused_naming_the_problem(text: str, fragment: str, code: str) -> None:
    """Every refusal names the call and the field."""
    with pytest.raises(ExchangeParseError, match=fragment) as caught:
        parse_grpc_calls(text)
    assert caught.value.code == code


# =============================================================================================
# Saved contracts
# =============================================================================================

_CASE = {
    "name": "Get an order",
    "protocol": "grpc",
    "operation": {"service": "acme.orders.v1.Orders", "method": "GetOrder"},
    "request": {
        "headers": [{"name": "authorization", "value": "Bearer FIXTURE-BEARER-7420"}],
        "body": {"json": {"orderId": "42", "password": "hunter2"}},
    },
    "response": {"status": "OK", "body": {"base64": "CgI0Mg=="}},
}


def test_a_grpc_case_is_stored_redacted_and_given_back_as_an_exchange() -> None:
    """Metadata and JSON messages are redacted like any exchange; the protocol and method survive."""
    document = {"openapi": "3.1.0", "paths": {"/x": {"get": {"responses": {"200": {}}}}}}

    def redact(exchange: Dict[str, Any]) -> Any:
        result = redact_case_exchange(exchange, document=document)
        return result.exchange, result.pointers

    stored = prepare_case(_CASE, redact=redact)
    again = stored.as_exchange()
    assert again["protocol"] == "grpc" and again["operation"] == _CASE["operation"]
    assert again["response"] == {"status": "OK", "headers": [], "body": {"base64": "CgI0Mg=="}}
    assert "FIXTURE-BEARER-7420" not in json.dumps(again) and "hunter2" not in json.dumps(again)
    assert "/request/body/json/password" in stored.redactions
    unnamed = {key: value for key, value in _CASE.items() if key != "name"}
    assert prepare_case(unnamed, redact=lambda e: (e, [])).name == "GRPC Orders/GetOrder"


def test_a_grpc_case_round_trips_through_a_contract_file() -> None:
    """The file keeps the protocol and the method, validates, and writes the case out on its own."""
    stored = prepare_case(_CASE, redact=lambda exchange: (exchange, []))
    case = {"name": stored.name, "expect": "valid", "operation": stored.operation, "exchange": stored.exchange}
    document = build_document({"name": "Shop", "project": "shop"}, [case])
    assert document["cases"][0]["operation"] == _CASE["operation"] and validate_contract_file(document) == []
    nameless = {key: value for key, value in document["cases"][0].items() if key != "operation"}
    assert validate_contract_file({**document, "cases": [nameless]})
    outside, files = externalize_cases(document)
    assert validate_contract_file(outside) == []
    again = resolve_cases(outside, read_file=lambda path: files[path].encode())
    assert again == resolve_cases(document, read_file=lambda path: b"") and again[0]["protocol"] == "grpc"


def test_saving_a_grpc_case_says_whether_it_lands_on_the_descriptors() -> None:
    """The save advice resolves a case against the bound version's descriptors."""
    stored = prepare_case(_CASE, redact=lambda exchange: (exchange, []))
    cases = [{"id": "c1", "position": 0, "name": "ok", "exchange": stored.as_exchange()}]
    spec = CheckSpec(ref="x", document={}, grpc=fixtures.SOURCE)
    advice = case_advice(BoundVersion(reference="x", document={}, spec=spec), cases)
    assert advice["cases"][0]["resolved"]
    assert advice["cases"][0]["operation"]["operationId"] == "acme.orders.v1.Orders.GetOrder"
    without = case_advice(BoundVersion(reference="x", document={}, spec=CheckSpec(ref="x", document={})), cases)
    assert without["cases"][0]["outcome"] == OUTCOME_NO_DESCRIPTORS


def test_a_run_reads_the_descriptors_for_coverage_only_when_it_checked_a_call() -> None:
    """Coverage of a run without gRPC cases never loads the descriptors."""
    plan = SimpleNamespace(spec=CheckSpec(ref="x", document={}, grpc=fixtures.SOURCE))
    assert _run_grpc(plan, [{"protocol": "grpc"}]) is fixtures.SOURCE
    assert _run_grpc(plan, [{"verdict": "passed"}]) is None


def test_a_grpc_case_is_no_part_of_the_http_surface_a_consumer_declares() -> None:
    """It declares no operation, and is not reported as one that could not be placed."""
    case = SimpleNamespace(exchange=grpc_exchange({"service": "S", **_GET}), kind="exchange", case_id="c1")
    surface, unresolved = surface_of_run({"paths": {}}, [case], [{"verdict": "passed"}], mode="consumer")
    assert not surface.operations and not unresolved


# =============================================================================================
# The version's descriptors
# =============================================================================================


def test_the_source_of_a_model_is_what_the_importer_kept() -> None:
    """Protobuf models have one (or a reason); any other model has none."""
    assert fixtures.SOURCE.required["acme.orders.v1.Line"] == ("sku",)
    assert fixtures.SOURCE.required_oneofs == {"acme.orders.v1.PlaceOrderRequest": ("buyer",)}
    assert grpc_source_of_model(SimpleNamespace(raw={"openapi": "3.1.0"}, format="openapi-3.1")) is None
    bare = grpc_source_of_model(SimpleNamespace(raw=None, format="protobuf"))
    assert bare is not None and bare.descriptor_set is None and bare.reason
    broken = grpc_source_of_model(SimpleNamespace(raw={"descriptor_set": "file {"}, format="protobuf", types=[]))
    assert broken is not None and "not readable" in str(broken.reason)
