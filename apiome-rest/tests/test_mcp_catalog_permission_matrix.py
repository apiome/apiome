"""The MCP catalog and mock permission matrix, proved route by route — RCH-3 (#7526).

``docs/mcp-catalog-permission-matrix.json`` tables every write route of the MCP catalog, the mock
instances and the project identity links: the ``resource:action`` permission its guard asks for, or
— under ``open`` — why any member of the tenant may make it. This suite checks that:

* every write route those modules mount has a row or an ``open`` entry, and every entry names a
  mounted route — so a new write cannot ship without a decision;
* for viewer / editor / admin / owner and every row, a role the table refuses gets **403** naming
  the permission, and a role the table allows passes the guard (the stubbed predicate answers
  "granted" with a sentinel 418, so the call stops at the guard without touching the database);
* an ``open`` route never consults the guard, and names no ``enforce_permission`` call;
* a live test of a tool flagged destructive needs ``mcp_catalog:publish`` once it is confirmed;
* the table's grants are the built-in roles' grants in ``apiome.seed_builtin_roles``.
"""

from __future__ import annotations

import inspect
import json
import re
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import mcp_catalog_routes
from app.auth import validate_authentication
from app.database import db
from app.main import app
from app.permissions import ACTIONS, RESOURCES, Action, Resource

_REPO_ROOT = Path(__file__).resolve().parents[2]
MATRIX_PATH = _REPO_ROOT / "docs" / "mcp-catalog-permission-matrix.json"
MATRIX: Dict[str, Any] = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
ROLES: List[str] = list(MATRIX["roles"])

#: Values substituted into the table's path templates.
PATH_VALUES = {
    "tenant": "acme",
    "endpoint": "00000000-0000-4000-8000-000000000001",
    "source": "00000000-0000-4000-8000-000000000002",
    "version": "00000000-0000-4000-8000-000000000003",
    "target": "00000000-0000-4000-8000-000000000004",
    "collection": "00000000-0000-4000-8000-000000000005",
    "search": "00000000-0000-4000-8000-000000000006",
    "note": "00000000-0000-4000-8000-000000000007",
    "mock": "00000000-0000-4000-8000-000000000008",
    "slug": "payments",
    "tag": "billing",
}

#: The status the stubbed predicate raises for a granted permission.
GRANTED = 418

#: The modules whose write routes the table covers.
_MODULES = re.compile(
    r"^app\.(mcp_catalog_routes|mcp_collection_routes|mcp_categorization_routes|mcp_endpoint_note_routes"
    r"|mcp_saved_search_routes|mcp_probe_routes|mcp_manifest_routes|mcp_catalog_digest_routes"
    r"|mcp_trust_baseline_routes|identity_routes|mock_routes)$"
)
#: A mock's own data plane (``/v1/mock/{mock_id}/…``): the mocked API, not a management route.
_MOCK_DATA_PLANE = "/v1/mock/"

client = TestClient(app, raise_server_exceptions=False)


def _shape(path: str) -> str:
    """A path with every ``{param}`` blanked, for matching rows to routes."""
    return re.sub(r"\{[^}]+\}", "{}", path)


def _write_routes() -> Iterator[Tuple[str, APIRoute]]:
    """Every (method, route) pair the table must cover: the modules' routes that are not a GET."""
    for route in app.routes:
        if not isinstance(route, APIRoute) or not _MODULES.match(route.endpoint.__module__):
            continue
        if route.path.startswith(_MOCK_DATA_PLANE):
            continue
        for method in sorted(route.methods - {"GET", "HEAD", "OPTIONS"}):
            yield method, route


def _route_for(entry: Dict[str, Any]) -> APIRoute:
    """The mounted route a ``writes`` row or an ``open`` entry names."""
    for method, route in _write_routes():
        if method == entry["method"] and _shape(route.path) == _shape(entry["path"]):
            return route
    raise AssertionError(f"no mounted route {entry['method']} {entry['path']}")


def role_may(role: str, permission: Optional[str]) -> bool:
    """Whether the table lets ``role`` perform an action needing ``permission``."""
    spec = MATRIX["roles"][role]
    return permission is None or spec["tenantAdmin"] or permission in spec["grants"]


# ---------------------------------------------------------------------------
# The table covers every write route, and nothing else.
# ---------------------------------------------------------------------------


def test_every_write_route_has_a_row_or_is_listed_open() -> None:
    """A write route with neither would ship with no decision about who may call it."""
    listed = {(entry["method"], _shape(entry["path"])) for entry in MATRIX["writes"] + MATRIX["open"]}
    missing = sorted(
        f"{method} {route.path} ({route.endpoint.__module__}.{route.endpoint.__name__})"
        for method, route in _write_routes()
        if (method, _shape(route.path)) not in listed
    )
    assert missing == [], "write routes missing from docs/mcp-catalog-permission-matrix.json:\n" + "\n".join(missing)


def test_every_entry_names_a_mounted_route_once() -> None:
    """A stale entry (a route renamed or removed) fails here rather than proving nothing."""
    seen = set()
    for entry in MATRIX["writes"] + MATRIX["open"]:
        _route_for(entry)
        key = (entry["method"], _shape(entry["path"]))
        assert key not in seen, f"listed twice: {entry['method']} {entry['path']}"
        seen.add(key)


