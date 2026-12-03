"""Validating a payload against a spec file that is not imported — SCT-9.4 (#7479).

* **Same verdicts.** Over the SCT-2.7 corpus, a fixture's spec sent as ``spec_document`` judges every
  request body, against every component schema, as the stored version does — plain validation, and the
  report of each profile and reading.
* **JSON Schema files.** A JSON Schema file judges a payload as the validator of the file's own draft
  does; references to files, ``$id`` and anchors are resolved; what cannot be resolved is never a pass.
* **The route** reads and writes nothing in the database, and refuses what it cannot read with a code.
"""

from __future__ import annotations

import base64
import io
import json
import zipfile
from typing import Any, Dict, Iterator, List, Optional
from unittest.mock import MagicMock, patch

import contract_check_corpus as corpus
import pytest
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.config import settings
from app.contract_check_policy import CheckPolicy, judge_schema
from app.contract_check_schema import SchemaChecker
from app.contract_local_document import LocalDocument
from app.contracts_limits import reset_contract_check_state
from app.jsonschema_as_openapi import JsonSchemaError, as_openapi
from app.main import app
from app.openapi_spec_schema import SpecSchemas
from app.schema_instance_validation import validate_json_instance
from app.schema_local_document import resolve_local_schema
from app.schema_reference import SchemaReferenceError

client = TestClient(app)

_TENANT = "11111111-1111-4111-8111-111111111111"
_ORDER: Dict[str, Any] = {
    "type": "object",
    "required": ["id"],
    "properties": {"id": {"type": "integer"}, "total": {"type": "number", "minimum": 0}},
}
_SPEC = {
    "openapi": "3.0.3",
    "info": {"title": "shop", "version": "1"},
    "paths": {},
    "components": {"schemas": {"Order": _ORDER, "Sku": {"type": "string", "nullable": True}}},
}


def _doc(spec: Any, name: str = "openapi.json") -> LocalDocument:
    """A one-file document."""
    return LocalDocument(name=name, content=spec if isinstance(spec, str) else json.dumps(spec))


