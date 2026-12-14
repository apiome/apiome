"""Removed mainframe record-layout formats — SCP-3 (#8015).

Pins what is left of ``cobolcopybook``, ``ims``, ``natural-ddm``, ``pli``, ``vsam-idcams`` and
``cics-bms`` now that their adapters, emitters and analyzers are gone:

* they are absent from the import-source registry, the export-target registry and the format
  matrix, and z/OS Connect stays (without its copybook binding route);
* an import naming one — by key, alias, or a file extension only it used — fails with the
  ``FORMAT_REMOVED`` taxonomy code and a message naming the format, at submit, in pre-flight,
  in a queued job and in a bulk plan;
* a catalog item already stored in one is listed and readable with ``formatSupported: false``,
  its original source still downloads, and convert / projection / lint are refused by name.
"""

from __future__ import annotations

import asyncio
import base64
from typing import Any, Dict
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import spec_import_engine as sie
from app.auth import validate_authentication
from app.catalog_conversion import resolve_conversion_adapter
from app.conversion_job import ConversionError
from app.emitter import available_emit_formats
from app.format_matrix import build_format_matrix
from app.import_preflight import run_import_preflight
from app.import_source import available_import_sources, get_import_source
from app.intake_error_taxonomy import descriptor_for
from app.main import app
from app.models import CatalogItemSchema, ImportPreflightRequest, SpecImportJobStatus
from app.removed_formats import (
    REMOVED_FORMAT_CODE,
    REMOVED_FORMATS,
    RemovedFormatError,
    is_removed_format,
    looks_like_cobol_copybook,
    removed_format_for,
    removed_format_for_filename,
    removed_format_for_import,
    removed_format_message,
)

client = TestClient(app)

_REMOVED_KEYS = ("cobolcopybook", "ims", "natural-ddm", "pli", "vsam-idcams", "cics-bms")

_TENANT_ID = "550e8400-e29b-41d4-a716-446655440000"

_COPYBOOK = (
    "       01  CUSTOMER-RECORD.\n"
    "           05  CUST-ID                 PIC 9(8).\n"
    "           05  CUST-NAME               PIC X(30).\n"
)

#: A catalog item imported as a COBOL copybook before the format was removed — the fixture the
#: ticket's "existing items stay read-only, source downloadable" criterion is tested against.
_COPYBOOK_ITEM: Dict[str, Any] = {
    "id": "cat-copybook",
    "tenant_id": "test-tenant-id",
    "creator_id": "user-1",
    "name": "Customer record",
    "description": "imported from customer.cpy",
    "slug": "customer-record",
    "enabled": True,
    "metadata": {},
    "publishable": False,
    "created_at": "2026-01-01T00:00:00",
    "updated_at": "2026-01-01T00:00:00",
    "deleted_at": None,
    "versions_count": 1,
    "source_format": "cobolcopybook",
    "protocol": "data_schema",
    "format_metadata": {
        "sourceLabel": "customer.cpy",
        "inputKind": "file",
        "sourceContent": _COPYBOOK,
    },
    "tool_versions": {},
    "latest_version_id": "rev-1",
}

_SUPPORTED_ITEM: Dict[str, Any] = {**_COPYBOOK_ITEM, "id": "cat-proto", "source_format": "protobuf"}


@pytest.fixture
def _auth():
    app.dependency_overrides[validate_authentication] = lambda tenant_slug=None: {
        "tenant_id": "test-tenant-id",
        "tenant_slug": tenant_slug,
        "user_id": "660e8400-e29b-41d4-a716-446655440001",
        "auth_method": "jwt",
    }
    yield
    app.dependency_overrides.pop(validate_authentication, None)


# ---------------------------------------------------------------------------
# The names that are left
# ---------------------------------------------------------------------------


