"""Bodies beyond JSON and forms: XML, text, binary and line-based streams — SCT-2.6 (#7383).

Golden fixtures in ``tests/golden/contract_check_bodies/*.json`` (one per format: ``xml``, ``text``,
``binary``, ``ndjson``, ``event_stream``) each hold one spec and cases; a case names its ``side``
(``request`` or ``response``), the exchange, the rule codes the check must report (exactly), the
parts it must report unchecked, and optionally individual findings (a subset of their fields).
Every finding's exchange and spec pointers must resolve.

The XML Schema path (a WSDL or XSD revision) runs ``xmllint`` through IXH-5.1; it is tested with
the adapter's runner faked — accepted, rejected, and **missing**, which must leave the body
unchecked with the reason and never pass it.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

import pytest

from app.contract_check_bodies import (
    KIND_BINARY,
    KIND_EVENTS,
    KIND_LINES,
    KIND_TEXT,
    KIND_XML,
    MAX_ITEMS,
    _events,
    _lines,
    body_kind,
    is_xml_media_type,
)
from app.contract_check_findings import RULES
from app.contract_check_request import RequestChecker
from app.contract_check_resolve import OperationIndex, resolve_exchange
from app.contract_check_response import ResponseChecker
from app.contract_check_service import CheckSpec, check_exchanges
from app.contract_exchange import normalize_exchange
from app.external_linter_runner import FAILURE_UNAVAILABLE, RestrictedRunFailure, RestrictedRunSuccess
from app.pact_oas_schema import pointer_tokens
from app.xml_instance_validation import XmlValidationResult, validate_xml_instance

GOLDEN = Path(__file__).resolve().parent / "golden" / "contract_check_bodies"
FIXTURES = sorted(GOLDEN.glob("*.json"))
DOCS_PAGE = Path(__file__).resolve().parents[2] / "apiome-docs" / "docs" / "ship" / "contracts" / "check-a-payload.mdx"


def _fixture(path: Path) -> Dict[str, Any]:
    """Read one fixture file."""
    return json.loads(path.read_text(encoding="utf-8"))


CASES = [(f"{path.stem}: {case['name']}", path, case) for path in FIXTURES for case in _fixture(path)["cases"]]


def _resolves(document: Any, pointer: str) -> bool:
    """Whether a JSON Pointer names a node of a document."""
    node = document
    for token in pointer_tokens(pointer):
        if isinstance(node, Mapping) and token in node:
            node = node[token]
        elif isinstance(node, list) and token.isdigit() and int(token) < len(node):
            node = node[int(token)]
        else:
            return False
    return True


def _check(spec: Dict[str, Any], exchange: Dict[str, Any], side: str, **options: Any) -> Dict[str, Any]:
    """Check one side of one exchange and return its JSON form."""
    resolution = resolve_exchange(OperationIndex.from_document(spec), exchange)
    assert resolution.resolved, resolution.reason
    if side == "request":
        return RequestChecker(spec, **options).check(exchange, resolution).to_dict()
    return ResponseChecker(spec, **options).check(exchange, resolution).to_dict()


# =============================================================================================
# Golden cases
# =============================================================================================


def test_there_is_a_fixture_per_format() -> None:
    """XML, text, binary, NDJSON and event streams each have a fixture file."""
    assert {path.stem for path in FIXTURES} == {"xml", "text", "binary", "ndjson", "event_stream"}


@pytest.mark.parametrize(("case_id", "path", "case"), CASES, ids=[case_id for case_id, _p, _c in CASES])
def test_golden_case(case_id: str, path: Path, case: Dict[str, Any]) -> None:
    """Codes, unchecked parts and listed findings are as recorded; every pointer resolves."""
    spec = _fixture(path)["spec"]
    exchange = normalize_exchange(case["exchange"])
    result = _check(spec, exchange, case["side"])
    codes = sorted({finding["code"] for finding in result["findings"]})
    assert codes == sorted(case["codes"]), json.dumps(result, indent=1)
    assert sorted({entry["part"] for entry in result["unchecked"]}) == sorted(case["unchecked"]), json.dumps(
        result, indent=1
    )
    for expected in case.get("findings", []):
        assert any(
            all(finding.get(key) == value for key, value in expected.items()) for finding in result["findings"]
        ), f"no finding matches {expected}: {json.dumps(result['findings'], indent=1)}"
    for finding in result["findings"]:
        assert finding["code"] in RULES
        assert _resolves(exchange, finding["exchangePointer"]), finding
        assert _resolves(spec, finding["specPointer"]), finding
    for entry in result["unchecked"]:
        assert _resolves(exchange, entry["exchangePointer"]), entry
        assert entry["reason"]


def test_every_format_has_a_passing_and_a_failing_case() -> None:
    """Each fixture holds a case with no findings and one with a finding."""
    for path in FIXTURES:
        cases = _fixture(path)["cases"]
        assert any(not case["codes"] and not case["unchecked"] for case in cases), path.stem
        assert any(case["codes"] for case in cases), path.stem


def test_checking_twice_is_byte_identical() -> None:
    """The same body gives the same findings twice."""
    for _case_id, path, case in CASES:
        spec = _fixture(path)["spec"]
        exchange = normalize_exchange(case["exchange"])
        assert json.dumps(_check(spec, exchange, case["side"])) == json.dumps(_check(spec, exchange, case["side"]))


# =============================================================================================
# Readers
# =============================================================================================


@pytest.mark.parametrize(
    ("media", "schema", "kind"),
    [
        ("application/xml", None, KIND_XML),
        ("text/xml", None, KIND_XML),
        ("application/soap+xml", None, KIND_XML),
        ("application/x-ndjson", None, KIND_LINES),
        ("application/jsonl", None, KIND_LINES),
        ("application/json-seq", None, KIND_LINES),
        ("text/event-stream", None, KIND_EVENTS),
        ("text/plain", {"type": "string"}, KIND_TEXT),
        ("text/csv", None, KIND_TEXT),
        ("application/octet-stream", {"type": "object"}, KIND_BINARY),
        ("image/png", None, KIND_BINARY),
        ("application/vnd.acme", {"type": "string", "format": "binary"}, KIND_BINARY),
        ("text/plain", {"type": "string", "format": "byte"}, KIND_BINARY),
        ("application/vnd.acme", {"type": "object"}, None),
    ],
)
def test_body_kind(media: str, schema: Any, kind: Optional[str]) -> None:
    """Each media type (and binary schema) picks its reader; an unknown one picks none."""
    assert body_kind(media, schema) == kind


def test_is_xml_media_type() -> None:
    """XML types, any ``+xml``; not JSON."""
    assert is_xml_media_type("application/atom+xml") and is_xml_media_type("TEXT/XML")
    assert not is_xml_media_type("application/json") and not is_xml_media_type(None)


def test_event_stream_parsing() -> None:
    """Fields, comments, multi-line data, retry, CRLF and a final event without a blank line."""
    text = "event: a\r\nid: 7\r\ndata: one\r\ndata: two\r\nretry: 30\r\n\r\n: comment\n\ndata:x\nretry: soon"
    assert _events(text) == [
        {"event": "a", "id": "7", "data": "one\ntwo", "retry": 30},
        {"data": "x", "retry": "soon"},
    ]


def test_line_parsing() -> None:
    """Blank lines are skipped; json-seq splits on RS; positions are 1-based."""
    assert _lines('{"a":1}\n\n {"b":2} \n', "application/x-ndjson") == [(1, '{"a":1}'), (3, '{"b":2}')]
    assert _lines('\x1e{"a":1}\n\x1e\n\x1e{"b":2}', "application/json-seq") == [(1, '{"a":1}'), (3, '{"b":2}')]


def test_a_long_stream_is_checked_up_to_the_item_limit() -> None:
    """Past MAX_ITEMS lines the rest is unchecked with the reason."""
    path = GOLDEN / "ndjson.json"
    spec = _fixture(path)["spec"]
    text = "\n".join('{"id": 1}' for _ in range(MAX_ITEMS + 5))
    exchange = normalize_exchange(
        {
            "request": {
                "method": "POST",
                "path": "/events",
                "headers": [{"name": "Content-Type", "value": "application/x-ndjson"}],
                "body": {"contentType": "application/x-ndjson", "text": text},
            }
        }
    )
    result = _check(spec, exchange, "request")
    assert result["findings"] == []
    assert [entry["reason"] for entry in result["unchecked"]] == [f"only the first {MAX_ITEMS:,} lines were checked"]


# =============================================================================================
# The revision's XML Schema (WSDL / XSD sources)
# =============================================================================================

XSD = """<?xml version="1.0" encoding="UTF-8"?>
<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema">
  <xs:element name="note">
    <xs:complexType><xs:sequence>
      <xs:element name="to" type="xs:string"/>
      <xs:element name="priority" type="xs:integer"/>
    </xs:sequence></xs:complexType>
  </xs:element>