def _archive(members: Dict[str, Any], root: Optional[str] = None) -> Dict[str, Any]:
    """The request object of a zip of JSON files."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, value in members.items():
            archive.writestr(path, json.dumps(value))
    document = {"name": "schemas.zip", "archive": base64.b64encode(buffer.getvalue()).decode()}
    return {**document, "root": root} if root else document


# ------------------------------------------------------------------------------- same verdicts


@pytest.mark.parametrize("fixture", corpus.load_fixtures(), ids=lambda fixture: fixture.key)
def test_a_sent_spec_judges_payloads_as_the_stored_version_does(fixture: Any) -> None:
    """Offline and online verdicts agree over the corpus, for each profile and reading."""
    online = SchemaChecker(fixture.data["spec"])
    document = _doc(fixture.data["spec"])
    requests = [exchange.get("request") or {} for exchange in corpus.case_exchanges(fixture)]
    bodies: List[Any] = [r["body"]["json"] for r in requests if "json" in (r.get("body") or {})]
    bodies += [{}, {"nobody_declares_this": 1}, None, "text", [1]]
    for name in online.spec.names():
        resolved = resolve_local_schema(f"local/{name}", document)
        offline = SchemaChecker(resolved.spec_document or {})
        stored = online.spec.named(name)
        assert stored is not None
        for body in bodies:
            mine = validate_json_instance(
                resolved.document or {}, body, dialect=resolved.dialect, retrieve=resolved.retrieve
            )
            theirs = validate_json_instance(stored.document, body, dialect=stored.dialect, retrieve=stored.retrieve)
            assert mine.valid == theirs.valid, (name, body)
            for mode in ("provider", "consumer"):
                checks = (
                    offline.check(str(resolved.coordinates["schema_pointer"]), body, mode=mode),
                    online.check(name, body, mode=mode),
                )
                for profile in ("strict", "balanced", "lenient"):
                    mine_, theirs_ = (judge_schema(check, CheckPolicy(profile=profile)) for check in checks)
                    assert mine_.verdict == theirs_.verdict, (name, body, mode, profile)
                    assert [f.code for f in mine_.findings] == [f.code for f in theirs_.findings]


# -------------------------------------------------------------------------- JSON Schema files

_DRAFT = {
    "04": "http://json-schema.org/draft-04/schema#",
    "06": "http://json-schema.org/draft-06/schema#",
    "07": "http://json-schema.org/draft-07/schema#",
    "2019-09": "https://json-schema.org/draft/2019-09/schema",
    "2020-12": "https://json-schema.org/draft/2020-12/schema",
}

_CASES = [
    ("04", {"minimum": 1, "exclusiveMinimum": True}, [1, 2, 0]),
    ("04", {"maximum": 1, "exclusiveMaximum": False}, [1, 2, 0]),
    ("04", {"const": 1, "contains": {"type": "null"}}, [1, 2, [3]]),
    ("06", {"if": {"type": "string"}, "then": {"minLength": 3}}, ["a", "abc", 1]),
    ("07", {"if": {"type": "string"}, "then": {"minLength": 3}}, ["a", "abc", 1]),
    (
        "07",
        {"items": [{"type": "string"}, {"type": "integer"}], "additionalItems": False},
        [["a", 1], ["a", 1, 2], [1]],
    ),
    ("07", {"items": [{"type": "string"}], "additionalItems": {"type": "null"}}, [["a", None], ["a", 1]]),
    ("07", {"items": {"type": "string"}, "additionalItems": False}, [["a", "b"], [1]]),
    ("07", {"dependencies": {"a": ["b"], "c": {"required": ["d"]}}}, [{"a": 1}, {"a": 1, "b": 1}, {"c": 1}, {}]),
    ("07", {"dependentRequired": {"a": ["b"]}, "unevaluatedProperties": False}, [{"a": 1}]),
    ("07", {"definitions": {"s": {"type": "string"}}, "$ref": "#/definitions/s", "minLength": 9}, ["a", 1]),
    ("2019-09", {"$defs": {"s": {"type": "string"}}, "$ref": "#/$defs/s", "minLength": 3}, ["a", "abc", 1]),
    ("2019-09", {"items": [{"type": "string"}], "additionalItems": False}, [["a"], ["a", 1]]),
    ("2020-12", {"prefixItems": [{"type": "string"}], "items": False}, [["a"], ["a", 1]]),
    (
        "2020-12",
        {"type": "object", "unevaluatedProperties": False, "allOf": [{"properties": {"a": True}}]},
        [{"a": 1}, {"b": 1}],
    ),
    (
        "2020-12",
        {"type": ["object", "null"], "properties": {"me": {"$ref": "#"}}, "required": ["me"]},
        [None, {"me": None}, {"me": {}}],
    ),
    (
        "2020-12",
        {"properties": {"$ref": {"type": "string"}, "$id": {"type": "string"}}},
        [{"$ref": 1}, {"$ref": "a"}, {"$id": 1}],
    ),
    (
        "2020-12",
        {"properties": {"a b%": {"type": "string"}, "c": {"$ref": "#/properties/a%20b%25"}}},
        [{"c": 1}, {"c": "x"}],
    ),
]


@pytest.mark.parametrize(("draft", "schema", "payloads"), _CASES)
def test_a_json_schema_file_is_judged_by_its_own_draft(draft: str, schema: Dict[str, Any], payloads: List[Any]) -> None:
    """The document built from a file accepts exactly what the file's own draft accepts."""
    written = {"$schema": _DRAFT[draft], **schema}
    resolved = resolve_local_schema("local", _doc(written, "thing.schema.json"))
    assert resolved.source_format == "json-schema" and resolved.projected is False
    checker = SchemaChecker(resolved.spec_document or {})
    verdicts = set()
    for payload in payloads:
        own = validate_json_instance(written, payload)
        mine = validate_json_instance(
            resolved.document or {}, payload, dialect=resolved.dialect, retrieve=resolved.retrieve
        )
        assert own.validated and mine.validated
        assert mine.valid == own.valid, payload
        verdict = judge_schema(checker.check(resolved.pointer_prefix, payload)).verdict
        assert verdict == ("passed" if own.valid else "failed"), payload
        verdicts.add(verdict)
    assert verdicts


def _valid(files: Any, payload: Any) -> Optional[bool]:
    """Whether a payload fits the root schema of the files read (``None``: it could not be used)."""
    found = SpecSchemas(files.document).at(files.root)
    assert found is not None
    return validate_json_instance(found.document, payload, retrieve=found.retrieve).valid


