"""Class-property request bodies and the ids they carry — RCH-2 (#7525).

DB-free checks of what the routes and the data layer do with the ids of a class property:

* the bodies are typed: a ``name`` that is not a string, or an id that is not a UUID, answers
  ``422`` (they used to answer ``500``);
* an id the class may not use answers ``404``, and an unexpected error ``500`` without the
  database's text;
* the data layer checks every id against the class before it writes, and counts a primitive use
  only within the class's tenant or the system.

The same rules against PostgreSQL, across two tenants, are in
``tests/test_class_property_tenant_isolation_db.py``.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.database import ClassPropertyReferenceNotFoundError, Database
from app.main import app

client = TestClient(app)

_TENANT_ID = "550e8400-e29b-41d4-a716-446655440000"
_CLASS_ID = "880e8400-e29b-41d4-a716-446655440003"
_PROP_ID = "990e8400-e29b-41d4-a716-446655440009"
_FOREIGN_ID = "aa0e8400-e29b-41d4-a716-4466554400aa"
_URL = f"/v1/classes/acme/{_CLASS_ID}/properties"


@pytest.fixture(autouse=True)
def _auth() -> Any:
    app.dependency_overrides[validate_authentication] = lambda: {
        "tenant_id": _TENANT_ID,
        "tenant_slug": "acme",
        "auth_method": "api_key",
    }
    yield
    app.dependency_overrides.pop(validate_authentication, None)


def _row(**overrides: Any) -> Dict[str, Any]:
    row = {
        "id": _PROP_ID,
        "class_id": _CLASS_ID,
        "property_id": None,
        "name": "x",
        "description": None,
        "data": {"$ref": "#/x"},
        "parent_id": None,
        "primitive_id": None,
        "primitive_ref": None,
    }
    row.update(overrides)
    return row


# ───────────────────────────── typed bodies ─────────────────────────────


def test_add_with_a_non_string_name_answers_422() -> None:
    with patch("app.classes_routes.db") as mdb:
        mdb.get_class_by_id.return_value = {"id": _CLASS_ID}
        response = client.post(_URL, json={"name": 123, "data": {"$ref": "#/x"}})
    assert response.status_code == 422, response.text
    mdb.add_property_to_class.assert_not_called()


@pytest.mark.parametrize("field", ["property_id", "parent_id", "primitive_id"])
def test_add_with_a_non_uuid_id_answers_422(field: str) -> None:
    with patch("app.classes_routes.db") as mdb:
        mdb.get_class_by_id.return_value = {"id": _CLASS_ID}
        response = client.post(_URL, json={"name": "x", "data": {"$ref": "#/x"}, field: "not-a-uuid"})
    assert response.status_code == 422, response.text
    mdb.add_property_to_class.assert_not_called()


def test_add_normalizes_ids_to_canonical_uuids() -> None:
    with patch("app.classes_routes.db") as mdb:
        mdb.get_class_by_id.return_value = {"id": _CLASS_ID}
        mdb.add_property_to_class.return_value = _row()
        response = client.post(_URL, json={"name": "x", "data": {"$ref": "#/x"}, "parent_id": _FOREIGN_ID.upper()})
    assert response.status_code == 200, response.text
    assert mdb.add_property_to_class.call_args.kwargs["parent_id"] == _FOREIGN_ID


def test_add_without_data_still_answers_400() -> None:
    with patch("app.classes_routes.db") as mdb:
        mdb.get_class_by_id.return_value = {"id": _CLASS_ID}
        response = client.post(_URL, json={"name": "x", "data": {}})
    assert response.status_code == 400
    assert response.json()["detail"] == "Property data is required"


def test_add_with_a_blank_name_still_answers_400() -> None:
    with patch("app.classes_routes.db") as mdb:
        mdb.get_class_by_id.return_value = {"id": _CLASS_ID}
        response = client.post(_URL, json={"name": "  ", "data": {"$ref": "#/x"}})
    assert response.status_code == 400
    assert response.json()["detail"] == "Property name is required"


def test_update_with_a_non_string_name_or_non_uuid_primitive_answers_422() -> None:
    with patch("app.classes_routes.db") as mdb:
        mdb.get_class_by_id.return_value = {"id": _CLASS_ID}
        assert client.put(f"{_URL}/{_PROP_ID}", json={"name": 5}).status_code == 422
        assert client.put(f"{_URL}/{_PROP_ID}", json={"primitive_id": "nope"}).status_code == 422
    mdb.update_class_property.assert_not_called()


def test_update_passes_only_the_fields_sent() -> None:
    with patch("app.classes_routes.db") as mdb:
        mdb.get_class_by_id.return_value = {"id": _CLASS_ID}
        mdb.update_class_property.return_value = _row()
        response = client.put(f"{_URL}/{_PROP_ID}", json={"description": None, "primitive_id": None})
    assert response.status_code == 200, response.text
    assert mdb.update_class_property.call_args.kwargs["updates"] == {"description": None, "primitive_id": None}


# ───────────────────────────── error answers ─────────────────────────────


def test_add_with_an_id_the_class_may_not_use_answers_404() -> None:
    with patch("app.classes_routes.db") as mdb:
        mdb.get_class_by_id.return_value = {"id": _CLASS_ID}
        mdb.add_property_to_class.side_effect = ClassPropertyReferenceNotFoundError("property_id", _FOREIGN_ID)
        response = client.post(_URL, json={"name": "x", "data": {"$ref": "#/x"}, "property_id": _FOREIGN_ID})
    assert response.status_code == 404
    assert response.json()["detail"] == f"property_id not found: {_FOREIGN_ID}"


def test_update_with_a_primitive_the_class_may_not_use_answers_404() -> None:
    with patch("app.classes_routes.db") as mdb:
        mdb.get_class_by_id.return_value = {"id": _CLASS_ID}
        mdb.update_class_property.side_effect = ClassPropertyReferenceNotFoundError("primitive_id", _FOREIGN_ID)
        response = client.put(f"{_URL}/{_PROP_ID}", json={"primitive_id": _FOREIGN_ID})
    assert response.status_code == 404
    assert response.json()["detail"] == f"primitive_id not found: {_FOREIGN_ID}"


@pytest.mark.parametrize("method", ["post", "put"])
def test_an_unexpected_error_answers_500_without_the_database_text(method: str) -> None:
    secret = 'insert or update on table "class_properties" violates foreign key constraint'
    with patch("app.classes_routes.db") as mdb:
        mdb.get_class_by_id.return_value = {"id": _CLASS_ID}
        mdb.add_property_to_class.side_effect = RuntimeError(secret)
        mdb.update_class_property.side_effect = RuntimeError(secret)
        if method == "post":
            response = client.post(_URL, json={"name": "x", "data": {"$ref": "#/x"}})
        else:
            response = client.put(f"{_URL}/{_PROP_ID}", json={"name": "x"})
    assert response.status_code == 500
    assert response.json()["detail"] == "Internal server error"
    assert "class_properties" not in response.text


def test_a_raw_unique_violation_answers_409() -> None:
    with patch("app.classes_routes.db") as mdb:
        mdb.get_class_by_id.return_value = {"id": _CLASS_ID}
        mdb.add_property_to_class.side_effect = RuntimeError("duplicate key value violates unique constraint")
        response = client.post(_URL, json={"name": "x", "data": {"$ref": "#/x"}})
    assert response.status_code == 409


# ───────────────────────────── data layer ─────────────────────────────


class _Cursor:
    """Cursor stub: answers the reference check with ``checks`` and records every statement."""

    def __init__(self, checks: Dict[str, bool]) -> None:
        self.checks = checks
        self.executed: List[str] = []
        self._last = ""

    def __enter__(self) -> "_Cursor":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def execute(self, query: str, params: Any = None) -> None:
        self._last = " ".join(query.split())
        self.executed.append(self._last)

    def fetchone(self) -> Optional[Dict[str, Any]]:
        if "AS property_ok" in self._last:
            return dict(self.checks)
        return _row()


class _Connection:
    def __init__(self, cursor: _Cursor) -> None:
        self._cursor = cursor
        self.committed = False
        self.rolled_back = False

    def cursor(self) -> _Cursor:
        return self._cursor

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True


def _database(checks: Dict[str, bool]) -> tuple:
    cursor = _Cursor({"property_ok": True, "parent_ok": True, "primitive_ok": True, **checks})
    conn = _Connection(cursor)
    database = Database()
    database.connect = lambda: conn  # type: ignore[method-assign]
    return database, cursor, conn


@pytest.mark.parametrize("field", ["property_id", "parent_id", "primitive_id"])
def test_add_writes_nothing_when_an_id_is_refused(field: str) -> None:
    database, cursor, conn = _database({field.replace("_id", "_ok"): False})
    with pytest.raises(ClassPropertyReferenceNotFoundError) as refused:
        database.add_property_to_class(
            **{
                "class_id": _CLASS_ID,
                "property_id": None,
                "name": "x",
                "description": None,
                "data": {"$ref": "#/x"},
                field: _FOREIGN_ID,
            }
        )
    assert refused.value.field == field
    assert not any("INSERT" in query or "UPDATE" in query for query in cursor.executed)
    assert conn.rolled_back and not conn.committed


def test_add_checks_ids_against_the_class_then_counts_the_use_in_scope() -> None:
    database, cursor, conn = _database({})
    database.add_property_to_class(
        _CLASS_ID, _PROP_ID, "x", None, {"type": "string"}, parent_id=_PROP_ID, primitive_id=_FOREIGN_ID
    )
    check, insert, usage = cursor.executed
    assert "AS property_ok" in check and "pr.deleted_at IS NULL" in check
    assert "cp.class_id = %(class_id)s::uuid" in check
    assert "(pm.is_system = true OR pm.tenant_id = pj.tenant_id)" in check
    assert insert.startswith("INSERT INTO apiome.class_properties")
    assert usage.startswith("UPDATE apiome.primitives pm SET usage_count")
    assert "(pm.is_system = true OR pm.tenant_id = pj.tenant_id)" in usage
    assert conn.committed


def test_update_refuses_a_foreign_primitive_before_writing() -> None:
    database, cursor, conn = _database({"primitive_ok": False})
    database.execute_query = lambda *args, **kwargs: [{"id": _PROP_ID, "class_id": _CLASS_ID, "primitive_id": None}]  # type: ignore[method-assign]
    with pytest.raises(ClassPropertyReferenceNotFoundError):
        database.update_class_property(_PROP_ID, _CLASS_ID, _TENANT_ID, {"primitive_id": _FOREIGN_ID})
    assert not any(query.startswith("UPDATE") for query in cursor.executed)
    assert not conn.committed


def test_update_clearing_a_primitive_needs_no_check() -> None:
    database, cursor, conn = _database({})
    database.execute_query = lambda *args, **kwargs: [{"id": _PROP_ID, "class_id": _CLASS_ID, "primitive_id": _FOREIGN_ID}]  # type: ignore[method-assign]
    database.update_class_property(_PROP_ID, _CLASS_ID, _TENANT_ID, {"primitive_id": None})
    assert len(cursor.executed) == 1 and cursor.executed[0].startswith("UPDATE apiome.class_properties")
    assert conn.committed
