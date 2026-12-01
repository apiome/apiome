"""The ``apiome.contract/v1`` JSON Schema — SCT-3.5 (#7389).

The schema file is ``data/contract_file_v1_schema.json``. apiome-cli embeds the same file
(``apiome_cli/contract_schemas/contract.v1.json``); ``tests/test_contract_exchange_parity.py`` fails
when the two differ. Its exchange definitions (``request``, ``response``, ``body``…) are the
exchange schema's (``data/contract_exchange_v1_schema.json``), copied so editors need one file;
``tests/test_contract_file.py`` fails when they drift. It is served by
``GET /v1/contracts/file-schema`` (:mod:`app.contract_file_routes`), and its ``$id`` is that URL.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List

from jsonschema import Draft202012Validator

__all__ = ["SCHEMA_PATH", "file_schema", "schema_errors"]

#: Where the schema lives.
SCHEMA_PATH = Path(__file__).parent / "data" / "contract_file_v1_schema.json"


@lru_cache(maxsize=1)
def file_schema() -> Dict[str, Any]:
    """The schema document (read once)."""
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def schema_errors(document: Any) -> List[str]:
    """Every schema violation in a contract file, as ``<json path>: <message>`` lines (empty when valid).

    Args:
        document: A parsed contract file.

    Returns:
        The messages, sorted by location.
    """
    validator = Draft202012Validator(file_schema())
    errors = sorted(validator.iter_errors(document), key=lambda error: list(map(str, error.absolute_path)))
    return [f"{error.json_path}: {error.message}" for error in errors]