def test_references_to_files_ids_and_anchors_are_resolved() -> None:
    members = {
        "api/order.json": json.dumps(
            {
                "$id": "https://example.com/order.json",
                "properties": {
                    "file": {"$ref": "../common/money.json#/$defs/Amount"},
                    "whole": {"$ref": "sku.json"},
                    "by_id": {"$ref": "https://example.com/inner.json"},
                    "in_id": {"$ref": "https://example.com/inner.json#/$defs/flag"},
                    "anchor": {"$ref": "#here"},
                },
                "$defs": {
                    "a": {"$id": "inner.json", "type": "integer", "$defs": {"flag": {"type": "boolean"}}},
                    "b": {"$anchor": "here", "type": "null"},
                },
            }
        ),
        "api/sku.json": json.dumps({"type": "string", "$comment": "x"}),
        "common/money.json": json.dumps({"$defs": {"Amount": {"$ref": "#/$defs/N"}, "N": {"type": "number"}}}),
        "broken.json": "{ not read: it is not reached",
    }
    files = as_openapi("api/order.json", members, title="order")
    assert sorted(files.document["components"]["schemas"]) == ["api/sku.json", "common/money.json", "order"]
    assert sorted(files.definitions) == ["a", "b"]
    assert _valid(files, {"file": 1.5, "whole": "s", "by_id": 1, "in_id": True, "anchor": None}) is True
    for key, value in {"file": "x", "whole": 1, "by_id": "x", "in_id": 1, "anchor": 1}.items():
        assert _valid(files, {key: value}) is False, key


def test_files_that_reach_each_other_end() -> None:
    members = {
        "a.json": json.dumps({"type": "object", "properties": {"b": {"$ref": "b.json"}}}),
        "b.json": json.dumps({"type": "object", "properties": {"a": {"$ref": "a.json"}}}),
    }
    files = as_openapi("a.json", members, title="a")
    assert _valid(files, {"b": {"a": {"b": {}}}}) is True
    assert _valid(files, {"b": {"a": {"b": 1}}}) is False


def test_a_reference_to_nothing_sent_is_never_a_pass() -> None:
    resolved = resolve_local_schema("local", _doc({"properties": {"a": {"$ref": "https://example.com/x.json"}}}))
    checker = SchemaChecker(resolved.spec_document or {})
    assert judge_schema(checker.check(resolved.pointer_prefix, {"a": 1})).verdict == "unchecked"


@pytest.mark.parametrize(
    ("schema", "why"),
    [
        ({"properties": {"a": {"$dynamicRef": "#n"}}}, r"\$dynamicRef"),
        ({"properties": {"a": {"$recursiveRef": "#"}}}, r"\$recursiveRef"),
        ({"$schema": "http://json-schema.org/draft-03/schema#"}, "draft 03"),
    ],
)
def test_what_cannot_be_read_is_refused(schema: Dict[str, Any], why: str) -> None:
    with pytest.raises(JsonSchemaError, match=why):
        as_openapi("a.json", {"a.json": json.dumps(schema)}, title="a")


def test_the_root_keeps_its_component_beside_a_file_of_the_same_name() -> None:
    members = {"order.json": json.dumps({"$ref": "order"}), "order": json.dumps({"type": "string"})}
    files = as_openapi("order.json", members, title="order")
    assert _valid(files, "x") is True and _valid(files, 1) is False


# ------------------------------------------------------------------------------ naming a schema


@pytest.mark.parametrize(
    ("ref", "document", "pointer", "status", "candidates"),
    [
        ("project/shop/1/Order", _doc(_SPEC), None, 400, []),
        ("local/Order", _doc(_SPEC), "/components/schemas/Order", 400, []),
        ("local", _doc(_SPEC), "components", 400, []),
        ("local", _doc(_SPEC), None, 422, ["Order", "Sku"]),
        ("local", _doc(_SPEC), "/info", 422, []),
        ("local", _doc(_SPEC), "/components/schemas/No", 404, []),
        ("local/No", _doc(_SPEC), None, 404, ["Order", "Sku"]),
        ("local/No", _doc({"$defs": {"A": {"type": "string"}}}), None, 404, ["A"]),
        ("local", _doc({"$defs": {"A": {"type": "string"}}}), "/$defs", 422, []),
    ],
)
def test_a_schema_that_is_not_named_rightly(
    ref: str, document: LocalDocument, pointer: Optional[str], status: int, candidates: List[str]
) -> None:
    with pytest.raises(SchemaReferenceError) as caught:
        resolve_local_schema(ref, document, pointer=pointer)
    assert caught.value.status_code == status
    assert caught.value.candidates == candidates


def test_the_only_component_needs_no_name() -> None:
    spec = {**_SPEC, "components": {"schemas": {"Order": _ORDER}}}
    assert resolve_local_schema("local", _doc(spec)).coordinates["schema_pointer"] == "/components/schemas/Order"


# ------------------------------------------------------------------------------------ the route


