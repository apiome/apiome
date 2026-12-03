"""A schema is checked as the spec writes it — SCT-9.1 (#7476).

Before this fix a type of an OpenAPI revision was validated against a JSON Schema projected from
the canonical model, which keeps no ``additionalProperties``, no ``nullable`` and no ``allOf``.
These tests pin the four defects found on 2026-12-02 in OpenAPI 3.0, OpenAPI 3.1 and Swagger 2.0,
and the keywords the projection could never carry (``oneOf``, ``anyOf``, ``discriminator``,
``patternProperties``, ``unevaluatedProperties``, ``$ref`` siblings, recursion).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest

from app.canonical_json_schema import build_type_json_schema
from app.openapi_normalizer import OpenApiNormalizer
from app.openapi_spec_schema import SpecSchemas, is_openapi_document
from app.schema_instance_synthesis import synthesize_instances
from app.schema_instance_validation import JsonValidationResult, validate_json_instance

DIALECTS = ("oas30", "oas31", "swagger20")


def _nullable(dialect: str, schema: Dict[str, Any]) -> Dict[str, Any]:
    """A schema that also admits ``null``, as each dialect writes it."""
    if dialect == "oas31":
        return {**schema, "type": [schema["type"], "null"]}
    return {**schema, "x-nullable" if dialect == "swagger20" else "nullable": True}


def _document(dialect: str, schemas: Dict[str, Any]) -> Dict[str, Any]:
    """A document of one dialect holding ``schemas`` (references are written ``#/components/schemas/X``)."""
    if dialect == "swagger20":
        text_schemas = _retarget(schemas)
        return {"swagger": "2.0", "info": {"title": "t", "version": "1"}, "paths": {}, "definitions": text_schemas}
    version = "3.0.3" if dialect == "oas30" else "3.1.0"
    return {"openapi": version, "info": {"title": "t", "version": "1"}, "paths": {}, "components": {"schemas": schemas}}


def _retarget(node: Any) -> Any:
    """Rewrite ``#/components/schemas/X`` references as Swagger 2.0 writes them."""
    if isinstance(node, dict):
        return {
            key: value.replace("#/components/schemas/", "#/definitions/")
            if key == "$ref" and isinstance(value, str)
            else _retarget(value)
            for key, value in node.items()
        }
    if isinstance(node, list):
        return [_retarget(item) for item in node]
    return node


def _check(document: Dict[str, Any], name: str, instance: Any) -> JsonValidationResult:
    """Validate an instance against a named schema of a document, as the validate route does."""
    found = SpecSchemas(document).named(name)
    assert found is not None, f"no schema named {name}"
    result = validate_json_instance(found.document, instance, dialect=found.dialect, retrieve=found.retrieve)
    assert result.validated and not result.diagnostics
    return result


def _keywords(result: JsonValidationResult) -> List[str]:
    return [finding.keyword for finding in result.findings]


def _order_schemas(dialect: str) -> Dict[str, Any]:
    """The schemas of the four defects."""
    return {
        "Closed": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"theme": {"type": "string"}},
        },
        "Counts": {
            "type": "object",
            "properties": {"unit": {"type": "string"}},
            "additionalProperties": {"type": "integer"},
        },
        "Note": {
            "type": "object",
            "required": ["text"],
            "properties": {"text": _nullable(dialect, {"type": "string"})},
        },
        "Base": {"type": "object", "required": ["id"], "properties": {"id": {"type": "integer"}}},
        "Order": {
            "allOf": [
                {"$ref": "#/components/schemas/Base"},
                {"type": "object", "required": ["total"], "properties": {"total": {"type": "number", "minimum": 0}}},
            ]
        },
    }


# --- The four defects, in every dialect ----------------------------------------------------------


@pytest.mark.parametrize("dialect", DIALECTS)
def test_additional_properties_false_refuses_an_extra_property(dialect: str) -> None:
    document = _document(dialect, _order_schemas(dialect))
    assert _check(document, "Closed", {"theme": "dark"}).valid is True
    refused = _check(document, "Closed", {"theme": "dark", "font": "mono"})
    assert refused.valid is False
    assert _keywords(refused) == ["additionalProperties"]


