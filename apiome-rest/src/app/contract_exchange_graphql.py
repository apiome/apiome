"""GraphQL calls as exchanges — SCT-8.2 (#7419).

A GraphQL call copied from a playground, a client's log or a test fixture is a document, some
variables and what came back. :func:`parse_graphql_calls` reads such calls, written the way people
write them, into ``protocol: graphql`` exchanges of an ``apiome.contract.exchange/v1`` document.

The input is JSON: one call or an array of calls. A call is::

    {
      "name": "One user",                              # optional
      "expect": "valid",                               # optional: "valid" (default) or "invalid"
      "query": "query U($id: ID!) { user(id: $id) { name } }",
      "variables": {"id": "1"},                        # optional
      "operationName": "U",                            # optional
      "response": {"data": {"user": {"name": "Ada"}}}, # optional: the response body, as it came back
      "status": 200                                    # optional: its HTTP status (200 when left out)
    }

The request becomes a ``POST`` whose JSON body holds ``query``, ``variables``, ``operationName``
and ``extensions`` as given; the response a JSON body. Nothing else is added or changed, and the
GraphQL document is not parsed here: the check does that.

The module is pure (no I/O). ``apiome_cli/contract_exchange_graphql.py`` and
``apiome-rest/src/app/contract_exchange_graphql.py`` hold the same code (the parity test in
apiome-rest fails when they drift).
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Optional, Union

from .contract_exchange import (
    MAX_EXCHANGES,
    PROTOCOL_GRAPHQL,
    ExchangeParseError,
    Json,
    build_document,
    normalize_exchange,
)

__all__ = ["graphql_exchange", "looks_like_graphql_calls", "parse_graphql_calls"]

#: The members of a call that make up its request body, in the order they are written.
_BODY_KEYS = ("query", "variables", "operationName", "extensions")
_CALL_KEYS = ("name", "expect", *_BODY_KEYS, "response", "status")

#: Keys that say a JSON object is something else: an exchange, a document or a HAR capture.
_NOT_A_CALL = ("format", "exchanges", "protocol", "request", "message", "operation", "log")

_JSON_TYPE = "application/json"


def _fail(message: str, *, where: str, index: Optional[int]) -> ExchangeParseError:
    """An error about the value at ``where`` (prefixed to the message)."""
    return ExchangeParseError(f"{where}: {message}", code="INPUT_MALFORMED", index=index, location=where)


def graphql_exchange(value: Any, *, where: str = "call", index: Optional[int] = None) -> Json:
    """Turn one GraphQL call, as people write it, into a canonical ``protocol: graphql`` exchange.

    Args:
        value: The call object (see the module docstring).
        where: Its location, used in error messages (``calls[3]``).
        index: Its position in the input, carried on an error.

    Returns:
        The canonical exchange.

    Raises:
        ExchangeParseError: ``INPUT_MALFORMED`` naming the offending field.
    """
    if not isinstance(value, Mapping):
        raise _fail("a GraphQL call must be a JSON object", where=where, index=index)
    unknown = sorted(set(value) - set(_CALL_KEYS))
    if unknown:
        raise _fail(f"unknown field `{unknown[0]}`", where=where, index=index)
    if not isinstance(value.get("query"), str) or not value["query"].strip():
        raise _fail("a GraphQL call needs its document in `query`", where=where, index=index)
    if "status" in value and "response" not in value:
        raise _fail("`status` describes a response, and the call has none", where=where, index=index)
    body = {key: value[key] for key in _BODY_KEYS if key in value}
    exchange: Json = {
        "protocol": PROTOCOL_GRAPHQL,
        "request": {"method": "POST", "body": {"contentType": _JSON_TYPE, "json": body}},
    }
    if "response" in value:
        exchange["response"] = {
            "status": value.get("status", 200),
            "body": {"contentType": _JSON_TYPE, "json": value["response"]},
        }
    for key in ("name", "expect"):
        if key in value:
            exchange[key] = value[key]
    return normalize_exchange(exchange, where=where, index=index)


def looks_like_graphql_calls(data: Union[bytes, str]) -> bool:
    """Whether an input is GraphQL calls rather than exchange JSON.

    Args:
        data: The input.

    Returns:
        True for JSON holding one call (an object with a ``query`` text and no exchange keys) or a
        non-empty array whose first item is one. False for anything else, unreadable input
        included (the JSON reader then reports what is wrong with it).
    """
    try:
        text = data.decode("utf-8") if isinstance(data, bytes) else data
        value = json.loads(text.lstrip("﻿"))
    except (UnicodeDecodeError, ValueError):
        return False
    if isinstance(value, list):
        value = value[0] if value else None
    return (
        isinstance(value, Mapping)
        and isinstance(value.get("query"), str)
        and not any(key in value for key in _NOT_A_CALL)
    )


def parse_graphql_calls(data: Union[bytes, str]) -> Json:
    """Read GraphQL calls into an exchange document.

    Args:
        data: JSON text (or UTF-8 bytes): one call or an array of calls.

    Returns:
        A canonical document of ``protocol: graphql`` exchanges, in input order.

    Raises:
        ExchangeParseError: ``INPUT_MALFORMED`` with the line for a syntax error and the call's
            index for a field error; ``FORMAT_MISMATCH`` when the JSON is not calls;
            ``LIMIT_EXCEEDED`` over 5,000 calls or a body over 2 MiB.
    """
    if isinstance(data, bytes):
        try:
            data = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ExchangeParseError(f"The input is not UTF-8 text (byte {exc.start})", code="INPUT_MALFORMED") from exc
    try:
        value = json.loads(data.lstrip("﻿"))
    except json.JSONDecodeError as exc:
        raise ExchangeParseError(
            f"line {exc.lineno}, column {exc.colno}: not valid JSON ({exc.msg})", line=exc.lineno
        ) from exc
    if not isinstance(value, (list, Mapping)):
        raise ExchangeParseError("GraphQL calls must be a JSON object or an array", code="FORMAT_MISMATCH")
    items = value if isinstance(value, list) else [value]
    if len(items) > MAX_EXCHANGES:
        return build_document(items)  # raises LIMIT_EXCEEDED with the count
    return build_document(
        (graphql_exchange(item, where=f"calls[{position}]", index=position) for position, item in enumerate(items)),
        empty_message="The input holds no GraphQL calls",
    )
