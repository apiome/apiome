"""Event messages as exchanges — SCT-8.1 (#7418).

An event message copied from a broker console, a consumer's log or a test fixture is not an HTTP
call: it has a channel (a topic, a queue, an address), maybe a key and some headers, and a
payload. :func:`parse_messages` reads such messages, written the way people write them, into
``protocol: message`` exchanges of an ``apiome.contract.exchange/v1`` document.

The input is JSON: one message, an array of messages, or ``{"messages": [...]}``. A message is::

    {
      "name": "Order created",                 # optional
      "expect": "valid",                       # optional: "valid" (default) or "invalid"
      "channel": "orders/42/created",          # the address or topic, or a channel id of the spec
                                               # (``topic`` is read as another name for it)
      "messageId": "OrderCreated",             # optional: the message's name in the spec
      "key": "42",                             # optional: the record key
      "correlationId": "c-7781",               # optional
      "headers": {"trace-id": "abc", "retries": 2},   # a map, or [{name, value}] pairs
      "contentType": "application/json",       # optional: the payload's media type
      "payload": {"orderId": 42}               # any JSON value — or "payloadBase64": "…" for bytes
    }

A message needs a ``channel``, a ``messageId`` or both. What the reader does to a message, and
nothing more:

* a ``headers`` map becomes ordered ``{name, value}`` pairs, in the map's order; a number or a
  boolean value is written as the text a transport would carry (``2``, ``true``);
* a ``payload`` that is a string stays text unless ``contentType`` is a JSON type and it parses;
  any other JSON value is a JSON payload; ``payloadBase64`` is kept as bytes;
* ``contentType`` is kept as given and never guessed.

The module is pure (no I/O). ``apiome_cli/contract_exchange_message.py`` and
``apiome-rest/src/app/contract_exchange_message.py`` hold the same code (the parity test in
apiome-rest fails when they drift).
"""

from __future__ import annotations

import json
from typing import Any, List, Mapping, Optional, Sequence, Union

from .contract_exchange import (
    MAX_EXCHANGES,
    PROTOCOL_MESSAGE,
    ExchangeParseError,
    Json,
    build_document,
    is_json_media_type,
    normalize_exchange,
)

__all__ = ["looks_like_messages", "message_exchange", "parse_messages"]

_LOOSE_KEYS = (
    "name",
    "expect",
    "channel",
    "topic",
    "messageId",
    "key",
    "correlationId",
    "headers",
    "contentType",
    "payload",
    "payloadBase64",
)

#: Keys that say a JSON object is something else: an exchange, a document or a HAR capture.
_NOT_A_MESSAGE = ("format", "exchanges", "protocol", "request", "response", "message", "operation", "log")


def _fail(message: str, *, where: str, index: Optional[int], code: str = "INPUT_MALFORMED") -> ExchangeParseError:
    """An error about the value at ``where`` (prefixed to the message)."""
    return ExchangeParseError(f"{where}: {message}", code=code, index=index, location=where)


def _header_text(value: Any, *, where: str, index: Optional[int]) -> str:
    """A header value as the text a transport carries: strings as they are, scalars as JSON."""
    if isinstance(value, str):
        return value
    if isinstance(value, (bool, int, float)):
        return json.dumps(value)
    raise _fail("a header value must be a string, a number or a boolean", where=where, index=index)


def _headers(value: Any, *, where: str, index: Optional[int]) -> List[Json]:
    """Headers as ordered ``{name, value}`` pairs, from a map or from pairs."""
    if isinstance(value, Mapping):
        return [
            {"name": str(name), "value": _header_text(item, where=f"{where}.{name}", index=index)}
            for name, item in value.items()
        ]
    if isinstance(value, list):
        return value  # Pairs already: the exchange normalizer checks them.
    raise _fail("must be a map of header names to values, or a list of {name, value} pairs", where=where, index=index)


def _payload(value: Mapping[str, Any], *, where: str, index: Optional[int]) -> Optional[Json]:
    """The message's payload as an exchange body, or ``None`` when it has none."""
    if "payload" in value and "payloadBase64" in value:
        raise _fail("give `payload` or `payloadBase64`, not both", where=where, index=index)
    body: Json = {}
    if "contentType" in value:
        body["contentType"] = value["contentType"]
    if "payloadBase64" in value:
        body["base64"] = value["payloadBase64"]
        return body
    if "payload" not in value:
        if body:
            raise _fail("`contentType` describes a payload, and the message has none", where=where, index=index)
        return None
    payload = value["payload"]
    if isinstance(payload, str):
        content_type = body.get("contentType")
        if isinstance(content_type, str) and is_json_media_type(content_type):
            try:
                body["json"] = json.loads(payload)
                return body
            except ValueError:
                pass  # Declared JSON but not JSON: keep the text, so the check can say so.
        body["text"] = payload
        return body
    body["json"] = payload
    return body