</xs:schema>
"""

XSD_SPEC: Dict[str, Any] = {
    "openapi": "3.1.0",
    "info": {"title": "Notes", "version": "1"},
    "paths": {
        "/notes": {
            "post": {
                "operationId": "sendNote",
                "requestBody": {"content": {"application/xml": {"schema": {"type": "object"}}}},
                "responses": {"200": {"description": "ok", "content": {"text/xml": {"schema": {"type": "object"}}}}},
            }
        }
    },
}


class _FakeRunner:
    """A RestrictedRunner stand-in returning one scripted outcome."""

    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.calls = 0

    async def run_spec(self, spec: Any, args: Sequence[str] = (), **_: Any) -> Any:
        self.calls += 1
        return self.outcome


def _success(exit_code: int, stderr: str = "") -> RestrictedRunSuccess:
    """An xmllint run that ended with ``exit_code``."""
    return RestrictedRunSuccess(
        key="xmllint", argv=("xmllint",), exit_code=exit_code, stdout="", stderr=stderr, duration_ms=1
    )


def _validator(outcome: Any) -> Tuple[Any, _FakeRunner]:
    """An XmlSchemaValidator running the real IXH-5.1 code over a faked runner."""
    runner = _FakeRunner(outcome)

    def validate(schema: str, instance: str) -> XmlValidationResult:
        return asyncio.run(validate_xml_instance(schema, instance, max_findings=50, runner=runner))

    return validate, runner


def _note_exchange(text: str, side: str) -> Dict[str, Any]:
    """A note exchange carrying ``text`` on one side."""
    body = {"contentType": "application/xml", "text": text}
    request: Dict[str, Any] = {"method": "POST", "path": "/notes"}
    exchange: Dict[str, Any] = {"request": request}
    if side == "request":
        request["headers"] = [{"name": "Content-Type", "value": "application/xml"}]
        request["body"] = body
    else:
        exchange["response"] = {
            "status": 200,
            "headers": [{"name": "Content-Type", "value": "text/xml"}],
            "body": {**body, "contentType": "text/xml"},
        }
    return normalize_exchange(exchange)


@pytest.mark.parametrize("side", ["request", "response"])
def test_xml_schema_accepts(side: str) -> None:
    """xmllint accepts the body: no finding, nothing unchecked."""
    validate, runner = _validator(_success(0))
    result = _check(
        XSD_SPEC,
        _note_exchange("<note><to>Ada</to><priority>1</priority></note>", side),
        side,
        xml_schema=XSD,
        xml_validator=validate,
    )
    assert result["findings"] == [] and result["unchecked"] == [] and runner.calls == 1


@pytest.mark.parametrize("side", ["request", "response"])
def test_xml_schema_rejects(side: str) -> None:
    """xmllint's rejection becomes a body.schema finding naming the element and the line."""
    stderr = (
        "instance.xml:1: element priority: Schemas validity error : Element 'priority': "
        "'high' is not a valid value of the atomic type 'xs:integer'.\ninstance.xml fails to validate\n"
    )
    validate, _runner = _validator(_success(3, stderr))
    result = _check(
        XSD_SPEC,
        _note_exchange("<note><to>Ada</to><priority>high</priority></note>", side),
        side,
        xml_schema=XSD,
        xml_validator=validate,
    )
    [finding] = result["findings"]
    assert finding["code"] == f"{side}.body.schema"
    assert "at /priority" in finding["message"] and "(line 1)" in finding["message"]
    assert "XML Schema" in finding["message"]
    assert _resolves(XSD_SPEC, finding["specPointer"])


