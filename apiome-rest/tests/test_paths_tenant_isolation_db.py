"""Path link, content-type and copy-from-class routes stay inside the caller's tenant — RCH-1 (#7524).

Two tenants (A and B), each with a revision holding a path, an operation, a shared parameter,
request body and response (each linked to the operation, each body / response with a JSON content
row) and a class with one property. Every test calls a route **as tenant A** with one of
**tenant B's** ids and checks:

* the answer is ``404``;
* tenant B's rows are unchanged (links still there, content rows untouched, nothing new linked).

The same routes still work inside tenant A, and a link between an operation and a shared object of
another revision of the same tenant is refused (both ends must sit on the same revision).

Runs in one always-rolled-back transaction (``tests/test_usage_index_db.py``'s ``tx``); skipped when
no database is reachable.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, Iterator, Tuple

import pytest
from fastapi.testclient import TestClient

from app import paths_routes
from app.auth import validate_authentication
from app.main import app
from tests import test_usage_index_db as index_db

tx = index_db.tx

pytestmark = pytest.mark.requires_db

client = TestClient(app)


def _seed(db: Any, cursor: Any, label: str) -> Dict[str, str]:
    """A tenant with one revision holding a path, an operation and linked shared objects.

    Args:
        db: The :class:`app.database.Database` on the test transaction.
        cursor: A raw cursor on the same transaction.
        label: Names the tenant's class and property, so leaks are easy to spot.

    Returns:
        The ids: ``tenant``, ``project``, ``version``, ``path``, ``operation``, ``parameter``,
        ``request_body``, ``response``, ``class`` and ``user``.
    """
    seeded = index_db._tenant(cursor)
    cursor.execute("SELECT id::text AS id FROM apiome.users LIMIT 1")
    user = cursor.fetchone()["id"]
    version = str(db.create_version(seeded["project"], user, "1.0.0")["id"])
    path = str(db.create_path(version, "/pets")["id"])
    operation = str(db.create_operation(path, "post")["id"])
    parameter = str(db.create_shared_parameter(path, "limit", "query")["id"])
    request_body = str(db.create_shared_request_body(path, "NewPet")["id"])
    response = str(db.create_shared_response(path, "200", description="OK", data={"description": "OK"})["id"])
    klass = str(db.create_class(version, f"{label}Secret", {"type": "object"})["id"])
    db.add_property_to_class(klass, None, f"{label}_ssn", None, {"$ref": "#/components/schemas/Ssn"})
    # Raw SQL, so the seed does not depend on the methods under test.
    cursor.execute(
        "INSERT INTO apiome.path_operation_parameter_link (path_operation_id, shared_path_parameter_id) "
        "VALUES (%s, %s)",
        (operation, parameter),
    )
    cursor.execute(
        "INSERT INTO apiome.path_operation_request_body_link (path_operation_id, shared_path_request_body_id) "
        "VALUES (%s, %s)",
        (operation, request_body),
    )
    cursor.execute(
        "INSERT INTO apiome.path_operation_response_link (path_operation_id, shared_path_response_id) "
        "VALUES (%s, %s)",
        (operation, response),
    )
    schema = json.dumps({"owner": label})
    cursor.execute(
        "INSERT INTO apiome.shared_path_request_body_content (shared_path_request_body_id, media_type, inline_schema) "
        "VALUES (%s, 'application/json', %s)",
        (request_body, schema),
    )
    cursor.execute(
        "INSERT INTO apiome.shared_path_response_content (shared_path_response_id, media_type, inline_schema) "
        "VALUES (%s, 'application/json', %s)",
        (response, schema),
    )
    return {
        "tenant": seeded["tenant"],
        "project": seeded["project"],
        "version": version,
        "path": path,
        "operation": operation,
        "parameter": parameter,
        "request_body": request_body,
        "response": response,
        "class": klass,
        "user": user,
    }


def _snapshot(cursor: Any, side: Dict[str, str]) -> Dict[str, Any]:
    """Everything the routes under test could change for one tenant's operation and shared objects."""
    cursor.execute(
        "SELECT shared_path_parameter_id::text AS id FROM apiome.path_operation_parameter_link "
        "WHERE path_operation_id = %s ORDER BY 1",
        (side["operation"],),
    )
    parameters = [row["id"] for row in cursor.fetchall()]
    cursor.execute(
        "SELECT shared_path_request_body_id::text AS id FROM apiome.path_operation_request_body_link "
        "WHERE path_operation_id = %s",
        (side["operation"],),
    )
    bodies = [row["id"] for row in cursor.fetchall()]
    cursor.execute(
        "SELECT shared_path_response_id::text AS id FROM apiome.path_operation_response_link "
        "WHERE path_operation_id = %s ORDER BY 1",
        (side["operation"],),
    )
    responses = [row["id"] for row in cursor.fetchall()]
    cursor.execute(
        "SELECT media_type, class_id, inline_schema, examples FROM apiome.shared_path_request_body_content "
        "WHERE shared_path_request_body_id = %s ORDER BY media_type",
        (side["request_body"],),
    )
    body_content = [dict(row) for row in cursor.fetchall()]
    cursor.execute(
        "SELECT media_type, class_id, inline_schema, examples FROM apiome.shared_path_response_content "
        "WHERE shared_path_response_id = %s ORDER BY media_type",
        (side["response"],),
    )
    response_content = [dict(row) for row in cursor.fetchall()]
    return {
        "parameters": parameters,
        "bodies": bodies,
        "responses": responses,
        "body_content": body_content,
        "response_content": response_content,
    }


