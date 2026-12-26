"""Valid schema content is never refused, misreported or lost by the CLI's local checks (#7686).

JSON Schema patterns are ECMAScript, unanchored regular expressions. The local checks used to judge
them with Python's ``re``: a valid pattern was refused, and one that backtracks hung the command.
A number JSON cannot carry (``NaN``, ``Infinity``) was uploaded as a bare ``NaN``.
"""

from __future__ import annotations

import json
import time

import pytest
from typer.testing import CliRunner

from apiome_cli.exit_codes import EXIT_USAGE
from apiome_cli.import_.json_schema import (
    JsonSchemaStructureError,
    validate_json_schema_structure,
    validate_json_schema_type_structure,
)
from apiome_cli.import_.openapi import OpenApiStructureError, validate_openapi_structure
from apiome_cli.import_.source import parse_mapping_document
from apiome_cli.import_.spec_import import document_bytes_from_spec
from apiome_cli.main import app
from apiome_cli.primitive_import import convert_rows
from apiome_cli.property_create import check_examples

VERSIONS = ["2.0", "3.0.3", "3.1.0", "3.2.0"]

#: Valid ECMAScript that Python's ``re`` cannot compile.
ECMA_PATTERNS = [r"^\p{L}+$", r"(?<year>\d{4})", r"^[^]*$", r"^\u{1F600}$", r"^(?<a>x)\k<a>$"]

#: Valid ECMAScript in which the ``regex`` engine sees a backwards range or nothing to repeat.
MISREAD_PATTERNS = ["[]z-a]", "[^]z-a]", r"[\uD83D\uDE00-\uD83D\uDE4F]", "{,5}", "a{,5}*", "[[:alpha:]--a]"]

#: Broken in every dialect.
BROKEN_PATTERNS = ["^(a$", "a)", "[a-z", "a\\", "*abc", "a**", "a{2,1}", "[z-a]", r"\p{L}[z-a]"]

#: Backtracks for longer than anybody waits on ``SLOW_TEXT``.
SLOW_PATTERN = "^(a|aa)+$"
SLOW_TEXT = "a" * 60 + "!"


def _document(schema: dict, version: str = "3.1.0") -> dict:
    """A document of the given OpenAPI (or Swagger 2.0) version holding one schema."""
    info = {"title": "t", "version": "1"}
    if version == "2.0":
        parameter = {"name": "q", "in": "query", **schema}
        operation = {"parameters": [parameter], "responses": {"200": {"description": "OK"}}}
        return {
            "swagger": "2.0",
            "info": info,
            "paths": {"/a": {"get": operation}},
            "definitions": {"Subject": schema},
        }
    return {"openapi": version, "info": info, "paths": {}, "components": {"schemas": {"Subject": schema}}}


def _notices(document: dict) -> list[str]:
    notices: list = []
    validate_openapi_structure(document, notices=notices)
    return [notice.message for notice in notices]


# ---- patterns: valid ones -------------------------------------------------------------------------


@pytest.mark.parametrize("version", VERSIONS)
@pytest.mark.parametrize("pattern", ECMA_PATTERNS)
def test_openapi_accepts_an_ecmascript_pattern(pattern: str, version: str) -> None:
    assert _notices(_document({"type": "string", "pattern": pattern}, version)) == []


@pytest.mark.parametrize("pattern", ECMA_PATTERNS)
def test_json_schema_accepts_an_ecmascript_pattern(pattern: str) -> None:
    schema = {"type": "object", "properties": {"a": {"type": "string", "pattern": pattern}}}
    validate_json_schema_structure(schema)
    validate_json_schema_type_structure({"$schema": "http://json-schema.org/draft-07/schema#", **schema})


@pytest.mark.parametrize("pattern", ECMA_PATTERNS + MISREAD_PATTERNS)
def test_primitives_import_accepts_an_ecmascript_pattern(pattern: str) -> None:
    rows, outcomes = convert_rows([{"name": "n", "base": "string", "pattern": pattern}])
    assert outcomes == []
    assert rows[0].schema["pattern"] == pattern


# ---- patterns: broken ones ------------------------------------------------------------------------


