"""The agreements permission matrix, API key scopes and built-in grants — CAG-1.1 (#6975).

The area also covers the agreement templates of CAG-1.3 (#6977) at ``…/agreement-templates``, the
negotiation routes of CAG-1.4 (#6978), the signing routes of CAG-1.5 (#6979) and the breaches of
CAG-1.6 (#6980) under ``…/agreements/{id}``, and the dashboard counts at ``…/agreements/dashboard``.

``docs/agreements-permission-matrix.json`` tables every route of the agreements area: the RBAC
permission it needs, the API key scope that admits it, the ``access_audit`` action it writes, and a
list's bounds. This suite checks that:

* every row is admitted by exactly the scope it names, and no agreements scope admits any other route;
* every mounted route under ``…/agreements`` has a row, enforces ``Resource.AGREEMENTS`` and records
  its row's audit action;
* a ``paged`` list is not in the list-bounds allowlist, and any other class is, with the row's reason;
* the table's grants are ``apiome.seed_builtin_roles`` (the newest migration that defines it).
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
from starlette.requests import Request

from app.agreements_audit import AUDIT_ACTIONS, ENGINE_AUDIT_ACTIONS
from app.auth import (
    API_KEY_SCOPE_AGREEMENTS_READ,
    API_KEY_SCOPE_AGREEMENTS_WRITE,
    acceptable_scopes_for_request,
    enforce_api_key_scopes,
)
from app.main import app
from app.permissions import RESOURCES, Resource
from tests.openapi_list_ops import REASONS, load_allowlist

_REPO_ROOT = Path(__file__).resolve().parents[2]
MATRIX: Dict[str, Any] = json.loads(
    (_REPO_ROOT / "docs" / "agreements-permission-matrix.json").read_text(encoding="utf-8")
)
ROWS: List[Dict[str, Any]] = MATRIX["routes"]

READ = API_KEY_SCOPE_AGREEMENTS_READ
WRITE = API_KEY_SCOPE_AGREEMENTS_WRITE
AGREEMENT_SCOPES = {READ, WRITE}

PATH_VALUES = {
    "tenant": "acme",
    "agreement": "00000000-0000-4000-8000-000000000001",
    "template": "c4a90000-0000-4000-8000-000000000001",
    "breach": "b4ea0000-0000-4000-8000-000000000001",
    "grant": "c0a50000-0000-4000-8000-000000000001",
    "notice": "70000000-0000-4000-8000-000000000001",
    "n": "3",
}
_AREA_PREFIXES = ("/v1/tenants/{tenant_slug}/agreements", "/v1/tenants/{tenant_slug}/agreement-templates")
_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _shape(path: str) -> str:
    """A path with every ``{param}`` blanked, for matching rows to routes."""
    return re.sub(r"\{[^}]+\}", "{}", path)


def _sample(path: str) -> str:
    """The table's path template filled with :data:`PATH_VALUES`."""
    return path.format(**PATH_VALUES)


def _area_routes() -> Iterator[Tuple[str, APIRoute]]:
    """Every mounted (method, route) pair under the agreements path."""
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path.startswith(_AREA_PREFIXES):
            for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                yield method, route


def _mounted(row: Dict[str, Any]) -> Optional[APIRoute]:
    """The mounted route a row names."""
    for method, route in _area_routes():
        if method == row["method"] and _shape(route.path) == _shape(row["path"]):
            return route
    return None


def _admits(scopes: Tuple[str, ...], method: str, path: str) -> bool:
    """Whether a key holding ``scopes`` gets past the scope check for ``method`` + ``path``."""
    request = Request({"type": "http", "method": method, "path": path, "headers": [], "query_string": b""})
    try:
        enforce_api_key_scopes({"auth_method": "api_key", "scopes": list(scopes), "tenant_id": "t"}, request)
    except HTTPException as exc:
        assert exc.status_code == 403
        return False
    return True


