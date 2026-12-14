"""The data-platform formats are removed (SCP-4, #8016).

Kafka Connect, dbt, ODCS, Apache Iceberg, Apache Arrow and SQL DDL describe how data is stored,
moved, transformed or governed, not an API, so Apiome no longer imports or exports them. These
tests pin the ticket's criteria for the six:

* each is named by key, alias and file ending, and refused with a message that says why;
* no import source, export target, validator or matrix row is left for them;
* an export to one is refused by name (HTTP 422), not as an unknown target;
* a saved **export preset** or **auto-export rule** that targets one is *disabled* with a message
  naming the format: it is still listed, but it cannot be applied, subscribed or queued, and a
  run queued before the removal closes by name without starting a job.

``test_removed_formats.py`` covers the behaviour the two removals share (the import gate, the
read-only catalog item, the source download).
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from app import export_auto_worker as worker
from app.auth import validate_authentication
from app.database import Database
from app.emitter import available_emit_formats
from app.export_auto_routes import subscription_model
from app.export_preset_routes import preset_model
from app.export_presets import ExportPresetCreate, ExportPresetRequestError, normalize_create
from app.export_service import ExportError, resolve_emit_format
from app.export_validation import _VALIDATORS
from app.format_capability_registry import registry_snapshot
from app.format_detection import DetectionInput, detect_format
from app.format_matrix import build_format_matrix
from app.import_source import available_import_sources
from app.main import app
from app.removed_formats import (
    REMOVED_FORMAT_CODE,
    REMOVED_FORMATS,
    disabled_reason_for_targets,
    looks_like_removed_format,
    removed_format_for,
    removed_format_for_filename,
    removed_format_message,
    removed_format_names,
    removed_formats_in_targets,
)
from fastapi.testclient import TestClient

client = TestClient(app)

_DATA_PLATFORM_KEYS = ("kafka-connect", "dbt", "odcs", "iceberg", "arrow", "sql-ddl")

_TENANT = "11111111-1111-4111-8111-111111111111"
_PRESET = "77777777-7777-4777-8777-777777777777"
_PROJECT = "22222222-2222-4222-8222-222222222222"
_SUB = "33333333-3333-4333-8333-333333333333"
_RUN = "44444444-4444-4444-8444-444444444444"
_AUTH = {"tenant_id": _TENANT, "user_id": "u1", "auth_method": "jwt"}

_SQL_TARGETS: List[Dict[str, Any]] = [
    {"target": "openapi", "options": {}},
    {"target": "sql-ddl", "options": {"dialect": "postgres"}},
]


@pytest.fixture
def auth():
    """Authenticate every request as one user of the test tenant."""
    app.dependency_overrides[validate_authentication] = lambda: _AUTH
    yield
    app.dependency_overrides.clear()


def _tenant():
    """Resolve the ``acme`` slug to the test tenant."""
    return patch("app.export_git_delivery_routes.db.get_tenant_row_by_slug", return_value={"id": _TENANT})


def _preset_row(**fields: Any) -> Dict[str, Any]:
    """A stored export preset; by default one that targets OpenAPI and the removed SQL DDL."""
    values: Dict[str, Any] = dict(
        id=_PRESET, tenant_id=_TENANT, name="warehouse-sync", description="Nightly",
        targets=_SQL_TARGETS, delivery_profile_id=None, delivery_profile_name=None,
    )
    values.update(fields)
    return values


# ---------------------------------------------------------------------------
# The names
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("key", _DATA_PLATFORM_KEYS)
def test_each_data_platform_format_is_in_the_removed_set(key: str) -> None:
    assert key in REMOVED_FORMATS and REMOVED_FORMATS[key].key == key


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("kafka-connect", "kafka-connect"), ("kafka_connect", "kafka-connect"),
        ("dbt", "dbt"), ("dbt-manifest", "dbt"),
        ("odcs", "odcs"), ("data-contract", "odcs"), ("  ODCS ", "odcs"),
        ("iceberg", "iceberg"), ("apache-iceberg", "iceberg"),
        ("arrow", "arrow"), ("arrow-flight", "arrow"), ("parquet", "arrow"),
        ("sql-ddl", "sql-ddl"), ("SQL", "sql-ddl"), ("sql_ddl", "sql-ddl"),
    ],
)
def test_a_data_platform_format_is_found_by_key_or_alias(name: str, key: str) -> None:
    assert removed_format_for(name).key == key


@pytest.mark.parametrize("name", ["avro", "asyncapi", "protobuf", "json-schema", "xsd", "graphql"])
def test_the_api_schema_languages_stay_supported(name: str) -> None:
    assert removed_format_for(name) is None


@pytest.mark.parametrize(
    ("filename", "key"),
    [
        ("schema.sql", "sql-ddl"), ("db/V1__init.DDL", "sql-ddl"), ("orders.pgsql", "sql-ddl"),
        ("trips.arrow", "arrow"), ("trips.feather", "arrow"), ("flight.arrow.json", "arrow"),
        ("orders.iceberg.json", "iceberg"), ("orders.odcs.yaml", "odcs"), ("c.odcs.json", "odcs"),
        ("sink.connect.json", "kafka-connect"),
    ],
)
def test_a_data_platform_format_is_found_by_its_file_ending(filename: str, key: str) -> None:
    assert removed_format_for_filename(filename).key == key


@pytest.mark.parametrize("filename", ["openapi.json", "orders.avsc", "schema.yaml", "manifest.json", ".sql", "sql"])
def test_a_shared_ending_is_not_claimed(filename: str) -> None:
    assert removed_format_for_filename(filename) is None


@pytest.mark.parametrize(
    ("key", "why"),
    [
        ("kafka-connect", "data integration"), ("dbt", "data transformation"), ("odcs", "data governance"),
        ("iceberg", "table storage"), ("arrow", "analytics data and storage"), ("sql-ddl", "database storage"),
    ],
)
def test_the_message_names_the_format_and_why_it_is_out_of_scope(key: str, why: str) -> None:
    removed = REMOVED_FORMATS[key]
    message = removed_format_message(removed, action="exported")
    assert removed.label in message and f"`{key}`" in message
    assert "cannot be exported" in message and "Apiome covers APIs only" in message
    assert why in message


def test_every_name_is_listed_for_checks_outside_python() -> None:
    names = removed_format_names()
    assert names == sorted(names) and len(set(names)) == len(names)
    assert {"sql-ddl", "sql", "kafka-connect", "odcs", "dbt", "iceberg", "arrow", "cobolcopybook"} <= set(names)
    assert all(name == name.lower().strip() for name in names)


# ---------------------------------------------------------------------------
# Recognised by content, so the refusal can name the format
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ("-- orders\nCREATE TABLE orders (id INT PRIMARY KEY);\n", "sql-ddl"),
        ("alter table orders add column note text;", "sql-ddl"),
        ("CREATE TEMPORARY TABLE t (a int);", "sql-ddl"),
        ("apiVersion: v3.0.2\nkind: DataContract\nid: orders\n", "odcs"),
        ('{\n  "kind": "DataContract",\n  "id": "orders"\n}', "odcs"),
        ("version: 2\nmodels:\n  - name: orders\n", "dbt"),
        ('{"metadata": {"dbt_schema_version": "https://schemas.getdbt.com/dbt/manifest/v12.json"}}', "dbt"),
    ],
)
def test_a_removed_document_is_named_from_its_text(text: str, key: str) -> None:
    assert looks_like_removed_format(text).key == key


@pytest.mark.parametrize(
    "text",
    [
        "",
        None,
        "openapi: 3.1.0\ninfo:\n  title: Orders\n  version: 1.0.0\npaths: {}\n",
        '{"type": "record", "name": "Order", "fields": []}',
        "version: 2\nservices:\n  web:\n    image: nginx\n",
        "The migration will create table rows later.",
        '{"description": "runs CREATE TABLE orders at start"}',
        "kind: Deployment\napiVersion: apps/v1\n",
    ],
)
def test_a_supported_document_is_not_claimed(text: Any) -> None:
    assert looks_like_removed_format(text) is None


def test_detection_names_a_sql_script_as_removed_not_as_a_guess() -> None:
    result = detect_format(DetectionInput(text="CREATE TABLE orders (id INT PRIMARY KEY);\n", filename="schema.sql"))
    assert result.detected is not None and result.detected.format == "sql-ddl"
    assert result.detected.importable is False


# ---------------------------------------------------------------------------
# Nothing is left registered
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("key", _DATA_PLATFORM_KEYS)
def test_no_import_source_export_target_or_validator_is_registered(key: str) -> None:
    assert key not in available_import_sources()
    assert key not in available_emit_formats()
    assert key not in _VALIDATORS


def test_the_format_matrix_and_capability_registry_list_none_of_them() -> None:
    matrix = build_format_matrix()
    listed = {row.key for row in matrix.formats}
    assert listed.isdisjoint(_DATA_PLATFORM_KEYS)
    assert not any(f'"{key}"' in registry_snapshot().model_dump_json() for key in _DATA_PLATFORM_KEYS)


def test_avro_stays_an_import_source_and_export_target() -> None:
    assert "avro" in available_import_sources() and "avro" in available_emit_formats()


# ---------------------------------------------------------------------------
# An export to a removed format is refused by name
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("target", ["sql-ddl", "sql", "arrow", "parquet", "iceberg", "odcs", "kafka-connect"])
def test_an_export_to_a_removed_format_is_refused_by_name(target: str) -> None:
    with pytest.raises(ExportError) as caught:
        resolve_emit_format(target)
    removed = removed_format_for(target)
    assert caught.value.status_code == 422
    assert removed.label in str(caught.value) and "no longer supported" in str(caught.value)
    assert "Unsupported export target" not in str(caught.value)


def test_an_unknown_target_is_still_an_unknown_target() -> None:
    with pytest.raises(ExportError) as caught:
        resolve_emit_format("no-such-format")
    assert "no longer supported" not in str(caught.value)


# ---------------------------------------------------------------------------
# Saved export presets
# ---------------------------------------------------------------------------


def test_the_removed_formats_in_a_target_list_are_named_once_in_order() -> None:
    targets = [{"target": "openapi"}, {"target": "SQL-DDL"}, {"target": "iceberg"}, {"target": "sql"}, "arrow", 7, None]
    assert [entry.key for entry in removed_formats_in_targets(targets)] == ["sql-ddl", "iceberg", "arrow"]
    assert removed_formats_in_targets(None) == []
    assert removed_formats_in_targets([{"target": "openapi"}, {"options": {}}]) == []


def test_the_disabled_reason_names_every_removed_format() -> None:
    assert disabled_reason_for_targets([{"target": "openapi"}, {"target": "protobuf"}]) is None
    assert disabled_reason_for_targets([]) is None and disabled_reason_for_targets(None) is None
    one = disabled_reason_for_targets(_SQL_TARGETS)
    assert one.startswith("Disabled:") and "SQL DDL (`sql-ddl`)" in one and "no longer supported" in one
    two = disabled_reason_for_targets([{"target": "iceberg"}, {"target": "arrow"}])
    assert "Apache Iceberg (`iceberg`)" in two and "Apache Arrow (`arrow`)" in two


def test_a_preset_that_targets_a_removed_format_is_listed_disabled() -> None:
    model = preset_model(_preset_row())
    assert model.disabled is True and "SQL DDL (`sql-ddl`)" in model.disabled_reason
    assert [t.target for t in model.targets] == ["openapi", "sql-ddl"]
    wire = model.model_dump(by_alias=True)
    assert wire["disabled"] is True and wire["disabledReason"] == model.disabled_reason


def test_a_supported_preset_is_not_disabled() -> None:
    model = preset_model(_preset_row(targets=[{"target": "openapi", "options": {}}]))
    assert model.disabled is False and model.disabled_reason is None


def test_the_preset_list_carries_the_disabled_state(auth) -> None:
    rows = [_preset_row(), _preset_row(id=_SUB, name="docs", targets=[{"target": "openapi", "options": {}}])]
    with patch("app.export_preset_routes.enforce_permission"), _tenant(), \
            patch("app.export_preset_routes.db.list_export_presets", return_value=rows):
        response = client.get("/v1/export/acme/presets")
    assert response.status_code == 200, response.text
    disabled, usable = response.json()["presets"]
    assert disabled["disabled"] is True and "sql-ddl" in disabled["disabledReason"]
    assert usable["disabled"] is False and usable["disabledReason"] is None


def test_applying_a_disabled_preset_is_refused_before_a_job_is_scheduled(auth) -> None:
    with patch("app.export_preset_routes.db.get_export_preset", return_value=_preset_row()), \
            patch("app.export_job_routes.schedule_export_job") as schedule:
        response = client.post("/v1/export/acme/jobs", json={"artifact": "a1", "preset": "warehouse-sync"})
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["code"] == REMOVED_FORMAT_CODE and detail["formats"] == ["sql-ddl"]
    assert "'warehouse-sync'" in detail["message"] and "SQL DDL" in detail["message"]
    schedule.assert_not_called()


def test_a_new_preset_cannot_target_a_removed_format() -> None:
    with pytest.raises(ExportPresetRequestError) as caught:
        normalize_create(ExportPresetCreate.model_validate({"name": "lake", "targets": [{"target": "iceberg"}]}))
    assert any("Apache Iceberg" in error and "no longer supported" in error for error in caught.value.errors)


def test_a_disabled_preset_can_still_be_deleted(auth) -> None:
    with patch("app.export_preset_routes.enforce_permission"), _tenant(), \
            patch("app.export_preset_routes.db.get_export_preset", return_value=_preset_row()), \
            patch("app.export_preset_routes.db.delete_export_preset", return_value=True) as delete, \
            patch("app.export_preset_routes.write_audit"):
        assert client.delete("/v1/export/acme/presets/warehouse-sync").status_code == 204
    delete.assert_called_once_with(_TENANT, _PRESET)


# ---------------------------------------------------------------------------
# Auto-export rules
# ---------------------------------------------------------------------------


def _sub_row(**fields: Any) -> Dict[str, Any]:
    """A stored auto-export subscription joined to its preset's targets."""
    values: Dict[str, Any] = dict(
        id=_SUB, project_id=_PROJECT, project_name="Orders API", preset_id=_PRESET, preset_name="warehouse-sync",
        halt_at="critical", approve_loss=False, active=True, created_by="u1", preset_targets=_SQL_TARGETS,
    )
    values.update(fields)
    return values