@pytest.mark.parametrize("pattern", BROKEN_PATTERNS)
def test_a_pattern_no_dialect_accepts_is_still_reported(pattern: str) -> None:
    schema = {"type": "string", "pattern": pattern}
    _, outcomes = convert_rows([{"name": "n", "schema": schema}])
    # Said once, not by the pattern check and again by the schema check.
    assert outcomes[0].message.startswith("pattern: not a regular expression (")
    assert ";" not in outcomes[0].message
    with pytest.raises(JsonSchemaStructureError):
        validate_json_schema_structure(schema)
    for version in VERSIONS[1:]:
        assert len(_notices(_document(schema, version))) == 1


# ---- patterns: values checked against them --------------------------------------------------------


@pytest.mark.parametrize("version", VERSIONS)
@pytest.mark.parametrize(
    "schema",
    [
        {"type": "string", "pattern": "^https?://", "default": "https://example.com"},
        {"type": "string", "pattern": r"^\p{L}+$", "default": "é"},
        {"type": "string", "pattern": r"(?<year>\d{4})", "default": "in 2020"},
    ],
)
def test_a_default_matching_its_pattern_is_not_reported(schema: dict, version: str) -> None:
    assert _notices(_document(schema, version)) == []


@pytest.mark.parametrize("version", VERSIONS)
def test_a_default_not_matching_its_pattern_is_reported(version: str) -> None:
    messages = _notices(_document({"type": "string", "pattern": r"^\p{L}+$", "default": "12"}, version))
    assert len(messages) == 1 and "'12' does not match" in messages[0]


def test_examples_are_checked_against_an_ecmascript_pattern() -> None:
    errors, warnings = check_examples({"type": "string", "pattern": r"^\p{L}+$"}, ["é", "12"])
    assert [error.field for error in errors] == ["examples[1]"]
    assert warnings == []


def test_an_example_of_an_uncheckable_pattern_is_a_warning_and_the_rest_are_checked() -> None:
    errors, warnings = check_examples({"type": "string", "pattern": "^[^]*$"}, ["x", 5])
    assert [error.field for error in errors] == ["examples[1]"]
    assert len(warnings) == 1 and "examples[0]" in warnings[0]


def test_pattern_named_properties_are_checked() -> None:
    schema = {
        "type": "object",
        "properties": {"id": {}},
        "patternProperties": {r"^\p{L}+$": {"type": "integer"}},
        "additionalProperties": False,
    }
    errors, warnings = check_examples(schema, [{"é": 1, "id": 1}, {"é": "x"}, {"12": 1}])
    assert [error.field for error in errors] == ["examples[1]", "examples[2]"]
    assert "'12' was unexpected" in errors[1].message
    assert warnings == []


def test_unevaluated_properties_with_pattern_names_are_left_to_the_server() -> None:
    schema = {
        "type": "object",
        "allOf": [{"patternProperties": {r"^\p{L}+$": {"type": "integer"}}}],
        "unevaluatedProperties": False,
    }
    errors, warnings = check_examples(schema, [{"é": 1}])
    assert errors == [] and len(warnings) == 1
    errors, warnings = check_examples({"properties": {"a": {}}, "unevaluatedProperties": False}, [{"b": 1}])
    assert len(errors) == 1 and warnings == []


# ---- patterns: time -------------------------------------------------------------------------------


@pytest.mark.parametrize("version", VERSIONS)
@pytest.mark.parametrize(
    "schema",
    [
        {"type": "string", "pattern": SLOW_PATTERN, "default": SLOW_TEXT},
        {
            "type": "object",
            "patternProperties": {SLOW_PATTERN: {}},
            "additionalProperties": False,
            "default": {SLOW_TEXT: 1},
        },
    ],
)
def test_a_backtracking_pattern_does_not_hang_the_openapi_check(schema: dict, version: str) -> None:
    if version == "2.0" and "patternProperties" in schema:
        document = _document({"type": "string"}, version)
        document["definitions"]["Subject"] = schema
    else:
        document = _document(schema, version)
    started = time.monotonic()
    _notices(document)
    assert time.monotonic() - started < 10


