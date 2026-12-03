"""Find the schemas a payload fits — SCT-9.12 (#7487).

* **The order**: no errors first, fewest findings, most properties declared; schemas that accept nearly
  anything last; the same for the same input, whatever order the document writes its schemas in.
* **Never a pick**: the report is ``unchecked``, and an empty object has no confident suggestion.
* **The budget**: a 1,000-schema version is tried whole or refused whole.
* **Every source**: a stored OpenAPI version, a JSON Schema file, another format, a file sent with the request.

The database is faked as in :mod:`test_schema_check_routes` and :mod:`test_schema_check_formats`.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, Iterator, List
from unittest.mock import patch

import pytest
import test_schema_check_formats as formats
import test_schema_check_routes as routes

from app.auth import validate_authentication
from app.config import settings
from app.contract_check_policy import CheckPolicy, parse_ignore_rules
from app.contract_check_service import CheckError
from app.contracts_limits import reset_contract_check_state
from app.main import app
from app.pact_oas_schema import ProviderSchemas
from app.schema_detect import (
    MAX_SUGGESTIONS,
    VersionSchemas,
    _components,
    _Named,
    accepts_nearly_anything,
    detection_reason,
    suggest_schemas,
)
from app.schema_instance_service import SchemaSourceInfo, SchemaSuggestion

_OBJECT: Dict[str, Any] = {"type": "object"}
_ORDER = {
    "type": "object",
    "required": ["id", "total"],
    "properties": {"id": {"type": "integer"}, "total": {"type": "number", "minimum": 0}},
}
_SHOP: Dict[str, Any] = {
    "Anything": {},
    "Metadata": {"type": "object", "additionalProperties": True},
    "Customer": {"type": "object", "required": ["email"], "properties": {"email": {"type": "string"}}},
    "Order": _ORDER,
    "OrderPatch": {"type": "object", "properties": {"total": {"type": "number"}}},
    "Page": {"type": "object", "properties": {"next": {"type": "string"}}},
    "Sku": {"type": "string"},
}


@pytest.fixture(autouse=True)
def _auth() -> Iterator[None]:
    """Authenticate every request, grant ``types:view`` and start with a full check budget."""
    reset_contract_check_state()
    app.dependency_overrides[validate_authentication] = lambda: {"tenant_id": routes._TENANT, "user_id": "u"}
    with patch("app.schema_validation_routes.enforce_permission"):
        yield
    app.dependency_overrides.clear()
    reset_contract_check_state()


def _document(schemas: Dict[str, Any], version: str = "3.1.0") -> Dict[str, Any]:
    """A document with these component schemas."""
    return {
        "openapi": version,
        "info": {"title": "shop", "version": "1"},
        "paths": {},
        "components": {"schemas": schemas},
    }


def _try(schemas: Dict[str, Any], payload: Any, *, seconds: float = 25, **judged: Any) -> List[SchemaSuggestion]:
    """Rank the schemas of a document for a payload."""
    document = _document(schemas)
    named = [_Named(name, f"local/{name}", pointer) for name, pointer in _components(document).items()]
    version = VersionSchemas(SchemaSourceInfo(kind="local", projected=False), document, "", named)
    policy = judged.pop("policy", CheckPolicy(profile=judged.pop("profile", "balanced")))
    mode = judged.pop("mode", "provider")
    return suggest_schemas(version, "local", payload, policy=policy, mode=mode, time_budget_seconds=seconds)


def _names(found: List[SchemaSuggestion]) -> List[str]:
    """The schemas' names, best first."""
    return [item.name for item in found]


def _confident(found: List[SchemaSuggestion]) -> List[str]:
    """The names of the confident suggestions."""
    return [item.name for item in found if item.confident]


# ------------------------------------------------------------------------------- the order


def test_the_schema_that_describes_the_payload_comes_first_and_open_ones_last() -> None:
    found = _try(_SHOP, {"id": 1, "total": 2})
    # OrderPatch declares one of the two properties, Page none; Customer misses one, Sku is a string.
    assert _names(found) == ["Order", "OrderPatch", "Page", "Customer", "Sku", "Anything", "Metadata"]
    assert _confident(found) == ["Order"]
    assert [item.name for item in found if item.accepts_nearly_anything] == ["Anything", "Metadata"]
    order = found[0]
    assert (order.verdict, order.errors, order.findings) == ("passed", 0, 0)
    assert (order.declared_properties, order.payload_properties) == (2, 2)
    assert order.ref == "local/Order" and order.pointer == "/components/schemas/Order"