def test_an_auto_export_rule_on_a_removed_format_is_listed_disabled() -> None:
    model = subscription_model(_sub_row())
    assert model.disabled is True and model.active is True
    assert "SQL DDL (`sql-ddl`)" in model.disabled_reason
    assert model.model_dump(by_alias=True)["disabledReason"] == model.disabled_reason
    usable = subscription_model(_sub_row(preset_targets=[{"target": "openapi", "options": {}}]))
    assert usable.disabled is False and usable.disabled_reason is None
    assert subscription_model(_sub_row(preset_targets=None)).disabled is False


def test_the_subscription_read_selects_the_preset_s_targets() -> None:
    assert "x.targets AS preset_targets" in Database._EXPORT_AUTO_SUBSCRIPTION_COLUMNS


def test_subscribing_a_disabled_preset_is_refused(auth) -> None:
    with patch("app.export_auto_routes.enforce_permission"), _tenant(), \
            patch("app.export_auto_routes.db.get_export_preset", return_value=_preset_row()), \
            patch("app.export_auto_routes.db.get_project_core", return_value={"id": _PROJECT}), \
            patch("app.export_auto_routes.db.insert_export_auto_subscription") as insert:
        response = client.post(
            "/v1/export/acme/auto-exports", json={"projectId": _PROJECT, "preset": "warehouse-sync"}
        )
    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "export-auto-invalid"
    assert "'warehouse-sync'" in detail["errors"][0] and "SQL DDL (`sql-ddl`)" in detail["errors"][0]
    insert.assert_not_called()


