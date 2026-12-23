"""Class-property ids stay inside the caller's tenant — RCH-2 (#7525).

Two tenants (A and B), each with a revision holding a class with one property, a library property
of its project and a private primitive. Every route test calls a route **as tenant A** on **tenant
A's** class with one of **tenant B's** ids and checks:

* the answer is ``404``;
* nothing was written on A's class, and B's primitive's ``usage_count`` is unchanged.

The same calls with tenant A's own ids (and a system primitive) still work. A last test seeds a
foreign ``parent_id`` by raw SQL (as the routes allowed before the fix) and checks that copying the
victim's revision does not carry the stray row into the copy.

Runs in one always-rolled-back transaction (``tests/test_usage_index_db.py``'s ``tx``); skipped when
no database is reachable.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, Iterator, Tuple

import pytest
from fastapi.testclient import TestClient

from app import classes_routes
from app.auth import validate_authentication
from app.main import app
from tests import test_usage_index_db as index_db

tx = index_db.tx

pytestmark = pytest.mark.requires_db

client = TestClient(app)


def _primitive(cursor: Any, tenant: str, name: str, *, is_system: bool = False) -> str:
    """A primitive of ``tenant`` (or a system one) with ``usage_count`` 0; returns its id."""
    cursor.execute(
        """INSERT INTO apiome.primitives (tenant_id, name, category, schema, is_system, namespace)
           VALUES (%s, %s, 'string', %s::jsonb, %s, %s) RETURNING id::text AS id""",
        (tenant, name, json.dumps({"type": "string"}), is_system, f"rch2/{uuid.uuid4().hex[:8]}"),
    )
    return cursor.fetchone()["id"]


def _seed(db: Any, cursor: Any, label: str) -> Dict[str, str]:
    """A tenant with a revision holding a class with one property, a library property and a primitive.

    Args:
        db: The :class:`app.database.Database` on the test transaction.
        cursor: A raw cursor on the same transaction.
        label: Names the tenant's rows, so leaks are easy to spot.

    Returns:
        The ids: ``tenant``, ``project``, ``version``, ``class``, ``class_property``,
        ``library_property``, ``primitive`` and ``user``.
    """
    seeded = index_db._tenant(cursor)
    cursor.execute("SELECT id::text AS id FROM apiome.users LIMIT 1")
    user = cursor.fetchone()["id"]
    version = str(db.create_version(seeded["project"], user, "1.0.0")["id"])
    klass = str(db.create_class(version, f"{label}Secret", {"type": "object"})["id"])
    class_property = str(
        db.add_property_to_class(klass, None, f"{label}_ssn", None, {"$ref": "#/components/schemas/Ssn"})["id"]
    )
    library_property = str(
        db.create_property(seeded["project"], f"{label}_library", None, {"type": "string", "x-owner": label})["id"]
    )
    return {
        "tenant": seeded["tenant"],
        "project": seeded["project"],
        "version": version,
        "class": klass,
        "class_property": class_property,
        "library_property": library_property,
        "primitive": _primitive(cursor, seeded["tenant"], f"{label}Type"),
        "user": user,
    }


def _class_rows(cursor: Any, class_id: str) -> list:
    """The class-property rows of one class, in a stable order."""
    cursor.execute(
        "SELECT id::text AS id, property_id::text AS property_id, parent_id::text AS parent_id, "
        "primitive_id::text AS primitive_id, name FROM apiome.class_properties "
        "WHERE class_id = %s ORDER BY name",
        (class_id,),
    )
    return [dict(row) for row in cursor.fetchall()]


def _usage(cursor: Any, primitive_id: str) -> int:
    """A primitive's ``usage_count``."""
    cursor.execute("SELECT usage_count FROM apiome.primitives WHERE id = %s", (primitive_id,))
    return cursor.fetchone()["usage_count"]


@pytest.fixture
def env(tx: Tuple[Any, Any], monkeypatch: pytest.MonkeyPatch) -> Iterator[Dict[str, Any]]:
    """Tenants A and B seeded; the classes routes on the test's transaction, signed in as tenant A."""
    db, cursor = tx
    a = _seed(db, cursor, "alpha")
    b = _seed(db, cursor, "bravo")
    monkeypatch.setattr(classes_routes, "db", db)
    monkeypatch.setattr(classes_routes, "enforce_permission", lambda *args, **kwargs: a["user"])
    app.dependency_overrides[validate_authentication] = lambda: {
        "tenant_id": a["tenant"],
        "auth_method": "session",
        "user_id": a["user"],
        "user_email": "ada@example.com",
    }
    yield {"db": db, "cursor": cursor, "a": a, "b": b}
    app.dependency_overrides.pop(validate_authentication, None)


def _url(side: Dict[str, str]) -> str:
    """The properties URL of one tenant's class."""
    return f"/v1/classes/acme/{side['class']}/properties"


# ───────────────────────────── POST: tenant B's ids on tenant A's class ─────────────────────────────


