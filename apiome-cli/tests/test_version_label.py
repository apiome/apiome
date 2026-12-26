"""``apiome --version`` tells a non-release build apart by its commit (#7675)."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

import apiome_cli
from apiome_cli.main import app


@pytest.mark.parametrize(
    "commit,suffix",
    [("", ""), ("0123456789abcdef0123456789abcdef01234567", " (commit 0123456789ab)")],
    ids=["release", "non-release"],
)
def test_version_output(monkeypatch: pytest.MonkeyPatch, commit: str, suffix: str) -> None:
    monkeypatch.setattr(apiome_cli, "COMMIT", commit)

    result = CliRunner().invoke(app, ["--version"])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == f"apiome {apiome_cli.__version__}{suffix}"
