"""Maturity on job results and the matrix ``maturity`` filter (FMT-3, #8019)."""

from __future__ import annotations

from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient

from app.auth import validate_session_credentials
from app.export_job_engine import ExportJobResult
from app.format_matrix import build_format_matrix
from app.format_maturity import FormatMaturity
from app.format_maturity_result import (
    beta_warning,
    format_maturity_for,
    maturity_and_warnings,
    worst_maturity,
)
from app.import_source import describe_import_sources
from app.import_source_pipeline import _AdapterRunState
from app.main import app

client = TestClient(app)


def _first_key(maturity: FormatMaturity) -> str:
    return next(d.key for d in describe_import_sources() if d.maturity is maturity)


def test_lookup_reads_the_adapter_maturity() -> None:
    assert format_maturity_for(_first_key(FormatMaturity.STABLE)) is FormatMaturity.STABLE
    assert format_maturity_for(_first_key(FormatMaturity.BETA)) is FormatMaturity.BETA


@pytest.mark.parametrize("key", [None, "", "  ", "no-such-format"])
def test_unknown_keys_are_beta(key: Any) -> None:
    assert format_maturity_for(key) is FormatMaturity.BETA


def test_beta_gets_a_warning_and_stable_does_not() -> None:
    stable = _first_key(FormatMaturity.STABLE)
    beta = _first_key(FormatMaturity.BETA)
    assert maturity_and_warnings(stable) == ("stable", [])
    value, warnings = maturity_and_warnings(beta)
    assert value == "beta"
    assert warnings == [beta_warning(beta)]
    assert "beta format" in warnings[0]


def test_worst_maturity() -> None:
    assert worst_maturity([]) is None
    assert worst_maturity(["stable", "stable"]) == "stable"
    assert worst_maturity(["stable", "beta"]) == "beta"


def test_export_result_carries_maturity() -> None:
    beta = _first_key(FormatMaturity.BETA)
    result = ExportJobResult(artifact="a", target=beta, dry_run=True)
    assert result.maturity == "beta"
    assert result.warnings == [beta_warning(beta)]
    stable = ExportJobResult(artifact="a", target=_first_key(FormatMaturity.STABLE), dry_run=True)
    assert stable.maturity == "stable"
    assert stable.warnings == []


def test_export_result_without_target_has_no_maturity() -> None:
    result = ExportJobResult(artifact="a", dry_run=True)
    assert result.maturity is None
    assert result.warnings == []


def test_import_snapshot_carries_maturity() -> None:
    state = _AdapterRunState("job-1")
    state.maturity, state.warnings = maturity_and_warnings(_first_key(FormatMaturity.BETA))
    status = state.snapshot(state="running", percent=10)
    assert status.maturity == "beta"
    assert len(status.warnings) == 1
    assert state.snapshot(state="running", percent=10).warnings is not status.warnings


@pytest.mark.parametrize("maturity", list(FormatMaturity))
def test_matrix_maturity_filter(maturity: FormatMaturity) -> None:
    matrix = build_format_matrix(maturity=maturity)
    assert matrix.formats
    assert {row.maturity for row in matrix.formats} == {maturity}
    assert matrix.filters.maturity is maturity
    assert matrix.counts.total == len(matrix.formats)


def test_matrix_route_filters_by_maturity() -> None:
    app.dependency_overrides[validate_session_credentials] = lambda: {"tenant_id": "t1"}
    try:
        body: Dict[str, Any] = client.get("/v1/formats/matrix", params={"maturity": "stable"}).json()
        assert {row["maturity"] for row in body["formats"]} == {"stable"}
        assert body["filters"]["maturity"] == "stable"
        assert client.get("/v1/formats/matrix", params={"maturity": "bogus"}).status_code == 422
    finally:
        app.dependency_overrides.clear()