def test_the_removed_set_is_the_mainframe_and_the_data_platform_formats() -> None:
    data_platform = {"kafka-connect", "dbt", "odcs", "iceberg", "arrow", "sql-ddl"}  # SCP-4 (#8016)
    assert set(REMOVED_FORMATS) == set(_REMOVED_KEYS) | data_platform


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("cobolcopybook", "cobolcopybook"),
        ("COBOL", "cobolcopybook"),
        (" copybook ", "cobolcopybook"),
        ("cobol-copybook", "cobolcopybook"),
        ("ims-dbd", "ims"),
        ("psb", "ims"),
        ("adabas", "natural-ddm"),
        ("pl/i", "pli"),
        ("pl1", "pli"),
        ("idcams", "vsam-idcams"),
        ("cics-map", "cics-bms"),
    ],
)
def test_a_removed_format_is_found_by_key_or_alias(name: str, key: str) -> None:
    removed = removed_format_for(name)
    assert removed is not None and removed.key == key
    assert is_removed_format(name)


@pytest.mark.parametrize("name", ["zosconnect", "openapi", "edix12", "protobuf", "", None, "   "])
def test_a_supported_or_empty_name_is_not_removed(name: Any) -> None:
    assert removed_format_for(name) is None
    assert not is_removed_format(name)


@pytest.mark.parametrize(
    ("filename", "key"),
    [
        ("customer.cpy", "cobolcopybook"),
        ("src/ORDERS.CBL", "cobolcopybook"),
        ("CUSTDB.dbd", "ims"),
        ("CUSTOMER.ddm", "natural-ddm"),
        ("payment.pl1", "pli"),
        ("cluster.idcams", "vsam-idcams"),
        ("ORDRSET.bms", "cics-bms"),
    ],
)
def test_a_removed_format_is_found_by_its_file_extension(filename: str, key: str) -> None:
    removed = removed_format_for_filename(filename)
    assert removed is not None and removed.key == key


@pytest.mark.parametrize("filename", ["job.jcl", "member.inc", "openapi.yaml", "noext", "", None])
def test_a_shared_or_unrelated_extension_is_not_claimed(filename: Any) -> None:
    assert removed_format_for_filename(filename) is None


def test_an_import_request_is_judged_by_its_source_kind_first() -> None:
    # A source kind decides: a supported format with a misleading extension goes ahead.
    assert removed_format_for_import("openapi", "notes.cpy") is None
    assert removed_format_for_import("ims", "spec.yaml").key == "ims"
    # Without one, the extension names the format.
    assert removed_format_for_import(None, "customer.cpy").key == "cobolcopybook"
    assert removed_format_for_import("", "spec.yaml") is None


def test_the_message_names_the_format_and_what_still_works() -> None:
    message = removed_format_message(REMOVED_FORMATS["natural-ddm"], action="converted")
    assert "Natural / ADABAS DDM" in message
    assert "`natural-ddm`" in message
    assert "cannot be converted" in message
    assert "APIs only" in message
    assert "read-only" in message


def test_the_error_detail_is_a_typed_taxonomy_refusal() -> None:
    detail = RemovedFormatError(REMOVED_FORMATS["pli"]).as_detail()
    assert detail["code"] == REMOVED_FORMAT_CODE == "FORMAT_REMOVED"
    assert detail["category"] == "format"
    assert detail["retriable"] is False
    assert detail["format"] == "pli"
    assert "PL/I structures" in detail["message"]
    assert detail["remediation"]


def test_format_removed_is_a_registered_taxonomy_code() -> None:
    descriptor = descriptor_for("FORMAT_REMOVED")
    assert descriptor is not None
    assert descriptor.category.value == "format"
    assert descriptor.retriable is False
    assert "z/OS Connect" in descriptor.remediation


def test_a_copybook_is_still_recognised_by_its_text() -> None:
    assert looks_like_cobol_copybook(_COPYBOOK)
    assert not looks_like_cobol_copybook('{"PIC": "01 X"}')
    assert not looks_like_cobol_copybook("1. Pick a PIC from the list\n2. Done\n")
    assert not looks_like_cobol_copybook("")


