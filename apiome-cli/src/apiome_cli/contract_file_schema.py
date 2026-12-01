"""The ``apiome.contract/v1`` JSON Schema, embedded in the CLI — SCT-3.5 (#7389).

The same schema apiome-rest serves at ``GET /v1/contracts/file-schema``; a parity test in
apiome-rest fails when the two files differ.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from typing import Any, Dict, List

from jsonschema import Draft202012Validator

__all__ = ["SCHEMA_FILE", "file_schema", "schema_errors"]

#: The schema's file name inside :mod:`apiome_cli.contract_schemas`.
SCHEMA_FILE = "contract.v1.json"


@lru_cache(maxsize=1)
def file_schema() -> Dict[str, Any]:
    """The schema document (read once from the package)."""
    text = resources.files("apiome_cli.contract_schemas").joinpath(SCHEMA_FILE).read_text("utf-8")
    return json.loads(text)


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