@pytest.mark.parametrize("dialect", DIALECTS)
def test_an_additional_properties_schema_is_applied_to_extra_values(dialect: str) -> None:
    document = _document(dialect, _order_schemas(dialect))
    assert _check(document, "Counts", {"apples": 3}).valid is True
    refused = _check(document, "Counts", {"apples": "three"})
    assert refused.valid is False
    assert [(finding.pointer, finding.keyword) for finding in refused.findings] == [("/apples", "type")]


@pytest.mark.parametrize("dialect", DIALECTS)
def test_a_nullable_property_accepts_null(dialect: str) -> None:
    document = _document(dialect, _order_schemas(dialect))
    assert _check(document, "Note", {"text": None}).valid is True
    assert _check(document, "Note", {"text": "hello"}).valid is True
    assert _keywords(_check(document, "Note", {"text": 5})) == ["type"]


@pytest.mark.parametrize("dialect", DIALECTS)
def test_all_of_keeps_the_constraints_of_every_branch(dialect: str) -> None:
    document = _document(dialect, _order_schemas(dialect))
    assert _check(document, "Order", {"id": 1, "total": 12.5}).valid is True
    missing = _check(document, "Order", {"total": 12.5})
    assert missing.valid is False and "required" in _keywords(missing)
    wrong = _check(document, "Order", {"id": 1, "total": "12.50"})
    assert [(finding.pointer, finding.keyword) for finding in wrong.findings] == [("/total", "type")]
    assert _check(document, "Order", {"id": 1, "total": -1}).valid is False


def test_the_projection_shows_the_defects_the_spec_schema_fixes() -> None:
    """The old path, on the same document: each wrong answer this fix replaces."""
    document = _document("oas30", _order_schemas("oas30"))
    api = OpenApiNormalizer().normalize(document)

    def projected(name: str, instance: Any) -> Optional[bool]:
        projection = build_type_json_schema(api, name)
        return validate_json_instance(projection.document, instance, dialect=projection.dialect).valid

    assert projected("Closed", {"theme": "dark", "font": "mono"}) is True
    assert projected("Counts", {"apples": "three"}) is True
    assert projected("Note", {"text": None}) is False
    assert projected("Order", {}) is True

    assert _check(document, "Closed", {"theme": "dark", "font": "mono"}).valid is False
    assert _check(document, "Counts", {"apples": "three"}).valid is False
    assert _check(document, "Note", {"text": None}).valid is True
    assert _check(document, "Order", {}).valid is False


def test_openapi_30_exclusive_bounds_are_read_as_30_writes_them() -> None:
    document = _document(
        "oas30", {"Price": {"type": "number", "minimum": 0, "exclusiveMinimum": True, "maximum": 10}}
    )
    assert _check(document, "Price", 0).valid is False
    assert _check(document, "Price", 0.5).valid is True
    assert _check(document, "Price", 10).valid is True


def test_nullable_is_not_an_openapi_31_keyword() -> None:
    """3.1 says ``type: [T, "null"]``; a stray ``nullable: true`` admits nothing, as in a contract check."""
    document = _document("oas31", {"Note": {"type": "string", "nullable": True}})
    assert _check(document, "Note", None).valid is False


# --- Keywords the projection never carried -------------------------------------------------------

_PETS = {
    "Cat": {
        "type": "object",
        "required": ["kind", "lives"],
        "properties": {"kind": {"type": "string", "enum": ["cat"]}, "lives": {"type": "integer"}},
    },
    "Dog": {
        "type": "object",
        "required": ["kind", "barks"],
        "properties": {"kind": {"type": "string", "enum": ["dog"]}, "barks": {"type": "boolean"}},
    },
    "Pet": {
        "oneOf": [{"$ref": "#/components/schemas/Cat"}, {"$ref": "#/components/schemas/Dog"}],
        "discriminator": {"propertyName": "kind", "mapping": {"cat": "#/components/schemas/Cat"}},
    },
    "Contact": {
        "type": "object",
        "anyOf": [{"required": ["email"]}, {"required": ["phone"]}],
        "properties": {"email": {"type": "string"}, "phone": {"type": "string"}},
    },
    "Loose": {"oneOf": [{"type": "object", "required": ["a"]}, {"type": "object", "required": ["b"]}]},
}


