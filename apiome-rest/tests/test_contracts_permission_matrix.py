"""The Contracts permission matrix, API key scopes and built-in grants — SCT-1.4 (#7377).

``docs/contracts-permission-matrix.json`` tables every route of the Contracts area (SCT epics 2–4,
and the settings of SCT-6.8): the RBAC permission it needs, the API key scope that admits it, the
``access_audit`` action it writes, whether the check limits apply, and a list's bounds. The rows are
written before the routes ship, so this suite checks two things:

* **now** — every row is admitted by exactly the scope it names and by no other scope; no contracts
  scope admits any route outside the table (the older ECA check-suite routes under
  ``…/contracts/{version_ref}`` included); a key holding only ``contracts:check`` can check and
  cannot read a saved contract; the table's grants are ``apiome.seed_builtin_roles``;
* **as routes ship** — every mounted route under a contracts path has a row (or an ``others`` entry),
  so an unclassified route fails here; a mounted row's handler calls the audit and limit helpers its
  row names; and a mounted list records its bounds in the list-bounds allowlist as the row says.
"""

from __future__ import annotations

import inspect
import json
import re
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from starlette.requests import Request

from app.auth import (
    API_KEY_SCOPE_CONTRACTS_CHECK,
    API_KEY_SCOPE_CONTRACTS_READ,
    API_KEY_SCOPE_CONTRACTS_WRITE,
    API_KEY_SCOPE_PACT_PUBLISH,
    API_KEY_SCOPE_PACT_READ,
    API_KEY_SCOPE_PACT_VERIFY,
    acceptable_scopes_for_request,
    enforce_api_key_scopes,
)
from app.contracts_audit import AUDIT_ACTIONS
from app.main import app
from app.permissions import RESOURCES, Resource
from tests.openapi_list_ops import REASONS, load_allowlist

_REPO_ROOT = Path(__file__).resolve().parents[2]
MATRIX_PATH = _REPO_ROOT / "docs" / "contracts-permission-matrix.json"
MATRIX: Dict[str, Any] = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
ROWS: List[Dict[str, Any]] = MATRIX["routes"]

CHECK = API_KEY_SCOPE_CONTRACTS_CHECK
READ = API_KEY_SCOPE_CONTRACTS_READ
WRITE = API_KEY_SCOPE_CONTRACTS_WRITE
CONTRACT_SCOPES = {CHECK, READ, WRITE}

#: Values substituted into the table's path templates.
PATH_VALUES = {
    "tenant": "acme",
    "contract": "orders-api",
    "case": "00000000-0000-4000-8000-000000000001",
    "revision": "00000000-0000-4000-8000-000000000002",
    "run": "00000000-0000-4000-8000-000000000003",
    "n": "3",
    "version_ref": "project/payments/1.0.0",
}

#: The issues of SCT epics 2–4 (SCT-3.4's schedule routes included), SCT-6.5 (the workspace run list) and
#: SCT-6.8 (the settings route owns ``contracts.settings.update``), and SCT-7.3 (the README badge).
PLANNED_ISSUES = {7382, 7386, 7387, 7388, 7389, 7390, 7394, 7407, 7409, 7410, 7414}

#: Mounted paths that belong to the Contracts area or share its prefix.
_AREA_PREFIXES = ("/v1/tenants/{tenant_slug}/contracts", "/v1/contracts")

_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _shape(path: str) -> str:
    """A path with every ``{param}`` (and ``{param:path}``) blanked, for matching rows to routes."""
    return re.sub(r"\{[^}]+\}", "{}", path)


def _sample(path: str) -> str:
    """The table's path template filled with :data:`PATH_VALUES`."""
    return path.format(**PATH_VALUES)


def _route_sample(path: str) -> str:
    """A mounted route's path with every parameter filled with a plain value."""
    return re.sub(r"\{[^}]+\}", "x", path)


def _contract_scopes(method: str, path: str) -> Set[str]:
    """The contracts scopes that admit ``method`` + ``path``."""
    return set(acceptable_scopes_for_request(method, path)) & CONTRACT_SCOPES


def _api_routes() -> Iterator[Tuple[str, APIRoute]]:
    """Every (method, route) pair the app mounts."""
    for route in app.routes:
        if isinstance(route, APIRoute):
            for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                yield method, route


