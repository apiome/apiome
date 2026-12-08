"""RMK-42 (#7766): with ``APIOME_MOCK_DB_TESTS_REQUIRED=1`` a skipped database test fails the run."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent

_SAMPLE = """
import pytest

@pytest.mark.requires_database
@pytest.mark.skipif(True, reason="no database")
def test_needs_database():
    pass

@pytest.mark.skip(reason="unrelated")
def test_other_skip():
    pass
"""


@pytest.mark.parametrize(
    ("required", "exit_code", "summary"), [("1", 1, ("1 error", "1 skipped")), ("", 0, ("2 skipped",))]
)
def test_a_required_database_test_cannot_skip(
    tmp_path: Path, required: str, exit_code: int, summary: tuple[str, ...]
) -> None:
    (tmp_path / "test_sample.py").write_text(_SAMPLE)
    env = {**os.environ, "PYTHONPATH": str(TESTS_DIR), "APIOME_MOCK_DB_TESTS_REQUIRED": required}
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "db_requirement", "-p", "no:cacheprovider", "test_sample.py"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert run.returncode == exit_code, run.stdout
    assert all(count in run.stdout for count in summary), run.stdout