@pytest.mark.parametrize("dialect", ["oas30", "oas31"])
def test_one_of_needs_exactly_one_branch(dialect: str) -> None:
    document = _document(dialect, _PETS)
    assert _check(document, "Loose", {"a": 1}).valid is True
    assert _keywords(_check(document, "Loose", {"a": 1, "b": 2}))[0] == "oneOf"
    assert _check(document, "Loose", {}).valid is False


@pytest.mark.parametrize("dialect", ["oas30", "oas31"])
def test_any_of_needs_at_least_one_branch(dialect: str) -> None:
    document = _document(dialect, _PETS)
    assert _check(document, "Contact", {"email": "a@example.com"}).valid is True
    assert _check(document, "Contact", {"email": "a@example.com", "phone": "1"}).valid is True
    assert _keywords(_check(document, "Contact", {}))[0] == "anyOf"


@pytest.mark.parametrize("dialect", ["oas30", "oas31"])
def test_a_discriminated_one_of_is_decided_by_its_branches(dialect: str) -> None:
    """``oneOf`` decides validity; the discriminator is not a constraint of its own (as in a contract check)."""
    document = _document(dialect, _PETS)
    assert _check(document, "Pet", {"kind": "cat", "lives": 9}).valid is True
    assert _check(document, "Pet", {"kind": "dog", "barks": True}).valid is True
    assert _check(document, "Pet", {"kind": "cat", "barks": True}).valid is False
    assert _check(document, "Pet", {"kind": "bird"}).valid is False


def test_pattern_properties_are_applied() -> None:
    document = _document(
        "oas31",
        {
            "Labels": {
                "type": "object",
                "patternProperties": {"^x-": {"type": "string"}},
                "additionalProperties": False,
            }
        },
    )
    assert _check(document, "Labels", {"x-team": "core"}).valid is True
    assert _keywords(_check(document, "Labels", {"x-team": 7})) == ["type"]
    assert _keywords(_check(document, "Labels", {"team": "core"})) == ["additionalProperties"]


def test_unevaluated_properties_sees_through_all_of() -> None:
    document = _document(
        "oas31",
        {
            "Base": {"type": "object", "properties": {"id": {"type": "integer"}}},
            "Strict": {
                "allOf": [{"$ref": "#/components/schemas/Base"}],
                "properties": {"name": {"type": "string"}},
                "unevaluatedProperties": False,
            },
        },
    )
    assert _check(document, "Strict", {"id": 1, "name": "a"}).valid is True
    assert _keywords(_check(document, "Strict", {"id": 1, "extra": True})) == ["unevaluatedProperties"]


def test_keywords_beside_a_ref_are_applied() -> None:
    """A ``$ref`` with siblings (OpenAPI 3.1): the target and the siblings both hold."""
    document = _document(
        "oas31",
        {
            "Name": {"type": "string", "minLength": 1},
            "ShortName": {"$ref": "#/components/schemas/Name", "maxLength": 3},
            "Holder": {
                "type": "object",
                "properties": {"name": {"$ref": "#/components/schemas/Name", "pattern": "^[a-z]+$"}},
            },
        },
    )
    assert _check(document, "ShortName", "abc").valid is True
    assert _keywords(_check(document, "ShortName", "abcd")) == ["maxLength"]
    assert _keywords(_check(document, "ShortName", "")) == ["minLength"]
    assert _keywords(_check(document, "Holder", {"name": "ABC"})) == ["pattern"]


@pytest.mark.parametrize("dialect", DIALECTS)
def test_a_recursive_schema_is_followed_to_the_bottom(dialect: str) -> None:
    document = _document(
        dialect,
        {
            "Node": {
                "type": "object",
                "required": ["name"],
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string"},
                    "children": {"type": "array", "items": {"$ref": "#/components/schemas/Node"}},
                },
            }
        },
    )
    tree = {"name": "a", "children": [{"name": "b", "children": [{"name": "c"}]}]}
    assert _check(document, "Node", tree).valid is True
    tree["children"][0]["children"][0]["name"] = 3
    broken = _check(document, "Node", tree)
    assert [(finding.pointer, finding.keyword) for finding in broken.findings] == [
        ("/children/0/children/0/name", "type")
    ]


# --- Addressing ----------------------------------------------------------------------------------


