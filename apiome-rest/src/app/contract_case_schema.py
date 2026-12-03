"""The schema a case of a run checked its payload against — SCT-9.11 (#7486). Pure.

A run's stored report entries say ``kind: schema`` and ``target`` for a schema case (SCT-9.6). The
publish card, the ``contract-tests`` signal and the notifications name that schema beside the case, so
they read it here, in one way. It imports nothing from the application, so the check suite and the database
layer can use it.
"""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

__all__ = ["case_schema", "schema_label"]

#: The ``kind`` of a schema case's entry (:data:`app.contract_model.KIND_SCHEMA`).
_KIND_SCHEMA = "schema"


def case_schema(entry: Any) -> Optional[Dict[str, Optional[str]]]:
    """The schema a report entry is about.

    Args:
        entry: A stored report entry, or the part of it with ``kind`` and ``target``.

    Returns:
        ``{name, pointer}`` (``name`` is ``None`` for a schema without one), or ``None`` when the case
        is an exchange or a trace.
    """
    if not isinstance(entry, Mapping) or entry.get("kind") != _KIND_SCHEMA:
        return None
    target = entry.get("target")
    target = target if isinstance(target, Mapping) else {}
    return {"name": target.get("name"), "pointer": target.get("pointer")}


def schema_label(schema: Optional[Mapping[str, Any]]) -> Optional[str]:
    """How a sentence names a schema.

    Args:
        schema: What :func:`case_schema` answered.

    Returns:
        Its name, else its pointer; ``None`` without either.
    """
    if not schema:
        return None
    return schema.get("name") or schema.get("pointer") or None
