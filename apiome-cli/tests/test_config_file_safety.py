"""Credentials file safety: 0600/0700, atomic replace, unknown keys kept (#7667)."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest
from typer.testing import CliRunner

from apiome_cli.config import merge_config_text, read_user_config_file, write_user_config_file
from apiome_cli.main import app
from apiome_cli.secret_input import read_secret_file
import typer

runner = CliRunner()


@pytest.fixture
def cfg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the CLI at an isolated config file."""
    from apiome_cli import config as config_module

    path = tmp_path / "apiome" / "config.toml"
    monkeypatch.setattr(config_module, "user_config_path", lambda: path)
    return path


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_new_file_is_0600_and_dir_0700(tmp_path: Path) -> None:
    path = tmp_path / "apiome" / "config.toml"
    write_user_config_file({"api_key": "secret"}, path=path)
    assert _mode(path) == 0o600
    assert _mode(path.parent) == 0o700
    assert not list(path.parent.glob(".*.tmp"))


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_wide_file_is_tightened_and_warned(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "config.toml"
    path.write_text('api_key = "old"\n')
    path.chmod(0o644)
    write_user_config_file({"api_key": "new"}, path=path)
    assert _mode(path) == 0o600
    assert "0644" in capsys.readouterr().err
    write_user_config_file({"api_key": "newer"}, path=path)
    assert capsys.readouterr().err == ""  # warned once


def test_unknown_keys_sections_and_comments_survive(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        '# mine\nbase_url = "http://a"\nextra = 1\n\n[browse]\nurl = "http://b"\n\n[other]\nx = "y"\n'
    )
    stored = read_user_config_file(path)
    stored["api_key"] = "k"
    stored["base_url"] = "http://c"
    write_user_config_file(stored, path=path)
    text = path.read_text()
    assert "# mine" in text and "extra = 1" in text and "[other]" in text and 'x = "y"' in text
    assert 'url = "http://b"' in text
    assert 'base_url = "http://c"' in text
    assert text.index('api_key = "k"') < text.index("[browse]")
    stored.pop("api_key")
    write_user_config_file(stored, path=path)
    assert "api_key" not in path.read_text()


def test_apiome_table_key_is_updated_in_place() -> None:
    out = merge_config_text('[apiome]\napi_key = "a"\n', {"api_key": "b"})
    assert out == '[apiome]\napi_key = "b"\n'


def test_empty_result_removes_file(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    write_user_config_file({"api_key": "k"}, path=path)
    write_user_config_file({}, path=path)
    assert not path.exists()


def test_failed_write_keeps_old_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "config.toml"
    path.write_text('api_key = "old"\n')

    def boom(*_a: object, **_k: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        write_user_config_file({"api_key": "new"}, path=path)
    assert path.read_text() == 'api_key = "old"\n'
    assert not list(tmp_path.glob(".*.tmp"))


def test_config_set_from_stdin_and_file(cfg: Path, tmp_path: Path) -> None:
    result = runner.invoke(app, ["config", "set", "api-key", "--from-file", "-"], input="abc123\n")
    assert result.exit_code == 0, result.output
    assert read_user_config_file()["api_key"] == "abc123"
    keyfile = tmp_path / "key.txt"
    keyfile.write_text("fromfile\n")
    result = runner.invoke(app, ["config", "set", "api-key", "--from-file", str(keyfile)])
    assert result.exit_code == 0
    assert read_user_config_file()["api_key"] == "fromfile"


def test_config_set_needs_a_value(cfg: Path) -> None:
    assert runner.invoke(app, ["config", "set", "api-key"]).exit_code != 0
    assert runner.invoke(app, ["config", "set", "api-key", "x", "--from-file", "-"], input="y").exit_code != 0


def test_secret_file_non_utf8_is_usage_error(tmp_path: Path) -> None:
    bad = tmp_path / "bad"
    bad.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(typer.Exit):
        read_secret_file(str(bad), label="--api-key-file")


def test_secret_file_oversized_is_refused_without_full_read(tmp_path: Path) -> None:
    big = tmp_path / "big"
    big.write_bytes(b"a" * (200 * 1024))
    with pytest.raises(typer.Exit):
        read_secret_file(str(big), label="--api-key-file")