@pytest.mark.parametrize("side", ["request", "response"])
def test_a_missing_xml_toolchain_is_unchecked_never_passed(side: str) -> None:
    """No xmllint: the body is unchecked with the reason, and there is no finding — never a pass."""
    validate, _runner = _validator(
        RestrictedRunFailure(
            key="xmllint", argv=("xmllint",), kind=FAILURE_UNAVAILABLE, message="tool 'xmllint' is not available"
        )
    )
    result = _check(
        XSD_SPEC,
        _note_exchange("<note><to>Ada</to><priority>1</priority></note>", side),
        side,
        xml_schema=XSD,
        xml_validator=validate,
    )
    assert result["findings"] == []
    [entry] = result["unchecked"]
    assert entry["part"] == "body" and "xmllint" in entry["reason"]


def test_an_unsafe_body_never_reaches_xmllint() -> None:
    """A DTD is refused by the hardened parser first: unchecked, and the tool is not run."""
    validate, runner = _validator(_success(0))
    text = '<?xml version="1.0"?><!DOCTYPE note [<!ENTITY x "y">]><note><to>&x;</to></note>'
    result = _check(XSD_SPEC, _note_exchange(text, "request"), "request", xml_schema=XSD, xml_validator=validate)
    assert result["findings"] == [] and [entry["part"] for entry in result["unchecked"]] == ["body"]
    assert runner.calls == 0


def test_the_check_service_passes_the_revision_xml_schema_on() -> None:
    """check_exchanges hands the spec's XML Schema and the validator to both checkers."""
    validate, runner = _validator(_success(0))
    spec = CheckSpec(ref="project/notes/1", document=XSD_SPEC, xml_schema=XSD)
    report = check_exchanges(
        spec,
        [_note_exchange("<note><to>Ada</to><priority>1</priority></note>", "request")],
        xml_validator=validate,
    )
    assert report["verdict"] == "passed" and runner.calls == 1


def test_without_an_xml_schema_the_xml_object_is_used() -> None:
    """No revision XML Schema: the body is read through the schema (an object here), not xmllint."""
    validate, runner = _validator(_success(0))
    result = _check(XSD_SPEC, _note_exchange("<note><to>Ada</to></note>", "request"), "request", xml_validator=validate)
    assert result["findings"] == [] and runner.calls == 0


def test_the_docs_page_has_a_body_formats_section() -> None:
    """check-a-payload.mdx documents every body format."""
    text = DOCS_PAGE.read_text(encoding="utf-8")
    assert "## Body formats" in text
    for word in ("XML", "text/event-stream", "application/x-ndjson", "contentMediaType", "itemSchema", "xmllint"):
        assert word in text, word
