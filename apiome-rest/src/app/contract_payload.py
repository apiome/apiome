"""The payload document, ``apiome.contract.payload/v1`` — SCT-9.3 (#7478). Pure.

A bare payload and the schema it is checked against, as a saved schema case and a file hold it::

    {
      "format": "apiome.contract.payload/v1",      # optional on input, always written
      "name": "One order",                         # optional
      "schema": "Order",                           # a component schema's name, or a JSON Pointer
      "body": {"json": {"id": 1, "total": 12.5}},  # or "text" / "base64", with an optional "contentType"
      "expect": "valid"                            # "valid" (the default) | "invalid" (a negative case)
    }

``schema`` is a pointer when it starts with ``/``: it names a schema of the version's OpenAPI document
(``/paths/~1orders/post/requestBody/content/application~1json/schema``), as the ``pointer`` of the
validate route does. ``body`` is a body of the exchange document (:mod:`app.contract_exchange`, SCT-1.3),
with its limit of 2 MiB. Nothing is redacted here, as there.

The format's JSON Schema is ``data/contract_payload_v1_schema.json``, published with the docs site at
:data:`SCHEMA_URL`; a test fails when the two copies differ.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

from .contract_exchange import EXPECTATIONS, ExchangeParseError, Json, _normalize_body, body_bytes

__all__ = [
    "FORMAT",
    "MAX_NAME",
    "MAX_SCHEMA",
    "SCHEMA_PATH",
    "SCHEMA_URL",
    "is_payload",
    "parse_payload",
    "payload_instance",
    "payload_schema",
]

#: The document's ``format`` value; a later, incompatible shape gets a new one.
FORMAT = "apiome.contract.payload/v1"
#: The longest ``name``.
MAX_NAME = 200
#: The longest ``schema``, as the validate route's ``pointer``.
MAX_SCHEMA = 2000
#: Where the JSON Schema lives.
SCHEMA_PATH = Path(__file__).parent / "data" / "contract_payload_v1_schema.json"
#: Where it is published (its ``$id``).
SCHEMA_URL = "https://docs.apiome.dev/contracts/contract-payload.v1.json"

_KEYS = ("format", "name", "schema", "body", "expect")
_POINTER = re.compile(r"(?:/(?:[^~/]|~[01])*)+")


@lru_cache(maxsize=1)
def payload_schema() -> Dict[str, Any]:
    """The JSON Schema of the document (read once).

    Returns:
        The schema document.
    """
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _fail(message: str, location: str, code: str = "INPUT_MALFORMED") -> ExchangeParseError:
    """An error about one field of the document."""
    return ExchangeParseError(f"{location}: {message}", code=code, location=location)


def _text(value: Any, location: str, limit: int) -> str:
    """A non-empty string of at most ``limit`` characters.

    Args:
        value: The field's value.
        location: The field, for messages.
        limit: The most characters.

    Returns:
        The trimmed text.

    Raises:
        ExchangeParseError: When it is anything else (``LIMIT_EXCEEDED`` when it is too long).
    """
    if not isinstance(value, str) or not value.strip():
        raise _fail("must be a non-empty string", location)
    text = value.strip()
    if len(text) > limit:
        raise _fail(f"is {len(text):,} characters; at most {limit:,} are kept", location, "LIMIT_EXCEEDED")
    return text


def parse_payload(value: Any) -> Json:
    """Validate a payload document and return it in canonical form.

    Args:
        value: The parsed JSON (or YAML) document.

    Returns:
        ``format``, ``name`` (when given), ``schema``, ``body`` and ``expect``, in that order.

    Raises:
        ExchangeParseError: Naming the offending field in ``location``; ``FORMAT_MISMATCH`` for another
            ``format``, ``LIMIT_EXCEEDED`` for a body over 2 MiB, a long name or a long pointer.
    """
    if not isinstance(value, Mapping):
        raise _fail("a payload document must be a JSON object", "payload")
    unknown = sorted(str(key) for key in set(value) - set(_KEYS))
    if unknown:
        raise _fail(f"unknown field `{unknown[0]}`", unknown[0])
    if "format" in value and value["format"] != FORMAT:
        raise _fail(f"must be {FORMAT}", "format", "FORMAT_MISMATCH")
    name: Optional[str] = _text(value["name"], "name", MAX_NAME) if "name" in value else None
    if "schema" not in value:
        raise _fail("is required: a component schema's name, or a JSON Pointer to a schema", "schema")
    schema = _text(value["schema"], "schema", MAX_SCHEMA)
    if schema.startswith("/") and not _POINTER.fullmatch(schema):
        raise _fail("is not an RFC 6901 JSON Pointer: write `~` inside a name as `~0`", "schema")
    if "body" not in value:
        raise _fail("is required: the payload, as `json`, `text` or `base64`", "body")
    expect = value.get("expect", EXPECTATIONS[0])
    if expect not in EXPECTATIONS:
        raise _fail(f"must be one of {', '.join(EXPECTATIONS)}", "expect")
    document: Json = {"format": FORMAT}
    if name is not None:
        document["name"] = name
    document["schema"] = schema
    document["body"] = _normalize_body(value["body"], where="body", index=None)
    document["expect"] = expect
    return document


def is_payload(value: Any) -> bool:
    """Whether a canonical document is a payload document, and not an exchange or a trace.

    Args:
        value: A document :func:`parse_payload`, :func:`app.contract_exchange.normalize_exchange` or
            :func:`app.contract_trace.parse_trace` returned.

    Returns:
        True when its ``format`` is :data:`FORMAT`.
    """
    return isinstance(value, Mapping) and value.get("format") == FORMAT


def payload_instance(body: Mapping[str, Any]) -> Tuple[Any, Optional[str]]:
    """The JSON value a payload document's body stands for.

    A schema check validates a JSON value. A ``json`` body is that value; a ``text`` or ``base64`` body
    is read as JSON text.

    Args:
        body: A normalized body (one of ``json``, ``text``, ``base64``).

    Returns:
        ``(value, None)``, or ``(None, reason)`` when the body is not JSON: one sentence saying why the
        payload cannot be checked.
    """
    if "json" in body:
        return body["json"], None
    form = "text" if "text" in body else "base64"
    try:
        return json.loads(body_bytes(body).decode("utf-8")), None
    except (UnicodeDecodeError, ValueError):
        return None, f"The payload's `{form}` body is not JSON, so it cannot be checked against a schema."