# ---------------------------------------------------------------------------
# Gone from every registry; z/OS Connect stays
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("key", _REMOVED_KEYS)
def test_no_import_source_is_registered(key: str) -> None:
    assert key not in available_import_sources()
    assert get_import_source(key) is None


def test_no_copybook_export_target_is_registered() -> None:
    assert "cobolcopybook" not in available_emit_formats()


def test_zos_connect_stays_an_import_source_and_export_target() -> None:
    assert get_import_source("zosconnect") is not None
    assert "zosconnect" in available_emit_formats()


def test_the_format_matrix_lists_none_of_them() -> None:
    """``GET /v1/formats/matrix`` and ``apiome formats`` are both built from this matrix."""
    keys = {row.key for row in build_format_matrix().formats}
    assert keys.isdisjoint(_REMOVED_KEYS)
    assert "zosconnect" in keys


def test_the_zos_connect_binding_route_is_gone(_auth) -> None:
    response = client.get("/v1/identity/acme/projects/p-1/zosconnect-binding")
    assert response.status_code in (404, 405)


# ---------------------------------------------------------------------------
# Importing a removed format fails by name
# ---------------------------------------------------------------------------


def _import_body(source_kind: Any, filename: str = "customer.cpy") -> Dict[str, Any]:
    metadata: Dict[str, Any] = {
        "project": {"name": "Customer", "slug": "customer"},
        "version": {"version_id": "1.0.0"},
        "options": {},
    }
    if source_kind is not None:
        metadata["source_kind"] = source_kind
    return {
        "metadata": metadata,
        "document_base64": base64.standard_b64encode(_COPYBOOK.encode()).decode("ascii"),
        "filename": filename,
        "content_type": "text/plain",
    }


@pytest.mark.parametrize(("source_kind", "filename"), [("cobolcopybook", "customer.txt"), ("ims", "x.txt"),
                                                       ("copybook", "x.txt"), ("", "customer.cpy")])
def test_an_import_start_is_refused_before_anything_is_stored(
    _auth, monkeypatch, source_kind: Any, filename: str
) -> None:
    stored = []
    monkeypatch.setattr(sie, "_stash_and_enqueue", lambda *args, **kwargs: stored.append(args) or "job-1")

    response = client.post("/v1/tenants/acme/imports", json=_import_body(source_kind, filename))

    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "FORMAT_REMOVED"
    assert "no longer supported" in detail["message"]
    assert stored == []


async def test_preflight_names_a_removed_source_kind() -> None:
    report = await run_import_preflight(
        ImportPreflightRequest(
            document_base64=base64.standard_b64encode(_COPYBOOK.encode()).decode("ascii"),
            filename="customer.cpy",
            source_kind="cobolcopybook",
        ),
        tenant_id=_TENANT_ID,
        tenant_slug="acme",
    )
    assert report.ok is False
    assert report.error is not None and report.error.code == "FORMAT_REMOVED"
    assert "COBOL copybook" in report.error.message


async def test_preflight_names_a_detected_copybook() -> None:
    report = await run_import_preflight(
        ImportPreflightRequest(
            document_base64=base64.standard_b64encode(_COPYBOOK.encode()).decode("ascii"),
            filename="customer.txt",
        ),
        tenant_id=_TENANT_ID,
        tenant_slug="acme",
    )
    assert report.ok is False
    assert report.error is not None and report.error.code == "FORMAT_REMOVED"


def test_a_queued_job_of_a_removed_format_fails_by_name(monkeypatch) -> None:
    """A job queued before the removal (or past the submit check) never reaches a parser."""

    async def _no_worker(payload: Dict[str, Any]) -> Dict[str, Any]:  # pragma: no cover - must not run
        raise AssertionError("the importer must not run for a removed format")

    async def _no_mirror(job_id: str) -> None:
        return None

    monkeypatch.setattr(sie, "_worker_runner", _no_worker)
    monkeypatch.setattr(sie, "_mirror_job", _no_mirror)
    job_id = "job-removed"
    sie._jobs[job_id] = sie._JobRecord(
        tenant_slug="acme",
        job_id=job_id,
        state="queued",
        status=SpecImportJobStatus(job_id=job_id, state="queued", percent=0),
    )
    payload = {"metadata": {"source_kind": "vsam-idcams"}, "filename": "cluster.idcams"}
    try:
        asyncio.run(sie._drive_job_inner(job_id, payload))
        status = sie._jobs[job_id].status
    finally:
        sie._jobs.pop(job_id, None)
    assert status.state == "failed"
    assert status.error is not None and status.error.code == "FORMAT_REMOVED"
    assert "VSAM" in status.error.message