@pytest.fixture
def database() -> Iterator[MagicMock]:
    """An authenticated caller, and a database that fails every read but the permission check's."""
    auth = {"tenant_id": _TENANT, "user_id": "u1", "auth_method": "api_key"}
    app.dependency_overrides[validate_authentication] = lambda: auth
    reset_contract_check_state()
    db = MagicMock()
    with (
        patch("app.schema_validation_routes.enforce_permission"),
        patch("app.schema_reference.db", db),
        patch("app.contract_settings_service.workspace_ignore_rules", return_value=[]),
    ):
        yield db
    app.dependency_overrides.pop(validate_authentication, None)
    reset_contract_check_state()


def _post(ref: str, **body: Any) -> Any:
    """Call the validate route."""
    return client.post(f"/v1/tenants/acme/schemas/{ref}/validate", json=body)


def test_the_route_checks_against_a_sent_openapi_file(database: MagicMock) -> None:
    document = {"name": "openapi.json", "content": json.dumps(_SPEC)}
    answer = _post("local/Order", instance={"id": 1, "x": 1}, profile="strict", spec_document=document)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["valid"] is True
    assert body["source"]["kind"] == "local" and body["source"]["projected"] is False
    assert body["report"]["verdict"] == "failed"
    assert body["report"]["findings"][0]["code"] == "payload.undeclared"
    assert _post("local/Order", instance={}, spec_document=document).json()["valid"] is False
    assert database.mock_calls == []


def test_pointers_are_told_in_the_json_schema_file(database: MagicMock) -> None:
    schema = {"type": "object", "properties": {"order": {"$ref": "#/$defs/Order"}}, "$defs": {"Order": _ORDER}}
    document = {"name": "cart.schema.json", "content": json.dumps(schema)}
    whole = _post("local", instance={"order": {"id": "x"}}, profile="balanced", spec_document=document).json()
    assert whole["report"]["target"] == {"name": "cart", "pointer": ""}
    (finding,) = whole["report"]["findings"]
    assert finding["specPointer"] == "/$defs/Order/properties/id/type"
    assert finding["exchangePointer"] == "/order/id"
    assert finding["specFragment"] == {"type": "integer"}
    named = _post("local/Order", instance={"id": 1}, mode="consumer", spec_document=document).json()
    assert named["report"]["target"] == {"name": "Order", "pointer": "/$defs/Order"}
    assert named["report"]["verdict"] == "passed"
    at = _post("local", instance="x", pointer="/$defs/Order/properties/id", profile="strict", spec_document=document)
    assert at.json()["report"]["verdict"] == "failed"
    assert at.json()["source"]["coordinates"]["schema_pointer"] == "/$defs/Order/properties/id"


def test_an_archive_is_read_from_its_root(database: MagicMock) -> None:
    members = {
        "cart.json": {"type": "object", "properties": {"order": {"$ref": "order.json"}}},
        "order.json": _ORDER,
        "openapi.json": _SPEC,
    }
    rooted = _post("local", instance={"order": {}}, spec_document=_archive(members, "cart.json"))
    assert rooted.json()["valid"] is False
    assert rooted.json()["source"]["source_format"] == "json-schema"
    spec = _post("local/Order", instance={"id": 1}, spec_document=_archive(members, "openapi.json"))
    assert spec.json()["valid"] is True and spec.json()["source"]["source_format"] == "openapi"


@pytest.mark.parametrize(
    "content",
    ["[1]", "{", json.dumps({"hello": "world"}), json.dumps({"asyncapi": "3.0.0", "info": {}})],
)
def test_a_file_that_is_neither_is_refused_with_its_code(database: MagicMock, content: str) -> None:
    answer = _post("local", instance=1, spec_document={"name": "a.json", "content": content})
    assert answer.status_code == 422
    assert answer.json()["detail"]["code"] == "contracts-check-spec-document-invalid"


def test_the_document_is_limited_and_budgeted(database: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    document = {"name": "a.json", "content": json.dumps(_ORDER)}
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "contracts_check_rate_limit_per_minute", 1)
    assert _post("local", instance={"id": 1}, spec_document=document).status_code == 200
    assert _post("local", instance={"id": 1}, spec_document=document).status_code == 429
    reset_contract_check_state()
    monkeypatch.setattr(settings, "contracts_check_spec_max_bytes", 10)
    assert _post("local", instance={"id": 1}, spec_document=document).status_code == 413


def test_local_without_a_document_is_refused(database: MagicMock) -> None:
    answer = _post("local/Order", instance=1)
    assert answer.status_code == 400
