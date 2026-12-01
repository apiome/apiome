"""The ``apiome.contract.exchange/v1`` JSON Schema — SCT-1.3 (#7376).

The schema file is ``data/contract_exchange_v1_schema.json``. apiome-cli embeds the same file
(``apiome_cli/contract_schemas/contract-exchange.v1.json``); ``tests/test_contract_exchange_parity.py``
fails when the two differ. It is served by ``GET /v1/contracts/exchange-schema``
(:mod:`app.contract_exchange_routes`).
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List

from jsonschema import Draft202012Validator

__all__ = ["SCHEMA_PATH", "exchange_schema", "schema_errors"]

#: Where the schema lives.
SCHEMA_PATH = Path(__file__).parent / "data" / "contract_exchange_v1_schema.json"


@lru_cache(maxsize=1)
def exchange_schema() -> Dict[str, Any]:
    """The schema document (read once)."""
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def schema_errors(document: Any) -> List[str]:
    """Every schema violation in a document, as ``<json path>: <message>`` lines (empty when valid).

    Args:
        document: A parsed exchange document.

    Returns:
        The messages, sorted by location.
    """
    validator = Draft202012Validator(exchange_schema())
    errors = sorted(validator.iter_errors(document), key=lambda error: list(map(str, error.absolute_path)))
    return [f"{error.json_path}: {error.message}" for error in errors]