def _area_routes() -> Iterator[Tuple[str, APIRoute]]:
    """Every mounted (method, route) pair under a contracts path."""
    for method, route in _api_routes():
        if route.path.startswith(_AREA_PREFIXES):
            yield method, route


def _mounted(row: Dict[str, Any]) -> Optional[APIRoute]:
    """The mounted route a row names, or ``None`` while it is still planned."""
    for method, route in _area_routes():
        if method == row["method"] and _shape(route.path) == _shape(row["path"]):
            return route
    return None


def _request(method: str, path: str) -> Request:
    """A minimal ASGI request for :func:`enforce_api_key_scopes`."""
    return Request({"type": "http", "method": method, "path": path, "headers": [], "query_string": b""})


def _key(*scopes: str) -> Dict[str, Any]:
    """The auth context of an API key holding ``scopes``."""
    return {"auth_method": "api_key", "scopes": list(scopes), "tenant_id": "tenant-acme"}


def _admits(scopes: Tuple[str, ...], method: str, path: str) -> bool:
    """Whether a key holding ``scopes`` gets past the scope check for ``method`` + ``path``."""
    try:
        enforce_api_key_scopes(_key(*scopes), _request(method, path))
    except HTTPException as exc:
        assert exc.status_code == 403
        return False
    return True


# ---------------------------------------------------------------------------
# The table is well formed.
# ---------------------------------------------------------------------------


def test_rows_are_unique_and_use_the_known_vocabulary() -> None:
    """Ids and routes are unique; permissions, scopes, actions, limits and bounds are known values."""
    ids = [row["id"] for row in ROWS]
    assert len(ids) == len(set(ids)), "duplicate row ids"
    keys = [(row["method"], _shape(row["path"])) for row in ROWS]
    assert len(keys) == len(set(keys)), "duplicate routes"
    grants = {grant for spec in MATRIX["roles"].values() for grant in spec["grants"]}
    for row in ROWS:
        assert row["issue"] in PLANNED_ISSUES, row["id"]
        assert row["path"].startswith("/v1/tenants/{tenant}/contracts"), row["id"]
        # A check needs read access to the project it checks against, not to saved contracts.
        assert row["permission"] in grants | {"versions:view"}, row["id"]
        assert row["scope"] in set(MATRIX["scopes"]) | {None}, row["id"]
        assert row["audit"] in set(AUDIT_ACTIONS) | {None}, row["id"]
        assert row.get("limits") in {None, "check"}, row["id"]
        if "listBounds" in row:
            assert row["method"] == "GET", row["id"]
            assert row["listBounds"] in {"paged"} | set(REASONS), row["id"]
        if row["method"] == "GET":
            assert row["audit"] is None and row["scope"] in {READ, None}, f"{row['id']}: a read is not audited"
        # A write that skips the audit, or that no restricted key may call, says why.
        if row["method"] in _WRITE_METHODS and (row["audit"] is None or row["scope"] is None):
            assert row.get("why"), f"{row['id']}: say why it is not audited or not admitted by a scope"


def test_every_audit_action_is_written_by_a_row() -> None:
    """An action no route writes is a filter nobody can hit."""
    refusals = {tool["refusalAudit"] for tool in MATRIX["mcpTools"]["tools"] if tool.get("refusalAudit")}
    assert {row["audit"] for row in ROWS if row["audit"]} | refusals == set(AUDIT_ACTIONS)


def test_the_checks_are_limited_counted_and_not_audited() -> None:
    """Stateless checks run under the check budget and body limit and write no audit row."""
    checks = [row for row in ROWS if row["scope"] == CHECK]
    assert {row["id"] for row in checks} == {"check", "check_trace"}
    for row in checks:
        assert row["limits"] == "check" and row["audit"] is None, row["id"]


def test_the_reserved_slugs_are_the_collection_route_names() -> None:
    """A contract slug equal to a route name would make its URLs ambiguous."""
    collection = "/v1/tenants/{tenant}/contracts/"
    names = {row["path"][len(collection) :] for row in ROWS if row["path"].startswith(collection)}
    direct = {name for name in names if "/" not in name and "{" not in name}
    assert set(MATRIX["reservedSlugs"]) == direct


