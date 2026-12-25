"""RCM-31 (#7662): the apiome-mcp workflow tests what ships, on a real database, before the merge.

Before #7662 ``.github/workflows/apiome-mcp.yml``:

* started an unmigrated ``postgres:16`` and never set ``APIOME_MCP_TEST_DATABASE_URL``, so every
  real-database test skipped;
* ran the tests on Python 3.11 while the image ships 3.12;
* built the image only on a push to main / develop, so a broken Dockerfile surfaced after the merge;
* pushed ``:latest`` and ``:<version>`` from develop as well as main;
* installed ``uv`` at ``version: "latest"``.

These tests read the workflow (and run its tag step) so none of that can come back unnoticed.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "apiome-mcp.yml"
START_POSTGRES = REPO_ROOT / ".github" / "scripts" / "start-pgvector-ci.sh"
DOCKERFILE = REPO_ROOT / "apiome-mcp" / "Dockerfile"
PYPROJECT = REPO_ROOT / "apiome-mcp" / "pyproject.toml"


@pytest.fixture(scope="module")
def workflow() -> dict[str, Any]:
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _triggers(workflow: dict[str, Any]) -> dict[str, Any]:
    # PyYAML reads the bare key `on` as the boolean True.
    triggers = workflow.get("on", workflow.get(True))
    assert isinstance(triggers, dict)
    return triggers


def _step(job: dict[str, Any], name: str) -> dict[str, Any]:
    for step in job["steps"]:
        if step.get("name") == name:
            return step
    raise AssertionError(f"no step named {name!r}")


def _step_index(job: dict[str, Any], predicate: Any) -> int:
    for index, step in enumerate(job["steps"]):
        if predicate(step):
            return index
    raise AssertionError("no matching step")


def _runs(step: dict[str, Any]) -> str:
    return str(step.get("run", ""))


# ==================================================================================================
# The test job's database
# ==================================================================================================
def test_test_job_uses_pgvector_not_bare_postgres(workflow: dict[str, Any]) -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    # The old `docker run … postgres:16` image argument (a comment may still name it).
    assert not re.search(r"(?m)^\s*postgres:16\b", text)
    start = _step(workflow["jobs"]["test"], "Start PostgreSQL (pgvector) on a random free port")
    assert ".github/scripts/start-pgvector-ci.sh" in _runs(start)
    assert "pgvector/pgvector:pg16" in START_POSTGRES.read_text(encoding="utf-8")
    assert os.access(START_POSTGRES, os.X_OK), "start-pgvector-ci.sh must be executable"


def test_test_job_migrates_and_requires_the_database_before_pytest(workflow: dict[str, Any]) -> None:
    job = workflow["jobs"]["test"]
    assert str(job["env"]["APIOME_MCP_DB_TESTS_REQUIRED"]) == "1"
    exported = _step_index(job, lambda s: "APIOME_MCP_TEST_DATABASE_URL=" in _runs(s) and "GITHUB_ENV" in _runs(s))
    migrate = _step_index(job, lambda s: "apiome-db/dist/cli.js migrate" in _runs(s))
    guard = _step_index(job, lambda s: 'test -n "${APIOME_MCP_TEST_DATABASE_URL:-}"' in _runs(s))
    pytest_step = _step_index(job, lambda s: _runs(s).strip() == "uv run pytest")
    assert exported < migrate < guard < pytest_step
    assert "$APIOME_MCP_TEST_DATABASE_URL" in _runs(job["steps"][migrate])


# ==================================================================================================
# The converter sandbox (REL-14, #8104)
# ==================================================================================================
def test_test_job_checks_the_converter_sandbox_first(workflow: dict[str, Any]) -> None:
    job = workflow["jobs"]["test"]
    check = _step_index(job, lambda s: "toolchain_launcher.py --check" in _runs(s))
    assert check < _step_index(job, lambda s: "start-pgvector-ci.sh" in _runs(s))
    step = job["steps"][check]
    assert "if" not in step and "continue-on-error" not in step
    script = re.search(r"(\S+toolchain_launcher\.py)", _runs(step))
    assert script and (REPO_ROOT / script.group(1)).is_file()


# ==================================================================================================
# Python versions and uv
# ==================================================================================================
def test_test_job_runs_the_images_python_and_the_floor(workflow: dict[str, Any]) -> None:
    shipped = re.search(r"^FROM python:(\d+\.\d+)", DOCKERFILE.read_text(encoding="utf-8"), re.M)
    floor = re.search(r'^requires-python = ">=(\d+\.\d+)"', PYPROJECT.read_text(encoding="utf-8"), re.M)
    assert shipped and floor
    legs = {str(v) for v in workflow["jobs"]["test"]["strategy"]["matrix"]["python"]}
    assert {shipped.group(1), floor.group(1)} <= legs
    uv = _step(workflow["jobs"]["test"], "Install uv")
    assert uv["with"]["python-version"] == "${{ matrix.python }}"


def test_uv_is_pinned(workflow: dict[str, Any]) -> None:
    uses = [s for job in workflow["jobs"].values() for s in job["steps"] if "setup-uv" in str(s.get("uses", ""))]
    assert uses
    for step in uses:
        assert re.fullmatch(r"\d+\.\d+\.\d+", str(step.get("with", {}).get("version", ""))), step


# ==================================================================================================
# The image
# ==================================================================================================
def test_image_is_built_and_smoke_tested_on_pull_requests(workflow: dict[str, Any]) -> None:
    assert "pull_request" in _triggers(workflow)
    job = workflow["jobs"]["image"]
    assert "if" not in job, "the image job must run on pull requests too"
    build = _step(job, "Build Docker image")
    assert build["with"]["file"] == "apiome-mcp/Dockerfile"
    assert build["with"]["push"] is False
    smoke = _runs(_step(job, "Smoke test (initialize + tools/list)"))
    assert "python - check" in smoke and "apiome-mcp/scripts/image_smoke.py" in smoke
    seed = _runs(_step(job, "Seed an MCP API key with the image"))
    assert "python - seed" in seed
    migrate = _step_index(job, lambda s: "apiome-db/dist/cli.js migrate" in _runs(s))
    assert migrate < _step_index(job, lambda s: s.get("name") == "Seed an MCP API key with the image")


def test_image_is_published_only_from_main_or_develop(workflow: dict[str, Any]) -> None:
    job = workflow["jobs"]["image"]
    for name in ("Log in to Docker registry", "Push Docker image"):
        assert _step(job, name)["if"] == "steps.tags.outputs.publish == 'true'"


def _image_tags(event: str, ref: str, tmp_path: Path) -> tuple[str, list[str]]:
    """Run the workflow's "Image tags" step for an event and ref; return (publish, tags)."""
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    step = _step(workflow["jobs"]["image"], "Image tags")
    output = tmp_path / f"output-{event}-{ref.replace('/', '-')}"
    env = {
        "PATH": os.environ.get("PATH", ""),
        "GITHUB_EVENT_NAME": event,
        "GITHUB_REF": ref,
        "GITHUB_SHA": "0123456789abcdef0123456789abcdef01234567",
        "GITHUB_OUTPUT": str(output),
        "DOCKER_REGISTRY": "registry.example",
        "IMAGE_NAME": "apiome-mcp",
    }
    subprocess.run(
        ["bash", "-c", step["run"]], cwd=REPO_ROOT / step["working-directory"], env=env, check=True, capture_output=True
    )
    text = output.read_text(encoding="utf-8")
    publish = re.search(r"^publish=(\w+)$", text, re.M)
    block = re.search(r"^tags<<EOF\n(.*?)^EOF$", text, re.M | re.S)
    assert publish and block
    return publish.group(1), [line for line in block.group(1).splitlines() if line]


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_image_tags_main_develop_and_pull_requests(tmp_path: Path) -> None:
    version = re.search(r'^version = "([^"]+)"', PYPROJECT.read_text(encoding="utf-8"), re.M)
    assert version
    v, sha, repo = version.group(1), "0123456789abcdef0123456789abcdef01234567", "registry.example/apiome-mcp"

    assert _image_tags("push", "refs/heads/main", tmp_path) == (
        "true",
        [f"{repo}:{v}", f"{repo}:latest", f"{repo}:{sha}"],
    )
    # develop never moves `latest` or the release version tag.
    assert _image_tags("push", "refs/heads/develop", tmp_path) == (
        "true",
        [f"{repo}:develop", f"{repo}:{v}-dev.{sha[:12]}", f"{repo}:{sha}"],
    )
    assert _image_tags("pull_request", "refs/pull/1/merge", tmp_path) == ("false", [])
    assert _image_tags("push", "refs/heads/feature", tmp_path) == ("false", [])
