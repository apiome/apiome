"""Merge and rollback carry the whole document, not only classes — against a live Postgres (#7542).

The real routes run on the ``petstore`` revision of ``test_version_path_copy`` (two classes, one path
with two operations and every kind of row under it) plus a server and two security schemes, inside
the always-rolled-back ``tx`` transaction. The new tip's **rendered OpenAPI document** is compared
with the revision it was made from.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterator, Tuple

import pytest
from fastapi import HTTPException

from app import version_merge_routes
from app.database import db
from app.models import VersionBranchMergeRequest, VersionBranchRollbackRequest
from app.version_path_copy import copy_api_surface_between_versions
from tests.test_catalog_graph_db import tx  # noqa: F401 - the fixture
from tests.test_version_path_copy import _one, _seed

pytestmark = pytest.mark.requires_db

SERVER = {
    "url": "https://{region}.example.com",
    "description": "Production",
    "variables": {"region": {"default": "eu", "enum": ["eu", "us"]}},
}


@pytest.fixture
def world(tx, monkeypatch) -> Iterator[Tuple[Dict[str, Any], Any]]:  # noqa: F811 - the fixture
    """The seeded project, with ``main`` at 1.0.0 and the routes reading the test's transaction."""
    tx_db, cursor = tx
    monkeypatch.setattr(db, "connection", tx_db.connection)
    # The routes check RBAC themselves; the seeded user holds no role.
    monkeypatch.setattr(version_merge_routes, "enforce_permission", lambda *a, **k: None)
    seed = _seed(cursor)
    cursor.execute(
        "INSERT INTO apiome.version_server (version_id, name, url, description, sort_order, variables, environment) "
        "VALUES (%s, 'Prod', %s, %s, 1, %s, 'prod'), (%s, 'Dev', 'http://localhost:8080', NULL, 2, NULL, 'dev')",
        (seed["version"], SERVER["url"], SERVER["description"], json.dumps(SERVER["variables"]), seed["version"]),
    )
    cursor.execute(
        "INSERT INTO apiome.version_security_scheme "
        "(version_id, scheme_name, scheme_type, in_location, param_name, http_scheme, description, data) VALUES "
        "(%s, 'apiKey', 'apiKey', 'header', 'X-API-Key', NULL, 'A key', '{}'), "
        "(%s, 'bearer', 'http', NULL, NULL, 'bearer', NULL, '{\"bearerFormat\": \"JWT\"}')",
        (seed["version"], seed["version"]),
    )
    seed["main"] = _branch(cursor, seed, "main", seed["version"])
    yield seed, cursor


def _branch(cursor: Any, seed: Dict[str, Any], name: str, tip: str) -> str:
    """Create a branch at ``tip`` and return its id."""
    return _one(
        cursor,
        "INSERT INTO apiome.version_branches (project_id, name, tip_version_id) "
        "VALUES (%s, %s, %s) RETURNING id::text AS id",
        (seed["project"], name, tip),
    )["id"]


def _child(cursor: Any, seed: Dict[str, Any], label: str) -> str:
    """Add a child revision of 1.0.0 that holds its classes only, and return its id."""
    # One transaction shares CURRENT_TIMESTAMP, and the "latest" version labels the new revision.
    version = _one(
        cursor,
        "INSERT INTO apiome.versions (project_id, creator_id, version_id, parent_version_id, created_at) "
        "VALUES (%s, %s, %s, %s, clock_timestamp()) RETURNING id::text AS id",
        (seed["project"], seed["user"], label, seed["version"]),
    )["id"]
    db.copy_classes_from_version_for_merge(cursor, seed["version"], version)
    return version


def _auth(seed: Dict[str, Any]) -> Dict[str, Any]:
    """The seeded user's authentication data."""
    return {"tenant_id": seed["tenant"], "user_id": seed["user"]}


def _document(seed: Dict[str, Any], revision_id: str) -> Dict[str, Any]:
    """The OpenAPI document a reader of the revision gets."""
    return version_merge_routes.openapi_for_revision(
        db.get_version_by_id(revision_id, seed["tenant"]), "acme", seed["tenant"]
    )


def _tip(cursor: Any, branch_id: str) -> str:
    """The revision a branch points at."""
    return _one(
        cursor, "SELECT tip_version_id::text AS tip FROM apiome.version_branches WHERE id = %s", (branch_id,)
    )["tip"]


def _merge(seed: Dict[str, Any], source: str) -> str:
    """Merge a branch into ``main`` at 1.0.0 and return the new revision's id."""
    result = version_merge_routes.version_branch_merge(
        "acme",
        seed["project"],
        VersionBranchMergeRequest(
            source_branch_name=source, target_branch_name="main", base_revision_id=seed["version"]
        ),
        _auth(seed),
    )
    return str(result["version"]["id"])


def _assert_carried(document: Dict[str, Any], expected: Dict[str, Any]) -> None:
    """The document has the expected revision's paths, servers and security schemes."""
    # The seed is worth comparing: it has both operations, a server and both schemes.
    assert {"get", "put"} <= set(expected["paths"]["/pets/{petId}"])
    assert expected["servers"][0] == SERVER
    assert set(expected["components"]["securitySchemes"]) == {"apiKey", "bearer"}

    assert document["paths"] == expected["paths"]
    assert document["servers"] == expected["servers"]
    assert document["components"]["securitySchemes"] == expected["components"]["securitySchemes"]


