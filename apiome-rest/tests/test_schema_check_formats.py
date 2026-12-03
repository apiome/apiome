"""A payload checked against a schema that is not OpenAPI — SCT-9.10 (#7485).

One fixture per format (``tests/fixtures/schema_check_formats``), read by the format's real import
adapter. The database is faked, as in :mod:`test_schema_check_routes`; the resolution, the format
checks, the policy and the route are real.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.catalog_conversion import resolve_conversion_adapter
from app.contract_check_policy import CheckPolicy
from app.conversion_job import ConversionSource
from app.main import app
from app.schema_check_formats import MAX_REGISTRY_TYPES, check_in_format, format_label
from app.schema_check_service import _format_entry
from app.schema_instance_validation import InstanceFinding, ValidationDiagnostic
from app.schema_reference import ResolvedSchema, SchemaReference
from app.schema_validation import REGISTRY_BASE_URL
from app.xml_instance_validation import XmlValidationResult

client = TestClient(app)

_FIXTURES = Path(__file__).parent / "fixtures" / "schema_check_formats"
_TENANT = "test-tenant-id"
_ARTIFACT = "11111111-2222-4333-8444-555555555555"
_REVISION = "99999999-8888-4777-a666-555555555555"
_REF = "catalog/shop/2.0.0"

#: Format key → the fixture its revision is imported from.
_SOURCES = {
    "avro": "order.avsc",
    "protobuf": "order.proto",
    "graphql": "order.graphql",
    "json-schema": "order.schema.json",
    "xsd": "order.xsd",
}


@contextmanager
def _revision(source_format: str, *, text: Optional[str] = None) -> Iterator[None]:
    """Fake one catalog revision imported from a format's fixture.

    Args:
        source_format: A key of :data:`_SOURCES`.
        text: The source text, in place of the fixture's.
    """
    name = _SOURCES[source_format]
    fixture = (_FIXTURES / name).read_text(encoding="utf-8")
    adapter = resolve_conversion_adapter(source_format, fixture)
    api = adapter.normalize(adapter.parse(fixture, source_label=name))
    db_mock = MagicMock()
    row = {"id": _ARTIFACT, "slug": "shop", "publishable": False}
    db_mock.get_project_by_slug.side_effect = lambda slug, tenant: row if (slug, tenant) == ("shop", _TENANT) else None
    db_mock.get_version_source_projection.return_value = {
        "id": _ARTIFACT,
        "project_slug": "shop",
        "source_format": source_format,
        "protocol": None,
        "format_metadata": {},
        "tool_versions": {},
        "metadata": {},
        "version_label": "2.0.0",
    }
    source = ConversionSource(
        api=api,
        source_project_id=_ARTIFACT,
        source_version_id=_REVISION,
        source_format=source_format,
        source_text=fixture if text is None else text,
    )
    with (
        patch("app.schema_reference.db", db_mock),
        patch("app.schema_reference.resolve_revision_id", return_value=_REVISION),
        patch("app.export_source.build_conversion_source", return_value=source),
        patch("app.contract_settings_service.workspace_ignore_rules", return_value=[]),
    ):
        yield


@pytest.fixture(autouse=True)
def _auth() -> Iterator[None]:
    """Authenticate every request and grant ``types:view``."""
    app.dependency_overrides[validate_authentication] = lambda: {"tenant_id": _TENANT, "user_id": "u"}
    with patch("app.schema_validation_routes.enforce_permission"):
        yield
    app.dependency_overrides.clear()


def _answer(reference: str, **body: Any) -> Dict[str, Any]:
    """The validate route's answer to a call that succeeds, asked for a ``balanced`` report by default."""
    body.setdefault("profile", "balanced")
    response = client.post(f"/v1/tenants/acme/schemas/{reference}/validate", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def _report(reference: str, **body: Any) -> Dict[str, Any]:
    """The ``report`` of a call that succeeds."""
    return _answer(reference, **body)["report"]


def _codes(report: Dict[str, Any]) -> List[str]:
    """The codes of a report's findings that count, in order."""
    return [item["code"] for item in report["findings"] if item["severity"] == "error"]


# --- JSON Schema: the file as written -------------------------------------------------------------


def test_a_json_schema_source_validates_as_written() -> None:
    with _revision("json-schema"):
        good = _answer(f"{_REF}/Order", instance={"id": 1, "note": None, "line": {"sku": "A1"}, "code": "ab"})
        bad = _answer(f"{_REF}/Order", instance={"id": 0, "extra": True, "line": {"sku": "B1"}, "code": "a"})
    assert good["valid"] is True and good["source"]["projected"] is False
    assert good["report"]["verdict"] == "passed" and good["report"]["target"] == {"name": "Order", "pointer": ""}
    # The projection kept none of these four: `minimum`, `additionalProperties`, `pattern`, `allOf`.
    assert bad["valid"] is False and bad["report"]["verdict"] == "failed"
    where = sorted(item["exchangePointer"] for item in bad["report"]["findings"])
    assert where == ["/code", "/extra", "/id", "/line/sku"]
    assert {item["code"] for item in bad["report"]["findings"]} == {"payload.schema"}
    by_pointer = {item["exchangePointer"]: item for item in bad["report"]["findings"]}
    assert by_pointer["/id"]["specPointer"] == "/properties/id/minimum"
    assert by_pointer["/id"]["specFragment"] == {"type": "integer", "minimum": 1}


def test_a_json_schema_definition_is_a_type_and_a_pointer_names_any_schema() -> None:
    with _revision("json-schema"):
        named = _report(f"{_REF}/Line", instance={"sku": "B"})
        pointed = _answer(_REF, instance="B", pointer="/definitions/Line/properties/sku")
    assert named["verdict"] == "failed" and named["target"] == {"name": "Line", "pointer": "/definitions/Line"}
    assert pointed["report"]["verdict"] == "failed"
    assert pointed["source"]["coordinates"]["schema_pointer"] == "/definitions/Line/properties/sku"


def test_a_json_schema_source_that_cannot_be_read_keeps_the_projection() -> None:
    unreadable = '{"$schema": "https://json-schema.org/draft/2020-12/schema", "$dynamicRef": "#x"}'
    with _revision("json-schema", text=unreadable):
        answer = _answer(f"{_REF}/Order", instance={"id": 1})
    # The projection drops keywords, so what it accepts is not *passed*.
    assert answer["source"]["projected"] is True and answer["valid"] is True
    assert answer["report"]["verdict"] == "unchecked"
    assert answer["report"]["reason"].startswith("JSON Schema: This type could not be read from the source")
    assert answer["diagnostics"][0]["code"] == "INPUT_SEMANTIC_INVALID"


# --- Avro: the JSON form, against the schema as written -------------------------------------------

_AVRO_ORDER = {"id": 1, "note": None, "status": "PAID", "tags": ["a"], "attrs": {"n": 1}, "when": 1764633600000}


def test_an_avro_payload_in_its_json_form_passes() -> None:
    wrapped = {**_AVRO_ORDER, "note": {"string": "gift"}, "payment": {"shop.Card": {"last4": "4242"}}}
    with _revision("avro"):
        plain = _report(f"{_REF}/Order", instance=_AVRO_ORDER)
        encoded = _report(f"{_REF}/Order", instance=wrapped)
        nested = _report(f"{_REF}/Card", instance={"last4": "4242"})
    assert plain["verdict"] == "passed" and plain["target"] == {"name": "Order", "pointer": "/types/shop.Order"}
    assert encoded["verdict"] == "passed"
    assert nested["verdict"] == "passed"


@pytest.mark.parametrize(
    ("change", "pointer", "words"),
    [
        ({"status": 1}, "/status", "Avro: the payload at /status"),  # the projection asked for the number
        ({"when": "2026-12-02T00:00:00Z"}, "/when", "Avro: the payload at /when"),  # and for a date string
        ({"id": "1"}, "/id", "Avro: the payload at /id"),
        ({"extra": 1}, "/extra", "does not declare"),
        ({"payment": 5}, "/payment", "Avro: the payload at /payment"),
    ],
)
def test_an_avro_payload_that_does_not_fit_names_avro(change: Dict[str, Any], pointer: str, words: str) -> None:
    with _revision("avro"):
        report = _report(f"{_REF}/Order", instance={**_AVRO_ORDER, **change})
    assert report["verdict"] == "failed" and _codes(report) == ["payload.schema"]
    finding = report["findings"][0]
    assert finding["exchangePointer"] == pointer and words in finding["message"]
    assert finding["specPointer"].startswith("/types/shop.Order")


def test_an_avro_field_without_a_default_is_required_in_the_provider_reading_only() -> None:
    partial = {"id": 1}
    with _revision("avro"):
        provider = _report(f"{_REF}/Order", instance=partial)
        consumer = _report(f"{_REF}/Order", instance=partial, mode="consumer")
    assert provider["verdict"] == "failed" and "'status'" in provider["findings"][0]["message"]
    assert consumer["verdict"] == "passed"


def test_an_avro_type_the_schema_does_not_name_is_unchecked() -> None:
    with _revision("avro"):
        report = _report(f"{_REF}/Map_int", instance={"n": 1})
    assert report["verdict"] == "unchecked" and report["reason"].startswith("Avro: 'shop.Map_int' is not a named type")


def test_an_avro_source_that_is_not_a_schema_is_unchecked() -> None:
    with _revision("avro", text="protocol Shop { record Order { long id; } }"):
        report = _report(f"{_REF}/Order", instance=_AVRO_ORDER)
    assert report["verdict"] == "unchecked" and report["reason"].startswith("Avro: ")
    assert report["findings"] == []


# --- Protobuf: the proto3 JSON mapping, against the descriptors -----------------------------------


def test_a_protobuf_payload_in_the_proto3_json_mapping_passes() -> None:
    payload = {
        "id": "9007199254740993",  # a 64-bit number travels as a string
        "status": "NEW",  # an enum by its name
        "attrs": {"n": 1},
        "card": "4242",
        "createdAt": "2026-12-02T00:00:00Z",  # the JSON name, and a well-known type
        "note": None,  # null is "not set"
    }
    with _revision("protobuf"):
        report = _report(f"{_REF}/Order", instance=payload)
        by_field_name = _report(f"{_REF}/Order", instance={"created_at": "2026-12-02T00:00:00Z"})
    assert report["verdict"] == "passed", report
    assert report["target"] == {"name": "Order", "pointer": "/messages/shop.Order"}
    # `lines` and `attrs` were `required` in the projection; proto3 has no required fields.
    assert by_field_name["verdict"] == "passed"


@pytest.mark.parametrize(
    ("payload", "pointer"),
    [
        ({"id": "x"}, "/id"),
        ({"nope": 1}, "/nope"),
        ({"card": "1", "iban": "2"}, "/iban"),
        ({"createdAt": 5}, "/createdAt"),
        ({"lines": [{"qty": "many"}]}, "/lines/0/qty"),
    ],
)
def test_a_protobuf_payload_that_does_not_fit_fails_and_names_protobuf(payload: Dict[str, Any], pointer: str) -> None:
    with _revision("protobuf"):
        report = _report(f"{_REF}/Order", instance=payload)
    assert report["verdict"] == "failed" and _codes(report) == ["payload.schema"]
    finding = report["findings"][0]
    assert finding["exchangePointer"] == pointer and finding["message"].startswith("Protobuf: the payload")
    assert finding["specPointer"].startswith("/messages/shop.")


def test_an_undeclared_enum_number_is_a_convention_the_profile_weighs() -> None:
    with _revision("protobuf"):
        balanced = _report(f"{_REF}/Order", instance={"status": 7})
        strict = _report(f"{_REF}/Order", instance={"status": 7}, profile="strict")
        lenient = _report(f"{_REF}/Order", instance={"status": 7}, profile="lenient")
    assert [item["code"] for item in balanced["findings"]] == ["payload.convention"]
    assert (balanced["verdict"], balanced["findings"][0]["severity"]) == ("passed", "warning")
    assert (strict["verdict"], strict["findings"][0]["severity"]) == ("failed", "error")
    assert (lenient["verdict"], lenient["findings"][0]["severity"]) == ("passed", "info")


def test_a_protobuf_type_that_is_not_a_message_is_unchecked() -> None:
    with _revision("protobuf"):
        report = _report(f"{_REF}/Status", instance="NEW")
    assert report["verdict"] == "unchecked" and report["reason"].startswith("Protobuf: 'shop.Status' is not a message")


def test_protobuf_without_descriptors_is_unchecked() -> None:
    with _revision("protobuf"), patch("app.schema_check_formats.grpc_source_of_model", return_value=None):
        report = _report(f"{_REF}/Order", instance={})
    assert report["verdict"] == "unchecked"
    assert report["reason"] == (
        "Protobuf: the version's source carries no compiled descriptors, so the payload was not checked."
    )


# --- GraphQL: the projection, with what it cannot constrain reported ------------------------------


def test_a_graphql_field_without_a_bang_takes_null() -> None:
    line = {"sku": "A", "qty": None}
    with _revision("graphql"):
        good = _answer(f"{_REF}/Order", instance={"id": "1", "note": None, "status": "NEW", "lines": [line]})
        bad = _answer(f"{_REF}/Order", instance={"id": "1", "status": None, "lines": [None]})
    assert good["valid"] is True and good["report"]["verdict"] == "passed"
    assert bad["report"]["verdict"] == "failed"
    assert {item["exchangePointer"] for item in bad["report"]["findings"]} == {"/lines/0", "/status"}
    assert all(item["message"].startswith("GraphQL: ") for item in bad["report"]["findings"])


def test_an_unmapped_scalar_is_an_unchecked_part_and_never_passed() -> None:
    with _revision("graphql"):
        answer = _answer(f"{_REF}/Invoice", instance={"id": "1", "total": {"anything": "goes"}})
        failed = _report(f"{_REF}/Invoice", instance={"total": 1})
    report = answer["report"]
    assert answer["valid"] is True  # plain validation still says so, beside its diagnostic
    assert report["verdict"] == "unchecked" and report["findings"] == []
    assert report["reason"].startswith("GraphQL: These source scalar types have no JSON Schema equivalent")
    assert "Money" in report["unchecked"][0]["reason"]
    # A rule that failed is still a failure; the unchecked part stays listed.
    assert failed["verdict"] == "failed" and "Money" in failed["unchecked"][0]["reason"]


def test_a_truncated_projection_is_an_unchecked_part_and_never_passed() -> None:
    resolved = ResolvedSchema(
        reference=SchemaReference(kind="catalog", raw="catalog/shop/2.0.0/Order", artifact="shop", version="2.0.0"),
        document={"type": "object", "properties": {"id": {"type": "integer"}}},
        source_format="thrift",
        coordinates={"type_name": "Order", "type_key": "Order"},
        diagnostics=[ValidationDiagnostic(code="INPUT_EXPANSION_LIMIT", message="The deepest types were left out.")],
    )
    entry = _format_entry(resolved, {"id": 1}, None, CheckPolicy(), "provider")
    assert entry["verdict"] == "unchecked" and entry["reason"] == "Thrift: The deepest types were left out."
    assert _format_entry(resolved, {"id": "x"}, None, CheckPolicy(), "provider")["verdict"] == "failed"
    resolved.diagnostics = []
    assert _format_entry(resolved, {"id": 1}, None, CheckPolicy(), "provider")["verdict"] == "passed"


# --- XSD: XML by the grammar, JSON not at all -----------------------------------------------------


def test_a_json_payload_against_an_xml_grammar_is_unchecked() -> None:
    with _revision("xsd"):
        report = _report(f"{_REF}/Line", instance={"sku": "A"})
    assert report["verdict"] == "unchecked"
    assert report["reason"].startswith("XSD: this schema is an XML grammar")
    assert "application/xml" in report["reason"]


def _xml_report(result: XmlValidationResult) -> Dict[str, Any]:
    """The report of an XML payload whose grammar validator answered ``result``."""

    async def validate(*_: Any, **__: Any) -> XmlValidationResult:
        return result

    with _revision("xsd"), patch("app.schema_instance_service.validate_xml_instance", side_effect=validate):
        return _report(_REF, instance_text="<Order/>", media_type="application/xml")


def test_an_xml_payload_is_judged_by_the_grammar() -> None:
    finding = InstanceFinding(pointer="/Order", keyword="xsd", message="Element 'Order': Missing child element(s).")
    finding.line = 1
    passed = _xml_report(XmlValidationResult(valid=True, validated=True))
    rejected = XmlValidationResult(valid=False, validated=True, findings=[finding], total_findings=3, truncated=True)
    failed = _xml_report(rejected)
    assert passed["verdict"] == "passed" and passed["target"]["name"] is None
    assert failed["verdict"] == "failed" and _codes(failed) == ["payload.schema"]
    assert failed["findings"][0]["message"] == "XSD: Element 'Order': Missing child element(s). (line 1)"
    assert failed["unchecked"][0]["reason"] == "XSD: 2 more findings are not listed (`max_findings`)."


def test_an_xml_validator_that_did_not_run_or_ran_in_part_is_never_passed() -> None:
    missing = ValidationDiagnostic(code="TOOL_UNAVAILABLE", message="xmllint is not installed.")
    absent = _xml_report(XmlValidationResult(valid=None, validated=False, diagnostics=[missing]))
    partial = _xml_report(XmlValidationResult(valid=True, validated=True, diagnostics=[missing]))
    assert absent["verdict"] == "unchecked" and "XSD: the payload was not validated (xmllint is not" in absent["reason"]
    assert partial["verdict"] == "unchecked" and partial["reason"] == "XSD: xmllint is not installed."


# --- Registry types: check-only, as stored --------------------------------------------------------

_REGISTRY = {
    "acme/v1/order": {
        "$id": f"{REGISTRY_BASE_URL}acme/v1/order",
        "type": "object",
        "required": ["id"],
        "additionalProperties": False,
        "properties": {"id": {"type": "integer"}, "email": {"$ref": "primitives/email"}},
    },
    "acme/v1/primitives/email": {"type": "string", "pattern": "@"},
    "acme/v1/loose": {"type": "object", "properties": {"web": {"$ref": "https://example.com/elsewhere.json"}}},
}


@contextmanager
def _registry(types: Optional[Dict[str, Any]] = None) -> Iterator[MagicMock]:
    """Fake the type registry of one tenant."""
    stored = _REGISTRY if types is None else types
    db_mock = MagicMock()

    def by_id(schema_id: str, tenant_id: str) -> Optional[Dict[str, Any]]:
        """The stored type, for its own tenant only."""
        path = schema_id[len(REGISTRY_BASE_URL) :]
        if tenant_id != _TENANT or path not in stored:
            return None
        return {"id": "p1", "name": path.rsplit("/", 1)[-1], "namespace": "acme", "schema": stored[path]}

    db_mock.get_primitive_by_schema_id.side_effect = by_id
    with (
        patch("app.schema_reference.db", db_mock),
        patch("app.contract_settings_service.workspace_ignore_rules", return_value=[]),
    ):
        yield db_mock


def test_a_registry_type_is_checked_as_stored_with_the_types_it_reaches() -> None:
    with _registry():
        good = _report("registry/acme/v1/order", instance={"id": 1, "email": "a@b.c"})
        bad = _report("registry/acme/v1/order", instance={"email": "nope", "extra": 1})
    assert good["verdict"] == "passed" and good["target"] == {"name": "order", "pointer": ""}
    assert bad["verdict"] == "failed"
    assert sorted(item["exchangePointer"] for item in bad["findings"]) == ["/email", "/extra", "/id"]
    by_pointer = {item["exchangePointer"]: item for item in bad["findings"]}
    assert by_pointer["/email"]["specPointer"] == "/components/schemas/acme~1v1~1primitives~1email/pattern"


def test_a_registry_type_follows_the_profile_and_the_reading() -> None:
    open_type = {"acme/v1/open": {"type": "object", "required": ["id"], "properties": {"id": {"type": "integer"}}}}
    with _registry(open_type):
        balanced = _report("registry/acme/v1/open", instance={"id": 1, "extra": 1})
        strict = _report("registry/acme/v1/open", instance={"id": 1, "extra": 1}, profile="strict")
        consumer = _report("registry/acme/v1/open", instance={}, mode="consumer")
    assert balanced["verdict"] == "passed"
    assert strict["verdict"] == "failed" and _codes(strict) == ["payload.undeclared"]
    assert consumer["verdict"] == "passed"


def test_a_registry_type_that_reaches_outside_the_registry_is_unchecked() -> None:
    with _registry():
        report = _report("registry/acme/v1/loose", instance={"web": 1})
    assert report["verdict"] == "unchecked" and report["reason"].startswith("Registry type: ")


def test_a_registry_check_reads_a_bounded_number_of_types() -> None:
    chain = {
        f"acme/v1/t{index}": {"type": "object", "properties": {"next": {"$ref": f"t{index + 1}"}}}
        for index in range(MAX_REGISTRY_TYPES + 5)
    }
    read: List[str] = []

    def retrieve(uri: str) -> Optional[Dict[str, Any]]:
        """One stored type, counted."""
        read.append(uri)
        return chain.get(uri[len(REGISTRY_BASE_URL) :])

    resolved = ResolvedSchema(
        reference=SchemaReference(kind="registry", raw="registry/acme/v1/t0", registry_path="acme/v1/t0"),
        document=chain["acme/v1/t0"],
        retrieve=retrieve,
        source_format="registry",
        coordinates={"name": "t0"},
    )
    found = check_in_format(resolved, {"next": {}}, mode="provider")
    assert len(read) == MAX_REGISTRY_TYPES - 1
    # What the bound left unread holds the payload back from *passed*.
    assert found.held_back is not None and found.held_back.startswith("Registry type: this type reaches more than")
    assert _format_entry(resolved, {"next": {}}, None, CheckPolicy(), "provider")["verdict"] == "unchecked"


def test_another_tenants_registry_type_is_not_reached() -> None:
    app.dependency_overrides[validate_authentication] = lambda: {"tenant_id": "other", "user_id": "u"}
    with _registry():
        response = client.post("/v1/tenants/acme/schemas/registry/acme/v1/order/validate", json={"instance": {}})
    assert response.status_code == 404


# --- Shared ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "label"),
    [
        ("avro", "Avro"),
        ("protobuf", "Protobuf"),
        ("grpc", "Protobuf"),
        ("graphql", "GraphQL"),
        ("xsd", "XSD"),
        ("registry", "Registry type"),
        ("made-up", "made-up"),
        (None, "This format"),
    ],
)
def test_messages_name_the_format(key: Optional[str], label: str) -> None:
    assert format_label(key) == label


def test_an_old_request_has_no_report_whatever_the_format() -> None:
    with _revision("avro"):
        response = client.post(f"/v1/tenants/acme/schemas/{_REF}/Order/validate", json={"instance": _AVRO_ORDER})
    assert response.status_code == 200 and "report" not in response.json()


def test_a_check_in_a_format_never_raises_for_an_empty_reference() -> None:
    resolved = ResolvedSchema(reference=SchemaReference(kind="catalog", raw="catalog/shop/1"), source_format="thrift")
    found = check_in_format(resolved, {}, mode="provider")
    assert found.check.unchecked[0].reason == "Thrift: this reference resolves to no JSON schema."
    assert json.dumps(found.check.schema.pointer) == '""'
