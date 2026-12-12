"""No request runs engine work itself, except what the allowlist names (JOB-1.6, #7904).

A source check: it reads every module of ``app`` and compares what it finds with
:mod:`app.job_request_boundary`.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Dict, Set, Tuple

import pytest

from app.job_request_boundary import (
    BACKGROUND_TASK_CALLS,
    ENGINE_ENTRY_POINTS,
    PENDING_MOVES,
    REQUEST_ALLOWLIST,
    WORKER_MODULES,
)

_APP = Path(__file__).resolve().parents[1] / "src" / "app"
_ENTRY_POINTS: Set[str] = set().union(*ENGINE_ENTRY_POINTS.values())


def _tree(module: str) -> ast.AST:
    return ast.parse((_APP / f"{module}.py").read_text(encoding="utf-8"))


def _names_used(tree: ast.AST) -> Set[str]:
    """Every identifier the code refers to: plain names, attributes and imported names."""
    used: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            used.add(node.id)
        elif isinstance(node, ast.Attribute):
            used.add(node.attr)
        elif isinstance(node, ast.ImportFrom):
            used.update(alias.name for alias in node.names)
    return used


def _module_name(path: Path) -> str:
    """Dotted name of a module below ``app``: ``x`` for ``x.py``, ``pkg.x`` for ``pkg/x.py``."""
    return ".".join(path.relative_to(_APP).with_suffix("").parts)


def test_modules_in_subpackages_are_scanned():
    """The scan reaches below the top level, so a subpackage cannot hide a call."""
    assert _module_name(_APP / "main.py") == "main"
    assert _module_name(_APP / "mcp_client" / "__init__.py") == "mcp_client.__init__"
    assert any(path.parent != _APP for path in _APP.rglob("*.py"))


def _engine_references() -> Set[Tuple[str, str]]:
    """``(module, entry point)`` for every module outside the engines that names an entry point."""
    found: Set[Tuple[str, str]] = set()
    for path in sorted(_APP.rglob("*.py")):
        module = _module_name(path)
        if module in WORKER_MODULES:
            continue
        for name in _names_used(ast.parse(path.read_text(encoding="utf-8"))) & _ENTRY_POINTS:
            found.add((module, name))
    return found


def test_only_listed_modules_call_an_engine_entry_point():
    allowed = set(REQUEST_ALLOWLIST) | set(PENDING_MOVES)
    unlisted = sorted(_engine_references() - allowed)
    assert not unlisted, (
        "These modules run engine work themselves. Submit a job instead (app.job_submit); add a "
        f"pair to REQUEST_ALLOWLIST only with a size and time bound: {unlisted}"
    )


def test_the_lists_hold_nothing_stale():
    """A pair that no longer exists must leave the lists, so they only ever shrink."""
    stale = sorted((set(REQUEST_ALLOWLIST) | set(PENDING_MOVES)) - _engine_references())
    assert not stale, f"no longer calls an engine entry point; remove from the lists: {stale}"
    assert not set(REQUEST_ALLOWLIST) & set(PENDING_MOVES)


def test_every_allowlist_entry_states_its_bounds():
    for pair, bound in REQUEST_ALLOWLIST.items():
        assert bound.what.strip() and bound.size.strip() and bound.time.strip(), pair


def test_every_entry_point_exists_in_its_module():
    for module, names in ENGINE_ENTRY_POINTS.items():
        assert module in WORKER_MODULES
        defined = {
            node.name
            for node in ast.walk(_tree(module))
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        assert names <= defined, f"{module}: not defined: {sorted(names - defined)}"


def test_route_modules_are_not_worker_modules():
    """A route module can never be exempted by calling it a worker module."""
    assert not [module for module in WORKER_MODULES if module.endswith("_routes") or module == "main"]


def _functions_naming(tree: ast.AST, name: str) -> Set[str]:
    """Top-level functions of a module whose body refers to ``name``."""
    return {
        node.name
        for node in getattr(tree, "body", [])
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and name in _names_used(node)
    }


def test_the_import_engine_starts_a_run_only_from_the_job_handler():
    """The submit, status and cancel functions never drive an import (#7567, #7548)."""
    tree = _tree("spec_import_engine")
    assert _functions_naming(tree, "_drive_job") == {"run_import_job"}
    # The one caller of the handler body inside the engine is the submit path's test hook.
    assert _functions_naming(tree, "run_import_job") == {"_submit_import"}
    submit = next(
        node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name == "_submit_import"
    )
    guarded = [
        node
        for node in ast.walk(submit)
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "_run_inline"
    ]
    assert len(guarded) == 1 and "run_import_job" in _names_used(guarded[0])


def test_the_catalog_imports_run_the_pipeline_only_from_their_job_handler():
    """JOB-1.13 (#7996): the caller side submits and waits; only the handler runs the pipeline."""
    tree = _tree("catalog_import_jobs")
    assert _functions_naming(tree, "run_adapter_import_job") == {"run_catalog_import_job"}
    # The handler body runs in the caller's thread only from the test hook.
    assert _functions_naming(tree, "run_catalog_import_job") == {"_play_worker"}
    assert _functions_naming(tree, "_play_worker") == {"run_catalog_import"}
    submit = next(
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "run_catalog_import"
    )
    guarded = [
        node
        for node in ast.walk(submit)
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "_run_inline"
    ]
    assert len(guarded) == 1 and "_play_worker" in _names_used(guarded[0])


def test_no_catalog_import_is_pending():
    """The catalog imports moved in JOB-1.13; none of them may come back to the pending list."""
    catalog = {"catalog_upload_reconcile", "catalog_refresh", "catalog_refresh_apply", "catalog_connector_sync",
               "catalog_migration_store", "openapi_version_import", "schema_registry_service"}
    assert not {module for module, _ in PENDING_MOVES} & catalog


def _add_task_calls() -> Dict[str, int]:
    """``add_task`` calls per module."""
    counts: Dict[str, int] = {}
    for path in sorted(_APP.rglob("*.py")):
        calls = sum(
            1
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_task"
        )
        if calls:
            counts[_module_name(path)] = calls
    return counts


def test_background_tasks_only_shrink():
    """No new ``BackgroundTasks`` use, and the record follows every removal."""
    assert _add_task_calls() == BACKGROUND_TASK_CALLS, (
        "BackgroundTasks runs work in the API process after the response. Submit a job instead; "
        "when you remove a call, lower its count in app.job_request_boundary."
    )


@pytest.mark.parametrize("module", ["spec_import_routes", "bulk_import_routes"])
def test_import_routes_start_no_task_of_their_own(module):
    """The import routes submit; they never spawn a task or a thread for the work."""
    assert not {"create_task", "ensure_future", "BackgroundTasks"} & _names_used(_tree(module))