def test_fewest_findings_decides_between_schemas_that_fail() -> None:
    found = _try({"A": {**_ORDER, "required": ["id", "total", "x"]}, "B": _ORDER, "C": _ORDER}, {"id": "a"})
    assert [(item.name, item.errors) for item in found] == [("B", 2), ("C", 2), ("A", 3)]
    assert _confident(found) == []


def test_the_order_does_not_depend_on_how_the_document_is_written() -> None:
    payload = {"id": 1, "total": 2}
    there = _try(_SHOP, payload)
    back = _try(dict(reversed(list(_SHOP.items()))), payload)
    assert there == back
    # Equal schemas are told apart by name alone, and both are suggested.
    twins = _try({"B": _ORDER, "A": _ORDER}, payload)
    assert _names(twins) == ["A", "B"] == _confident(twins)


def test_the_profile_the_reading_and_the_ignore_rules_apply() -> None:
    payload = {"total": 2, "note": "x"}
    assert _try({"OrderPatch": _SHOP["OrderPatch"]}, payload)[0].verdict == "passed"
    assert _try({"OrderPatch": _SHOP["OrderPatch"]}, payload, profile="strict")[0].errors == 1
    assert _try({"Order": _ORDER}, {"total": 2})[0].verdict == "failed"
    assert _try({"Order": _ORDER}, {"total": 2}, mode="consumer")[0].confident
    rules = parse_ignore_rules([{"code": "payload.schema", "schema": "Order", "reason": "known"}])
    ignored = _try({"Order": _ORDER}, {"total": 2}, policy=CheckPolicy(ignore=rules))[0]
    assert (ignored.verdict, ignored.findings) == ("passed", 0)


@pytest.mark.parametrize("payload", [{}, [], [{}], None, "text", 3])
def test_a_payload_that_says_nothing_has_no_confident_suggestion(payload: Any) -> None:
    found = _try({**_SHOP, "List": {"type": "array"}, "Orders": {"type": "array", "items": _ORDER}}, payload)
    assert _confident(found) == []
    assert "none clearly fits this payload" in detection_reason(found)


def test_a_schema_that_declares_half_the_payload_or_less_is_not_confident() -> None:
    found = _try({"OrderPatch": _SHOP["OrderPatch"]}, {"total": 2, "note": "x"})
    assert found[0].verdict == "passed" and not found[0].confident


def test_nested_objects_and_array_items_count() -> None:
    schemas = {
        "Order": _ORDER,
        "Orders": {"type": "array", "items": {"$ref": "#/components/schemas/Order"}},
        "Cart": {"type": "object", "properties": {"order": {"$ref": "#/components/schemas/Order"}}},
    }
    listed = _try(schemas, [{"id": 1, "total": 2}, {"id": 2, "total": 3}])[0]
    assert (listed.name, listed.declared_properties, listed.payload_properties) == ("Orders", 4, 4)
    nested = _try(schemas, {"order": {"id": 1, "total": 2}})[0]
    assert (nested.name, nested.declared_properties, nested.confident) == ("Cart", 3, True)


def test_a_schema_that_cannot_be_used_is_unchecked_and_after_those_that_failed() -> None:
    found = _try({"Bad": {"type": "object", "required": "id"}, "Customer": _SHOP["Customer"]}, {"id": 1})
    assert [(item.name, item.verdict) for item in found] == [("Customer", "failed"), ("Bad", "unchecked")]
    assert "is not valid JSON Schema" in (found[1].reason or "")


# ------------------------------------------------------------------------------- schemas that say nothing


