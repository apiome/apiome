"""YAML loading for import documents (JSON-serializable output).

The text is parsed as it was written (#7685): nothing is edited before parsing, so a
tab or a blank line inside a block scalar reaches the document unchanged, and text
that is not valid YAML fails with the parser's message.
"""

from __future__ import annotations

from typing import Any

from yaml12 import parse_yaml

__all__ = [
    "safe_load",
    "safe_load_mapping",
]


def _coerce_yaml_input(text: str | bytes) -> str:
    if isinstance(text, bytes):
        return text.decode("utf-8")
    return text


def safe_load(text: str | bytes) -> Any:
    """Parse YAML *text*, as written, with YAML 1.2 semantics and JSON-serializable output.

    Raises:
        ValueError: If *text* is not valid YAML; the message is the parser's.
    """
    try:
        return parse_yaml(_coerce_yaml_input(text))
    except ValueError as exc:
        message = str(exc)
        if message.startswith("YAML parse error:"):
            raise ValueError(message.removeprefix("YAML parse error:").strip()) from exc
        raise


def safe_load_mapping(text: str | bytes) -> dict[str, Any]:
    """Parse YAML *text* to a top-level mapping without timestamp coercion."""
    data = safe_load(text)
    if not isinstance(data, dict):
        raise ValueError(
            f"Expected a YAML mapping at the top level, got {type(data).__name__}."
        )
    return data
