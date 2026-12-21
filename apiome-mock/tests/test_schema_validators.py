"""Compiled, cached schema validators (RMK-22, #7746).

Validation used to merge the whole OpenAPI document into every schema, normalise the copy, check
it against the metaschema and build a new validator on every call, and synthesis validated again
at every nested object. These tests pin the fix: each document is normalised once, each schema's
validator is built once, and synthesis does not re-validate nested objects.
"""

from __future__ import annotations

import copy
import gc
from typing import Any

import pytest
from app.mock_routing import extract_operations

from apiome_mock import schema_synthesizer, schema_validators
from apiome_mock.schema_synthesizer import generate_example, validate_value
from apiome_mock.schema_validators import (
    SchemaValidators,
    normalize_openapi_schema,
    operation_request_schemas,
    precompile_operation_validators,
    validators_for_root,
)


def _spec(operation_count: int = 3) -> dict[str, Any]:
    """An OpenAPI document with ``operation_count`` operations sharing component schemas."""
    paths: dict[str, Any] = {}
    for index in range(operation_count):
        paths[f"/items{index}/{{itemId}}"] = {
            "parameters": [{"$ref": "#/components/parameters/ItemId"}],
            "post": {
                "parameters": [
                    {"name": "limit", "in": "query", "schema": {"type": "integer", "minimum": 1, "maximum": 100}},
                    {"name": "X-Trace", "in": "header", "schema": {"type": "string", "format": "uuid"}},
                ],
                "requestBody": {
                    "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Item"}}},
                },
                "responses": {"200": {"description": "ok"}},
            },
        }
    return {
        "openapi": "3.0.3",
        "info": {"title": "Validators", "version": "1.0.0"},
        "paths": paths,
        "components": {
            "parameters": {"ItemId": {"name": "itemId", "in": "path", "required": True, "schema": {"type": "integer"}}},
            "schemas": {
                "Item": {
                    "type": "object",
                    "required": ["name", "price"],
                    "properties": {
                        "name": {"type": "string"},
                        "price": {"type": "number", "minimum": 0, "exclusiveMinimum": True},
                        "child": {"$ref": "#/components/schemas/Item"},
                    },
                },
            },
        },
    }


class _Counter:
    """Counts calls to a wrapped callable."""

    def __init__(self, wrapped: Any) -> None:
        self.wrapped = wrapped
        self.calls = 0

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.calls += 1
        return self.wrapped(*args, **kwargs)


class _CountingDict(dict):  # type: ignore[type-arg]
    """A document node that counts how often it is walked (``items()``)."""

    walks = 0

    def items(self):  # type: ignore[no-untyped-def]
        type(self).walks += 1
        return super().items()


def test_repeated_validation_does_not_walk_the_whole_document_again() -> None:
    """The regression: ten validations walk an unrelated part of the document once, not ten times."""
    spec = _spec()
    spec["info"] = _CountingDict(title="Validators", version="1.0.0")
    _CountingDict.walks = 0
    schema = spec["components"]["schemas"]["Item"]

    for _ in range(10):
        assert validate_value({"name": "a", "price": 1}, schema, spec) is None
        assert validate_value(7, {"type": "integer"}, spec) is None

    # Before the fix every call merged and re-normalised the whole document: twenty walks.
    assert _CountingDict.walks <= 1


def test_repeated_validation_reuses_one_validator() -> None:
    """The same schema object maps to the same compiled validator."""
    spec = _spec()
    validators = validators_for_root(spec)
    schema = spec["components"]["schemas"]["Item"]
    first = validators.validator_for(schema)
    assert validators.validator_for(schema) is first
    assert validate_value({"name": "a", "price": 1}, schema, spec) is None
    assert validators.validator_for(schema) is first


def test_the_document_is_normalised_once_not_per_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """The whole document is walked once, however many schemas are validated against it."""
    spec = _spec()
    walked: list[Any] = []
    original = schema_validators.normalize_openapi_schema

    def spy(value: Any) -> Any:
        walked.append(value)
        return original(value)

    monkeypatch.setattr(schema_validators, "normalize_openapi_schema", spy)
    for _ in range(5):
        validate_value(3, {"type": "integer"}, spec)
        validate_value({"name": "a", "price": 1}, spec["components"]["schemas"]["Item"], spec)

    assert sum(1 for value in walked if value is spec) == 1


