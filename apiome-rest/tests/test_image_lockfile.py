"""The Docker image installs the Python versions the tests run against (REL-3, #8083).

Tests and CI install from ``uv.lock`` (``uv sync``). The image used to install a second list,
``requirements.txt``, which drifted: it shipped ``pyjwt`` 2.8.0 while the tests ran 2.10.1. The image
now installs ``uv.lock`` itself, so these checks keep a second list from coming back.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_DOCKERFILE = (_ROOT / "Dockerfile").read_text()


def _instructions(dockerfile: str) -> list[str]:
    """The Dockerfile's instructions, comment lines dropped and continuation lines joined.

    Args:
        dockerfile: The Dockerfile's text.

    Returns:
        One string per instruction (``RUN …``, ``COPY …``), in file order.
    """
    lines = [line for line in dockerfile.splitlines() if not line.lstrip().startswith("#")]
    return [part.strip() for part in re.split(r"(?<!\\)\n", "\n".join(lines)) if part.strip()]


def _joined(instructions: list[str]) -> list[str]:
    """Each instruction with its backslash-newline continuations folded into one line."""
    return [re.sub(r"\\\n\s*", " ", text) for text in instructions]


_RUNS = [step for step in _joined(_instructions(_DOCKERFILE)) if step.startswith("RUN ")]
_COPIES = [step for step in _joined(_instructions(_DOCKERFILE)) if step.startswith("COPY ")]


def test_there_is_no_second_list_of_versions() -> None:
    assert not (_ROOT / "requirements.txt").exists(), (
        "apiome-rest/requirements.txt is back: the image installs uv.lock, so a second list only drifts"
    )


def test_image_copies_the_lockfile_and_syncs_it_locked() -> None:
    assert any("uv.lock" in step for step in _COPIES), "the Dockerfile must COPY apiome-rest/uv.lock"
    syncs = [step for step in _RUNS if "uv sync" in step]
    assert syncs, "the Dockerfile must install the Python dependencies with `uv sync`"
    for step in syncs:
        assert "--locked" in step, f"`uv sync` must install uv.lock and fail when it is stale: {step}"
        assert "--no-dev" in step, f"the image must not ship the dev dependency group: {step}"


def test_image_runs_no_pip_install() -> None:
    """``pip install`` of a Python package would add a version uv.lock does not name."""
    offenders = [step for step in _RUNS if re.search(r"\bpip3? install\b", step)]
    assert not offenders, f"install Python packages from uv.lock, not with pip: {offenders}"


def test_runtime_puts_the_locked_virtualenv_first_on_path() -> None:
    assert "COPY --from=pydeps /app/.venv /app/.venv" in _DOCKERFILE
    path = re.search(r"(?<![A-Z_])PATH=([^\s\\]+)", _DOCKERFILE)
    assert path, "the runtime stage must set PATH"
    assert path.group(1).startswith("/app/.venv/bin:"), path.group(1)


def test_runtime_has_the_file_that_names_the_release() -> None:
    """The project is not installed in the image: ``apiome_build_info`` reads its version from this file."""
    runtime = _joined(_instructions(_DOCKERFILE[_DOCKERFILE.rindex("\nFROM ") :]))
    assert "COPY apiome-rest/pyproject.toml /app/pyproject.toml" in runtime


def test_lockfile_names_the_project_version() -> None:
    """``uv sync --locked`` fails the image build on a lockfile older than ``pyproject.toml``."""
    version = tomllib.loads((_ROOT / "pyproject.toml").read_text())["project"]["version"]
    lock = tomllib.loads((_ROOT / "uv.lock").read_text())
    locked = next(pkg for pkg in lock["package"] if pkg["name"] == "apiome-rest")
    assert locked["version"] == version, "run `uv lock` in apiome-rest"