@pytest.fixture
def env(tx: Tuple[Any, Any], monkeypatch: pytest.MonkeyPatch) -> Iterator[Dict[str, Any]]:
    """Tenants A and B seeded; the paths routes on the test's transaction, signed in as tenant A."""
    db, cursor = tx
    a = _seed(db, cursor, "alpha")
    b = _seed(db, cursor, "bravo")
    monkeypatch.setattr(paths_routes, "db", db)
    monkeypatch.setattr(paths_routes, "enforce_permission", lambda *args, **kwargs: a["user"])
    app.dependency_overrides[validate_authentication] = lambda: {
        "tenant_id": a["tenant"],
        "auth_method": "session",
        "user_id": a["user"],
        "user_email": "ada@example.com",
    }
    yield {"db": db, "cursor": cursor, "a": a, "b": b}
    app.dependency_overrides.pop(validate_authentication, None)


def _base(side: Dict[str, str]) -> str:
    """The URL prefix of one tenant's path."""
    return f"/v1/paths/acme/{side['version']}/{side['path']}"


# ───────────────────────────── unlink: tenant B's operation ─────────────────────────────


@pytest.mark.parametrize(
    "suffix",
    [
        "operations/{operation}/parameters/{parameter}/link",
        "operations/{operation}/request-body/link",
        "operations/{operation}/responses/{response}/link",
    ],
)
def test_unlink_refuses_another_tenants_operation(env: Dict[str, Any], suffix: str) -> None:
    b = env["b"]
    before = _snapshot(env["cursor"], b)
    response = client.delete(f"{_base(env['a'])}/{suffix.format(**b)}")
    assert response.status_code == 404, response.text
    assert _snapshot(env["cursor"], b) == before


# ───────────────────────────── content types: tenant B's body / response ─────────────────────────────


@pytest.mark.parametrize("kind", ["request-bodies", "responses"])
def test_add_content_type_refuses_another_tenants_shared_object(env: Dict[str, Any], kind: str) -> None:
    b = env["b"]
    target = b["request_body"] if kind == "request-bodies" else b["response"]
    before = _snapshot(env["cursor"], b)
    response = client.post(
        f"{_base(env['a'])}/{kind}/{target}/content-types",
        json={"media_type": "application/json", "inline_schema": {"owner": "mallory"}, "examples": [{"x": 1}]},
    )
    assert response.status_code == 404, response.text
    assert _snapshot(env["cursor"], b) == before


