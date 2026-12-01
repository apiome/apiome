"""Shared golden cases for the exchange parsers — SCT-1.3 (#7376).

``tests/golden/contract_exchange/cases.json`` names an input, its source and options; the expected
document (or ``{"error": …}``) is ``expected/<id>.json``. apiome-cli runs the very same cases
against its copy of the parsers (``apiome-cli/tests/test_contract_exchange_golden.py``), so REST and
CLI cannot read an input differently.

This file also checks that

* every expected document validates against the published JSON Schema;
* the source detector names the case's source;
* each parser round-trips: reading an input, writing the document back in that source's format
  (JSON, HAR, raw HTTP, curl) and reading it again gives the same document.

Regenerate the expected files with ``pytest tests/test_contract_exchange_golden.py --update-golden``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import pytest

from app.contract_exchange import ExchangeParseError, dump_document, exchange_from_body, parse_exchange_json
from app.contract_exchange_curl import parse_curl, render_curl
from app.contract_exchange_har import HarFilters, document_to_har, parse_har
from app.contract_exchange_http import parse_http_messages, render_http_exchange
from app.contract_exchange_schema import schema_errors
from app.contract_exchange_sources import detect_source, parse_exchange_input

GOLDEN = Path(__file__).resolve().parent / "golden" / "contract_exchange"
CASES = json.loads((GOLDEN / "cases.json").read_text(encoding="utf-8"))["cases"]
IDS = [case["id"] for case in CASES]
OK_CASES = [case for case in CASES if not case["id"].startswith("err-") and case["id"] != "har-filtered-none"]


def run_case(case: Dict[str, Any]) -> Dict[str, Any]:
    """Read one case's input with its source; an error is returned as ``{"error": …}``."""
    data = (GOLDEN / "inputs" / case["input"]).read_bytes()
    try:
        if case["source"] == "body":
            options = case["body"]
            exchange = exchange_from_body(
                data,
                direction=options["direction"],
                operation=options["operation"],
                status=options.get("status"),
                content_type=options.get("contentType"),
            )
            return {"format": "apiome.contract.exchange/v1", "exchanges": [exchange]}
        filters = case.get("filters")
        har_filters = (
            HarFilters(**{key: tuple(value) for key, value in filters.items()}) if filters is not None else None
        )
        return parse_exchange_input(data, source=case["source"], har_filters=har_filters)
    except ExchangeParseError as exc:
        return {"error": exc.as_dict()}


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_the_case_reads_as_its_golden(case: Dict[str, Any], request: pytest.FixtureRequest) -> None:
    """The parser output matches the checked-in expectation."""
    result = run_case(case)
    path = GOLDEN / "expected" / f"{case['id']}.json"
    if request.config.getoption("--update-golden"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dump_document(result), encoding="utf-8")
    assert path.exists(), f"no golden for {case['id']}; run with --update-golden"
    assert result == json.loads(path.read_text(encoding="utf-8"))


def test_every_input_file_has_a_case() -> None:
    """No fixture is left unused, and every case has its expectation."""
    used = {case["input"] for case in CASES}
    assert used == {path.name for path in (GOLDEN / "inputs").iterdir()}
    assert {f"{case_id}.json" for case_id in IDS} == {path.name for path in (GOLDEN / "expected").iterdir()}


@pytest.mark.parametrize("case", OK_CASES, ids=[case["id"] for case in OK_CASES])
def test_the_schema_validates_every_golden_document(case: Dict[str, Any]) -> None:
    """The published schema accepts what the parsers produce."""
    document = json.loads((GOLDEN / "expected" / f"{case['id']}.json").read_text(encoding="utf-8"))
    assert schema_errors(document) == []


@pytest.mark.parametrize(
    "case", [c for c in CASES if c["source"] != "body"], ids=[c["id"] for c in CASES if c["source"] != "body"]
)
def test_the_source_is_detected(case: Dict[str, Any]) -> None:
    """Auto-detection names the source each input was written in (truncated HAR included)."""
    assert detect_source((GOLDEN / "inputs" / case["input"]).read_bytes()) == case["source"]


def _ok(source: str):
    return [case for case in OK_CASES if case["source"] == source and "filters" not in case]


@pytest.mark.parametrize("case", _ok("json"), ids=[c["id"] for c in _ok("json")])
def test_json_round_trips(case: Dict[str, Any]) -> None:
    document = run_case(case)
    assert parse_exchange_json(dump_document(document)) == document


@pytest.mark.parametrize("case", _ok("har"), ids=[c["id"] for c in _ok("har")])
def test_har_round_trips(case: Dict[str, Any]) -> None:
    document = run_case(case)
    assert parse_har(json.dumps(document_to_har(document))) == document


@pytest.mark.parametrize("case", _ok("http"), ids=[c["id"] for c in _ok("http")])
def test_raw_http_round_trips(case: Dict[str, Any]) -> None:
    document = run_case(case)
    raw = b"\r\n".join(render_http_exchange(exchange) for exchange in document["exchanges"])
    assert parse_http_messages(raw) == document


@pytest.mark.parametrize("case", _ok("curl"), ids=[c["id"] for c in _ok("curl")])
def test_curl_round_trips(case: Dict[str, Any]) -> None:
    document = run_case(case)
    assert parse_curl(render_curl(document["exchanges"][0]["request"])) == document


def test_a_body_only_exchange_round_trips_as_json() -> None:
    for case in _ok("body"):
        document = run_case(case)
        assert parse_exchange_json(dump_document(document)) == document
