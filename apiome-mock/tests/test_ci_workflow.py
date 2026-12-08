"""RMK-42 (#7766): the apiome-mock workflow tests what ships, before the merge.

Before #7766 ``.github/workflows/apiome-mock.yml``:

* ran the tests on Python 3.11 while the image ships 3.12;
* built the image only after a merge, and pushed it without running ``selftest``;
* pushed ``:latest`` and ``:<version>`` from develop as well as main, overwriting version tags;
* installed ``uv`` at ``version: "latest"`` onto base images named by mutable tags;
* installed a stale ``uv.lock`` with ``--frozen``, which cannot notice that it is stale;
* started a Postgres that one ``SELECT 1`` used, so every real-database test skipped.

These tests read the workflow, the Dockerfile and the lock, and run the workflow's shell, so none of
that can come back unnoticed.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
MOCK_ROOT = REPO_ROOT / "apiome-mock"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "apiome-mock.yml"
PUSH_SCRIPT = REPO_ROOT / ".github" / "scripts" / "push-immutable-tags.sh"
DOCKERFILE = MOCK_ROOT / "Dockerfile"
SHA = "0123456789abcdef0123456789abcdef01234567"

needs_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")


def _workflow() -> dict[str, Any]:
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _step(job: str, name: str) -> dict[str, Any]:
    for step in _workflow()["jobs"][job]["steps"]:
        if step.get("name") == name:
            return step
    raise AssertionError(f"no step named {name!r} in job {job!r}")


def _step_index(job: str, text: str) -> int:
    """The index of the first step of ``job`` whose script contains ``text``."""
    for index, step in enumerate(_workflow()["jobs"][job]["steps"]):
        if text in str(step.get("run", "")):
            return index
    raise AssertionError(f"no step running {text!r} in job {job!r}")


def _project(directory: str) -> dict[str, Any]:
    return tomllib.loads((REPO_ROOT / directory / "pyproject.toml").read_text(encoding="utf-8"))["project"]


# ==================================================================================================
# The test job
# ==================================================================================================
def test_the_tests_run_on_the_images_python_and_the_floor() -> None:
    shipped = re.findall(r"^FROM python:(\d+\.\d+)", DOCKERFILE.read_text(encoding="utf-8"), re.M)
    floor = _project("apiome-mock")["requires-python"].removeprefix(">=")
    legs = {str(v) for v in _workflow()["jobs"]["test"]["strategy"]["matrix"]["python"]}
    assert shipped and {*shipped, floor} <= legs
    assert _step("test", "Install uv")["with"]["python-version"] == "${{ matrix.python }}"


def test_the_database_is_migrated_and_required_before_pytest() -> None:
    assert str(_workflow()["jobs"]["test"]["env"]["APIOME_MOCK_DB_TESTS_REQUIRED"]) == "1"
    order = [
        _step_index("test", "start-pgvector-ci.sh"),
        _step_index("test", 'echo "APIOME_MOCK_TEST_DATABASE_URL='),
        _step_index("test", "apiome-db/dist/cli.js migrate"),
        _step_index("test", 'test -n "${APIOME_MOCK_TEST_DATABASE_URL:-}"'),
        _step_index("test", "uv run pytest"),
    ]
    assert order == sorted(order)


def test_every_test_that_reads_the_database_url_is_marked_as_required() -> None:
    """An unmarked database test would skip in CI without failing the job."""
    unmarked = [
        path.name
        for path in sorted((MOCK_ROOT / "tests").glob("test_*.py"))
        if path != Path(__file__).resolve()
        and 'environ.get("APIOME_MOCK_TEST_DATABASE_URL")' in (text := path.read_text(encoding="utf-8"))
        and "pytest.mark.requires_database" not in text
    ]
    assert unmarked == []


# ==================================================================================================
# The lock
# ==================================================================================================
def test_the_workflow_checks_the_lock_before_installing_it() -> None:
    assert _step_index("test", "uv lock --check") < _step_index("test", "uv sync --frozen")


@pytest.mark.parametrize("package", ["apiome-mock", "apiome-mcp", "apiome-rest"])
def test_the_lock_has_every_dependency_of_the_local_packages(package: str) -> None:
    lock = tomllib.loads((MOCK_ROOT / "uv.lock").read_text(encoding="utf-8"))
    locked = next(p for p in lock["package"] if p["name"] == package)
    declared = {re.split(r"[\s\[<>=!~;]", spec, maxsplit=1)[0].lower() for spec in _project(package)["dependencies"]}
    assert declared - {dep["name"] for dep in locked["dependencies"]} == set()


# ==================================================================================================
# Pins
# ==================================================================================================
def test_every_external_image_is_pinned_by_digest() -> None:
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    stages: set[str] = set()
    images = re.findall(r"^FROM (\S+)(?: AS (\S+))?", dockerfile, re.M)
    assert images
    for image, stage in images:
        assert re.search(r"@sha256:[0-9a-f]{64}$", image), image
        stages.add(stage)
    for source in re.findall(r"--from=(\S+)", dockerfile):
        assert source in stages, f"--from={source} is not a pinned stage"


def test_uv_is_pinned_and_the_same_in_ci_and_in_the_image() -> None:
    ci = str(_step("test", "Install uv")["with"]["version"])
    image = re.search(r"^FROM ghcr\.io/astral-sh/uv:(\d+\.\d+\.\d+)@", DOCKERFILE.read_text(encoding="utf-8"), re.M)
    assert image and ci == image.group(1)


# ==================================================================================================
# The image job
# ==================================================================================================
def test_the_image_is_built_and_self_tested_on_pull_requests() -> None:
    workflow = _workflow()
    # PyYAML reads the bare key `on` as the boolean True.
    assert "pull_request" in workflow.get("on", workflow.get(True))
    assert "if" not in workflow["jobs"]["image"], "the image job must run on pull requests too"
    build = _step("image", "Build Docker image")["with"]
    assert build["file"] == "apiome-mock/Dockerfile" and build["push"] is False
    assert _step("image", "Self-test the image")["run"].endswith('"$SELFTEST_IMAGE" selftest')
    assert _step_index("image", "selftest") < _step_index("image", "push-immutable-tags.sh")
    for name in ("Log in to Docker registry", "Push Docker image"):
        assert _step("image", name)["if"] == "steps.tags.outputs.publish == 'true'"


def _image_tags(event: str, ref: str, tmp_path: Path) -> tuple[str, str, list[str]]:
    """Run the workflow's "Image tags" step; return (publish, release tag, other tags)."""
    step = _step("image", "Image tags")
    output = tmp_path / "output"
    output.unlink(missing_ok=True)
    env = {
        "PATH": os.environ.get("PATH", ""),
        "GITHUB_EVENT_NAME": event,
        "GITHUB_REF": ref,
        "GITHUB_SHA": SHA,
        "GITHUB_OUTPUT": str(output),
        "DOCKER_REGISTRY": "registry.example",
        "IMAGE_NAME": "apiome-mock",
    }
    subprocess.run(
        ["bash", "-c", step["run"]], cwd=REPO_ROOT / step["working-directory"], env=env, check=True, capture_output=True
    )
    text = output.read_text(encoding="utf-8")
    publish = re.search(r"^publish=(\w+)$", text, re.M)
    release = re.search(r"^release=(.*)$", text, re.M)
    block = re.search(r"^tags<<EOF\n(.*?)^EOF$", text, re.M | re.S)
    assert publish and release and block
    return publish.group(1), release.group(1), [line for line in block.group(1).splitlines() if line]