@pytest.mark.parametrize("kind", ["request-bodies", "responses"])
def test_add_content_type_refuses_another_tenants_class(env: Dict[str, Any], kind: str) -> None:
    a, b = env["a"], env["b"]
    target = a["request_body"] if kind == "request-bodies" else a["response"]
    before = _snapshot(env["cursor"], a)
    response = client.post(
        f"{_base(a)}/{kind}/{target}/content-types",
        json={"media_type": "application/json", "class_id": b["class"]},
    )
    assert response.status_code == 404, response.text
    assert _snapshot(env["cursor"], a) == before


# ───────────────────────────── copy-from-class ─────────────────────────────


@pytest.mark.parametrize("kind", ["request-bodies", "responses"])
def test_copy_from_class_refuses_another_tenants_class(env: Dict[str, Any], kind: str) -> None:
    a, b = env["a"], env["b"]
    target = a["request_body"] if kind == "request-bodies" else a["response"]
    before = _snapshot(env["cursor"], a)
    response = client.post(
        f"{_base(a)}/{kind}/{target}/content-types/application_json/copy-from-class",
        json={"class_id": b["class"]},
    )
    assert response.status_code == 404, response.text
    assert "bravo_ssn" not in response.text
    assert _snapshot(env["cursor"], a) == before


@pytest.mark.parametrize("kind", ["request-bodies", "responses"])
def test_copy_from_class_refuses_another_tenants_shared_object(env: Dict[str, Any], kind: str) -> None:
    a, b = env["a"], env["b"]
    target = b["request_body"] if kind == "request-bodies" else b["response"]
    before = _snapshot(env["cursor"], b)
    response = client.post(
        f"{_base(a)}/{kind}/{target}/content-types/application_json/copy-from-class",
        json={"class_id": a["class"]},
    )
    assert response.status_code == 404, response.text
    assert _snapshot(env["cursor"], b) == before


# ───────────────────────────── link: tenant B's shared object onto tenant A's operation ─────────────────────────────


@pytest.mark.parametrize(
    "suffix",
    [
        "operations/{operation}/parameters/{foreign_parameter}/link",
        "operations/{operation}/request-body/{foreign_request_body}/link",
        "operations/{operation}/responses/{foreign_response}/link",
    ],
)
def test_link_refuses_another_tenants_shared_object(env: Dict[str, Any], suffix: str) -> None:
    a, b = env["a"], env["b"]
    before = _snapshot(env["cursor"], a)
    url = suffix.format(
        operation=a["operation"],
        foreign_parameter=b["parameter"],
        foreign_request_body=b["request_body"],
        foreign_response=b["response"],
    )
    response = client.post(f"{_base(a)}/{url}", json={})
    assert response.status_code == 404, response.text
    assert _snapshot(env["cursor"], a) == before
    # Nothing of tenant B's reads back through tenant A's operation.
    db = env["db"]
    assert all(str(p["id"]) != b["parameter"] for p in db.get_parameters_for_operation(a["operation"]))
    assert all(str(r["id"]) != b["response"] for r in db.get_responses_for_operation(a["operation"]))


@pytest.mark.parametrize(
    "suffix",
    [
        "operations/{operation}/parameters/{parameter}/link",
        "operations/{operation}/request-body/{request_body}/link",
        "operations/{operation}/responses/{response}/link",
    ],
)
def test_link_refuses_another_tenants_operation(env: Dict[str, Any], suffix: str) -> None:
    b = env["b"]
    before = _snapshot(env["cursor"], b)
    response = client.post(f"{_base(env['a'])}/{suffix.format(**b)}", json={})
    assert response.status_code == 404, response.text
    assert _snapshot(env["cursor"], b) == before