def test_synthesis_does_not_validate_every_nested_object(monkeypatch: pytest.MonkeyPatch) -> None:
    """A nested object tree is synthesized without validating each level (it was once per object)."""
    schema: dict[str, Any] = {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}}}
    for depth in range(5):
        schema = {"type": "object", "required": [f"level{depth}"], "properties": {f"level{depth}": schema}}
    counter = _Counter(schema_synthesizer.validate_value)
    monkeypatch.setattr(schema_synthesizer, "validate_value", counter)

    value = generate_example(schema, seed=1)

    assert counter.calls == 0
    assert validate_value(value, schema) is None


def test_synthesis_still_fills_required_properties_after_if_then() -> None:
    """Required properties added by ``then`` are still synthesized without the per-object loop."""
    schema = {
        "type": "object",
        "required": ["kind"],
        "properties": {"kind": {"const": "a"}, "extra": {"type": "integer"}},
        "if": {"properties": {"kind": {"const": "a"}}},
        "then": {"required": ["extra"], "properties": {"extra": {"type": "integer"}}},
    }
    value = generate_example(schema, seed=3)
    assert "extra" in value
    assert validate_value(value, schema) is None


def test_refs_resolve_against_the_document_without_merging_it() -> None:
    """``#/components/...`` refs (recursive ones included) resolve through the shared registry."""
    spec = _spec()
    body = {"$ref": "#/components/schemas/Item"}
    assert validate_value({"name": "a", "price": 2, "child": {"name": "b", "price": 1}}, body, spec) is None
    error = validate_value({"name": "a", "price": 2, "child": {"name": 5, "price": 1}}, body, spec)
    assert error == "child/name: 5 is not of type 'string'"


def test_openapi_30_boolean_exclusive_bounds_still_apply_through_refs() -> None:
    """``exclusiveMinimum: true`` in a referenced schema is honoured (the document is normalised)."""
    spec = _spec()
    error = validate_value({"name": "a", "price": 0}, {"$ref": "#/components/schemas/Item"}, spec)
    assert error is not None
    assert "price" in error


def test_the_document_is_not_mutated() -> None:
    """Normalising never writes into the caller's document."""
    spec = _spec()
    before = copy.deepcopy(spec)
    validate_value({"name": "a", "price": 1}, {"$ref": "#/components/schemas/Item"}, spec)
    assert spec == before


def test_normalize_returns_unchanged_nodes_as_they_are() -> None:
    """A document without boolean bounds is not copied; changed nodes are new objects."""
    plain = {"type": "object", "properties": {"n": {"type": "integer", "minimum": 0}}, "allOf": [{"type": "object"}]}
    assert normalize_openapi_schema(plain) is plain

    bounded = {"properties": {"n": {"minimum": 1, "exclusiveMinimum": True}}, "items": [{"type": "string"}]}
    normalized = normalize_openapi_schema(bounded)
    assert normalized == {"properties": {"n": {"exclusiveMinimum": 1}}, "items": [{"type": "string"}]}
    assert normalized["items"] is bounded["items"]
    assert bounded["properties"]["n"] == {"minimum": 1, "exclusiveMinimum": True}


def test_operation_request_schemas_lists_parameters_and_bodies() -> None:
    """Path-level ``$ref`` parameters are not the operation's; its own and its body's are listed."""
    spec = _spec(1)
    operation = spec["paths"]["/items0/{itemId}"]["post"]
    schemas = operation_request_schemas(operation, spec)
    assert schemas == [
        {"type": "integer", "minimum": 1, "maximum": 100},
        {"type": "string", "format": "uuid"},
        {"$ref": "#/components/schemas/Item"},
    ]
    with_ref = {"parameters": [{"$ref": "#/components/parameters/ItemId"}, {"$ref": "#/nope"}, "junk"]}
    assert operation_request_schemas(with_ref, spec) == [{"type": "integer"}]


def test_precompile_builds_every_request_validator_ahead_of_requests() -> None:
    """After precompilation a request's validations build nothing."""
    spec = _spec(4)
    operations = extract_operations(spec)
    validators = precompile_operation_validators(spec, operations)
    assert validators is validators_for_root(spec)
    assert len(validators) == 4 * 3

    operation = spec["paths"]["/items2/{itemId}"]["post"]
    for schema in operation_request_schemas(operation, spec):
        validate_value(1, schema, spec)
    assert len(validators) == 4 * 3


def test_a_compiled_set_lives_as_long_as_its_holder(monkeypatch: pytest.MonkeyPatch) -> None:
    """An anchored set is found by identity even after it left the recently-used list."""
    monkeypatch.setattr(schema_validators, "MAX_UNANCHORED_ROOTS", 1)
    spec = _spec(1)
    anchored = precompile_operation_validators(spec, extract_operations(spec))
    for _ in range(3):
        validators_for_root(_spec(1))
    gc.collect()
    assert validators_for_root(spec) is anchored