@pytest.mark.parametrize(
    "schema, example",
    [
        ({"type": "string", "pattern": SLOW_PATTERN}, SLOW_TEXT),
        ({"type": "object", "patternProperties": {SLOW_PATTERN: {}}}, {SLOW_TEXT: 1}),
    ],
)
def test_a_backtracking_pattern_does_not_hang_primitives_import(schema: dict, example: object) -> None:
    started = time.monotonic()
    rows, outcomes = convert_rows([{"name": "n", "schema": {**schema, "examples": [example]}}])
    assert time.monotonic() - started < 10
    # Not judged here: the row goes to the server as written.
    assert outcomes == [] and rows[0].schema["examples"] == [example]


# ---- the validator follows the document's version -------------------------------------------------


def test_the_validator_follows_the_documents_version() -> None:
    """Several types, and any of them for a value, are valid from 3.1 on and not in 3.0."""
    schemas = [
        {"type": ["string", "integer"], "default": 5},
        {"type": ["string", "integer"], "enum": ["auto", 1, 2]},
    ]
    for schema in schemas:
        assert _notices(_document(schema, "3.1.0")) == []
        assert _notices(_document(schema, "3.2.0")) == []
        with pytest.raises(OpenApiStructureError):
            validate_openapi_structure(_document(schema, "3.0.3"))


# ---- content that used to be rewritten is uploaded as written ----------------------------------------


@pytest.mark.parametrize(
    "schema",
    [
        {"allOf": [{"$ref": "#/components/schemas/Pet"}, {"type": "object", "required": ["name", "breed"]}]},
        {"type": "string", "pattern": r"^\p{L}+$", "default": "é"},
        {"type": ["string", "integer"], "enum": ["auto", 1, 2], "default": 5},
        {"enum": [1, True, "1"]},
        {"type": "number", "default": "NaN"},
        {"type": "string", "format": "password", "default": ""},
        {
            "type": "object",
            "properties": {
                name: {"type": "string"} for name in ("required", "enum", "type", "default", "example")
            },
        },
    ],
)
def test_the_uploaded_bytes_hold_the_schema_as_written(schema: dict) -> None:
    document = _document(schema)
    document["components"]["schemas"]["Pet"] = {"type": "object", "properties": {"name": {"type": "string"}}}
    written = json.dumps(document)
    validate_openapi_structure(document, notices=[])
    assert json.dumps(json.loads(document_bytes_from_spec(document))) == written


# ---- numbers JSON cannot carry --------------------------------------------------------------------


@pytest.mark.parametrize("literal, shown", [(".nan", "NaN"), (".inf", "Infinity"), ("-.inf", "-Infinity")])
def test_a_yaml_number_json_cannot_carry_is_refused_with_its_place(literal: str, shown: str) -> None:
    text = f"openapi: 3.1.0\npaths:\n  /a:\n    x-list: [1, {literal}]\n"
    with pytest.raises(ValueError) as caught:
        parse_mapping_document(text, source="spec.yaml", suffix=".yaml")
    assert f"{shown} at /paths/~1a/x-list/1" in str(caught.value)


@pytest.mark.parametrize("suffix", [".json", None])
def test_a_json_nan_literal_is_refused(suffix: str | None) -> None:
    with pytest.raises(ValueError, match="NaN at /default"):
        parse_mapping_document('{"default": NaN}', source="-", suffix=suffix)


def test_document_bytes_never_hold_a_bare_nan() -> None:
    with pytest.raises(ValueError):
        document_bytes_from_spec({"default": float("nan")})


def test_a_primitive_row_with_nan_is_invalid() -> None:
    rows, outcomes = convert_rows([{"name": "n", "base": "number", "default": float("nan")}])
    assert rows == []
    assert "NaN at /default" in outcomes[0].message


@pytest.mark.parametrize("command", ["openapi", "auto"])
def test_import_exits_2_on_nan_before_any_request(command: str, tmp_path) -> None:
    source = tmp_path / "spec.yaml"
    source.write_text(
        "openapi: 3.1.0\ninfo: {title: t, version: '1'}\npaths: {}\n"
        "components: {schemas: {A: {type: number, default: .nan}}}\n",
        encoding="utf-8",
    )
    env = {
        "APIOME_API_KEY": "obj_test_key",
        "APIOME_BASE_URL": "http://localhost:8000",
        "APIOME_TENANT_ID": "acme",
    }
    result = CliRunner().invoke(app, ["import", command, str(source)], env=env)
    assert result.exit_code == EXIT_USAGE
    assert "NaN at /components/schemas/A/default" in result.output