def message_exchange(value: Any, *, where: str = "message", index: Optional[int] = None) -> Json:
    """Turn one message, as people write it, into a canonical ``protocol: message`` exchange.

    Args:
        value: The message object (see the module docstring).
        where: Its location, used in error messages (``messages[3]``).
        index: Its position in the input, carried on an error.

    Returns:
        The canonical exchange.

    Raises:
        ExchangeParseError: ``INPUT_MALFORMED`` naming the offending field.
    """
    if not isinstance(value, Mapping):
        raise _fail("a message must be a JSON object", where=where, index=index)
    unknown = sorted(set(value) - set(_LOOSE_KEYS))
    if unknown:
        raise _fail(f"unknown field `{unknown[0]}`", where=where, index=index)
    if "topic" in value and "channel" in value:
        raise _fail("give `channel` or `topic`, not both: they name the same thing", where=where, index=index)
    message: Json = {key: value[key] for key in ("channel", "messageId", "key", "correlationId") if key in value}
    if "topic" in value:
        message["channel"] = value["topic"]
    if "headers" in value:
        message["headers"] = _headers(value["headers"], where=f"{where}.headers", index=index)
    payload = _payload(value, where=where, index=index)
    if payload is not None:
        message["payload"] = payload
    exchange: Json = {"protocol": PROTOCOL_MESSAGE, "message": message}
    for key in ("name", "expect"):
        if key in value:
            exchange[key] = value[key]
    return normalize_exchange(exchange, where=where, index=index)


def _items(value: Any) -> Optional[Sequence[Any]]:
    """The messages a parsed JSON value holds, or ``None`` when it is not a message input."""
    if isinstance(value, list):
        return value
    if isinstance(value, Mapping):
        if set(value) == {"messages"} and isinstance(value["messages"], list):
            return value["messages"]
        return [value]
    return None


def _is_message(value: Any) -> bool:
    """Whether a JSON value reads as one message: a channel or message id, and no exchange keys."""
    return (
        isinstance(value, Mapping)
        and ("channel" in value or "topic" in value or "messageId" in value)
        and not any(key in value for key in _NOT_A_MESSAGE)
    )


def looks_like_messages(data: Union[bytes, str]) -> bool:
    """Whether an input is messages rather than exchange JSON.

    Args:
        data: The input.

    Returns:
        True for JSON holding one message, a non-empty array whose first item is a message, or
        ``{"messages": [...]}``. False for anything else, exchange JSON and unreadable input
        included (the JSON reader then reports what is wrong with it).
    """
    try:
        text = data.decode("utf-8") if isinstance(data, bytes) else data
        value = json.loads(text.lstrip("﻿"))
    except (UnicodeDecodeError, ValueError):
        return False
    if isinstance(value, Mapping) and set(value) == {"messages"}:
        return isinstance(value["messages"], list)
    items = _items(value)
    return bool(items) and _is_message(items[0])


def parse_messages(data: Union[bytes, str]) -> Json:
    """Read messages into an exchange document.

    Args:
        data: JSON text (or UTF-8 bytes): one message, an array, or ``{"messages": [...]}``.

    Returns:
        A canonical document of ``protocol: message`` exchanges, in input order.

    Raises:
        ExchangeParseError: ``INPUT_MALFORMED`` with the line for a syntax error and the message
            index for a field error; ``FORMAT_MISMATCH`` when the JSON is not messages;
            ``LIMIT_EXCEEDED`` over 5,000 messages or a payload over 2 MiB.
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
    items = _items(value)
    if items is None:
        raise ExchangeParseError("Messages must be a JSON object or an array", code="FORMAT_MISMATCH")
    if len(items) > MAX_EXCHANGES:
        return build_document(items)  # raises LIMIT_EXCEEDED with the count
    return build_document(
        (message_exchange(item, where=f"messages[{position}]", index=position) for position, item in enumerate(items)),
        empty_message="The input holds no messages",
    )