def test_the_cache_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    """Throw-away schemas cannot grow one set's cache past its limit."""
    monkeypatch.setattr(schema_validators, "MAX_CACHED_VALIDATORS", 5)
    validators = SchemaValidators(_spec(1))
    for index in range(20):
        assert validators.validate(index, {"type": "integer", "maximum": 100}) is None
    assert len(validators) == 5


def test_an_invalid_schema_is_reported_not_raised() -> None:
    """A schema that fails its metaschema answers ``invalid schema`` (and is cached as such)."""
    validators = SchemaValidators(None)
    schema = {"type": 5}
    assert validators.validate(1, schema) is not None
    assert str(validators.validate(1, schema)).startswith("invalid schema:")


def test_standalone_schemas_resolve_refs_against_themselves() -> None:
    """Without a document, a schema's ``#/$defs/...`` refs point into the schema itself."""
    schema = {"$defs": {"n": {"type": "integer"}}, "type": "object", "properties": {"n": {"$ref": "#/$defs/n"}}}
    assert validate_value({"n": 1}, schema) is None
    assert validate_value({"n": "x"}, schema) == "n: 'x' is not of type 'integer'"
    assert validate_value({"n": 1}, schema, {}) is None


def test_a_document_nested_too_deeply_is_reported_not_raised() -> None:
    """Compiling a pathological document never raises; its validations report the nesting."""
    deep: dict[str, Any] = {"type": "integer"}
    for _ in range(5000):
        deep = {"not": deep}
    spec = {
        "openapi": "3.1.0",
        "paths": {"/x": {"get": {"parameters": [{"name": "a", "in": "query", "schema": deep}]}}},
    }
    validators = precompile_operation_validators(spec, extract_operations(spec))
    assert validators.validate(1, {"type": "integer"}) == "<root>: schema nesting is too deep to validate"


@pytest.mark.parametrize("schema_id", [None, "https://example.test/payload"])
def test_a_schemas_own_defs_resolve_with_a_document_as_root(schema_id: str | None) -> None:
    """``#/$defs/...`` in a schema (with or without its own ``$id``) resolves with a non-empty root."""
    schema: dict[str, Any] = {
        "$defs": {"n": {"type": "integer"}},
        "type": "object",
        "properties": {"n": {"$ref": "#/$defs/n"}, "item": {"$ref": "#/components/schemas/Item"}},
    }
    if schema_id is not None:
        schema["$id"] = schema_id
    spec = _spec(1)
    assert validate_value({"n": 1}, schema, spec) is None
    assert validate_value({"n": "x"}, schema, spec) == "n: 'x' is not of type 'integer'"
    assert validate_value({"n": 1}, schema, {"openapi": "3.1.0", "paths": {}}) is None
    if schema_id is None:
        assert validate_value({"item": {"name": 5, "price": 1}}, schema, spec) == "item/name: 5 is not of type 'string'"


@pytest.mark.parametrize("bad_dialect", [5, []])
def test_a_malformed_schema_does_not_fail_precompilation(bad_dialect: Any) -> None:
    """A parameter schema that makes ``jsonschema`` raise is reported per request, not at compile."""
    spec = {
        "openapi": "3.1.0",
        "paths": {
            "/bad": {"get": {"parameters": [{"name": "a", "in": "query", "schema": {"$schema": bad_dialect}}]}},
            "/good": {"get": {"parameters": [{"name": "b", "in": "query", "schema": {"type": "integer"}}]}},
        },
    }
    validators = precompile_operation_validators(spec, extract_operations(spec))
    bad = spec["paths"]["/bad"]["get"]["parameters"][0]["schema"]
    good = spec["paths"]["/good"]["get"]["parameters"][0]["schema"]
    assert str(validators.validate("x", bad)).startswith("invalid schema:")
    assert validators.validate(1, good) is None


def test_a_conditionally_required_property_is_filled_at_the_depth_cap() -> None:
    """``then: {required: [x]}`` naming a parent property still yields ``x`` past the depth cap."""
    schema: dict[str, Any] = {
        "type": "object",
        "required": ["kind"],
        "properties": {"kind": {"const": "a"}, "extra": {"type": "integer"}},
        "if": {"properties": {"kind": {"const": "a"}}},
        "then": {"required": ["extra"]},
    }
    for _ in range(6):
        schema = {"type": "object", "required": ["n"], "properties": {"n": schema}}
    assert validate_value(generate_example(schema, seed=1), schema) is None
