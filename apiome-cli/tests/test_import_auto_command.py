"""Tests for ``apiome import auto`` format detection and routing."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from apiome_cli.exit_codes import EXIT_USAGE
from apiome_cli.main import app

runner = CliRunner()

_OPENAPI_SPEC = {
    "openapi": "3.2.0",
    "info": {"title": "Auto API", "version": "1.0.0"},
    "paths": {},
}

_SWAGGER_SPEC = {
    "swagger": "2.0",
    "info": {"title": "Auto API", "version": "1.0.0"},
    "paths": {},
}

_ARAZZO_SPEC = {
    "arazzo": "1.0.0",
    "info": {"title": "Auto Flow", "version": "1.0.0"},
    "sourceDescriptions": [
        {"name": "api", "url": "https://example.test/openapi.json", "type": "openapi"},
    ],
    "workflows": [
        {
            "workflowId": "flow",
            "steps": [{"stepId": "createCart", "operationId": "createCart"}],
        }
    ],
}

_JSON_SCHEMA_SPEC = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "properties": {"id": {"type": "string"}},
}

_TYPE_LIBRARY = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$defs": {
        "Email": {"type": "string", "format": "email"},
    },
}

_ARAZZO_NO_VERSION = {
    "info": {"title": "Auto Flow", "version": "1.0.0"},
    "sourceDescriptions": [
        {"name": "api", "url": "https://example.test/openapi.json", "type": "openapi"},
    ],
    "workflows": [{"workflowId": "flow", "steps": []}],
}


@pytest.mark.parametrize(
    ("spec", "runner_name"),
    [
        (_OPENAPI_SPEC, "_run_openapi_import"),
        (_SWAGGER_SPEC, "_run_openapi_import"),
        (_ARAZZO_SPEC, "_run_arazzo_import"),
        (_JSON_SCHEMA_SPEC, "_run_json_schema_import"),
        (_TYPE_LIBRARY, "_run_json_schema_type_import"),
    ],
)
def test_import_auto_dispatches_to_matching_runner(
    tmp_path: Path,
    spec: dict,
    runner_name: str,
) -> None:
    """Auto-detect delegates to the importer matching document headers."""
    spec_path = tmp_path / "document.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")

    with patch(f"apiome_cli.commands.import_.{runner_name}") as mock_run:
        result = runner.invoke(
            app,
            ["--no-progress", "import", "auto", str(spec_path)],
            env={"APIOME_API_KEY": "obj_test_key"},
        )

    assert result.exit_code == 0, result.stderr
    mock_run.assert_called_once()
    assert mock_run.call_args.kwargs["document"] == spec


def test_import_auto_unknown_document_exits_usage(tmp_path: Path) -> None:
    """Unrecognized headers fail before any importer runs."""
    spec_path = tmp_path / "mystery.json"
    spec_path.write_text(json.dumps({"title": "mystery"}), encoding="utf-8")

    with patch("apiome_cli.commands.import_._run_openapi_import") as mock_openapi:
        result = runner.invoke(
            app,
            ["import", "auto", str(spec_path)],
            env={"APIOME_API_KEY": "obj_test_key"},
        )

    assert result.exit_code == EXIT_USAGE
    assert "Could not determine import type" in result.stderr
    mock_openapi.assert_not_called()


def test_import_auto_arazzo_filename_hint_routes_to_arazzo(tmp_path: Path) -> None:
    """A marker-less ``*.arazzo.yaml`` file routes to the Arazzo importer."""
    spec_path = tmp_path / "checkout.arazzo.yaml"
    spec_path.write_text(json.dumps(_ARAZZO_NO_VERSION), encoding="utf-8")

    with patch("apiome_cli.commands.import_._run_arazzo_import") as mock_run:
        result = runner.invoke(
            app,
            ["--no-progress", "import", "auto", str(spec_path)],
            env={"APIOME_API_KEY": "obj_test_key"},
        )

    assert result.exit_code == 0, result.stderr
    mock_run.assert_called_once()


def test_import_auto_arazzo_filename_hint_progress_label(tmp_path: Path) -> None:
    """The progress line names the filename-based Arazzo detection."""
    spec_path = tmp_path / "checkout.arazzo.yaml"
    spec_path.write_text(json.dumps(_ARAZZO_NO_VERSION), encoding="utf-8")

    with patch("apiome_cli.commands.import_._run_arazzo_import"):
        result = runner.invoke(
            app,
            ["import", "auto", str(spec_path)],
            env={"APIOME_API_KEY": "obj_test_key"},
        )

    assert result.exit_code == 0, result.stderr
    assert "Detected Arazzo (by filename); running import arazzo." in result.stderr


def test_import_auto_arazzo_content_without_filename_hint_fails(tmp_path: Path) -> None:
    """A marker-less Arazzo document without the naming hint stays unresolved."""
    spec_path = tmp_path / "checkout.yaml"
    spec_path.write_text(json.dumps(_ARAZZO_NO_VERSION), encoding="utf-8")

    with patch("apiome_cli.commands.import_._run_arazzo_import") as mock_run:
        result = runner.invoke(
            app,
            ["import", "auto", str(spec_path)],
            env={"APIOME_API_KEY": "obj_test_key"},
        )

    assert result.exit_code == EXIT_USAGE
    assert "Could not determine import type" in result.stderr
    mock_run.assert_not_called()


def test_import_auto_help_lists_command() -> None:
    result = runner.invoke(app, ["import", "auto", "--help"])
    assert result.exit_code == 0
    assert "Detect document format" in result.stdout


# --- The source is read once (RCC-19) ---------------------------------------

_JOB_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
_IMPORTS_URL = "http://localhost:8000/v1/tenants/acme-corp/imports"
_OPENAPI_YAML = """\
openapi: 3.1.0
info:
  title: Piped API
  version: 1.0.0
