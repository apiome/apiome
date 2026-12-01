"""``apiome arazzo run … --save-trace FILE`` — SCT-4.4 (#7395).

The run's evidence (the ``run`` member of the response) is written as an
``apiome.contract.trace/v1`` file: each step that received a response, with its ``stepId``, method,
path and status, ``recorded: "status"``. A refused run writes nothing.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from apiome_cli.arazzo_run import save_trace
from apiome_cli.exit_codes import EXIT_ARAZZO_RUN_FAILED, EXIT_POLICY_BLOCKED, EXIT_SUCCESS, EXIT_USAGE
from apiome_cli.main import app
from apiome_cli.workflow_run_trace import WorkflowRunTraceError

pytestmark = pytest.mark.usefixtures("api_key_env")

runner = CliRunner()

_BASE = "http://localhost:8000"
_PROJECT_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
_VERSION_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
_ITEM_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
_SCOPE = ["--project", "pets-flows", "--version", "1.0.0"]
_RUN_URL = f"{_BASE}/v1/workflows/acme-corp/versions/{_VERSION_ID}/workflows/adoptPet/run"


@pytest.fixture
def api_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tier-2 commands require an API key."""
    monkeypatch.setenv("APIOME_API_KEY", "test-key")
    monkeypatch.setenv("APIOME_BASE_URL", _BASE)
    monkeypatch.setenv("APIOME_TENANT_ID", "acme-corp")


def _mock_scope(httpx_mock: object) -> None:
    """Answer the project and version lookups of ``--project pets-flows --version 1.0.0``."""
    httpx_mock.add_response(
        url=f"{_BASE}/v1/projects/acme-corp/by-slug/pets-flows",
        json={"id": _PROJECT_ID, "name": "Pets", "slug": "pets-flows"},
    )
    httpx_mock.add_response(
        url=f"{_BASE}/v1/versions/acme-corp/{_PROJECT_ID}/by-version/1.0.0",
        json={"id": _VERSION_ID, "project_id": _PROJECT_ID, "version": "1.0.0", "slug": "1.0.0"},
    )


def _ran(outcome: str = "passed") -> dict:
    """An executed ``ArazzoWorkflowRunResponse`` (its ``run`` is set by the tests)."""
    return {
        "ok": True,
        "version_id": _VERSION_ID,
        "workflow_id": "adoptPet",
        "digest": "sha256:" + "a" * 64,
        "report": {
            "workflow_id": "adoptPet",
            "outcome": outcome,
            "target": {"slug": "pets-mock", "environment": "mock", "base_url": "http://mock.test/pets"},
            "steps": [],
            "not_reached": [],
            "outputs": {},
            "output_errors": [],
            "counts": {"steps": 2, "executed": 2, "passed": 2, "failed": 0, "errored": 0},
        },
        "run": None,
        "refusals": [],
        "fixture_findings": [],
        "created": True,
    }


def _refused(code: str) -> dict:
    """A refused ``ArazzoWorkflowRunResponse``: nothing was sent."""
    return {
        "ok": False,
        "version_id": _VERSION_ID,
        "workflow_id": "adoptPet",
        "refusals": [{"code": code, "message": f"refused: {code}", "step_id": "createPet"}],
        "fixture_findings": [],
        "error": {"code": code, "message": "refused"},
    }


def _evidence(*statuses: int | None) -> dict:
    """The evidence of a findPets → getPet run whose steps answered ``statuses``."""
    paths = [("findPets", "/pets"), ("getPet", "/pets/7")]
    return {
        "id": "run-1",
        "source": {"artifact_kind": "arazzo_workflow", "version_id": _VERSION_ID, "workflow_id": "adoptPet"},
        "operations": [
            {
                "sequence": index,
                "case_id": step_id,
                "operation_name": step_id,
                "http_method": "GET",
                "http_path": path,
                "actual_status": status,
            }
            for index, ((step_id, path), status) in enumerate(zip(paths, statuses, strict=False))
        ],
    }


def _ran_with(*statuses: int | None, outcome: str = "passed") -> dict:
    payload = _ran(outcome)
    payload["run"] = _evidence(*statuses)
    return payload


