"""What the CLI prints when the plan has no room for another project or library item (#8118).

The limit is the server's; these tests pin that its sentence reaches the person at the terminal
instead of a JSON body, whichever command met it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from apiome_cli.exit_codes import EXIT_USAGE
from apiome_cli.main import app
from pytest_httpx import HTTPXMock
from typer.testing import CliRunner, Result

runner = CliRunner()

_IMPORTS = "http://localhost:8000/v1/tenants/acme-corp/imports"
_PROJECT = "You have 5 projects, and your free plan allows 5."
_LIBRARY = "You have 5 API Library items, and your free plan allows 5."
_HINT = "Everything you have stays, and you can still add new versions to it."


@pytest.fixture(autouse=True)
def _api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_API_KEY", "test-key")
    monkeypatch.setenv("APIOME_BASE_URL", "http://localhost:8000")
    monkeypatch.setenv("APIOME_TENANT_ID", "acme-corp")


def _refuse(httpx_mock: HTTPXMock, url: str, message: str) -> None:
    """Answer ``url`` as apiome-rest refuses an addition over the plan."""
    detail = {
        "code": "PLAN_LIMIT_REACHED",
        "category": "policy",
        "message": message,
        "remediation": _HINT,
        "retriable": False,
    }
    httpx_mock.add_response(
        url=url,
        method="POST",
        status_code=403,
        json={"detail": detail, "error": {"message": "Request failed"}},
    )


def _import(tmp_path: Path, command: str, name: str, document: str) -> Result:
    """Run ``apiome import <command>`` on a file holding ``document``."""
    spec = tmp_path / name
    spec.write_text(document, encoding="utf-8")
    return runner.invoke(app, ["import", command, str(spec)])


def test_the_sixth_project_is_refused_in_words(httpx_mock: HTTPXMock, tmp_path: Path) -> None:
    """OpenAPI becomes a project: the project limit is named, with what to do."""
    _refuse(httpx_mock, f"{_IMPORTS}/upload", _PROJECT)
    document = {"openapi": "3.1.0", "info": {"title": "Orders", "version": "1"}, "paths": {}}
    result = _import(tmp_path, "openapi", "orders.json", json.dumps(document))
    assert result.exit_code == EXIT_USAGE, result.output
    assert f"HTTP 403: {_PROJECT}" in result.output and f"Hint: {_HINT}" in result.output
    assert "{" not in result.output


def test_the_sixth_library_item_is_refused_in_words(httpx_mock: HTTPXMock, tmp_path: Path) -> None:
    """GraphQL becomes a library item: the library limit is named."""
    source = {
        "key": "graphql", "label": "GraphQL", "description": "", "icon": "waypoints", "paradigm": "graph",
        "input_kinds": ["file"], "supports_live_discovery": False, "formats": ["graphql"],
    }
    httpx_mock.add_response(
        url="http://localhost:8000/v1/import/sources", method="GET", json={"sources": [source]}
    )
    _refuse(httpx_mock, _IMPORTS, _LIBRARY)
    result = _import(tmp_path, "graphql", "orders.graphql", "type Query { order: String }\n")
    assert result.exit_code == EXIT_USAGE, result.output
    assert f"HTTP 403: {_LIBRARY}" in result.output and "{" not in result.output