def _assert_references_stay_inside(cursor: Any, revision_id: str) -> None:
    """Every class the revision's shared responses and bodies use is one of its own live classes."""
    cursor.execute(
        """
        SELECT c.version_id::text AS version, c.deleted_at
        FROM apiome.version_path p
        JOIN apiome.shared_path_response r ON r.version_path_id = p.id
        JOIN apiome.classes c ON c.id = r.class_id
        WHERE p.version_id = %(v)s
        UNION ALL
        SELECT c.version_id::text, c.deleted_at
        FROM apiome.version_path p
        JOIN apiome.shared_path_request_body b ON b.version_path_id = p.id
        JOIN apiome.shared_path_request_body_content bc ON bc.shared_path_request_body_id = b.id
        JOIN apiome.classes c ON c.id = bc.class_id
        WHERE p.version_id = %(v)s
        """,
        {"v": revision_id},
    )
    rows = cursor.fetchall()
    assert len(rows) == 2
    assert all(row["version"] == revision_id and row["deleted_at"] is None for row in rows)


def test_merge_keeps_the_target_tips_paths_servers_and_security_schemes(world):
    """A merge that replaces a class the paths use still renders the target's whole document."""
    seed, cursor = world
    source = _child(cursor, seed, "1.1.0")
    # Pet is replaced by the source's copy, so the paths must point at the replacement.
    cursor.execute(
        "UPDATE apiome.classes SET schema = %s WHERE version_id = %s AND name = 'Pet'",
        (json.dumps({"type": "object", "title": "A better pet"}), source),
    )
    _branch(cursor, seed, "feature", source)
    before = _document(seed, seed["version"])

    merged = _merge(seed, "feature")

    assert _tip(cursor, seed["main"]) == merged
    document = _document(seed, merged)
    _assert_carried(document, before)
    assert document["components"]["schemas"]["Pet"] == _document(seed, source)["components"]["schemas"]["Pet"]
    assert document["components"]["schemas"]["Pet"] != before["components"]["schemas"]["Pet"]
    _assert_references_stay_inside(cursor, merged)
    # The revision it was made from is untouched.
    _assert_carried(_document(seed, seed["version"]), before)


def test_merge_that_drops_a_class_the_paths_use_is_refused(world):
    """The kept paths would point at nothing, so ``main`` stays where it was."""
    seed, cursor = world
    source = _child(cursor, seed, "1.1.0")
    cursor.execute("DELETE FROM apiome.classes WHERE version_id = %s AND name = 'Pet'", (source,))
    _branch(cursor, seed, "feature", source)

    with pytest.raises(HTTPException) as refused:
        _merge(seed, "feature")

    assert refused.value.status_code == 409
    assert refused.value.detail["conflictPaths"] == ["schemas.Pet"]
    assert _tip(cursor, seed["main"]) == seed["version"]


def test_rollback_restores_the_targets_paths_servers_and_security_schemes(world):
    """Rolling back to 1.0.0 from a tip that lost its paths brings the whole document back."""
    seed, cursor = world
    head = _child(cursor, seed, "1.1.0")
    cursor.execute("UPDATE apiome.version_branches SET tip_version_id = %s WHERE id = %s", (head, seed["main"]))
    before = _document(seed, seed["version"])
    assert not _document(seed, head).get("paths")

    result = version_merge_routes.version_branch_rollback(
        "acme",
        seed["project"],
        VersionBranchRollbackRequest(
            branch_name="main",
            target_revision_id=seed["version"],
            base_revision_id=head,
            skip_compat_warning=True,
        ),
        _auth(seed),
    )

    restored = str(result["version"]["id"])
    assert _tip(cursor, seed["main"]) == restored
    document = _document(seed, restored)
    _assert_carried(document, before)
    assert document["components"]["schemas"] == before["components"]["schemas"]
    _assert_references_stay_inside(cursor, restored)


def test_merge_of_revisions_without_paths_still_works(world):
    """A target tip with no paths, servers or schemes merges as before."""
    seed, cursor = world
    for table in ("version_path", "version_server", "version_security_scheme"):
        cursor.execute(f"DELETE FROM apiome.{table} WHERE version_id = %s", (seed["version"],))
    source = _child(cursor, seed, "1.1.0")
    cursor.execute(
        "INSERT INTO apiome.classes (version_id, name, schema) VALUES (%s, 'Tag', '{\"type\": \"object\"}')", (source,)
    )
    _branch(cursor, seed, "feature", source)

    document = _document(seed, _merge(seed, "feature"))

    assert not document.get("paths")
    assert set(document["components"]["schemas"]) == {"Pet", "Owner", "Tag"}


@pytest.mark.parametrize("table", ["version_server", "version_security_scheme"])
def test_every_column_of_the_version_level_tables_is_copied(world, table):
    """Schema-drift guard: the copied rows equal their sources in every column but the row's own."""
    seed, cursor = world
    target = _child(cursor, seed, "1.1.0")
    copy_api_surface_between_versions(cursor, seed["version"], target)

    def rows(version: str) -> list:
        cursor.execute(f"SELECT * FROM apiome.{table} WHERE version_id = %s", (version,))
        own = {"id", "version_id", "created_at", "updated_at"}
        return sorted(
            json.dumps({k: v for k, v in row.items() if k not in own}, sort_keys=True) for row in cursor.fetchall()
        )

    assert len(rows(target)) == 2
    assert rows(target) == rows(seed["version"])