def test_rows_are_unique_and_use_the_known_vocabulary() -> None:
    """Ids and routes are unique; permissions, scopes, actions and bounds are known values."""
    ids = [row["id"] for row in ROWS]
    assert len(ids) == len(set(ids))
    keys = [(row["method"], _shape(row["path"])) for row in ROWS]
    assert len(keys) == len(set(keys))
    grants = {grant for spec in MATRIX["roles"].values() for grant in spec["grants"]}
    for row in ROWS:
        assert row["issue"] in (6975, 6976, 6977, 6978, 6979, 6980, 6981, 6982, 6983, 6984, 6985), row["id"]
        assert row["path"].startswith(
            ("/v1/tenants/{tenant}/agreements", "/v1/tenants/{tenant}/agreement-templates")
        ), row["id"]
        assert row["permission"] in grants, row["id"]
        assert row["scope"] in set(MATRIX["scopes"]) | {None}, row["id"]
        assert row["audit"] in set(AUDIT_ACTIONS) | {None}, row["id"]
        if row["method"] == "GET":
            assert row["audit"] is None and row["scope"] == READ, row["id"]
            if row.get("returns"):
                # A download (the signed PDF) or plain counts (the dashboard) is not a JSON list: no bounds to class.
                assert "listBounds" not in row, row["id"]
            else:
                assert row["listBounds"] in {"paged"} | set(REASONS), row["id"]
        else:
            assert row["audit"], f"{row['id']}: every write is audited"
            if row["scope"] is None:
                assert row.get("why"), f"{row['id']}: say why no restricted key may call it"


def test_every_audit_action_is_written_by_a_row() -> None:
    """An action no route writes is a filter nobody can hit — except the lifecycle engine's own (CAG-2.5)."""
    assert {row["audit"] for row in ROWS if row["audit"]} == set(AUDIT_ACTIONS) - set(ENGINE_AUDIT_ACTIONS)


@pytest.mark.parametrize("row", ROWS, ids=lambda row: row["id"])
def test_each_route_is_admitted_by_exactly_its_scope(row: Dict[str, Any]) -> None:
    """The allowlist in ``app.auth`` agrees with the row; ``null`` means full-access keys only."""
    expected = {row["scope"]} if row["scope"] else set()
    assert set(acceptable_scopes_for_request(row["method"], _sample(row["path"]))) & AGREEMENT_SCOPES == expected
    others = AGREEMENT_SCOPES - expected
    for scope in others:
        assert not _admits((scope,), row["method"], _sample(row["path"])), f"{scope} admits {row['id']}"


def test_agreements_scopes_admit_no_route_outside_the_area() -> None:
    """A read or write agreements key reaches nothing else."""
    for method, path in [
        ("GET", "/v1/tenants/acme/contracts"),
        ("GET", "/v1/tenants/acme/projects"),
        ("POST", "/v1/tenants/acme/contracts"),
        ("GET", "/v1/tenants/acme/pact-broker/pacticipants"),
    ]:
        assert not _admits((READ, WRITE), method, path), path


def test_a_read_key_reads_templates_and_cannot_use_them() -> None:
    """``agreements:read`` lists and reads templates; saving one or creating a draft needs write."""
    templates = "/v1/tenants/acme/agreement-templates"
    assert _admits((READ,), "GET", templates)
    assert _admits((READ,), "GET", templates + "/" + PATH_VALUES["template"])
    assert not _admits((READ,), "POST", templates)
    assert not _admits((READ,), "POST", templates + "/" + PATH_VALUES["template"] + "/instantiate")
    assert _admits((WRITE,), "POST", templates + "/" + PATH_VALUES["template"] + "/instantiate")


def test_a_read_key_reads_and_cannot_write() -> None:
    """``agreements:read`` lists and reads; it cannot create, move or delete."""
    assert _admits((READ,), "GET", "/v1/tenants/acme/agreements")
    assert not _admits((READ,), "POST", "/v1/tenants/acme/agreements")
    assert not _admits((READ,), "POST", _sample("/v1/tenants/{tenant}/agreements/{agreement}/activate"))


def test_a_read_key_follows_a_negotiation_and_cannot_take_part() -> None:
    """``agreements:read`` reads comments and approvals; commenting, proposing and approving need write."""
    agreement = _sample("/v1/tenants/{tenant}/agreements/{agreement}")
    for tail in ("/comments", "/approvals"):
        assert _admits((READ,), "GET", agreement + tail)
    for tail in ("/comments", "/propose", "/approve"):
        assert not _admits((READ,), "POST", agreement + tail)
        assert _admits((WRITE,), "POST", agreement + tail)


