"""Tests for the server-side capability presence matrix (RCU-50, #7854).

Covers the pure projection (:func:`app.mcp_presence_matrix.build_presence_matrix`) and the
``GET /v1/mcp/{slug}/endpoints/{id}/insight/presence`` route: the cell states, the one batched
item read (never one read per snapshot), the window/truncation, and the guards (wrong tenant,
signed out, any member's role, bad limit).
"""

from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.main import app
from app.mcp_presence_matrix import build_presence_matrix

client = TestClient(app)

_JWT_T1 = {"tenant_id": "t1", "user_id": "user-1", "auth_method": "jwt"}
_NOW = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)

_EP = "11111111-1111-1111-1111-111111111111"
_V1 = "22222222-2222-2222-2222-222222222221"
_V2 = "22222222-2222-2222-2222-222222222222"
_V3 = "22222222-2222-2222-2222-222222222223"
_PATH = f"/v1/mcp/acme/endpoints/{_EP}/insight/presence"

_ENDPOINT_ROW = {"id": _EP, "tenant_id": "t1", "name": "Acme", "current_version_id": _V3}


def _version(version_id, seq):
    """A row shaped like ``list_mcp_endpoint_versions`` returns."""
    return {"id": version_id, "version_seq": seq, "version_tag": f"tag-{seq}", "discovered_at": _NOW}


def _tool(name, description="does a thing", **extra):
    """A minimal ``mcp_capability_items`` tool row."""
    row = {
        "item_type": "tool",
        "name": name,
        "title": None,
        "description": description,
        "input_schema": {"type": "object"},
        "output_schema": None,
        "annotations": None,
        "uri": None,
        "uri_template": None,
        "raw": {},
        "ordinal": 0,
    }
    row.update(extra)
    return row


# --- pure projection ------------------------------------------------------------------------


def test_cells_are_classified_against_the_previous_column():
    versions = [_version(_V3, 3), _version(_V1, 1), _version(_V2, 2)]  # any order in
    items = {
        _V1: [_tool("stable"), _tool("changes"), _tool("gone")],
        _V2: [_tool("stable"), _tool("changes", description="new words"), _tool("fresh")],
        _V3: [_tool("stable"), _tool("changes", description="new words"), _tool("fresh"), _tool("gone")],
    }
    matrix = build_presence_matrix(versions, items, _V3)

    assert [c["version_seq"] for c in matrix["columns"]] == [1, 2, 3]
    assert [c["is_current"] for c in matrix["columns"]] == [False, False, True]
    assert matrix["columns"][0]["discovered_at"] == _NOW.isoformat()
    cells = {row["name"]: row["cells"] for row in matrix["rows"]}
    assert cells["stable"] == ["added", "present", "present"]
    assert cells["changes"] == ["added", "modified", "present"]
    assert cells["gone"] == ["added", "absent", "added"]
    assert cells["fresh"] == ["absent", "added", "present"]


def test_key_order_and_unprojected_fields_do_not_count_as_modified():
    a = _tool("t", input_schema={"type": "object", "properties": {"a": {}, "b": {}}}, raw={"size": 1})
    b = _tool("t", input_schema={"properties": {"b": {}, "a": {}}, "type": "object"}, raw={"size": 2})
    matrix = build_presence_matrix([_version(_V1, 1), _version(_V2, 2)], {_V1: [a], _V2: [b]}, None)
    assert matrix["rows"][0]["cells"] == ["added", "present"]
    assert not any(c["is_current"] for c in matrix["columns"])


def test_same_name_different_kind_are_separate_rows_and_unnamed_items_skipped():
    prompt = _tool("x", item_type="prompt")
    unnamed = _tool("")
    matrix = build_presence_matrix([_version(_V1, 1)], {_V1: [_tool("x"), prompt, unnamed]}, _V1)
    assert sorted((r["item_type"], r["name"]) for r in matrix["rows"]) == [("prompt", "x"), ("tool", "x")]


def test_empty_history_is_an_empty_matrix():
    assert build_presence_matrix([], {}, None) == {"columns": [], "rows": []}


# --- route ----------------------------------------------------------------------------------


@pytest.fixture
def authed():
    app.dependency_overrides[validate_authentication] = lambda: _JWT_T1
    yield
    app.dependency_overrides.pop(validate_authentication, None)


