"""Maturity notices on import, export and conversion results (FMT-3, #8019)."""

from __future__ import annotations

from typing import Any

import pytest

from apiome_cli.client.conversion_output import format_conversion_summary
from apiome_cli.import_.upload import _completed_payload
from apiome_cli.maturity import maturity_label, maturity_notice_lines
from apiome_cli.output import emit_import_result

_WARNING = "grpc is a beta format: its round-trip fidelity is not tested in CI, so check the result."


def test_labels() -> None:
    assert maturity_label("stable") == "Stable"
    assert maturity_label("beta") == "Beta"
    assert maturity_label("experimental") == "experimental"
    assert maturity_label(None) == ""


def test_beta_prints_the_maturity_and_each_warning() -> None:
    lines = maturity_notice_lines({"maturity": "beta", "warnings": [_WARNING, 3, ""]})
    assert lines == ["Format maturity: beta", f"Warning: {_WARNING}"]


@pytest.mark.parametrize("payload", [None, {}, {"maturity": "stable", "warnings": []}, {"warnings": ["x"]}])
def test_stable_or_absent_prints_nothing(payload: Any) -> None:
    assert maturity_notice_lines(payload) == []


def test_conversion_summary_leads_with_the_notice() -> None:
    report = {"score": 80, "grade": "B", "tier": "high", "items": [], "losses": []}
    lines = format_conversion_summary(
        {"report": report, "maturity": "beta", "warnings": [_WARNING]}, committed=False
    )
    assert lines[1] == "Format maturity: beta"
    assert f"Warning: {_WARNING}" in lines


def test_import_payload_lifts_maturity_and_warnings_from_the_status() -> None:
    final = {"state": "completed", "result": {"project_id": "p"}, "maturity": "beta", "warnings": [_WARNING]}
    payload = _completed_payload(final, "job-1")
    assert payload["maturity"] == "beta"
    assert payload["warnings"] == [_WARNING]


def test_import_payload_keeps_existing_warnings() -> None:
    final = {"result": {"warnings": [{"message": "old"}]}, "maturity": "beta", "warnings": [_WARNING]}
    assert _completed_payload(final, "job-1")["warnings"] == [{"message": "old"}, _WARNING]


def test_import_result_prints_maturity_and_string_warnings(capsys: pytest.CaptureFixture[str]) -> None:
    emit_import_result(
        {"project_id": "p", "maturity": "beta", "warnings": [_WARNING]}, json_mode=False
    )
    out = capsys.readouterr().out
    assert "Format maturity: Beta" in out
    assert _WARNING in out
