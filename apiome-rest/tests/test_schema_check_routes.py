"""The validate and targets routes speak Contracts — SCT-9.3 (#7478).

The database and the canonical-model rebuild are faked, as in
:mod:`test_schema_reference_spec_schema`; the schema resolution, the check engine, the policy and the
renderings are real.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional
from unittest.mock import MagicMock, patch
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.conversion_job import ConversionSource
from app.main import app
from app.openapi_normalizer import OpenApiNormalizer
from app.schema_instance_service import SchemaInstanceValidationResponse

client = TestClient(app)

_TENANT = "test-tenant-id"
_ARTIFACT = "11111111-2222-4333-8444-555555555555"
_REVISION = "99999999-8888-4777-a666-555555555555"
_REF = "project/shop/2.0.0"
_INLINE = "/paths/~1orders/post/requestBody/content/application~1json/schema"

_SCHEMAS: Dict[str, Any] = {
    "Order": {
        "type": "object",
        "required": ["id", "total"],
        "properties": {"id": {"type": "integer"}, "total": {"type": "number", "minimum": 0}},
        "example": {"id": 1, "type": "object"},
    },
    "Broken": {"type": "object", "properties": {"a": {"$ref": "#/components/schemas/Bad"}}},
    "Bad": {"type": "object", "required": "id"},
}

#: Schemas and no operations.
_NO_OPERATIONS: Dict[str, Any] = {
    "openapi": "3.2.0",
    "info": {"title": "shop", "version": "2.0.0"},
    "paths": {},
    "components": {"schemas": _SCHEMAS},
}

_WITH_OPERATIONS: Dict[str, Any] = {
    **_NO_OPERATIONS,
    "paths": {
        "/orders": {
            "post": {
                "operationId": "createOrder",
                "requestBody": {
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "required": ["sku"],
                                "properties": {"sku": {"type": "string"}, "strict": True},
                            }
                        }
                    }
                },
                "responses": {
                    "201": {
                        "description": "ok",
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Order"}}},
                    },
                    "400": {"$ref": "#/components/responses/Problem"},
                },
            }
        }
    },
    "webhooks": {
        "orderCreated": {
            "post": {
                "requestBody": {
                    "content": {
                        "application/json": {
                            "schema": {"type": "array", "items": {"$ref": "#/components/schemas/Order"}}
                        }
                    }
                },
                "responses": {"204": {"description": "ok"}},
            }
        }
    },
    "components": {
        "schemas": _SCHEMAS,
        "responses": {
            "Problem": {
                "description": "bad",
                "content": {"application/problem+json": {"schema": {"type": "object"}}},
            }
        },
    },
}


@contextmanager
def _revision(
    document: Optional[Dict[str, Any]] = None,
    *,
    source_format: str = "openapi",
    workspace_ignore: Optional[List[Dict[str, Any]]] = None,
) -> Iterator[MagicMock]:
    """Fake one revision that renders to a document.

    Args:
        document: The OpenAPI document (default :data:`_NO_OPERATIONS`).
        source_format: The revision's source format.
        workspace_ignore: The workspace's ignore rules.

    Yields:
        The database mock the resolution reads.
    """
    document = _NO_OPERATIONS if document is None else document
    api = OpenApiNormalizer().normalize(json.loads(json.dumps(document)))
    db_mock = MagicMock()

    def by_slug(slug: str, tenant_id: str) -> Optional[Dict[str, Any]]:
        """The project, for its own tenant only."""
        row = {"id": _ARTIFACT, "slug": "shop", "publishable": True}
        return row if (slug, tenant_id) == ("shop", _TENANT) else None

    db_mock.get_project_by_slug.side_effect = by_slug
    db_mock.get_version_source_projection.return_value = {
        "id": _ARTIFACT,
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
        source_project_id=_ARTIFACT,
        source_version_id=_REVISION,
        source_format=source_format,
        source_text="{}",
    )
    rendered = MagicMock()
    rendered.json.side_effect = lambda: json.loads(json.dumps(document))
    with (
        patch("app.schema_reference.db", db_mock),
        patch("app.schema_reference.resolve_revision_id", return_value=_REVISION),
        patch("app.export_source.build_conversion_source", return_value=source),
        patch("app.schema_reference.rendered_document", return_value=rendered),
        patch("app.contract_settings_service.workspace_ignore_rules", return_value=workspace_ignore or []),
    ):
        yield db_mock


@pytest.fixture(autouse=True)
def _auth() -> Iterator[None]:
    """Authenticate every request and grant ``types:view``."""
    app.dependency_overrides[validate_authentication] = lambda: {"tenant_id": _TENANT, "user_id": "u"}
    with (
        patch("app.schema_validation_routes.enforce_permission"),
        patch("app.schema_targets_routes.enforce_permission"),
    ):
        yield
    app.dependency_overrides.clear()


def _post(reference: str = f"{_REF}/Order", *, accept: Optional[str] = None, **body: Any) -> Any:
    """Call the validate route."""
    headers = {"Accept": accept} if accept else {}
    return client.post(f"/v1/tenants/acme/schemas/{reference}/validate", json=body, headers=headers)


def _report(reference: str = f"{_REF}/Order", **body: Any) -> Dict[str, Any]:
    """The ``report`` of a call that succeeds."""
    response = _post(reference, **body)
    assert response.status_code == 200, response.text
    return response.json()["report"]


# --- An old request -------------------------------------------------------------------------------


@pytest.mark.parametrize("body", [{"instance": {"id": 1, "total": 2}}, {"instance": {}}, {}, {"instance_text": "{"}])
@pytest.mark.parametrize("accept", [None, "text/markdown", "application/xml"])
def test_an_old_request_gets_the_same_response_shape(body: Dict[str, Any], accept: Optional[str]) -> None:
    with _revision():
        response = _post(accept=accept, **body)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert set(response.json()) == set(SchemaInstanceValidationResponse.model_fields) - {"report", "suggestions"}


def test_an_old_request_reads_no_workspace_settings() -> None:
    with _revision(), patch("app.schema_check_service.with_workspace_ignore") as rules:
        assert _post(instance={}).json()["valid"] is False
    rules.assert_not_called()


# --- The report -----------------------------------------------------------------------------------


@pytest.mark.parametrize("options", [{"profile": "balanced"}, {"mode": "provider"}, {"ignore": []}])
def test_any_option_adds_the_report_with_the_defaults_of_the_others(options: Dict[str, Any]) -> None:
    with _revision():
        report = _report(instance={"id": 1, "total": 2}, **options)
    assert report == {
        "index": 0,
        "kind": "schema",
        "target": {"name": "Order", "pointer": "/components/schemas/Order"},
        "mode": "provider",
        "verdict": "passed",
        "expect": "valid",
        "profile": "balanced",
        "findings": [],
        "unchecked": [],
        "expiredIgnores": [],
        "counts": {"findings": 0, "errors": 0, "warnings": 0, "info": 0, "ignored": 0, "byCode": []},
    }


def test_findings_carry_their_code_severity_and_the_fragment_of_the_spec() -> None:
    with _revision():
        response = _post(instance={"total": "12.50"}, profile="strict").json()
    report = response["report"]
    assert response["valid"] is False and report["verdict"] == "failed"
    by_pointer = {finding["exchangePointer"]: finding for finding in report["findings"]}
    assert set(by_pointer) == {"/id", "/total"}
    assert {finding["code"] for finding in report["findings"]} == {"payload.schema"}
    assert {finding["severity"] for finding in report["findings"]} == {"error"}
    assert by_pointer["/total"]["specFragment"] == {"type": "number", "minimum": 0}
    assert by_pointer["/total"]["actual"] == "12.50"
    assert "specFragment" in by_pointer["/id"]
    assert report["counts"]["errors"] == 2
    assert report["counts"]["byCode"] == [{"code": "payload.schema", "count": 2, "errors": 2, "ignored": 0}]


def test_the_profile_decides_undeclared_properties_and_leaves_valid_alone() -> None:
    payload = {"id": 1, "total": 2, "extra": True}
    with _revision():
        strict = _post(instance=payload, profile="strict").json()
        balanced = _report(instance=payload, profile="balanced")
    assert strict["valid"] is True and strict["findings"] == []
    assert strict["report"]["verdict"] == "failed"
    assert [finding["code"] for finding in strict["report"]["findings"]] == ["payload.undeclared"]
    assert balanced["verdict"] == "passed"


def test_the_consumer_reading_lifts_required_and_refuses_unknown_fields() -> None:
    with _revision():
        partial = _post(instance={"id": 1}, mode="consumer").json()
        unknown = _report(instance={"nope": 1}, mode="consumer")
    assert partial["valid"] is False and partial["report"]["verdict"] == "passed"
    assert unknown["verdict"] == "failed" and unknown["mode"] == "consumer"


def test_ignore_rules_of_the_request_and_the_workspace_apply() -> None:
    rules = [{"code": "payload.schema", "pointer": "/id", "schema": "Order", "reason": "Added later."}]
    workspace = [{"pointer": "/total", "reason": "Known."}]
    with _revision(workspace_ignore=workspace):
        report = _report(instance={}, ignore=rules)
        only_workspace = _report(instance={}, profile="balanced")
    assert report["verdict"] == "passed"
    assert [finding["ignored"]["rule"] for finding in report["findings"]] == [0, 1]
    assert (report["counts"]["errors"], report["counts"]["ignored"]) == (0, 2)
    assert only_workspace["verdict"] == "failed" and only_workspace["counts"]["ignored"] == 1


def test_an_unusable_ignore_rule_is_refused_before_anything_is_read() -> None:
    with _revision() as database:
        response = _post(instance={}, ignore=[{"code": "payload.schema"}])
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "contracts-check-policy-invalid" and "ignore[0].reason" in detail["message"]
    database.get_project_by_slug.assert_not_called()


@pytest.mark.parametrize("options", [{"profile": "loose"}, {"mode": "both"}, {"ignore": "x"}, {"pointer": 3}])
def test_a_wrong_option_value_is_refused(options: Dict[str, Any]) -> None:
    with _revision():
        assert _post(instance={}, **options).status_code == 422


# --- Unchecked, never passed ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "body", [{}, {"instance_text": "{"}, {"instance_text": "<a/>", "media_type": "application/xml"}]
)
def test_a_payload_that_cannot_be_read_is_unchecked_with_the_reason(body: Dict[str, Any]) -> None:
    with _revision():
        response = _post(profile="strict", **body).json()
    assert response["ok"] is False
    assert response["report"]["verdict"] == "unchecked"
    assert response["report"]["reason"] == response["error"]["message"]
    assert response["report"]["unchecked"][0]["reason"] == response["error"]["message"]


def test_a_schema_that_cannot_be_used_is_unchecked() -> None:
    with _revision():
        report = _report(f"{_REF}/Broken", instance={"a": {}}, profile="strict")
    assert report["verdict"] == "unchecked" and "not valid JSON Schema" in report["reason"]


def test_a_schema_whose_source_cannot_be_read_is_unchecked_and_still_validated() -> None:
    # The fake revision's Avro source is `{}`. `test_schema_check_formats` covers the formats (SCT-9.10).
    with _revision(source_format="avro"):
        response = _post(instance={"id": 1, "total": 2}, profile="strict").json()
    assert response["valid"] is True
    assert response["report"]["verdict"] == "unchecked"
    assert response["report"]["reason"].startswith("Avro: the version's Avro schema is not valid")


# --- Pointers -------------------------------------------------------------------------------------


def test_a_pointer_names_an_inline_schema_and_needs_no_report() -> None:
    with _revision(_WITH_OPERATIONS):
        plain = _post(_REF, instance={}, pointer=_INLINE).json()
        report = _report(_REF, instance={}, pointer=_INLINE, profile="balanced")
    assert "report" not in plain
    assert plain["valid"] is False and plain["source"]["projected"] is False
    assert plain["source"]["coordinates"]["schema_pointer"] == _INLINE
    assert report["target"] == {"name": None, "pointer": _INLINE}
    assert [finding["exchangePointer"] for finding in report["findings"]] == ["/sku"]


def test_a_pointer_to_a_component_is_that_component() -> None:
    with _revision():
        report = _report(_REF, instance={"id": 1, "total": 1}, pointer="/components/schemas/Order", profile="strict")
    assert report["target"]["name"] == "Order" and report["verdict"] == "passed"


@pytest.mark.parametrize(
    ("reference", "pointer", "status", "words"),
    [
        (_REF, "", 400, "RFC 6901"),
        (_REF, "#/components/schemas/Order", 400, "RFC 6901"),
        (_REF, "components/schemas/Order", 400, "RFC 6901"),
        (_REF, "/components/~2", 400, "RFC 6901"),
        (f"{_REF}/Order", "/components/schemas/Order", 400, "without a type segment"),
        ("registry/std/v0/primitives/email", "/components/schemas/Order", 400, "whole version"),
        (_REF, "/components/schemas/Nope", 404, "holds nothing"),
        (_REF, "/info", 422, "not a schema"),
        (_REF, "/components/schemas", 422, "not a schema"),
        (_REF, "/components/schemas/Order/properties", 422, "not a schema"),
        (_REF, "/components/schemas/Order/example", 422, "not a schema"),
        (_REF, "/components/schemas/Order/required", 422, "not a schema"),
    ],
)
def test_a_pointer_that_names_no_schema_is_refused(reference: str, pointer: str, status: int, words: str) -> None:
    with _revision():
        response = _post(reference, instance={}, pointer=pointer)
    assert response.status_code == status, response.text
    assert words in response.json()["detail"]["message"]


def test_a_pointer_into_a_version_without_an_openapi_document_is_refused() -> None:
    with _revision(source_format="avro"):
        response = _post(_REF, instance={}, pointer="/components/schemas/Order")
    assert response.status_code == 422 and "has none" in response.json()["detail"]["message"]


def test_another_tenants_version_is_not_reached() -> None:
    app.dependency_overrides[validate_authentication] = lambda: {"tenant_id": "other", "user_id": "u"}
    with _revision():
        by_name = _post(instance={}, profile="strict")
        by_pointer = _post(_REF, instance={}, pointer="/components/schemas/Order", profile="strict")
        targets = client.get(f"/v1/tenants/acme/schemas/{_REF}/targets")
    assert [by_name.status_code, by_pointer.status_code, targets.status_code] == [404, 404, 404]


def test_nothing_is_stored() -> None:
    """The database is only read, and the check is neither counted nor audited."""
    with _revision() as database, patch("app.schema_validation_routes.db") as route_db:
        _report(instance={}, profile="strict")
    called = {call[0].split(".")[0] for call in [*database.mock_calls, *route_db.mock_calls]}
    assert all(name.startswith("get_") for name in called), called


# --- Other formats --------------------------------------------------------------------------------


def test_junit_names_the_schema_and_lists_the_errors() -> None:
    with _revision():
        response = _post(instance={"id": 1}, profile="strict", accept="application/junit+xml")
    assert response.headers["content-type"].startswith("application/junit+xml")
    case = ElementTree.fromstring(response.text).find(".//testcase")
    assert case is not None
    assert (case.get("classname"), case.get("name")) == ("schema Order", "#1 payload")
    failure = case.find("failure")
    assert failure is not None and "/total" in (failure.text or "")


def test_markdown_counts_payloads_and_claims_no_coverage() -> None:
    with _revision():
        response = _post(instance={"id": 1}, profile="strict", accept="text/markdown")
        unchecked = _post(profile="strict", accept="text/markdown")
    assert response.headers["content-type"].startswith("text/markdown")
    assert response.text.startswith("## Contract check: failed")
    assert "| Verdict | Payloads |" in response.text and "Coverage" not in response.text
    assert "#### #1 payload → schema Order" in response.text and "`payload.schema`" in response.text
    assert unchecked.text.startswith("## Contract check: unchecked")


def test_sarif_points_into_the_spec() -> None:
    with _revision():
        response = _post(instance={"id": 1}, profile="strict", accept="application/sarif+json")
    assert response.headers["content-type"].startswith("application/sarif+json")
    run = json.loads(response.text)["runs"][0]
    assert [result["ruleId"] for result in run["results"]] == ["apiome-contract-check/payload.schema"]
    assert run["results"][0]["properties"]["operation"] == "schema Order"
    assert run["properties"]["revisionId"] == _REVISION


# --- Targets --------------------------------------------------------------------------------------


def test_targets_list_component_schemas_and_inline_bodies_by_pointer() -> None:
    with _revision(_WITH_OPERATIONS):
        listing = client.get(f"/v1/tenants/acme/schemas/{_REF}/targets").json()
        pointers = [entry["pointer"] for entry in listing["component_schemas"] + listing["inline_bodies"]]
        statuses = [_post(_REF, instance={}, pointer=pointer).status_code for pointer in pointers]
    assert [entry["name"] for entry in listing["component_schemas"]] == ["Bad", "Broken", "Order"]
    assert [
        tuple(body[key] for key in ("operation_key", "operation_id", "role", "status_code", "media_type", "pointer"))
        for body in listing["inline_bodies"]
    ] == [
        ("POST /orders", "createOrder", "request", None, "application/json", _INLINE),
        (
            "POST /orders",
            "createOrder",
            "response",
            "400",
            "application/problem+json",
            "/components/responses/Problem/content/application~1problem+json/schema",
        ),
        (
            "POST webhook:orderCreated",
            None,
            "request",
            None,
            "application/json",
            "/webhooks/orderCreated/post/requestBody/content/application~1json/schema",
        ),
    ]
    assert statuses == [200] * len(pointers)
    assert "`inline_bodies`" in listing["diagnostics"][0]["message"]


def test_targets_of_a_version_with_schemas_and_no_operations() -> None:
    with _revision():
        listing = client.get(f"/v1/tenants/acme/schemas/{_REF}/targets").json()
    assert len(listing["component_schemas"]) == 3 and listing["inline_bodies"] == []


def test_targets_of_another_format_have_no_pointers() -> None:
    with _revision(source_format="avro"):
        listing = client.get(f"/v1/tenants/acme/schemas/{_REF}/targets").json()
    assert listing["component_schemas"] == [] and listing["inline_bodies"] == []
