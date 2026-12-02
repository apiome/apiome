"""The GraphQL fixtures of the contract check engine — SCT-8.2 (#7419).

``tests/fixtures/contract_check_graphql/`` holds one schema (``schema.graphql``) and one YAML file
per area the issue names — queries, mutations, fragments, variables and partial ``data`` with
``errors``. A file lists calls the way people write them (the ``graphql`` source), each with the
``verdict`` the test asserts::

    description: What the fixture pins.
    calls:
      - name: A query that fits
        verdict: passed                    # passed | failed
        query: "{ orders { id } }"
        response: {data: {orders: []}}

Each file's report entries are pinned by ``tests/golden/contract_check_graphql/<area>.json``,
regenerated with ``pytest tests/test_contract_check_graphql.py --update-golden``.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any, Dict, List

import yaml

from app.contract_check_service import CheckSpec, check_exchanges
from app.contract_exchange_graphql import parse_graphql_calls

#: The fixtures directory.
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "contract_check_graphql"
#: Where the goldens live.
GOLDEN = Path(__file__).resolve().parent / "golden" / "contract_check_graphql"

#: The areas SCT-8.2 names; each has a fixture file.
AREAS = ("queries", "mutations", "fragments", "variables", "partial")

#: The schema every fixture calls.
SDL = (FIXTURES / "schema.graphql").read_text(encoding="utf-8")

#: The day every fixture check runs on.
FIXTURE_DAY = date(2026, 12, 2)


def load_calls(area: str) -> List[Dict[str, Any]]:
    """The calls of one fixture file, each with its declared ``verdict``."""
    return list(yaml.safe_load((FIXTURES / f"{area}.yaml").read_text(encoding="utf-8"))["calls"])


def check_calls(calls: List[Dict[str, Any]], *, sdl: Any = SDL, **options: Any) -> Dict[str, Any]:
    """Run loosely written calls through the whole engine.

    Args:
        calls: The calls (a ``verdict`` key is left out).
        sdl: The schema to check against.
        **options: Passed to :func:`app.contract_check_service.check_exchanges`.

    Returns:
        The check report.
    """
    loose = [{key: value for key, value in call.items() if key != "verdict"} for call in calls]
    spec = CheckSpec(ref="fixture/shop", document={}, graphql=sdl)
    return check_exchanges(spec, parse_graphql_calls(json.dumps(loose))["exchanges"], today=FIXTURE_DAY, **options)


def golden_text(area: str, report: Dict[str, Any]) -> str:
    """What a golden pins: each call's verdict, operation, findings and unchecked parts."""
    document = {
        "fixture": area,
        "byVerdict": report["summary"]["byVerdict"],
        "coverage": {key: report["coverage"][key] for key in ("total", "touched")},
        "calls": [
            {
                "name": entry["name"],
                "verdict": entry["verdict"],
                "operation": entry["resolution"]["operation"],
                "findings": entry["findings"],
                "unchecked": entry["unchecked"],
            }
            for entry in report["exchanges"]
        ],
    }
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"