paths: {}
"""
_SWAGGER_YAML = """\
swagger: "2.0"
info:
  title: Piped API
  version: 1.0.0
paths: {}
"""


@pytest.fixture
def tenant_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Credentials and tenant for runs that reach the (mocked) REST service."""
    monkeypatch.setenv("APIOME_API_KEY", "test-import-key")
    monkeypatch.setenv("APIOME_TENANT_ID", "acme-corp")


def _mock_import_completed(httpx_mock: object, *, url: str = _IMPORTS_URL) -> None:
    """Register an accepted import POST at *url* and its completed job."""
    httpx_mock.add_response(  # type: ignore[attr-defined]
        url=url,
        method="POST",
        status_code=202,
        json={"job_id": _JOB_ID, "state": "pending"},
    )
    httpx_mock.add_response(  # type: ignore[attr-defined]
        url=f"{_IMPORTS_URL}/{_JOB_ID}",
        method="GET",
        json={
            "state": "completed",
            "job_id": _JOB_ID,
            "result": {"dry_run": False, "warnings": [], "errors": []},
        },
    )


def _imported_document(httpx_mock: object) -> dict:
    """Return the document carried by the JSON import POST."""
    [request] = httpx_mock.get_requests(method="POST")  # type: ignore[attr-defined]
    body = json.loads(request.content)
    return json.loads(base64.b64decode(body["document_base64"]))


@pytest.mark.usefixtures("tenant_env")
@pytest.mark.parametrize(
    ("text", "marker", "label"),
    [
        (_OPENAPI_YAML, "openapi", "OpenAPI"),
        (json.dumps({**_OPENAPI_SPEC, "openapi": "3.1.0"}), "openapi", "OpenAPI"),
        (_SWAGGER_YAML, "swagger", "Swagger"),
    ],
    ids=["openapi-yaml", "openapi-json", "swagger-yaml"],
)
def test_import_auto_stdin_imports_the_piped_document(
    httpx_mock: object,
    text: str,
    marker: str,
    label: str,
) -> None:
    """``import auto -`` uploads the document it detected; stdin can be read only once."""
    _mock_import_completed(httpx_mock)

    result = runner.invoke(app, ["import", "auto", "-"], input=text)

    assert result.exit_code == 0, result.output
    assert f"running import {marker}." in result.stderr
    assert f"Uploading {label} document stdin" in result.stderr
    assert marker in _imported_document(httpx_mock)


@pytest.mark.usefixtures("tenant_env")
def test_import_auto_url_is_fetched_once(httpx_mock: object) -> None:
    """The document imported from a URL is the one detected, from a single GET."""
    spec_url = "https://example.com/petstore.yaml"
    httpx_mock.add_response(url=spec_url, text=_OPENAPI_YAML)  # type: ignore[attr-defined]
    _mock_import_completed(httpx_mock)

    result = runner.invoke(app, ["import", "auto", spec_url])

    assert result.exit_code == 0, result.output
    assert len(httpx_mock.get_requests(url=spec_url)) == 1  # type: ignore[attr-defined]
    assert _imported_document(httpx_mock)["info"]["title"] == "Piped API"


@pytest.mark.usefixtures("tenant_env")
def test_import_auto_file_is_loaded_once(httpx_mock: object, tmp_path: Path) -> None:
    """A local file is not read and parsed again by the OpenAPI importer."""
    spec_path = tmp_path / "petstore.yaml"
    spec_path.write_text(_OPENAPI_YAML, encoding="utf-8")
    _mock_import_completed(httpx_mock, url=f"{_IMPORTS_URL}/upload")

    with patch("apiome_cli.commands.import_.load_openapi_file") as mock_load:
        result = runner.invoke(app, ["import", "auto", str(spec_path)])

    assert result.exit_code == 0, result.output
    mock_load.assert_not_called()


@pytest.mark.usefixtures("tenant_env")
def test_import_auto_empty_stdin_exits_usage() -> None:
    """Empty input is reported by detection, before any importer runs."""
    with patch("apiome_cli.commands.import_._run_openapi_import") as mock_run:
        result = runner.invoke(app, ["import", "auto", "-"], input="")

    assert result.exit_code == EXIT_USAGE
    assert "could not be parsed as JSON or YAML" in result.stderr
    mock_run.assert_not_called()
