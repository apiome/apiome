"""The ``apiome.contract.payload/v1`` JSON Schema — SCT-9.3 (#7478).

The schema file is ``data/contract_payload_v1_schema.json``, published with the docs site at
:data:`SCHEMA_URL`; a test fails when the two copies differ. :mod:`app.contract_payload` reads the
format itself.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict

__all__ = ["SCHEMA_PATH", "SCHEMA_URL", "payload_schema"]

#: Where the JSON Schema lives.
SCHEMA_PATH = Path(__file__).parent / "data" / "contract_payload_v1_schema.json"
#: Where it is published (its ``$id``).
SCHEMA_URL = "https://docs.apiome.dev/contracts/contract-payload.v1.json"


@lru_cache(maxsize=1)
def payload_schema() -> Dict[str, Any]:
    """The JSON Schema of the document (read once).

    Returns:
        The schema document.
    """
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
