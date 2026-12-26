"""Numbers JSON cannot carry (#7686).

YAML has ``.nan`` and ``.inf``, and Python reads and writes a bare ``NaN`` in JSON. No JSON parser
on the server accepts one, so a document that holds one is refused with the place of the number.
"""

from __future__ import annotations

import json
import math
from typing import Any


def non_finite_number(document: Any) -> str | None:
    """Find the first ``NaN`` or infinity in a parsed document.

    Args:
        document: Parsed JSON or YAML.

    Returns:
        The number and its JSON Pointer, such as ``NaN at /info/x-weight``, or ``None``.
    """
    pending: list[tuple[str, Any]] = [("", document)]
    while pending:
        pointer, node = pending.pop()
        if isinstance(node, float) and not math.isfinite(node):
            return f"{json.dumps(node)} at {pointer or 'the top level'}"
        if isinstance(node, dict):
            children = [(str(key).replace("~", "~0").replace("/", "~1"), value) for key, value in node.items()]
        elif isinstance(node, list):
            children = [(str(index), value) for index, value in enumerate(node)]
        else:
            continue
        pending.extend((f"{pointer}/{token}", value) for token, value in reversed(children))
    return None
