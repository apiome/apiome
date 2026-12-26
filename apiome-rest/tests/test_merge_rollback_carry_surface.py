"""Merge and rollback copy paths, servers and security schemes into the new tip (#7542).

No database here: the routes run against a cursor that records the order of what they do. What the
copy itself writes, and the document it renders to, is in ``test_merge_rollback_carry_surface_db.py``.
"""

from __future__ import annotations

from typing import Any, List
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app import version_merge_routes as routes
from app.models import VersionBranchMergePreviewRequest, VersionBranchMergeRequest, VersionBranchRollbackRequest
from app.version_path_copy import VERSION_TABLES, copy_api_surface_between_versions

PROJECT = "p1"
AUTH = {"tenant_id": "t1", "user_id": "u1"}


def _spec(**schemas: Any) -> dict:
    """An OpenAPI document with the given schemas."""
    return {"openapi": "3.1.0", "info": {"title": "t", "version": "1"}, "components": {"schemas": schemas}}


SPECS = {
    "base": _spec(Pet={"type": "object"}),
    "target": _spec(Pet={"type": "object"}),
    "source": _spec(Pet={"type": "object", "title": "Changed"}),
}


@pytest.fixture
def steps():
    """The routes' collaborators faked; yields the ordered list of steps they take."""
    log: List[tuple] = []
    cursor = MagicMock()
    cursor.fetchone.return_value = {"id": "new"}
    cursor.rowcount = 1

    def execute(sql: str, params: Any = None) -> None:
        if "UPDATE apiome.version_branches" in sql:
            log.append(("tip", params[0]))

    cursor.execute.side_effect = execute
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cursor
    conn.commit.side_effect = lambda: log.append(("commit",))
    conn.rollback.side_effect = lambda: log.append(("rollback",))

    db = MagicMock()
    db.connect.return_value = conn
    db.get_project_by_id.return_value = {"id": PROJECT, "metadata": {}}
    db.get_version_branch_by_name.side_effect = lambda _p, _t, name: {"id": name, "tip_version_id": name}
    db.get_version_by_id.side_effect = lambda vid, _t: {"id": vid, "project_id": PROJECT, "version_id": "1.0.0"}
    db.compute_merge_base_revision_id.return_value = "base"
    db.collect_revision_ancestors.return_value = {"target", "base"}
    db.get_latest_version_for_project.return_value = "1.0.0"
    db.copy_classes_from_version_for_merge.side_effect = lambda _c, src, new: log.append(("classes", src, new))

    def copy_class(_cursor: Any, src: str, new: str, name: str) -> dict:
        log.append(("class", src, new, name))
        return {"success": True}

    db.copy_single_class_between_versions_for_merge.side_effect = copy_class

    def copy_surface(used: Any, src: str, new: str) -> dict:
        assert used is cursor, "the copy must run in the route's own transaction"
        log.append(("surface", src, new))
        return {"paths": 0, "operations": 0}

    with patch.object(routes, "db", db), patch.object(routes, "enforce_permission"), patch.object(
        routes, "openapi_for_revision", side_effect=lambda ver, *_a: SPECS.get(ver["id"], SPECS["target"])
    ), patch.object(routes, "copy_api_surface_between_versions", side_effect=copy_surface) as surface:
        yield log, surface


def _merge() -> dict:
    """Merge ``source`` into ``target``."""
    body = VersionBranchMergeRequest(
        source_branch_name="source", target_branch_name="target", base_revision_id="target"
    )
    return routes.version_branch_merge("acme", PROJECT, body, AUTH)


def test_merge_copies_the_target_tips_surface_after_the_classes_are_final(steps):
    """The surface copy follows the last class change and precedes the tip update and the commit."""
    log, _surface = steps
    assert _merge()["success"]
    assert log == [
        ("classes", "target", "new"),
        ("class", "source", "new", "Pet"),
        ("surface", "target", "new"),
        ("tip", "new"),
        ("commit",),
    ]


def test_rollback_copies_the_rollback_targets_surface(steps):
    """A rollback copies from the revision it restores, not from the tip it replaces."""
    log, _surface = steps
    body = VersionBranchRollbackRequest(branch_name="target", target_revision_id="base", base_revision_id="target")
    assert routes.version_branch_rollback("acme", PROJECT, body, AUTH)["success"]
    assert log == [("classes", "base", "new"), ("surface", "base", "new"), ("tip", "new"), ("commit",)]


def test_a_failed_surface_copy_rolls_the_merge_back(steps):
    """No half-copied revision is committed and the branch tip does not move."""
    log, surface = steps
    surface.side_effect = RuntimeError("copy failed")
    with pytest.raises(RuntimeError, match="copy failed"):
        _merge()
    assert log[-1] == ("rollback",)
    assert not {"tip", "commit"} & {step[0] for step in log}


REF_TO_PET = {"/pets": {"get": {"responses": {"200": {"$ref": "#/components/schemas/Pet"}}}}}


@pytest.mark.parametrize("paths, blocked", [(REF_TO_PET, True), ({}, False)])
def test_a_merge_that_drops_a_schema_is_refused_only_while_a_path_uses_it(steps, monkeypatch, paths, blocked):
    """The preview and the merge agree, and a refused merge writes nothing."""
    log, _surface = steps
    monkeypatch.setitem(SPECS, "base", _spec(Pet={"type": "object"}, PetFood={"type": "object"}))
    # PetFood shares Pet's prefix and is dropped too, but no path uses it.
    monkeypatch.setitem(SPECS, "target", {**SPECS["base"], "paths": paths})
    monkeypatch.setitem(SPECS, "source", _spec(Tag={"type": "object"}))
    routes.db.get_project_core.return_value = {"id": PROJECT}
    routes.db.get_version_core.side_effect = routes.db.get_version_by_id.side_effect

    preview = routes.version_branch_merge_preview(
        "acme",
        PROJECT,
        VersionBranchMergePreviewRequest(source_branch_name="source", target_branch_name="target"),
        AUTH,
    )

    assert preview["classification"]["canAutoMerge"] is not blocked
    assert preview["classification"]["threeWayConflictPaths"] == (["schemas.Pet"] if blocked else [])
    if not blocked:
        assert _merge()["success"]
        return
    with pytest.raises(HTTPException) as refused:
        _merge()
    assert refused.value.status_code == 409
    assert refused.value.detail["code"] == "MERGE_UNRESOLVED_CONFLICTS"
    assert refused.value.detail["conflictPaths"] == ["schemas.Pet"]
    assert refused.value.detail["message"].endswith("removed schema(s): Pet")
    assert log == []


def test_the_surface_copy_covers_paths_servers_and_security_schemes():
    """Every version-level table is copied from the source to the target, after the paths."""
    cursor = MagicMock()
    counts = {"paths": 2, "operations": 3}
    with patch("app.version_path_copy.copy_paths_between_versions", return_value=counts) as paths:
        assert copy_api_surface_between_versions(cursor, "src", "new") == counts
    paths.assert_called_once_with(cursor, "src", "new")
    assert set(VERSION_TABLES) == {"version_server", "version_security_scheme"}
    assert [call.args[1] for call in cursor.execute.call_args_list] == [("new", "src")] * 2
    for table, call in zip(VERSION_TABLES, cursor.execute.call_args_list):
        assert call.args[0].startswith(f"INSERT INTO apiome.{table} (version_id, ")
        assert call.args[0].endswith(f"FROM apiome.{table} WHERE version_id = %s")