@pytest.mark.parametrize(
    ("schema", "anything"),
    [
        ({}, True),
        ({"title": "T", "description": "d", "x-note": {"type": "string"}}, True),
        (_OBJECT, True),
        ({"type": ["object", "null"], "required": []}, True),
        ({"type": "array", "items": {}}, True),
        ({"properties": {"a": {}, "b": True}}, True),
        ({"additionalProperties": {"type": "object"}}, True),
        ({"anyOf": [{"type": "string"}, {}]}, True),
        ({"allOf": [{}, {"$ref": "#/components/schemas/Open"}]}, True),
        ({"$ref": "#/components/schemas/Loop"}, True),
        ({"type": "string"}, False),
        ({"type": "array", "items": {"type": "string"}}, False),
        ({"required": ["a"]}, False),
        ({"properties": {"a": {"type": "string"}}}, False),
        ({"additionalProperties": False}, False),
        ({"allOf": [{}, {"$ref": "#/components/schemas/Order"}]}, False),
        ({"anyOf": [{"type": "string"}, {"type": "number"}]}, False),
        ({"enum": [1]}, False),
        ({"$ref": "https://elsewhere.example/x"}, False),
        ({"$ref": "#/components/schemas/Gone"}, False),
    ],
)
def test_which_schemas_accept_nearly_anything(schema: Dict[str, Any], anything: bool) -> None:
    loop = {"type": "object", "properties": {"next": {"$ref": "#/components/schemas/Loop"}}}
    document = _document({"T": schema, "Open": _OBJECT, "Loop": loop, "Order": _ORDER})
    assert accepts_nearly_anything(ProviderSchemas(document), "/components/schemas/T") is anything


def test_a_long_chain_of_schemas_is_followed_to_a_point() -> None:
    chain = {f"S{i}": {"properties": {"a": {"$ref": f"#/components/schemas/S{i + 1}"}}} for i in range(400)}
    document = _document({**chain, "S400": {}})
    assert not accepts_nearly_anything(ProviderSchemas(document), "/components/schemas/S0")


# ------------------------------------------------------------------------------- the budget


def _thousand() -> Dict[str, Any]:
    """A thousand schemas, each linked to the next ones."""
    return {
        f"T{i:04}": {
            "type": "object",
            "required": ["id"],
            "properties": {
                "id": {"type": "integer"},
                f"f{i}": {"type": "string"},
                "next": {"$ref": f"#/components/schemas/T{(i + 1) % 1000:04}"},
                "other": {"anyOf": [{"$ref": f"#/components/schemas/T{(i * 7) % 1000:04}"}, {"type": "null"}]},
            },
        }
        for i in range(1000)
    }


def test_a_thousand_schemas_are_tried_within_the_budget() -> None:
    started = time.monotonic()
    found = _try(_thousand(), {"id": 1, "f500": "x", "next": {"id": 2}}, seconds=25)
    assert len(found) == 1000 and found[0].name == "T0500" and found[0].confident
    assert time.monotonic() - started < 25


def test_out_of_time_is_refused_whole() -> None:
    with pytest.raises(CheckError) as refused:
        _try(_thousand(), {"id": 1}, seconds=0.05)
    assert refused.value.status_code == 413
    assert refused.value.detail()["code"] == "contracts-check-over-time-budget"
    assert refused.value.detail()["schemas"] == 1000


def test_a_pattern_that_never_ends_is_refused_too() -> None:
    evil = {"Evil": {"type": "object", "properties": {"a": {"type": "string", "pattern": "^(a|a)*$"}}}}
    with pytest.raises(CheckError) as refused:
        _try(evil, {"a": "a" * 60 + "!"}, seconds=5)
    assert refused.value.status_code == 413


# ------------------------------------------------------------------------------- the route


def _detect(reference: str = routes._REF, **body: Any) -> Any:
    """Call the validate route with ``detect``."""
    return routes._post(reference, detect=True, **body)


def test_the_route_suggests_and_never_picks() -> None:
    with routes._revision():
        response = _detect(instance={"id": 1, "total": 2})
    body = response.json()
    assert response.status_code == 200, response.text
    assert (body["ok"], body["valid"], body["validated"]) == (True, None, False)
    report = body["report"]
    assert report["verdict"] == "unchecked" and report["target"] == {"name": None, "pointer": None}
    assert report["profile"] == "balanced" and report["mode"] == "provider"
    assert "the payload fits 'Order'" in report["reason"]
    assert body["suggestions"]["tried"] == 3
    best = body["suggestions"]["schemas"][0]
    assert best["name"] == "Order" and best["ref"] == f"{routes._REF}/Order" and best["confident"] is True
    # What is suggested can be validated against as it is.
    with routes._revision():
        assert routes._report(best["ref"], instance={"id": 1, "total": 2}, profile="balanced")["verdict"] == "passed"