def test_rows_are_unique_and_use_the_guards_vocabulary() -> None:
    """Ids are unique; every permission is a ``resource:action`` the REST guard knows."""
    ids = [row["id"] for row in MATRIX["writes"]]
    assert len(ids) == len(set(ids)), "duplicate row ids"
    for row in MATRIX["writes"]:
        resource, action = row["permission"].split(":")
        assert resource in RESOURCES and action in ACTIONS, row["id"]
        assert resource in {Resource.MCP_CATALOG, Resource.MOCKS, Resource.PROJECTS}, row["id"]
    for entry in MATRIX["open"]:
        assert entry["why"], entry["path"]


def test_the_new_resources_are_in_the_guards_vocabulary() -> None:
    """``mcp_catalog`` and ``mocks`` are resources the REST guard knows."""
    assert Resource.MCP_CATALOG == "mcp_catalog" and Resource.MOCKS == "mocks"
    assert {Resource.MCP_CATALOG, Resource.MOCKS} <= RESOURCES


# ---------------------------------------------------------------------------
# Each role is answered as the table says.
# ---------------------------------------------------------------------------


class _Granted(HTTPException):
    """Raised by the stubbed predicate when the role holds the permission."""


@pytest.fixture
def as_role(monkeypatch):
    """Authenticate as a member of ``acme`` holding ``role``'s grants; record what the guard asks."""
    asked: List[str] = []

    def use(role: str, *, stop_when_granted: bool = True) -> List[str]:
        spec = MATRIX["roles"][role]
        auth = {"tenant_id": "tenant-acme", "tenant_slug": "acme", "user_id": f"user-{role}", "auth_method": "jwt"}
        app.dependency_overrides[validate_authentication] = lambda: auth

        def user_has_permission(tenant_id, user_id, resource, action) -> bool:
            permission = f"{resource}:{action}"
            asked.append(permission)
            granted = bool(spec["tenantAdmin"] or permission in spec["grants"])
            if granted and stop_when_granted:
                raise _Granted(status_code=GRANTED, detail=f"granted {permission}")
            return granted

        monkeypatch.setattr(db, "user_has_permission", user_has_permission)
        monkeypatch.setattr(db, "is_user_tenant_admin", lambda *a, **k: bool(spec["tenantAdmin"]))
        monkeypatch.setattr(db, "write_access_audit", lambda *a, **k: None)
        return asked

    yield use
    app.dependency_overrides.pop(validate_authentication, None)


def _request(entry: Dict[str, Any]) -> Any:
    """Call the route an entry names, with its minimal body."""
    kwargs: Dict[str, Any] = {"json": entry["body"]} if "body" in entry else {}
    return client.request(entry["method"], entry["path"].format(**PATH_VALUES), **kwargs)


def _cases() -> Iterator[Any]:
    for row in MATRIX["writes"]:
        for role in ROLES:
            yield pytest.param(row, role, id=f"{row['id']}:{role}")


@pytest.mark.parametrize("row,role", list(_cases()))
def test_each_role_is_answered_as_the_table_says(as_role, row: Dict[str, Any], role: str) -> None:
    """A refused role gets the guard's 403; an allowed one passes it."""
    asked = as_role(role)
    response = _request(row)
    permission = row["permission"]
    assert asked[:1] == [permission], (
        f"{row['id']}: the guard did not ask for {permission} first (asked {asked}; "
        f"status {response.status_code}: {response.text[:200]})"
    )
    if role_may(role, permission):
        assert response.status_code == GRANTED, f"{role} should pass: {response.status_code} {response.text[:200]}"
    else:
        assert response.status_code == 403, f"{role} should be refused: {response.status_code} {response.text[:200]}"
        assert permission in response.text


@pytest.mark.parametrize("entry", MATRIX["open"], ids=lambda e: f"{e['method']} {e['path']}")
def test_an_open_route_has_no_permission_guard(entry: Dict[str, Any]) -> None:
    """An ``open`` write is any member's: its handler calls no ``enforce_permission``."""
    source = inspect.getsource(inspect.unwrap(_route_for(entry).endpoint))
    assert "enforce_permission(" not in source, f"{entry['method']} {entry['path']} is guarded; move it to writes"


# ---------------------------------------------------------------------------
# A confirmed destructive live call needs the elevated grant.
# ---------------------------------------------------------------------------


def _live_test_surface(monkeypatch, hints: List[str]) -> None:
    """One endpoint with a discovered tool whose danger hints are ``hints``; the call stops after the gates."""

    def stop(*args: Any, **kwargs: Any) -> None:
        raise _Granted(status_code=GRANTED, detail="past the gates")

    endpoint = {"current_version_id": PATH_VALUES["version"], "endpoint_url": "https://mcp.example.com/mcp"}
    monkeypatch.setattr(mcp_catalog_routes, "_require_tenant_endpoint", lambda *a, **k: endpoint)
    monkeypatch.setattr(mcp_catalog_routes, "_resolve_test_capability", lambda *a, **k: {"name": "wipe"})
    monkeypatch.setattr(mcp_catalog_routes, "_confirmation_required_hints", lambda _item: hints)
    monkeypatch.setattr(mcp_catalog_routes, "_validate_test_arguments", stop)