def test_link_refuses_a_shared_object_of_another_revision(env: Dict[str, Any]) -> None:
    """Same tenant, other revision: both ends of a link must sit on the same revision."""
    db, cursor, a = env["db"], env["cursor"], env["a"]
    other_version = str(db.create_version(a["project"], a["user"], f"2.0.{uuid.uuid4().int % 1000}")["id"])
    other_path = str(db.create_path(other_version, "/pets")["id"])
    other_parameter = str(db.create_shared_parameter(other_path, "page", "query")["id"])
    other_body = str(db.create_shared_request_body(other_path, "Other")["id"])
    other_response = str(db.create_shared_response(other_path, "201", data={"description": "Created"})["id"])
    before = _snapshot(cursor, a)
    base = f"{_base(a)}/operations/{a['operation']}"
    for url in (
        f"{base}/parameters/{other_parameter}/link",
        f"{base}/request-body/{other_body}/link",
        f"{base}/responses/{other_response}/link",
    ):
        response = client.post(url, json={})
        assert response.status_code == 404, (url, response.text)
    assert _snapshot(cursor, a) == before


# ───────────────────────────── the same routes inside tenant A ─────────────────────────────


def test_routes_still_work_inside_the_tenant(env: Dict[str, Any]) -> None:
    db, cursor, a = env["db"], env["cursor"], env["a"]
    base = _base(a)
    operation = f"{base}/operations/{a['operation']}"

    # Link again (idempotent) and to a second parameter / response of the same revision.
    second_parameter = str(db.create_shared_parameter(a["path"], "page", "query")["id"])
    second_response = str(db.create_shared_response(a["path"], "404", data={"description": "Missing"})["id"])
    again = client.post(f"{operation}/parameters/{a['parameter']}/link")
    assert again.status_code == 200, again.text
    assert again.json()["shared_path_parameter_id"] == a["parameter"]
    linked = client.post(f"{operation}/parameters/{second_parameter}/link")
    assert linked.status_code == 200 and linked.json()["shared_path_parameter_id"] == second_parameter
    body = client.post(f"{operation}/request-body/{a['request_body']}/link", json={"metadata": {"x": 1}})
    assert body.status_code == 200 and body.json()["metadata"] == {"x": 1}
    resp = client.post(f"{operation}/responses/{second_response}/link", json={})
    assert resp.status_code == 200 and resp.json()["shared_path_response_id"] == second_response

    # Content types, by class and by copy.
    content = client.post(
        f"{base}/request-bodies/{a['request_body']}/content-types",
        json={"media_type": "application/xml", "class_id": a["class"]},
    )
    assert content.status_code == 200, content.text
    assert content.json()["class_id"] == a["class"]
    copied = client.post(
        f"{base}/responses/{a['response']}/content-types/application_json/copy-from-class",
        json={"class_id": a["class"]},
    )
    assert copied.status_code == 200, copied.text
    assert copied.json()["class_id"] is None
    assert [p["name"] for p in copied.json()["inline_schema"]["properties"]] == ["alpha_ssn"]
    copied_body = client.post(
        f"{base}/request-bodies/{a['request_body']}/content-types/application_json/copy-from-class",
        json={"class_id": a["class"]},
    )
    assert copied_body.status_code == 200, copied_body.text

    # Unlink.
    for url in (
        f"{operation}/parameters/{second_parameter}/link",
        f"{operation}/request-body/link",
        f"{operation}/responses/{second_response}/link",
    ):
        response = client.delete(url)
        assert response.status_code == 200 and response.json() == {"success": True}, (url, response.text)
    # Unlinking what is not linked is not an error, as before.
    missing = client.delete(f"{operation}/request-body/link")
    assert missing.status_code == 200 and missing.json() == {"success": False}

    after = _snapshot(cursor, a)
    assert after["parameters"] == [a["parameter"]]
    assert after["bodies"] == []
    assert after["responses"] == [a["response"]]


def test_copy_from_unknown_class_is_404(env: Dict[str, Any]) -> None:
    a = env["a"]
    response = client.post(
        f"{_base(a)}/responses/{a['response']}/content-types/application_json/copy-from-class",
        json={"class_id": str(uuid.uuid4())},
    )
    assert response.status_code == 404, response.text