# ---------------------------------------------------------------------------
# Existing catalog items stay read-only, source downloadable
# ---------------------------------------------------------------------------


def test_the_catalog_schema_marks_a_removed_format_unsupported() -> None:
    assert CatalogItemSchema(**_COPYBOOK_ITEM).format_supported is False
    assert CatalogItemSchema(**_SUPPORTED_ITEM).format_supported is True
    # Derived, never taken from the caller.
    assert CatalogItemSchema(**{**_COPYBOOK_ITEM, "format_supported": True}).format_supported is False
    dumped = CatalogItemSchema(**_COPYBOOK_ITEM).model_dump(by_alias=True)
    assert dumped["formatSupported"] is False


def test_an_existing_copybook_item_is_listed_and_opens_read_only(_auth) -> None:
    with patch("app.catalog_routes.db") as mock_db:
        mock_db.get_catalog_item_by_id.return_value = _COPYBOOK_ITEM
        mock_db.get_artifact_tags_for_projects.return_value = {}
        mock_db.get_related_artifact_rows.return_value = []
        response = client.get("/v1/catalog/test-tenant/cat-copybook")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["sourceFormat"] == "cobolcopybook"
    assert body["formatSupported"] is False


def test_a_supported_item_is_marked_supported(_auth) -> None:
    with patch("app.catalog_routes.db") as mock_db:
        mock_db.get_catalog_item_by_id.return_value = _SUPPORTED_ITEM
        mock_db.get_artifact_tags_for_projects.return_value = {}
        mock_db.get_related_artifact_rows.return_value = []
        response = client.get("/v1/catalog/test-tenant/cat-proto")
    assert response.status_code == 200, response.text
    assert response.json()["formatSupported"] is True


def test_the_original_source_of_a_removed_format_still_downloads(_auth) -> None:
    with patch("app.catalog_routes.db") as mock_db:
        mock_db.get_catalog_item_by_id.return_value = _COPYBOOK_ITEM
        response = client.get("/v1/catalog/test-tenant/cat-copybook/source")
    assert response.status_code == 200, response.text
    assert "CUSTOMER-RECORD" in response.text
    assert response.headers["content-disposition"] == 'attachment; filename="customer.cpy"'


@pytest.mark.parametrize(
    ("method", "path", "action"),
    [
        ("post", "/v1/catalog/test-tenant/cat-copybook/convert", "converted"),
        ("post", "/v1/catalog/test-tenant/cat-copybook/projection", "converted"),
        ("get", "/v1/catalog/test-tenant/cat-copybook/lint", "linted"),
    ],
)
def test_a_removed_format_item_is_not_converted_projected_or_linted(_auth, method, path, action) -> None:
    with patch("app.catalog_routes.db") as mock_db, patch("app.catalog_routes.enforce_permission"):
        mock_db.get_catalog_item_by_id.return_value = _COPYBOOK_ITEM
        response = getattr(client, method)(path)
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "FORMAT_REMOVED"
    assert f"cannot be {action}" in detail["message"]


def test_rebuilding_a_removed_format_model_is_refused_by_name() -> None:
    """Every rebuild (convert job, export, lint) goes through this resolver."""
    with pytest.raises(ConversionError) as caught:
        resolve_conversion_adapter("cobolcopybook", _COPYBOOK)
    assert caught.value.code == "FORMAT_REMOVED"
    assert caught.value.status_code == 422
    assert "COBOL copybook" in str(caught.value)