def test_the_answer_lists_the_best_and_counts_them_all() -> None:
    schemas = {f"S{i:02}": _ORDER for i in range(MAX_SUGGESTIONS + 5)}
    document = {"name": "openapi.json", "content": json.dumps(_document(schemas))}
    body = _detect("local", instance={"id": 1, "total": 2}, spec_document=document).json()
    assert body["suggestions"]["tried"] == MAX_SUGGESTIONS + 5
    assert [item["name"] for item in body["suggestions"]["schemas"]] == sorted(schemas)[:MAX_SUGGESTIONS]
    assert f"and {MAX_SUGGESTIONS} more" in body["report"]["reason"]


def test_a_report_format_says_why_it_is_unchecked() -> None:
    with routes._revision():
        response = _detect(instance={"id": 1, "total": 2}, accept="text/markdown")
    assert response.headers["content-type"].startswith("text/markdown")
    assert "No schema was named" in response.text


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"instance_text": "{"}, "INPUT_MALFORMED"),
        ({}, "INPUT_EMPTY"),
        ({"instance_text": "<a/>", "media_type": "application/xml"}, "FORMAT_MISMATCH"),
    ],
)
def test_a_payload_that_cannot_be_read_is_not_tried(body: Dict[str, Any], code: str) -> None:
    with routes._revision():
        answer = _detect(**body).json()
    assert answer["ok"] is False and answer["error"]["code"] == code
    assert "suggestions" not in answer and answer["report"]["verdict"] == "unchecked"


@pytest.mark.parametrize(
    ("reference", "extra"),
    [
        (f"{routes._REF}/Order", {}),
        (routes._REF, {"pointer": "/components/schemas/Order"}),
        ("registry/std/v0/primitives/email", {}),
        ("local/Order", {"spec_document": {"name": "a.json", "content": json.dumps(_document(_SHOP))}}),
    ],
)
def test_a_request_that_names_a_schema_is_refused(reference: str, extra: Dict[str, Any]) -> None:
    with routes._revision():
        assert _detect(reference, instance={}, **extra).status_code == 400


def test_a_version_with_no_named_schema_is_refused() -> None:
    document = {"name": "openapi.json", "content": json.dumps(_document({}))}
    response = _detect("local", instance={}, spec_document=document)
    assert response.status_code == 422 and "no named schema" in response.json()["detail"]["message"]


def test_over_the_time_budget_is_413_and_each_request_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "contracts_check_time_budget_seconds", 0.0)
    with routes._revision():
        refused = _detect(instance={"id": 1})
    assert refused.status_code == 413
    assert refused.json()["detail"]["code"] == "contracts-check-over-time-budget"
    with routes._revision(), patch("app.schema_check_service.enforce_contract_check_budget") as budget:
        _detect(instance={"id": 1})
        routes._post(instance={"id": 1})
    budget.assert_called_once_with(routes._TENANT, "check")


def test_a_json_schema_file_is_read_with_its_definitions() -> None:
    sent = {"$schema": "https://json-schema.org/draft/2020-12/schema", **_ORDER, "$defs": {"Line": _SHOP["Customer"]}}
    document = {"name": "order.schema.json", "content": json.dumps(sent)}
    best = _detect("local", instance={"id": 1, "total": 2}, spec_document=document).json()["suggestions"]["schemas"][0]
    assert (best["name"], best["ref"], best["pointer"], best["confident"]) == ("order", "local", "", True)
    line = _detect("local", instance={"email": "a"}, spec_document=document).json()["suggestions"]["schemas"][0]
    assert (line["name"], line["ref"], line["pointer"]) == ("Line", "local/Line", "/$defs/Line")


@pytest.mark.parametrize("source_format", ["json-schema", "avro", "protobuf", "graphql"])
def test_every_suggestion_has_the_verdict_a_check_gives(source_format: str) -> None:
    payload = {"id": 1, "note": None, "line": {"sku": "A1"}, "code": "ab"}
    with formats._revision(source_format):
        answer = formats._answer(formats._REF, instance=payload, detect=True)
        found = answer["suggestions"]["schemas"]
        assert found and answer["report"]["verdict"] == "unchecked"
        for item in found:
            assert item["ref"] is not None
            report = formats._report(item["ref"], instance=payload)
            assert report["verdict"] == item["verdict"], item
            assert report["counts"]["errors"] == item["errors"], item
    assert answer["source"]["projected"] is (source_format != "json-schema")


def test_an_xml_grammar_has_no_schema_to_find() -> None:
    with formats._revision("xsd"):
        assert _detect(formats._REF, instance={}).status_code == 422