@pytest.mark.parametrize("dialect", DIALECTS)
def test_names_and_misses(dialect: str) -> None:
    schemas = SpecSchemas(_document(dialect, _order_schemas(dialect)))
    assert schemas.names() == ["Base", "Closed", "Counts", "Note", "Order"]
    assert schemas.named("Ghost") is None
    found = schemas.named("Order")
    assert found is not None and found.name == "Order" and found.pointer == "/components/schemas/Order"
    assert found.dialect == "2020-12"


def test_a_name_with_pointer_characters_is_escaped() -> None:
    document = _document("oas31", {"a/b~c": {"type": "integer"}})
    found = SpecSchemas(document).named("a/b~c")
    assert found is not None and found.pointer == "/components/schemas/a~1b~0c"
    assert _check(document, "a/b~c", "x").valid is False


def test_a_schema_is_addressable_by_pointer() -> None:
    document = _document("oas30", {})
    document["paths"] = {
        "/orders": {
            "post": {
                "requestBody": {
                    "content": {"application/json": {"schema": {"type": "object", "required": ["id"]}}}
                },
                "responses": {"204": {"description": "done"}},
            }
        }
    }
    schemas = SpecSchemas(document)
    pointer = "/paths/~1orders/post/requestBody/content/application~1json/schema"
    found = schemas.at(pointer)
    assert found is not None and found.name is None
    result = validate_json_instance(found.document, {}, dialect=found.dialect, retrieve=found.retrieve)
    assert result.valid is False
    assert schemas.at("/paths/~1orders/post/nothing") is None
    assert schemas.at("/info/title") is None


def test_the_document_is_not_mutated() -> None:
    document = _document("oas30", _order_schemas("oas30"))
    before = repr(document)
    _check(document, "Note", {"text": None})
    assert repr(document) == before
    assert document["components"]["schemas"]["Note"]["properties"]["text"]["nullable"] is True


def test_a_reference_that_leaves_the_document_is_never_fetched() -> None:
    document = _document("oas31", {"Remote": {"$ref": "https://example.com/schemas/pet.json"}})
    found = SpecSchemas(document).named("Remote")
    assert found is not None
    result = validate_json_instance(found.document, {}, dialect=found.dialect, retrieve=found.retrieve)
    assert result.valid is None and result.validated is False
    assert [diagnostic.code for diagnostic in result.diagnostics] == ["INPUT_REFERENCE_UNRESOLVED"]


@pytest.mark.parametrize(
    "document,expected",
    [
        ({"openapi": "3.0.3"}, True),
        ({"openapi": "3.1.0"}, True),
        ({"openapi": "3.2.0"}, True),
        ({"swagger": "2.0"}, True),
        ({"asyncapi": "3.0.0"}, False),
        ({"openapi": "4.0.0"}, False),
        ({}, False),
        (None, False),
        ("openapi: 3.0.3", False),
    ],
)
def test_is_openapi_document(document: Any, expected: bool) -> None:
    assert is_openapi_document(document) is expected


# --- Payload generation reads the same schema ----------------------------------------------------


@pytest.mark.parametrize("dialect", DIALECTS)
@pytest.mark.parametrize("name", ["Closed", "Counts", "Note", "Order"])
def test_generated_payloads_are_judged_by_the_schema_they_were_made_from(dialect: str, name: str) -> None:
    """A generated valid instance passes, and a mutant fails, the very schema validation reads."""
    document = _document(dialect, _order_schemas(dialect))
    found = SpecSchemas(document).named(name)
    assert found is not None
    result = synthesize_instances(found.document, dialect=found.dialect, seed=7, retrieve=found.retrieve)
    assert result.verified
    kinds = {instance.kind for instance in result.instances}
    assert "minimal" in kinds and "mutant" in kinds
    for instance in result.instances:
        verdict = _check(document, name, instance.instance).valid
        assert verdict is (instance.kind != "mutant"), (instance.kind, instance.instance)


def test_a_mutant_breaks_a_constraint_the_projection_dropped() -> None:
    document = _document("oas30", _order_schemas("oas30"))
    found = SpecSchemas(document).named("Closed")
    assert found is not None
    result = synthesize_instances(found.document, dialect=found.dialect, seed=7, retrieve=found.retrieve)
    mutations = {instance.mutation.kind for instance in result.instances if instance.mutation is not None}
    assert "additional-properties-injected" in mutations