def test_save_trace_writes_the_runs_steps(httpx_mock: object, tmp_path: Path) -> None:
    _mock_scope(httpx_mock)
    httpx_mock.add_response(url=_RUN_URL, method="POST", json=_ran_with(200, 200))
    out = tmp_path / "adopt.trace.json"

    result = runner.invoke(
        app, ["arazzo", "run", "adoptPet", *_SCOPE, "--target", "pets-mock", "--save-trace", str(out)]
    )

    assert result.exit_code == EXIT_SUCCESS, result.output
    assert json.loads(out.read_text(encoding="utf-8")) == {
        "format": "apiome.contract.trace/v1",
        "workflow": {"id": "adoptPet", "revision": f"project/pets-flows/{_VERSION_ID}"},
        "inputs": {},
        "recorded": "status",
        "steps": [
            {"stepId": "findPets", "request": {"method": "GET", "path": "/pets"}, "response": {"status": 200}},
            {"stepId": "getPet", "request": {"method": "GET", "path": "/pets/7"}, "response": {"status": 200}},
        ],
    }
    assert f"saved to {out}" in result.stderr and "2 call(s)" in result.stderr


def test_save_trace_keeps_a_failed_run_and_its_exit_code(httpx_mock: object, tmp_path: Path) -> None:
    _mock_scope(httpx_mock)
    httpx_mock.add_response(url=_RUN_URL, method="POST", json=_ran_with(200, None, outcome="errored"))
    out = tmp_path / "trace.json"

    result = runner.invoke(
        app, ["arazzo", "run", "adoptPet", *_SCOPE, "--target", "pets-mock", "--save-trace", str(out)]
    )

    assert result.exit_code == EXIT_ARAZZO_RUN_FAILED
    assert [step["stepId"] for step in json.loads(out.read_text(encoding="utf-8"))["steps"]] == ["findPets"]
    assert "Left out (no response): getPet" in result.stderr


def test_save_trace_keeps_stdout_json_clean(httpx_mock: object, tmp_path: Path) -> None:
    _mock_scope(httpx_mock)
    payload = _ran_with(200, 200)
    httpx_mock.add_response(url=_RUN_URL, method="POST", json=payload)
    out = tmp_path / "trace.json"

    result = runner.invoke(
        app,
        ["--json", "arazzo", "run", "adoptPet", *_SCOPE, "--target", "pets-mock", "--save-trace", str(out)],
    )

    assert result.exit_code == EXIT_SUCCESS
    assert json.loads(result.stdout) == payload and out.exists()


def test_a_refused_run_writes_no_trace(httpx_mock: object, tmp_path: Path) -> None:
    _mock_scope(httpx_mock)
    httpx_mock.add_response(url=_RUN_URL, method="POST", json=_refused("mutating-method-blocked"))
    out = tmp_path / "trace.json"

    result = runner.invoke(
        app, ["arazzo", "run", "adoptPet", *_SCOPE, "--target", "pets-mock", "--save-trace", str(out)]
    )

    assert result.exit_code == EXIT_POLICY_BLOCKED
    assert not out.exists() and "No trace saved" in result.stderr


def test_an_unwritable_trace_file_is_a_usage_error(httpx_mock: object, tmp_path: Path) -> None:
    _mock_scope(httpx_mock)
    httpx_mock.add_response(url=_RUN_URL, method="POST", json=_ran_with(200, 200))
    out = tmp_path / "missing" / "trace.json"

    result = runner.invoke(
        app, ["arazzo", "run", "adoptPet", *_SCOPE, "--target", "pets-mock", "--save-trace", str(out)]
    )

    assert result.exit_code == EXIT_USAGE and "--save-trace: cannot write" in result.stderr


def test_a_catalog_run_names_the_catalog_revision(httpx_mock: object, tmp_path: Path) -> None:
    httpx_mock.add_response(
        url=f"{_BASE}/v1/workflows/acme-corp/catalog/{_ITEM_ID}",
        json={"version_id": _VERSION_ID, "project_id": _ITEM_ID, "workflows": []},
    )
    httpx_mock.add_response(url=_RUN_URL, method="POST", json=_ran_with(200, 200))
    out = tmp_path / "trace.json"

    result = runner.invoke(
        app,
        ["arazzo", "run", "adoptPet", "--catalog", _ITEM_ID, "--target", "pets-mock", "--save-trace", str(out)],
    )

    assert result.exit_code == EXIT_SUCCESS, result.output
    workflow = json.loads(out.read_text(encoding="utf-8"))["workflow"]
    assert workflow == {"id": "adoptPet", "revision": f"catalog/{_ITEM_ID}/{_VERSION_ID}"}


def test_save_trace_refuses_a_response_without_evidence(tmp_path: Path) -> None:
    with pytest.raises(WorkflowRunTraceError, match="did not execute"):
        save_trace({"ok": True, "run": None}, tmp_path / "t.json", revision=None)
    assert not (tmp_path / "t.json").exists()


def test_the_help_names_the_flag() -> None:
    result = runner.invoke(app, ["arazzo", "run", "--help"])
    assert "--save-trace" in result.stdout