# ---------------------------------------------------------------------------
# Each route is admitted by exactly its scope.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("row", ROWS, ids=lambda row: row["id"])
def test_each_route_is_admitted_by_exactly_its_scope(row: Dict[str, Any]) -> None:
    """The allowlist in ``app.auth`` agrees with the row; ``null`` means full-access keys only."""
    expected = {row["scope"]} if row["scope"] else set()
    assert _contract_scopes(row["method"], _sample(row["path"])) == expected


@pytest.mark.parametrize("row", ROWS, ids=lambda row: row["id"])
def test_no_other_scope_admits_a_contracts_route(row: Dict[str, Any]) -> None:
    """A pact, registry, usage or CI key never reaches a Contracts route."""
    others = set(acceptable_scopes_for_request(row["method"], _sample(row["path"]))) - CONTRACT_SCOPES
    assert others == set(), row["id"]


def test_contracts_scopes_admit_no_route_outside_the_table() -> None:
    """Every other mounted route (the ECA routes under ``…/contracts`` included) refuses them."""
    listed = {(row["method"], _shape(row["path"])) for row in ROWS}
    leaks = sorted(
        f"{method} {route.path} admitted by {sorted(scopes)}"
        for method, route in _api_routes()
        if (method, _shape(route.path)) not in listed
        and (scopes := _contract_scopes(method, _route_sample(route.path)))
    )
    assert leaks == []


@pytest.mark.parametrize("other", MATRIX["others"], ids=lambda other: f"{other['method']} {other['path']}")
def test_the_routes_sharing_the_prefix_are_not_admitted(other: Dict[str, Any]) -> None:
    """The ECA routes take a multi-segment version reference; no contracts scope reaches them."""
    assert _contract_scopes(other["method"], _sample(other["path"])) == set()


# ---------------------------------------------------------------------------
# What a key can do.
# ---------------------------------------------------------------------------


def test_a_check_only_key_can_check_and_cannot_read_a_saved_contract() -> None:
    """The acceptance criterion: ``contracts:check`` alone runs checks and reads nothing stored."""
    for row in ROWS:
        allowed = _admits((CHECK,), row["method"], _sample(row["path"]))
        assert allowed == (row["scope"] == CHECK), f"{row['id']}: check-only key allowed={allowed}"
    assert not _admits((CHECK,), "GET", _sample("/v1/tenants/{tenant}/contracts/{contract}"))
    assert not _admits((CHECK,), "GET", _sample("/v1/tenants/{tenant}/contracts/{contract}/runs/{run}"))
    # Nor can it publish pacts or versions.
    assert not _admits((CHECK,), "POST", "/v1/tenants/acme/pact-broker/contracts/publish")
    assert not _admits((CHECK,), "POST", "/v1/versions/acme/proj/ver/publish")


def test_a_read_key_reads_and_cannot_check_or_write() -> None:
    for row in ROWS:
        assert _admits((READ,), row["method"], _sample(row["path"])) == (row["scope"] == READ), row["id"]


def test_the_ci_preset_admits_every_scoped_route_and_no_admin_route() -> None:
    """**CI: contract tests** checks, reads and runs; deleting and settings stay full-access."""
    preset = MATRIX["presets"]["contracts_ci"]
    assert preset["label"] == "CI: contract tests"
    assert set(preset["scopes"]) == CONTRACT_SCOPES
    for row in ROWS:
        allowed = _admits(tuple(preset["scopes"]), row["method"], _sample(row["path"]))
        assert allowed == (row["scope"] is not None), row["id"]
    assert {row["id"] for row in ROWS if row["scope"] is None} == {
        "contract.delete",
        "contract.restore",
        "settings.update",
    }


def test_a_full_access_key_reaches_every_route() -> None:
    for row in ROWS:
        assert _admits(("*",), row["method"], _sample(row["path"])), row["id"]


def test_pact_scopes_admit_no_contracts_route() -> None:
    """The two areas never share a key."""
    for row in ROWS:
        for scope in (API_KEY_SCOPE_PACT_READ, API_KEY_SCOPE_PACT_PUBLISH, API_KEY_SCOPE_PACT_VERIFY):
            assert not _admits((scope,), row["method"], _sample(row["path"])), f"{row['id']} via {scope}"


# ---------------------------------------------------------------------------
# Mounted routes are classified and wired as their rows say.
# ---------------------------------------------------------------------------