def test_a_publish_queues_nothing_for_a_rule_on_a_removed_format() -> None:
    """The enqueue statement skips presets that target a removed format, by every name it has."""
    source = inspect.getsource(Database.enqueue_export_auto_runs)
    assert "jsonb_array_elements" in source and "removed_format_names()" in source
    assert "NOT EXISTS" in source and "t.entry ->> 'target'" in source


async def test_a_run_queued_before_the_removal_closes_by_name_without_a_job() -> None:
    database = MagicMock()
    database.get_export_auto_subscription.return_value = {"created_by": "owner-1"}
    database.finish_export_auto_run.side_effect = lambda run_id, **kw: {
        "id": run_id, "tenant_id": _TENANT, "project_id": _PROJECT, **kw,
    }
    database.notify_export_auto_run.return_value = 1
    run = dict(
        id=_RUN, tenant_id=_TENANT, project_id=_PROJECT, version_record_id="rev-1", subscription_id=_SUB,
        preset_id=_PRESET, preset_name="warehouse-sync", halt_at="critical", approve_loss=False, status="running",
        published_by="55555555-5555-4555-8555-555555555555", tenant_slug="acme", project_name="Orders API",
        claim_token="tok", preset_targets=_SQL_TARGETS, preset_delivery_profile_id=None,
    )
    with patch.object(worker, "schedule_export_job", new=AsyncMock()) as schedule, \
            patch.object(worker, "get_export_job_status", new=AsyncMock(return_value=SimpleNamespace())), \
            patch.object(worker, "write_audit"):
        closed = await worker.run_auto_export(database, run)
    assert closed["status"] == "failed" and closed["error_code"] == REMOVED_FORMAT_CODE
    assert "SQL DDL (`sql-ddl`)" in closed["error_message"]
    schedule.assert_not_called()