def test_a_read_key_reads_the_signatures_and_no_restricted_key_signs() -> None:
    """``agreements:read`` reads the signatures and the signed PDF; no agreements scope admits ``sign``."""
    agreement = _sample("/v1/tenants/{tenant}/agreements/{agreement}")
    for tail in ("/signatures", "/signed-document"):
        assert _admits((READ,), "GET", agreement + tail)
    assert not _admits((READ, WRITE), "POST", agreement + "/sign")
    # A full-access key gets past the scope check; the route itself refuses it (signature_needs_user).
    assert _admits(("*",), "POST", agreement + "/sign")


def test_a_read_key_reads_the_dashboard_and_breaches_and_a_write_key_reports_them() -> None:
    """``agreements:read`` reads the counts and the breaches; reporting and resolving need write."""
    assert _admits((READ,), "GET", "/v1/tenants/acme/agreements/dashboard")
    assert not _admits((WRITE,), "GET", "/v1/tenants/acme/agreements/dashboard")
    breaches = _sample("/v1/tenants/{tenant}/agreements/{agreement}/breaches")
    resolve = breaches + "/" + PATH_VALUES["breach"] + "/resolve"
    assert _admits((READ,), "GET", breaches)
    for path in (breaches, resolve):
        assert not _admits((READ,), "POST", path)
        assert _admits((WRITE,), "POST", path)


def test_a_full_access_key_reaches_every_route() -> None:
    for row in ROWS:
        assert _admits(("*",), row["method"], _sample(row["path"])), row["id"]


def test_every_mounted_route_is_classified_and_wired() -> None:
    """Every mounted route has a row, enforces the resource and records its audit action."""
    rows = {(row["method"], _shape(row["path"])) for row in ROWS}
    mounted = {(method, _shape(route.path)) for method, route in _area_routes()}
    assert mounted == rows
    problems: List[str] = []
    for row in ROWS:
        route = _mounted(row)
        source = inspect.getsource(inspect.getmodule(inspect.unwrap(route.endpoint)))
        if "Resource.AGREEMENTS" not in source:
            problems.append(f"{row['id']}: does not enforce agreements")
        if row["audit"]:
            action = row["audit"].rsplit(".", 1)[1]
            # The moves build the action from the route's name; the rest name it literally.
            if f'"{row["audit"]}"' not in source and f'_transition("{action}"' not in source:
                problems.append(f"{row['id']}: does not record {row['audit']}")
    assert problems == []


def test_mounted_lists_record_their_bounds() -> None:
    """A ``paged`` list is not allowlisted; any other class is, with the row's reason."""
    allowlist = load_allowlist()
    problems: List[str] = []
    for row in ROWS:
        if "listBounds" not in row:
            continue
        reason = allowlist.get(_mounted(row).path)
        if row["listBounds"] == "paged" and reason is not None:
            problems.append(f"{row['id']}: paged, but allowlisted as {reason}")
        if row["listBounds"] != "paged" and reason != row["listBounds"]:
            problems.append(f"{row['id']}: allowlist says {reason}, the row says {row['listBounds']}")
    assert problems == []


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


def test_table_grants_match_the_builtin_role_seed() -> None:
    """Viewer views; Editor views, creates and edits; Owner and Admin also delete."""
    sql = _latest_seed_sql()
    every = re.search(r"all_resources TEXT\[\] := ARRAY\[([^\]]*)\]", sql)
    assert every and "'agreements'" in every.group(1)
    content = re.search(r"content_resources TEXT\[\] := ARRAY\[([^\]]*)\]", sql)
    assert content and "'agreements'" not in content.group(1)
    assert "SELECT v_editor, 'agreements', a FROM unnest(ARRAY['view','create','edit']) AS a;" in sql

    crud = ["agreements:view", "agreements:create", "agreements:edit", "agreements:delete"]
    assert MATRIX["roles"]["viewer"]["grants"] == crud[:1]
    assert MATRIX["roles"]["editor"]["grants"] == crud[:3]
    assert MATRIX["roles"]["admin"]["grants"] == crud
    assert MATRIX["roles"]["owner"]["grants"] == crud


def test_the_rest_guard_knows_the_resource() -> None:
    """The frozenset validates custom-role grids; forgetting it makes the resource ungrantable."""
    assert Resource.AGREEMENTS == "agreements"
    assert Resource.AGREEMENTS in RESOURCES
