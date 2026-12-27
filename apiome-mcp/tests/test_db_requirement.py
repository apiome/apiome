"""RCM-31 (#7662): ``APIOME_MCP_DB_TESTS_REQUIRED=1`` fails, not skips, ``requires_database`` tests."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

import test_spec_tools_db
from db_requirement import DB_TESTS_REQUIRED_ENV, REQUIRES_DATABASE_MARKER, db_tests_required, skip_must_fail

TESTS_DIR = Path(__file__).resolve().parent


class _Item:
    def __init__(self, *markers: str) -> None:
        self._markers = set(markers)

    def get_closest_marker(self, name: str) -> Any:
        return object() if name in self._markers else None


@pytest.mark.parametrize(
    ("value", "expected"), [("1", True), (" 1 ", True), ("", False), ("0", False), ("true", False)]
)
def test_db_tests_required_reads_the_flag(value: str, expected: bool) -> None:
    assert db_tests_required({DB_TESTS_REQUIRED_ENV: value}) is expected
    assert db_tests_required({}) is False


def test_only_marked_tests_must_not_skip() -> None:
    required = {DB_TESTS_REQUIRED_ENV: "1"}
    assert skip_must_fail(_Item(REQUIRES_DATABASE_MARKER), required)
    assert not skip_must_fail(_Item(), required)
    assert not skip_must_fail(_Item(REQUIRES_DATABASE_MARKER), {})


def test_the_real_database_tests_are_marked() -> None:
    marks = test_spec_tools_db.pytestmark
    assert any(m.name == REQUIRES_DATABASE_MARKER for m in marks)


_SAMPLE = textwrap.dedent(
    """
    import pytest

    @pytest.mark.requires_database
    @pytest.mark.skipif(True, reason="no database")
    def test_needs_db():
        pass

    @pytest.mark.skipif(True, reason="unrelated")
    def test_other_skip():
        pass
    """
)


def _run_sample(tmp_path: Path, required: str | None) -> subprocess.CompletedProcess[str]:
    (tmp_path / "test_sample.py").write_text(_SAMPLE, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != DB_TESTS_REQUIRED_ENV}
    if required is not None:
        env[DB_TESTS_REQUIRED_ENV] = required
    env["PYTHONPATH"] = os.pathsep.join([str(TESTS_DIR), env.get("PYTHONPATH", "")])
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "db_requirement",
            "-p",
            "no:cacheprovider",
            "-o",
            "markers=requires_database: test",
            "-rA",
            "-W",  # plugins' own deprecation warnings would change the summary line
            "ignore",
            "--rootdir",
            str(tmp_path),
            "-c",
            os.devnull,
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )


def test_a_required_database_test_that_skips_fails_the_run(tmp_path: Path) -> None:
    result = _run_sample(tmp_path, "1")
    assert result.returncode != 0, result.stdout
    assert "test_needs_db" in result.stdout and "was skipped (no database)" in result.stdout
    assert "1 skipped, 1 error" in result.stdout  # the unmarked skip stays a skip


def test_without_the_flag_both_skip(tmp_path: Path) -> None:
    result = _run_sample(tmp_path, None)
    assert result.returncode == 0, result.stdout
    assert "2 skipped" in result.stdout
