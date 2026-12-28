"""The governance rows of the Contracts MCP tools — SCT-5.6 (#7401).

``mcpTools`` in ``docs/contracts-permission-matrix.json`` lists every MCP tool of the area. Each row must:

* mirror a row of the REST table (or name the mounted route it mirrors), so the tool needs the same
  permission as the same call over REST;
* name an internal route that is mounted and fail-closed behind the internal service token;
* name a tool apiome-mcp registers (and every ``contract_*`` tool apiome-mcp registers has a row);
* never say *pact* in the tool's description (SCT-1.1 naming gate);
* read: MCP is read-only, so no row mirrors a call that stores something (#8127).
"""

from __future__ import annotations

import inspect
import json
import re
from pathlib import Path
from typing import Any, Dict, List

import pytest

from app.main import app
from app.schema_validation_routes import validate_instance_against_schema

_ROOT = Path(__file__).resolve().parents[2]
MATRIX: Dict[str, Any] = json.loads((_ROOT / "docs" / "contracts-permission-matrix.json").read_text("utf-8"))
TOOLS: List[Dict[str, Any]] = MATRIX["mcpTools"]["tools"]
REST_ROWS = {row["id"]: row for row in MATRIX["routes"]}
_SERVER = (_ROOT / "apiome-mcp" / "src" / "apiome_mcp" / "server.py").read_text("utf-8")
_MOUNTED = {route.path for route in app.routes if hasattr(route, "methods")}


def _tool_blocks() -> Dict[str, str]:
    """``@mcp.tool(name="contract_…", description=…)`` decorators of apiome-mcp: name → decorator text."""
    blocks: Dict[str, str] = {}
    for match in re.finditer(r'@mcp\.tool\(\s*name="(contract_[a-z_]+)"(.*?)\n\)\n', _SERVER, re.S):
        blocks[match.group(1)] = match.group(2)
    return blocks


BLOCKS = _tool_blocks()


def test_rows_are_unique() -> None:
    assert len({row["tool"] for row in TOOLS}) == len(TOOLS)
    assert len({row["route"] for row in TOOLS}) == len(TOOLS)


@pytest.mark.parametrize("row", TOOLS, ids=lambda row: row["tool"])
def test_each_tool_mirrors_a_rest_row_and_names_a_mounted_route(row: Dict[str, Any]) -> None:
    assert ("mirrors" in row) != ("mirrorsRoute" in row)
    if "mirrors" in row:
        assert row["mirrors"] in REST_ROWS
    else:
        assert row["mirrorsRoute"]["path"] in _MOUNTED
    assert row["route"] in _MOUNTED


def test_the_schema_check_mirrors_the_validate_route_and_its_permission() -> None:
    """SCT-9.11: the one tool over a route outside the Contracts table needs what that route enforces."""
    [row] = [row for row in TOOLS if "mirrorsRoute" in row]
    assert row["tool"] == "contract_schema_check"
    assert row["mirrorsRoute"]["permission"] == "types:view"
    source = inspect.getsource(validate_instance_against_schema)
    assert "Resource.TYPES, Action.VIEW" in source


@pytest.mark.parametrize("row", TOOLS, ids=lambda row: row["tool"])
def test_each_tool_is_registered_without_naming_the_other_area(row: Dict[str, Any]) -> None:
    assert row["tool"] in BLOCKS, f"{row['tool']} is not registered in apiome-mcp/server.py"
    assert "pact" not in BLOCKS[row["tool"]].lower()


def test_every_registered_contract_tool_has_a_row() -> None:
    assert set(BLOCKS) == {row["tool"] for row in TOOLS}


@pytest.mark.parametrize("row", TOOLS, ids=lambda row: row["tool"])
def test_no_tool_mirrors_a_call_that_stores_something(row: Dict[str, Any]) -> None:
    """MCP is read-only: a tool mirrors a read or a stateless check, and no switch lets it do more."""
    assert set(row) <= {"tool", "route", "mirrors", "mirrorsRoute"}
    if "mirrors" in row:
        mirrored = REST_ROWS[row["mirrors"]]
        assert mirrored["audit"] is None
        assert mirrored["method"] == "GET" or mirrored["scope"] == "contracts:check"


def test_the_checks_mirror_the_stateless_check_rows() -> None:
    for row in TOOLS:
        if row.get("mirrors") in {"check", "check_trace"}:
            assert REST_ROWS[row["mirrors"]]["scope"] == "contracts:check"
