"""An OpenAPI revision's type resolves to the schema its document holds — SCT-9.1 (#7476).

:mod:`test_openapi_spec_schema` pins what the spec's schema says. These tests pin *when* a
``project/…`` or ``catalog/…`` reference reaches it — an OpenAPI 3.x / Swagger 2.0 revision,
imported or built in the Designer — when it must not (every other format), and that the validate
and synthesize routes report it (``projected: false``). The database and the canonical-model
rebuild are faked, as in :mod:`test_schema_reference`.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.canonical_model import CanonicalApi
from app.conversion_job import ConversionSource
from app.main import app
from app.openapi_generator import generate_openapi_spec
from app.openapi_normalizer import OpenApiNormalizer
from app.rendered_documents import KIND_OPENAPI_MEMBERS
from app.schema_reference import parse_schema_reference, resolve_schema_reference

client = TestClient(app)

_TENANT = "test-tenant-id"
_ARTIFACT_ID = "11111111-2222-4333-8444-555555555555"
_REVISION_ID = "99999999-8888-4777-a666-555555555555"
_MOCK_AUTH = {"tenant_id": _TENANT, "user_id": "test-user-id", "auth_method": "jwt"}

#: The four defects of the issue, as the import stores an OpenAPI document (3.1 keywords).
_SPEC: Dict[str, Any] = {
    "openapi": "3.2.0",
    "info": {"title": "shop", "version": "2.0.0"},
    "paths": {},
    "components": {
        "schemas": {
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
                "properties": {"text": {"type": ["string", "null"]}},
            },
            "Base": {"type": "object", "required": ["id"], "properties": {"id": {"type": "integer"}}},
            "Order": {
                "allOf": [
                    {"$ref": "#/components/schemas/Base"},
                    {
                        "type": "object",
                        "required": ["total"],
                        "properties": {"total": {"type": "number", "minimum": 0}},
                    },
                ]
            },
        }
    },
}


class _Rendered:
    """A stand-in for :class:`app.rendered_documents.RenderedDocument`."""

    def __init__(self, document: Any) -> None:
        self._document = document

    def json(self) -> Any:
        return json.loads(json.dumps(self._document))


@contextmanager
def _revision(
    document: Optional[Dict[str, Any]] = None,
    *,
    publishable: bool = True,
    source_format: Optional[str] = "openapi",
    api: Optional[CanonicalApi] = None,
    rendered: Any = "document",
) -> Iterator[MagicMock]:
    """Fake one revision: its rows, its canonical model and its rendered OpenAPI document.

    Args:
        document: The OpenAPI document the revision renders to (default :data:`_SPEC`).
        publishable: A project (``True``) or a Catalog item (``False``).
        source_format: The revision's ``source_format`` column (``None`` for a Designer project).
        api: The canonical model; normalized from ``document`` when omitted.
        rendered: What ``rendered_document`` returns: ``"document"`` for ``document`` itself, an
            exception to raise, or any other value as is.

    Yields:
        The ``rendered_document`` mock, so a test can assert whether it was asked.
    """
    document = _SPEC if document is None else document
    api = api or OpenApiNormalizer().normalize(json.loads(json.dumps(document)))
    row = {"id": _ARTIFACT_ID, "slug": "shop", "publishable": publishable}
    db_mock = MagicMock()
    db_mock.get_project_by_slug.return_value = row
    db_mock.get_version_source_projection.return_value = {
        "id": _ARTIFACT_ID,
        "project_slug": "shop",
        "source_format": source_format,
        "protocol": "http",
        "format_metadata": {},
        "tool_versions": {},
        "metadata": {},
        "version_label": "2.0.0",
    }
    source = ConversionSource(
        api=api,
        source_project_id=_ARTIFACT_ID,
        source_version_id=_REVISION_ID,
        source_format=source_format or "",
        source_text="{}",
    )
    render = MagicMock()
    if isinstance(rendered, Exception):
        render.side_effect = rendered
    else:
        render.return_value = _Rendered(document) if rendered == "document" else rendered
    with patch("app.schema_reference.db", db_mock), patch(
        "app.schema_reference.resolve_revision_id", return_value=_REVISION_ID
    ), patch("app.export_source.build_conversion_source", return_value=source), patch(
        "app.schema_reference.rendered_document", render
    ):
        yield render


@pytest.fixture()
def _auth() -> Iterator[None]:
    """Authenticate every request and grant the permissions the two routes check."""
    app.dependency_overrides[validate_authentication] = lambda: _MOCK_AUTH
    with patch("app.schema_validation_routes.enforce_permission", return_value="test-user-id"), patch(
        "app.schema_synthesis_routes.enforce_permission", return_value="test-user-id"
    ):
        yield
    app.dependency_overrides.clear()


def _validate(reference: str, instance: Any) -> Dict[str, Any]:
    response = client.post(f"/v1/tenants/acme/schemas/{reference}/validate", json={"instance": instance})
    assert response.status_code == 200, response.text
    return response.json()


# --- Resolution -----------------------------------------------------------------------------------


def test_an_openapi_type_resolves_to_the_schema_in_the_rendered_document() -> None:
    with _revision() as render:
        resolved = resolve_schema_reference(parse_schema_reference("project/shop/2.0.0/Order"), tenant_id=_TENANT)

    assert resolved.projected is False
    assert resolved.dialect == "2020-12"
    assert list(resolved.document) == ["$ref"] and resolved.document["$ref"].endswith("#/components/schemas/Order")
    assert resolved.retrieve is not None and resolved.diagnostics == []
    assert resolved.coordinates["type_key"] == "Order"
    assert resolved.coordinates["type_name"] == "Order"
    assert resolved.coordinates["schema_pointer"] == "/components/schemas/Order"
    assert resolved.coordinates["revision_id"] == _REVISION_ID
    # The members' document: the one a contract check reads, asked of the caller's tenant only.
    (revision_id, kind), keywords = render.call_args
    assert (revision_id, kind, keywords["tenant_id"]) == (_REVISION_ID, KIND_OPENAPI_MEMBERS, _TENANT)


@pytest.mark.parametrize("source_format", ["openapi", "openapi-3.0", "swagger", "swagger-2.0", "", None])
def test_every_openapi_source_format_is_covered_designer_projects_included(source_format: Optional[str]) -> None:
    """An imported OpenAPI / Swagger revision and a Designer project (no source format) alike."""
    with _revision(source_format=source_format):
        resolved = resolve_schema_reference(parse_schema_reference("project/shop/latest/Closed"), tenant_id=_TENANT)
    assert resolved.projected is False


def test_a_catalog_item_is_covered() -> None:
    with _revision(publishable=False):
        resolved = resolve_schema_reference(parse_schema_reference("catalog/shop/2.0.0/Note"), tenant_id=_TENANT)
    assert resolved.projected is False and resolved.coordinates["kind"] == "catalog"


@pytest.mark.parametrize("source_format", ["avro", "protobuf", "asyncapi", "json-schema", "graphql", "xsd"])
def test_other_formats_stay_on_the_projection(source_format: str) -> None:
    """SCT-9.10 is for these; their rendered document is not even asked for."""
    with _revision(source_format=source_format) as render:
        resolved = resolve_schema_reference(parse_schema_reference("project/shop/2.0.0/Closed"), tenant_id=_TENANT)
    assert resolved.projected is True and resolved.retrieve is None
    assert resolved.document["type"] == "object" and "$ref" not in resolved.document
    render.assert_not_called()


@pytest.mark.parametrize(
    "rendered",
    [None, _Rendered({"asyncapi": "3.0.0"}), _Rendered([]), RuntimeError("the generator failed")],
    ids=["no-document", "not-openapi", "not-a-document", "render-raises"],
)
def test_without_a_usable_document_the_projection_is_kept_and_said(rendered: Any) -> None:
    with _revision(rendered=rendered):
        resolved = resolve_schema_reference(parse_schema_reference("project/shop/2.0.0/Closed"), tenant_id=_TENANT)
    assert resolved.projected is True and resolved.retrieve is None
    assert "schema_pointer" not in resolved.coordinates


def test_a_type_the_document_does_not_name_keeps_the_projection() -> None:
    """The canonical model can name a type the rendered document does not (an edited revision)."""
    api = OpenApiNormalizer().normalize(json.loads(json.dumps(_SPEC)))
    trimmed = json.loads(json.dumps(_SPEC))
    del trimmed["components"]["schemas"]["Closed"]
    with _revision(trimmed, api=api):
        resolved = resolve_schema_reference(parse_schema_reference("project/shop/2.0.0/Closed"), tenant_id=_TENANT)
    assert resolved.projected is True


def test_an_unknown_type_is_still_a_404_with_candidates() -> None:
    from app.schema_reference import SchemaReferenceError

    with _revision(), pytest.raises(SchemaReferenceError) as excinfo:
        resolve_schema_reference(parse_schema_reference("project/shop/2.0.0/Ghost"), tenant_id=_TENANT)
    assert excinfo.value.status_code == 404
    assert "Order" in excinfo.value.candidates


def test_a_single_type_revision_needs_no_type_segment() -> None:
    document = {**_SPEC, "components": {"schemas": {"Closed": _SPEC["components"]["schemas"]["Closed"]}}}
    with _revision(document):
        resolved = resolve_schema_reference(parse_schema_reference("project/shop/latest"), tenant_id=_TENANT)
    assert resolved.projected is False and resolved.coordinates["type_name"] == "Closed"


# --- The validate route ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "type_name,instance,valid,keyword",
    [
        ("Closed", {"theme": "dark"}, True, None),
        ("Closed", {"theme": "dark", "font": "mono"}, False, "additionalProperties"),
        ("Counts", {"apples": 3}, True, None),
        ("Counts", {"apples": "three"}, False, "type"),
        ("Note", {"text": None}, True, None),
        ("Note", {"text": 5}, False, "type"),
        ("Order", {"id": 1, "total": 12.5}, True, None),
        ("Order", {"total": 12.5}, False, "required"),
        ("Order", {"id": 1, "total": "12.50"}, False, "type"),
        ("Order", {}, False, "required"),
    ],
)
def test_the_validate_route_checks_what_the_spec_writes(
    _auth: None, type_name: str, instance: Any, valid: bool, keyword: Optional[str]
) -> None:
    with _revision():
        body = _validate(f"project/shop/2.0.0/{type_name}", instance)

    assert body["ok"] is True and body["validated"] is True
    assert body["valid"] is valid
    assert body["validator"] == "jsonschema/2020-12"
    assert body["source"]["projected"] is False
    assert body["source"]["dialect"] == "2020-12"
    assert body["source"]["coordinates"]["schema_pointer"] == f"/components/schemas/{type_name}"
    assert body["diagnostics"] == []
    if keyword:
        assert keyword in [finding["keyword"] for finding in body["findings"]]


def test_a_finding_points_into_the_schema_and_the_payload(_auth: None) -> None:
    with _revision():
        body = _validate("project/shop/2.0.0/Order", {"id": 1, "total": "12.50"})
    (finding,) = body["findings"]
    assert finding["pointer"] == "/total"
    assert finding["keyword"] == "type"
    assert finding["schema_pointer"].endswith("/properties/total/type")
    assert finding["actual"] == "12.50"


def test_a_malformed_schema_behind_a_ref_is_not_checked_and_says_so(_auth: None) -> None:
    """``required: "id"`` raises inside the keyword; the answer is "not checked", never a 500 or a pass."""
    document = json.loads(json.dumps(_SPEC))
    document["components"]["schemas"]["Base"]["required"] = 7
    api = OpenApiNormalizer().normalize(json.loads(json.dumps(_SPEC)))
    with _revision(document, api=api):
        body = _validate("project/shop/2.0.0/Order", {"total": 1})
    assert body["ok"] is True
    assert body["valid"] is None and body["validated"] is False
    assert [diagnostic["code"] for diagnostic in body["diagnostics"]] == ["INPUT_SEMANTIC_INVALID"]
    assert body["source"]["projected"] is False


def test_another_format_still_reports_projected(_auth: None) -> None:
    with _revision(source_format="avro"):
        body = _validate("project/shop/2.0.0/Closed", {"theme": "dark", "font": "mono"})
    assert body["source"]["projected"] is True
    assert body["valid"] is True  # the projection keeps no additionalProperties (SCT-9.10)


# --- The synthesize route -------------------------------------------------------------------------


def test_generated_payloads_and_validation_share_one_schema(_auth: None) -> None:
    """Every generated valid instance passes the validate route; every mutant fails it."""
    with _revision():
        response = client.post("/v1/tenants/acme/schemas/project/shop/2.0.0/Closed/synthesize", json={"seed": 11})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["ok"] is True and body["verified"] is True
        assert body["source"]["projected"] is False
        kinds = [instance["kind"] for instance in body["instances"]]
        assert "minimal" in kinds and "mutant" in kinds
        mutations = {(instance.get("mutation") or {}).get("kind") for instance in body["instances"]}
        assert "additional-properties-injected" in mutations
        for instance in body["instances"]:
            verdict = _validate("project/shop/2.0.0/Closed", instance["instance"])
            assert verdict["valid"] is (instance["kind"] != "mutant"), instance


# --- A project built in the Designer ---------------------------------------------------------------


def _designer_document() -> Dict[str, Any]:
    """The document the generator renders from Designer rows (classes and their properties)."""
    classes: List[Dict[str, Any]] = [
        {"id": "c-settings", "name": "Settings", "schema": {"additionalProperties": False}},
        {"id": "c-base", "name": "Base", "schema": {}},
        {
            "id": "c-order",
            "name": "Order",
            "schema": {"allOf": [{"$ref": "#/components/schemas/Base"}, {"required": ["total"]}]},
        },
    ]
    properties = {
        "c-settings": [
            {"id": "p1", "name": "theme", "parent_id": None, "data": {"type": "string", "required": True}},
            {"id": "p2", "name": "note", "parent_id": None, "data": {"type": ["string", "null"]}},
        ],
        "c-base": [{"id": "p3", "name": "id", "parent_id": None, "data": {"type": "integer", "required": True}}],
        "c-order": [{"id": "p4", "name": "total", "parent_id": None, "data": {"type": "number", "minimum": 0}}],
    }
    return generate_openapi_spec(
        "acme",
        "shop",
        "2.0.0",
        classes,
        properties,
        paths_data=[],
        security_scheme_rows=[],
        server_rows=[],
        component_pin_rows=[],
        openapi_version="3.2.0",
        include_private=True,
    )


@pytest.mark.parametrize(
    "type_name,instance,valid",
    [
        ("Settings", {"theme": "dark", "note": None}, True),
        ("Settings", {"theme": "dark", "font": "mono"}, False),
        ("Settings", {"note": "x"}, False),
        ("Order", {"id": 1, "total": 3}, True),
        ("Order", {"total": 3}, False),
        ("Order", {"id": 1}, False),
        ("Order", {"id": 1, "total": -1}, False),
    ],
)
def test_a_designer_project_is_checked_as_its_classes_are_written(
    _auth: None, type_name: str, instance: Any, valid: bool
) -> None:
    with _revision(_designer_document(), source_format=None):
        body = _validate(f"project/shop/latest/{type_name}", instance)
    assert body["source"]["projected"] is False
    assert body["valid"] is valid
