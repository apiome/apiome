"""``apiome export copybook`` after the COBOL copybook target was removed — SCP-3 (#8015).

Apiome covers APIs only, so the COBOL copybook export target (and its PL/I output mode) is gone from
the REST emitter registry. The CLI no longer maps ``copybook`` / ``cobol`` / ``cobol-copybook`` onto
it, and a user who types one of those spellings is told the target was removed, not that the format
is unknown.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from apiome_cli.client.export_registry import resolve_export_target, unknown_export_target_message
from apiome_cli.exit_codes import EXIT_USAGE
from apiome_cli.main import app

runner = CliRunner()

_FIXTURES = Path(__file__).resolve().parent / "fixtures"
#: A live-shaped targets list that, like every registry now, has no ``cobolcopybook`` entry.
_TARGETS = json.loads((_FIXTURES / "export-targets-asn1.json").read_text())

_PROJECT_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
_PROJECT = {"id": _PROJECT_ID, "name": "Orders", "slug": "orders", "enabled": True}
_BASE = "http://localhost:8000"
_TARGETS_URL = f"{_BASE}/v1/export/acme-corp/targets?artifact={_PROJECT_ID}&version=1.0.0"


@pytest.fixture
def api_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_API_KEY", "test-key")
    monkeypatch.setenv("APIOME_BASE_URL", _BASE)
    monkeypatch.setenv("APIOME_TENANT_ID", "acme-corp")


@pytest.mark.parametrize("spelling", ["copybook", "cobol", "cobol-copybook", "cobolcopybook", "COPYBOOK"])
def test_no_spelling_resolves_any_more(spelling: str) -> None:
    with pytest.raises(ValueError):
        resolve_export_target(spelling, _TARGETS["targets"])


@pytest.mark.parametrize("spelling", ["copybook", "cobol", "Cobol-Copybook", "cobolcopybook"])
def test_the_error_names_the_removed_copybook_target(spelling: str) -> None:
    message = unknown_export_target_message(spelling, _TARGETS["targets"])
    assert message.startswith("COBOL copybook (`cobolcopybook`) export is no longer supported")
    assert "APIs only" in message
    assert "Available targets:" in message


def test_the_error_names_the_removed_pli_mode() -> None:
    assert "PL/I structures" in unknown_export_target_message("pli", _TARGETS["targets"])


def test_an_unrelated_unknown_format_keeps_the_generic_message() -> None:
    message = unknown_export_target_message("nope", _TARGETS["targets"])
    assert message.startswith("Unknown export format 'nope'.")


@pytest.mark.usefixtures("api_key_env")
def test_export_copybook_exits_with_a_usage_error_naming_the_removal(httpx_mock: object, tmp_path: Path) -> None:
    httpx_mock.add_response(url=f"{_BASE}/v1/projects/acme-corp/by-slug/orders", json=_PROJECT)
    httpx_mock.add_response(url=_TARGETS_URL, json=_TARGETS)
    result = runner.invoke(
        app, ["export", "copybook", "orders", "--version", "1.0.0", "--out", str(tmp_path / "Order.cpy")]
    )
    assert result.exit_code == EXIT_USAGE, result.output
    assert "no longer supported" in result.output
    assert not (tmp_path / "Order.cpy").exists()