def _live_test(confirm: bool) -> Any:
    return client.post(
        f"/v1/mcp/acme/endpoints/{PATH_VALUES['endpoint']}/test",
        json={"item_type": "tool", "item_name": "wipe", "confirm": confirm},
    )


@pytest.mark.parametrize("role", ROLES)
def test_a_confirmed_destructive_test_call_needs_publish(as_role, monkeypatch, role: str) -> None:
    """``confirm=true`` on a tool flagged destructive asks for ``mcp_catalog:publish`` as well."""
    asked = as_role(role, stop_when_granted=False)
    _live_test_surface(monkeypatch, ["destructiveHint"])
    response = _live_test(confirm=True)
    if not role_may(role, "mcp_catalog:edit"):
        assert response.status_code == 403 and "mcp_catalog:edit" in response.text
        assert asked == ["mcp_catalog:edit"]
        return
    assert asked == ["mcp_catalog:edit", "mcp_catalog:publish"]
    if role_may(role, "mcp_catalog:publish"):
        assert response.status_code == GRANTED, response.text[:200]
    else:
        assert response.status_code == 403 and "mcp_catalog:publish" in response.text


def test_an_unconfirmed_destructive_test_call_is_still_428(as_role, monkeypatch) -> None:
    """Without ``confirm`` the safety gate answers first; the elevated grant is not consulted."""
    asked = as_role("editor", stop_when_granted=False)
    _live_test_surface(monkeypatch, ["destructiveHint"])
    assert _live_test(confirm=False).status_code == 428
    assert asked == ["mcp_catalog:edit"]


def test_a_test_call_of_a_safe_tool_needs_only_edit(as_role, monkeypatch) -> None:
    """A tool with no danger hint is an Editor's to invoke, confirmed or not."""
    asked = as_role("editor", stop_when_granted=False)
    _live_test_surface(monkeypatch, [])
    assert _live_test(confirm=True).status_code == GRANTED
    assert asked == ["mcp_catalog:edit"]


# ---------------------------------------------------------------------------
# The table's grants are the built-in roles' grants.
# ---------------------------------------------------------------------------


def _latest_seed_sql() -> str:
    """The body of ``apiome.seed_builtin_roles`` in the newest migration that defines it."""
    scripts = sorted(
        (_REPO_ROOT / "apiome-db" / "scripts").glob("V*__*.sql"),
        key=lambda p: int(re.match(r"V(\d+)__", p.name).group(1)),
    )
    defining = [p for p in scripts if "FUNCTION apiome.seed_builtin_roles" in p.read_text(encoding="utf-8")]
    sql = defining[-1].read_text(encoding="utf-8")
    start = sql.index("CREATE OR REPLACE FUNCTION apiome.seed_builtin_roles")
    return sql[start : sql.index("$$ LANGUAGE plpgsql;", start)]


def _grants(role: str, resource: str) -> List[str]:
    """The table's actions for one role on one resource, in the table's order."""
    return [g.split(":")[1] for g in MATRIX["roles"][role]["grants"] if g.startswith(f"{resource}:")]


def test_table_grants_match_the_builtin_role_seed() -> None:
    """Viewer views; Editor edits the catalog and manages mocks; Owner and Admin also delete and publish."""
    sql = _latest_seed_sql()
    every = re.search(r"all_resources TEXT\[\] := ARRAY\[([^\]]*)\]", sql)
    assert every and "'mcp_catalog'" in every.group(1) and "'mocks'" in every.group(1)
    content = re.search(r"content_resources TEXT\[\] := ARRAY\[([^\]]*)\]", sql)
    assert content and "'mocks'" in content.group(1), "mocks is Editor full CRUD"
    assert "'mcp_catalog'" not in content.group(1), "mcp_catalog must not get the Editor's full CRUD"
    assert "SELECT v_editor, 'mcp_catalog', a FROM unnest(ARRAY['view','create','edit']) AS a;" in sql
    assert "VALUES (v_owner, 'mcp_catalog', 'publish');" in sql
    assert "VALUES (v_admin, 'mcp_catalog', 'publish');" in sql
    assert "v_editor, 'mcp_catalog', 'publish'" not in sql and "v_viewer, 'mcp_catalog'" not in sql

    crud = [Action.VIEW, Action.CREATE, Action.EDIT, Action.DELETE]
    assert _grants("viewer", "mcp_catalog") == [Action.VIEW] and _grants("viewer", "mocks") == [Action.VIEW]
    assert _grants("editor", "mcp_catalog") == crud[:3] and _grants("editor", "mocks") == crud
    for role in ("admin", "owner"):
        assert _grants(role, "mcp_catalog") == crud + [Action.PUBLISH] and _grants(role, "mocks") == crud
    assert MATRIX["roles"]["owner"]["tenantAdmin"] is True