@needs_bash
def test_only_main_publishes_latest_and_the_version(tmp_path: Path) -> None:
    version = _project("apiome-mock")["version"]
    repo = "registry.example/apiome-mock"

    assert _image_tags("push", "refs/heads/main", tmp_path) == (
        "true",
        f"{repo}:{version}",
        [f"{repo}:latest", f"{repo}:{SHA}"],
    )
    assert _image_tags("push", "refs/heads/develop", tmp_path) == (
        "true",
        "",
        [f"{repo}:develop", f"{repo}:{version}-dev.{SHA[:12]}", f"{repo}:{SHA}"],
    )
    assert _image_tags("pull_request", "refs/pull/1/merge", tmp_path) == ("false", "", [])


# ==================================================================================================
# Version tags are immutable
# ==================================================================================================
def _push(tmp_path: Path, inspect: str, *refs: str) -> tuple[int, list[str]]:
    """Run the push script against a fake ``docker``; return (exit code, pushed refs).

    Args:
        tmp_path: Scratch directory for the fake and its log.
        inspect: Shell run by the fake for ``docker manifest inspect``.
        refs: The script's arguments.
    """
    log = tmp_path / "pushed"
    log.unlink(missing_ok=True)
    fake = tmp_path / "docker"
    fake.write_text(f'#!/usr/bin/env bash\nif [ "$1" = manifest ]; then {inspect}; fi\necho "$2" >> "{log}"\n')
    fake.chmod(0o755)
    env = {"PATH": f"{tmp_path}{os.pathsep}{os.environ.get('PATH', '')}"}
    result = subprocess.run(["bash", str(PUSH_SCRIPT), *refs], env=env, capture_output=True)
    return result.returncode, log.read_text().split() if log.exists() else []