@pytest.mark.parametrize(
    "field, key",
    [
        ("property_id", "library_property"),
        ("parent_id", "class_property"),
        ("primitive_id", "primitive"),
    ],
)
def test_add_refuses_another_tenants_id(env: Dict[str, Any], field: str, key: str) -> None:
    a, b, cursor = env["a"], env["b"], env["cursor"]
    before = _class_rows(cursor, a["class"])
    response = client.post(
        _url(a),
        json={"name": "stolen", "data": {"$ref": "#/components/schemas/Stolen"}, field: b[key]},
    )
    assert response.status_code == 404, response.text
    assert field in response.json()["detail"]
    assert _class_rows(cursor, a["class"]) == before
    assert _usage(cursor, b["primitive"]) == 0


def test_add_refuses_a_parent_of_another_class_of_the_same_tenant(env: Dict[str, Any]) -> None:
    a, db, cursor = env["a"], env["db"], env["cursor"]
    other = str(db.create_class(a["version"], "alphaOther", {"type": "object"})["id"])
    other_property = str(db.add_property_to_class(other, None, "o", None, {"$ref": "#/x"})["id"])
    response = client.post(
        _url(a), json={"name": "child", "data": {"$ref": "#/components/schemas/X"}, "parent_id": other_property}
    )
    assert response.status_code == 404, response.text
    assert _class_rows(cursor, other) == [
        {"id": other_property, "property_id": None, "parent_id": None, "primitive_id": None, "name": "o"}
    ]


def test_add_with_own_ids_and_a_system_primitive_still_works(env: Dict[str, Any]) -> None:
    a, b, cursor = env["a"], env["b"], env["cursor"]
    system = _primitive(cursor, b["tenant"], "SharedType", is_system=True)
    response = client.post(
        _url(a),
        json={
            "name": "child",
            "data": {"type": "string"},
            "property_id": a["library_property"],
            "parent_id": a["class_property"],
            "primitive_id": system,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["parent_id"] == a["class_property"]
    assert _usage(cursor, system) == 1
    response = client.post(
        _url(a), json={"name": "own", "data": {"$ref": "#/components/schemas/Own"}, "primitive_id": a["primitive"]}
    )
    assert response.status_code == 200, response.text
    assert _usage(cursor, a["primitive"]) == 1


# ───────────────────────────── PUT: tenant B's primitive ─────────────────────────────


def test_update_refuses_another_tenants_primitive(env: Dict[str, Any]) -> None:
    a, b, cursor = env["a"], env["b"], env["cursor"]
    before = _class_rows(cursor, a["class"])
    response = client.put(f"{_url(a)}/{a['class_property']}", json={"primitive_id": b["primitive"]})
    assert response.status_code == 404, response.text
    assert _class_rows(cursor, a["class"]) == before
    assert _usage(cursor, b["primitive"]) == 0


def test_update_with_own_primitive_still_works(env: Dict[str, Any]) -> None:
    a, cursor = env["a"], env["cursor"]
    response = client.put(f"{_url(a)}/{a['class_property']}", json={"primitive_id": a["primitive"]})
    assert response.status_code == 200, response.text
    assert response.json()["primitive_id"] == a["primitive"]
    assert _usage(cursor, a["primitive"]) == 1


# ───────────────────────────── reads and copies of rows stored before the fix ─────────────────────────────


def test_get_does_not_read_another_projects_library_property(env: Dict[str, Any]) -> None:
    a, b, cursor = env["a"], env["b"], env["cursor"]
    cursor.execute(
        "INSERT INTO apiome.class_properties (class_id, property_id, name, data) VALUES (%s, %s, 'leak', '{}')",
        (a["class"], b["library_property"]),
    )
    response = client.get(_url(a))
    assert response.status_code == 200, response.text
    assert "bravo_library" not in response.text
    leak = next(row for row in response.json() if row["name"] == "leak")
    assert leak["property_source_id"] is None


def test_copy_does_not_carry_a_foreign_child_into_the_victims_copy(env: Dict[str, Any]) -> None:
    a, b, db, cursor = env["a"], env["b"], env["db"], env["cursor"]
    # Tenant A's row hangs under tenant B's property, as the unfixed route allowed.
    cursor.execute(
        "INSERT INTO apiome.class_properties (class_id, parent_id, name, data) VALUES (%s, %s, 'planted', '{}')",
        (a["class"], b["class_property"]),
    )
    target = str(db.create_version(b["project"], b["user"], "2.0.0")["id"])
    db.copy_classes_from_version_for_merge(cursor, b["version"], target)
    cursor.execute(
        "SELECT cp.name FROM apiome.class_properties cp JOIN apiome.classes c ON c.id = cp.class_id "
        "WHERE c.version_id = %s ORDER BY cp.name",
        (target,),
    )
    assert [row["name"] for row in cursor.fetchall()] == ["bravo_ssn"]