def test_every_mounted_contracts_route_is_classified() -> None:
    """A route under a contracts path without a row (or an ``others`` entry) fails here."""
    listed = {(row["method"], _shape(row["path"])) for row in ROWS + MATRIX["others"]}
    missing = sorted(
        f"{method} {route.path} ({route.endpoint.__module__}.{route.endpoint.__name__})"
        for method, route in _area_routes()
        if (method, _shape(route.path)) not in listed
    )
    assert missing == [], "routes missing from docs/contracts-permission-matrix.json:\n" + "\n".join(missing)


def test_every_others_entry_names_a_mounted_route() -> None:
    """A stale ``others`` entry fails rather than hiding a future row."""
    mounted = {(method, _shape(route.path)) for method, route in _area_routes()}
    for other in MATRIX["others"]:
        assert (other["method"], _shape(other["path"])) in mounted, other
        assert other["why"], other


def _endpoint_source(route: APIRoute) -> str:
    return inspect.getsource(inspect.getmodule(inspect.unwrap(route.endpoint)))


def test_mounted_rows_wire_their_audit_and_limits() -> None:
    """Once a route ships, its module calls the audit and limit helpers its row names."""
    problems: List[str] = []
    for row in ROWS:
        route = _mounted(row)
        if route is None:
            continue
        source = _endpoint_source(route)
        if row["audit"] and ("record_contract_audit(" not in source or f'"{row["audit"]}"' not in source):
            problems.append(f"{row['id']}: does not record {row['audit']}")
        if row.get("limits") == "check" and not (
            "enforce_contract_check_budget(" in source
            # ``read_contract_cases_body`` is the same reader with a HAR capture's limit (SCT-3.6).
            and ("read_contract_check_body" in source or "read_contract_cases_body" in source)
        ):
            problems.append(f"{row['id']}: does not apply the check budget and body limit")
        if row["permission"].startswith("contracts:") and "Resource.CONTRACTS" not in source:
            problems.append(f"{row['id']}: does not enforce {row['permission']}")
    assert problems == []


def test_mounted_lists_record_their_bounds() -> None:
    """A ``paged`` list is not allowlisted; any other class is, with the row's reason."""
    allowlist = load_allowlist()
    problems: List[str] = []
    for row in ROWS:
        route = _mounted(row)
        if route is None or "listBounds" not in row:
            continue
        reason = allowlist.get(route.path)
        if row["listBounds"] == "paged" and reason is not None:
            problems.append(f"{row['id']}: paged, but allowlisted as {reason}")
        if row["listBounds"] != "paged" and reason != row["listBounds"]:
            problems.append(f"{row['id']}: allowlist says {reason}, the row says {row['listBounds']}")
    assert problems == []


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


def test_table_grants_match_the_builtin_role_seed() -> None:
    """Viewer views; Editor views, creates and edits; Owner and Admin also delete."""
    sql = _latest_seed_sql()
    every = re.search(r"all_resources TEXT\[\] := ARRAY\[([^\]]*)\]", sql)
    assert every and "'contracts'" in every.group(1), "contracts is not in all_resources"
    content = re.search(r"content_resources TEXT\[\] := ARRAY\[([^\]]*)\]", sql)
    assert content and "'contracts'" not in content.group(1), "contracts must not get the Editor's full CRUD"
    assert "SELECT v_editor, 'contracts', a FROM unnest(ARRAY['view','create','edit']) AS a;" in sql
    # The Pact resource is untouched.
    assert "SELECT v_editor, 'pacts', a FROM unnest(ARRAY['view','create','edit']) AS a;" in sql

    crud = ["contracts:view", "contracts:create", "contracts:edit", "contracts:delete"]
    assert MATRIX["roles"]["viewer"]["grants"] == crud[:1]
    assert MATRIX["roles"]["editor"]["grants"] == crud[:3]
    assert MATRIX["roles"]["admin"]["grants"] == crud
    assert MATRIX["roles"]["owner"]["grants"] == crud


def test_the_rest_guard_knows_the_resource() -> None:
    """The frozenset validates custom-role grids; forgetting it makes the resource ungrantable."""
    assert Resource.CONTRACTS == "contracts"
    assert Resource.CONTRACTS in RESOURCES
    assert Resource.PACTS == "pacts" and Resource.PACTS in RESOURCES