@needs_bash
def test_a_new_version_tag_is_pushed(tmp_path: Path) -> None:
    absent = 'echo "no such manifest: r/m:1.0.0" >&2; exit 1'
    assert _push(tmp_path, absent, "r/m:1.0.0", "r/m:latest") == (0, ["r/m:1.0.0", "r/m:latest"])


@needs_bash
def test_a_published_version_tag_is_never_overwritten(tmp_path: Path) -> None:
    assert _push(tmp_path, "exit 0", "r/m:1.0.0", "r/m:latest") == (0, ["r/m:latest"])
    assert _push(tmp_path, "exit 0", "r/m:1.0.0") == (0, [])


@needs_bash
def test_an_unreachable_registry_pushes_nothing(tmp_path: Path) -> None:
    refused = 'echo "unauthorized: authentication required" >&2; exit 1'
    code, pushed = _push(tmp_path, refused, "r/m:1.0.0", "r/m:latest")
    assert code != 0 and pushed == []


@needs_bash
def test_without_a_version_tag_the_moving_tags_are_pushed(tmp_path: Path) -> None:
    assert _push(tmp_path, "exit 1", "", "r/m:develop") == (0, ["r/m:develop"])


def test_the_push_script_is_executable() -> None:
    assert os.access(PUSH_SCRIPT, os.X_OK)


# ==================================================================================================
# run.sh
# ==================================================================================================
@needs_bash
@pytest.mark.parametrize(
    ("env_file", "expected"),
    [("OTHER=1\n", "unset"), ('DATABASE_URL="postgresql://db/dev"\n', "postgresql://db/dev")],
)
def test_run_sh_starts_with_or_without_a_database_url_in_the_rest_env(
    tmp_path: Path, env_file: str, expected: str
) -> None:
    """An apiome-rest/.env without DATABASE_URL used to end the script silently with status 1."""
    mock = tmp_path / "apiome-mock"
    mock.mkdir()
    shutil.copy(MOCK_ROOT / "run.sh", mock / "run.sh")
    (tmp_path / "apiome-rest").mkdir()
    (tmp_path / "apiome-rest" / ".env").write_text(env_file)
    fake = tmp_path / "uv"
    fake.write_text('#!/usr/bin/env bash\necho "${APIOME_MOCK_DATABASE_URL:-unset}"\n')
    fake.chmod(0o755)

    env = {"PATH": f"{tmp_path}{os.pathsep}{os.environ.get('PATH', '')}"}
    result = subprocess.run(["bash", str(mock / "run.sh")], env=env, capture_output=True, text=True)

    assert (result.returncode, result.stdout.strip()) == (0, expected)