def test_route_reads_items_in_one_batch_and_returns_the_grid(authed):
    with patch("app.mcp_catalog_routes.db") as mdb:
        mdb.get_mcp_endpoint.return_value = _ENDPOINT_ROW
        mdb.list_mcp_endpoint_versions.return_value = [_version(_V3, 3), _version(_V2, 2), _version(_V1, 1)]
        mdb.get_mcp_capability_items_for_versions.return_value = {
            _V1: [_tool("a")],
            _V2: [_tool("a"), _tool("b")],
            _V3: [_tool("b")],
        }
        r = client.get(_PATH)

    assert r.status_code == 200
    body = r.json()
    assert body["success"] is True
    assert body["endpoint_id"] == _EP
    assert body["truncated"] is False
    assert [c["version_id"] for c in body["columns"]] == [_V1, _V2, _V3]
    assert {row["name"]: row["cells"] for row in body["rows"]} == {
        "a": ["added", "present", "absent"],
        "b": ["absent", "added", "present"],
    }
    # One batched item read — never one per snapshot, never the single-version reader.
    mdb.get_mcp_capability_items_for_versions.assert_called_once()
    mdb.get_mcp_capability_items.assert_not_called()
    mdb.list_mcp_endpoint_versions.assert_called_once_with(_EP, limit=201)


def test_route_marks_a_truncated_window(authed):
    with patch("app.mcp_catalog_routes.db") as mdb:
        mdb.get_mcp_endpoint.return_value = _ENDPOINT_ROW
        mdb.list_mcp_endpoint_versions.return_value = [_version(_V3, 3), _version(_V2, 2), _version(_V1, 1)]
        mdb.get_mcp_capability_items_for_versions.return_value = {}
        r = client.get(_PATH, params={"limit": 2})

    assert r.status_code == 200
    body = r.json()
    assert body["truncated"] is True
    assert [c["version_seq"] for c in body["columns"]] == [2, 3]
    mdb.get_mcp_capability_items_for_versions.assert_called_once_with([_V3, _V2])


def test_route_never_discovered_is_empty_not_500(authed):
    with patch("app.mcp_catalog_routes.db") as mdb:
        mdb.get_mcp_endpoint.return_value = dict(_ENDPOINT_ROW, current_version_id=None)
        mdb.list_mcp_endpoint_versions.return_value = []
        mdb.get_mcp_capability_items_for_versions.return_value = {}
        r = client.get(_PATH)
    assert r.status_code == 200
    assert r.json()["columns"] == []
    assert r.json()["rows"] == []


def test_route_wrong_tenant_is_404_before_any_version_read(authed):
    with patch("app.mcp_catalog_routes.db") as mdb:
        mdb.get_mcp_endpoint.return_value = None
        r = client.get(_PATH)
    assert r.status_code == 404
    mdb.get_mcp_endpoint.assert_called_once_with("t1", _EP)
    mdb.list_mcp_endpoint_versions.assert_not_called()


@pytest.mark.parametrize("limit", [0, 1001])
def test_route_rejects_an_out_of_range_limit(authed, limit):
    with patch("app.mcp_catalog_routes.db") as mdb:
        mdb.get_mcp_endpoint.return_value = _ENDPOINT_ROW
        r = client.get(_PATH, params={"limit": limit})
    assert r.status_code == 422


@pytest.mark.parametrize("role", ["viewer", "editor", "admin", "owner"])
def test_route_is_any_members_read_and_consults_no_role_guard(role):
    """The role guard: like every ``insight/*`` read, no role is refused, not even the viewer.

    The presence grid is a read of the tenant's own endpoint, so the only guards are the tenant
    scope (wrong tenant → 404 above) and authentication (below). A role check added here later
    would have to be a deliberate change to this test, not a silent one.
    """
    auth = dict(_JWT_T1, user_id=f"user-{role}", role=role)
    app.dependency_overrides[validate_authentication] = lambda: auth
    try:
        with patch("app.mcp_catalog_routes.db") as mdb, patch(
            "app.mcp_catalog_routes.enforce_permission"
        ) as guard:
            mdb.get_mcp_endpoint.return_value = _ENDPOINT_ROW
            mdb.list_mcp_endpoint_versions.return_value = [_version(_V3, 3)]
            mdb.get_mcp_capability_items_for_versions.return_value = {}
            r = client.get(_PATH)
    finally:
        app.dependency_overrides.pop(validate_authentication, None)

    assert r.status_code == 200
    guard.assert_not_called()
    mdb.user_has_permission.assert_not_called()
    mdb.get_mcp_endpoint.assert_called_once_with("t1", _EP)


def test_route_requires_authentication():
    r = client.get(_PATH)
    assert r.status_code in (401, 403)
