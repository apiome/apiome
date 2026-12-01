"""The CLI reads every shared exchange golden case as apiome-rest does — SCT-1.3 (#7376).

The cases live in ``apiome-rest/tests/golden/contract_exchange/`` (``cases.json``, ``inputs/``,
``expected/``) and apiome-rest's ``tests/test_contract_exchange_golden.py`` runs the same ones, so
the check engine and ``apiome contract`` cannot read a payload differently. Every expected document
must also validate against the schema the CLI embeds.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import pytest

from apiome_cli.contract_exchange import FORMAT, ExchangeParseError, exchange_from_body
from apiome_cli.contract_exchange_har import HarFilters
from apiome_cli.contract_exchange_schema import exchange_schema, schema_errors
from apiome_cli.contract_exchange_sources import parse_exchange_input

GOLDEN = Path(__file__).resolve().parents[2] / "apiome-rest" / "tests" / "golden" / "contract_exchange"

if not GOLDEN.exists():  # pragma: no cover - a packaged CLI without the monorepo beside it
    pytest.skip("apiome-rest golden files are not checked out", allow_module_level=True)

CASES = json.loads((GOLDEN / "cases.json").read_text(encoding="utf-8"))["cases"]


def _run(case: Dict[str, Any]) -> Dict[str, Any]:
    """Read one case with the CLI's parsers; an error becomes ``{"error": …}``."""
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
            return {"format": FORMAT, "exchanges": [exchange]}
        filters = case.get("filters")
        har_filters = HarFilters(**{k: tuple(v) for k, v in filters.items()}) if filters else None
        return parse_exchange_input(data, source=case["source"], har_filters=har_filters)
    except ExchangeParseError as exc:
        return {"error": exc.as_dict()}


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_the_cli_reads_the_case_as_the_server_golden(case: Dict[str, Any]) -> None:
    expected = json.loads((GOLDEN / "expected" / f"{case['id']}.json").read_text(encoding="utf-8"))
    result = _run(case)
    assert result == expected
    if "error" not in expected:
        assert schema_errors(result) == []


def test_the_embedded_schema_is_packaged_and_names_the_format() -> None:
    schema = exchange_schema()
    assert schema["properties"]["format"]["const"] == FORMAT
    assert schema["$id"].endswith("/v1/contracts/exchange-schema")


def test_schema_errors_name_the_offending_path() -> None:
    document = {"format": FORMAT, "exchanges": [{"response": {"status": 42}}]}
    assert any(message.startswith("$.exchanges[0].response.status") for message in schema_errors(document))
