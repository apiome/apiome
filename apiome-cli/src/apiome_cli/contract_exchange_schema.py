"""The ``apiome.contract.exchange/v1`` JSON Schema, embedded in the CLI — SCT-1.3 (#7376).

The same schema apiome-rest serves at ``GET /v1/contracts/exchange-schema``; a parity test in
apiome-rest fails when the two files differ.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from typing import Any, Dict, List

from jsonschema import Draft202012Validator

__all__ = ["SCHEMA_FILE", "exchange_schema", "schema_errors"]

#: The schema's file name inside :mod:`apiome_cli.contract_schemas`.
SCHEMA_FILE = "contract-exchange.v1.json"


@lru_cache(maxsize=1)
def exchange_schema() -> Dict[str, Any]:
    """The schema document (read once from the package)."""
    text = resources.files("apiome_cli.contract_schemas").joinpath(SCHEMA_FILE).read_text("utf-8")
    return json.loads(text)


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
