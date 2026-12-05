"""The data-sharing bodies, the schema property reader and the exported spec — CAG-2.1 (#6981)."""

from __future__ import annotations

from datetime import date
from typing import Any, Dict

import pytest
from pydantic import ValidationError

from app.agreement_data_sharing_model import (
    MAX_ELEMENTS,
    SPEC_FORMAT,
    DataSharingBody,
    DataSharingElementIn,
    build_spec,
    element_snapshot,
    schema_properties,
)

CS = "c5000000-0000-4000-8000-000000000001"


def _element(**overrides: Any) -> Dict[str, Any]:
    """An element body."""
    body = {"class_schema_id": CS, "included_properties": ["id", "email"], "access_level": "read"}
    body.update(overrides)
    return body


# ---------------------------------------------------------------------------------------- bodies


def test_an_element_defaults_to_no_handling_requirement() -> None:
    element = DataSharingElementIn.model_validate(_element())
    assert element.handling_requirements.model_dump() == {
        "encryption_at_rest": False,
        "no_export": False,
        "retention_days": None,
    }


@pytest.mark.parametrize("level", ["read", "write", "aggregate_only"])
def test_every_access_level_is_accepted(level: str) -> None:
    assert DataSharingElementIn.model_validate(_element(access_level=level)).access_level == level


@pytest.mark.parametrize(
    "overrides",
    [
        {"access_level": "admin"},
        {"included_properties": []},
        {"included_properties": ["id", " id "]},
        {"included_properties": ["  "]},
        {"handling_requirements": {"retention_days": 0}},
        {"handling_requirements": {"retention_days": 36501}},
        {"handling_requirements": {"purge": True}},
        {"extra": 1},
    ],
)
def test_a_bad_element_is_refused(overrides: Dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        DataSharingElementIn.model_validate(_element(**overrides))


def test_property_names_are_trimmed() -> None:
    element = DataSharingElementIn.model_validate(_element(included_properties=[" id ", "email"]))
    assert element.included_properties == ["id", "email"]


def test_a_class_is_shared_once() -> None:
    with pytest.raises(ValidationError, match="shared once"):
        DataSharingBody.model_validate({"elements": [_element(), _element(class_schema_id=CS.upper())]})


def test_the_body_caps_its_elements() -> None:
    elements = [_element(class_schema_id=f"c5000000-0000-4000-8000-{n:012d}") for n in range(MAX_ELEMENTS + 1)]
    with pytest.raises(ValidationError):
        DataSharingBody.model_validate({"elements": elements})


def test_an_empty_body_is_a_valid_replacement() -> None:
    assert DataSharingBody.model_validate({"elements": []}).elements == []


# ------------------------------------------------------------------------------------ properties


def test_schema_properties_reads_types_requirements_and_inherited_parts() -> None:
    schema = {
        "type": "object",
        "required": ["id"],
        "properties": {
            "id": {"type": "string", "format": "uuid", "description": "The id."},
            "tags": {"type": ["array", "null"]},
            "owner": {"$ref": "#/$defs/User"},
        },
        "allOf": [
            {"required": ["kind"], "properties": {"kind": {"enum": ["a", "b"]}, "id": {"type": "integer"}}},
            "not a schema",
        ],
    }
    assert schema_properties(schema) == [
        {"name": "id", "type": "string", "description": "The id.", "required": True},
        {"name": "tags", "type": "array", "description": None, "required": False},
        {"name": "owner", "type": "object", "description": None, "required": False},
        {"name": "kind", "type": "enum", "description": None, "required": True},
    ]


@pytest.mark.parametrize("schema", [None, "text", [], {"properties": "x"}])
def test_schema_properties_of_anything_else_is_empty(schema: Any) -> None:
    assert schema_properties(schema) == []


# ------------------------------------------------------------------------------- snapshot & spec


def test_element_snapshot_fills_the_handling_keys() -> None:
    row = {
        "class_schema_id": CS,
        "project_slug": "crm",
        "version_label": "1.0.0",
        "class_name": "Customer",
        "included_properties": ["id"],
        "access_level": "aggregate_only",
        "handling_requirements": {"no_export": True},
    }
    assert element_snapshot(row)["handling_requirements"] == {
        "encryption_at_rest": False,
        "no_export": True,
        "retention_days": None,
    }
    assert element_snapshot({**row, "class_schema_id": None})["class_schema_id"] is None


def test_build_spec_binds_the_shares_to_the_version() -> None:
    agreement = {
        "id": "a1",
        "title": "Acme ↔ Globex",
        "status": "draft",
        "version": 4,
        "parties": [{"name": "Acme", "role": "provider", "contact": "x@example.com"}],
        "effective_start": date(2027, 1, 1),
        "effective_end": None,
    }
    element = {
        "class_schema_id": CS,
        "project_slug": "crm",
        "version_label": "1.0.0",
        "class_name": "Customer",
        "schema_id": "https://apiome.dev/acme/crm/1.0.0/Customer.json",
        "available": True,
        "included_properties": ["id", "gone"],
        "access_level": "read",
        "handling_requirements": {"encryption_at_rest": True, "no_export": False, "retention_days": 30},
        "properties": [{"name": "id", "type": "string"}],
    }
    spec = build_spec(agreement, [element], content_hash="ab" * 32)
    assert spec["format"] == SPEC_FORMAT
    assert spec["agreement"] == {
        "id": "a1",
        "title": "Acme ↔ Globex",
        "status": "draft",
        "version": 4,
        "content_hash": "ab" * 32,
        "parties": [{"name": "Acme", "role": "provider"}],
        "effective_start": "2027-01-01",
        "effective_end": None,
    }
    share = spec["shares"][0]
    assert share["class"]["schema_id"].endswith("/Customer.json")
    assert share["properties"] == [{"name": "id", "type": "string"}, {"name": "gone", "type": None}]
    assert share["handling_requirements"]["retention_days"] == 30
