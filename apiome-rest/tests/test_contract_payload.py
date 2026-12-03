"""The ``apiome.contract.payload/v1`` document — SCT-9.3 (#7478)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import pytest
from jsonschema import Draft202012Validator

from app.contract_exchange import MAX_BODY_BYTES, ExchangeParseError
from app.contract_payload import FORMAT, parse_payload
from app.contract_payload_schema import SCHEMA_PATH, SCHEMA_URL, payload_schema

_PUBLISHED = Path(__file__).resolve().parents[2] / "apiome-docs" / "static" / "contracts" / "contract-payload.v1.json"
_POINTER = "/paths/~1orders/post/requestBody/content/application~1json/schema"


def _document(**changes: Any) -> Dict[str, Any]:
    """A valid document with some fields changed; ``None`` leaves a field out."""
    document = {"schema": "Order", "body": {"json": {"id": 1}}, **changes}
    return {key: value for key, value in document.items() if value is not None}


def test_a_document_is_returned_in_canonical_form() -> None:
    parsed = parse_payload({"expect": "invalid", "body": {"json": [1]}, "schema": " Order ", "name": "One"})
    assert list(parsed.items()) == [
        ("format", FORMAT),
        ("name", "One"),
        ("schema", "Order"),
        ("body", {"json": [1]}),
        ("expect", "invalid"),
    ]
    assert parse_payload(parsed) == parsed


@pytest.mark.parametrize(
    "body", [{"json": None}, {"text": "{}", "contentType": "application/json"}, {"base64": "e30="}]
)
def test_every_body_form_and_a_pointer_are_accepted(body: Dict[str, Any]) -> None:
    parsed = parse_payload(_document(schema=_POINTER, body=body))
    assert parsed["schema"] == _POINTER and parsed["body"] == body and parsed["expect"] == "valid"


@pytest.mark.parametrize(
    ("value", "code", "location"),
    [
        ([], "INPUT_MALFORMED", "payload"),
        (_document(operation="x"), "INPUT_MALFORMED", "operation"),
        (_document(format="apiome.contract.exchange/v1"), "FORMAT_MISMATCH", "format"),
        (_document(name=" "), "INPUT_MALFORMED", "name"),
        (_document(name="n" * 201), "LIMIT_EXCEEDED", "name"),
        (_document(schema=None), "INPUT_MALFORMED", "schema"),
        (_document(schema=3), "INPUT_MALFORMED", "schema"),
        (_document(schema="/components/~2"), "INPUT_MALFORMED", "schema"),
        (_document(schema="/" + "a" * 2000), "LIMIT_EXCEEDED", "schema"),
        (_document(body=None), "INPUT_MALFORMED", "body"),
        (_document(body={"json": 1, "text": "1"}), "INPUT_MALFORMED", "body"),
        (_document(body={"text": "a" * (MAX_BODY_BYTES + 1)}), "LIMIT_EXCEEDED", "body"),
        (_document(expect="maybe"), "INPUT_MALFORMED", "expect"),
    ],
)
def test_a_refusal_names_the_field(value: Any, code: str, location: str) -> None:
    with pytest.raises(ExchangeParseError) as caught:
        parse_payload(value)
    assert (caught.value.code, caught.value.location) == (code, location)


def test_the_json_schema_agrees_with_the_reader() -> None:
    schema = payload_schema()
    Draft202012Validator.check_schema(schema)
    assert schema["$id"] == SCHEMA_URL and schema["properties"]["format"]["const"] == FORMAT
    validator = Draft202012Validator(schema)
    for valid in (_document(), _document(name="n", schema=_POINTER, expect="invalid"), parse_payload(_document())):
        assert validator.is_valid(valid)
    for invalid in (
        _document(schema=None),
        _document(schema="/components/~2"),
        _document(body={"json": 1, "text": "1"}),
        _document(expect="maybe"),
        _document(operation="x"),
    ):
        assert not validator.is_valid(invalid)


def test_the_published_schema_is_the_servers() -> None:
    if not _PUBLISHED.parent.exists():
        pytest.skip("apiome-docs is not checked out beside apiome-rest (a packaged image)")
    assert json.loads(_PUBLISHED.read_text(encoding="utf-8")) == json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
