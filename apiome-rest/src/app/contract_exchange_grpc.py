"""gRPC calls as exchanges — SCT-8.3 (#7420).

A gRPC call copied from ``grpcurl``, a client's log or a test fixture is a service, a method, a
request message and what came back. :func:`parse_grpc_calls` reads such calls, written the way
people write them, into ``protocol: grpc`` exchanges of an ``apiome.contract.exchange/v1`` document.

The input is JSON: one call or an array of calls. A call is::

    {
      "name": "One order",                     # optional
      "expect": "valid",                       # optional: "valid" (default) or "invalid"
      "service": "acme.orders.v1.Orders",
      "method": "GetOrder",
      "metadata": {"x-tenant": "acme"},        # optional: a map, or [{name, value}] pairs
      "request": {"orderId": "42"},            # proto3 JSON — or "requestBase64": "…" for the bytes
      "reply": {"id": "42"},                   # optional: proto3 JSON — or "replyBase64": "…"
      "status": "OK",                          # optional: name (any case) or number; OK with a reply
      "replyMetadata": {"x-cache": "hit"}      # optional: initial metadata and trailers
    }

A call needs a request, a reply or a ``status``. Nothing is guessed: a message is kept as given and
read against its descriptor by the check.

The module is pure (no I/O). ``apiome_cli/contract_exchange_grpc.py`` and
``apiome-rest/src/app/contract_exchange_grpc.py`` hold the same code (the parity test in
apiome-rest fails when they drift).
"""

from __future__ import annotations

import json
from typing import Any, List, Mapping, Optional, Union

from .contract_exchange import (
    MAX_EXCHANGES,
    PROTOCOL_GRPC,
    ExchangeParseError,
    Json,
    build_document,
    normalize_exchange,
)

__all__ = ["grpc_exchange", "looks_like_grpc_calls", "parse_grpc_calls"]

_CALL_KEYS = (
    "name",
    "expect",
    "service",
    "method",
    "metadata",
    "request",
    "requestBase64",
    "reply",
    "replyBase64",
    "replyMetadata",
    "status",
)

#: Keys that say a JSON object is something else: an exchange, a document or a HAR capture.
_NOT_A_CALL = ("format", "exchanges", "protocol", "response", "message", "operation", "log")


def _fail(message: str, *, where: str, index: Optional[int]) -> ExchangeParseError:
    """An error about the value at ``where`` (prefixed to the message)."""
    return ExchangeParseError(f"{where}: {message}", code="INPUT_MALFORMED", index=index, location=where)


def _metadata(value: Any, *, where: str, index: Optional[int]) -> List[Json]:
    """Metadata as ordered ``{name, value}`` pairs, from a map of texts or from pairs."""
    if isinstance(value, Mapping):
        return [{"name": str(name), "value": item} for name, item in value.items()]
    if isinstance(value, list):
        return value  # Pairs already: the exchange normalizer checks them.
    raise _fail("must be a map of names to values, or a list of {name, value} pairs", where=where, index=index)


def _message(value: Mapping[str, Any], key: str, *, where: str, index: Optional[int]) -> Optional[Json]:
    """The message under ``key`` (proto3 JSON) or ``<key>Base64`` (bytes) as a body, or ``None``."""
    encoded = f"{key}Base64"
    if key in value and encoded in value:
        raise _fail(f"give `{key}` or `{encoded}`, not both", where=where, index=index)
    if encoded in value:
        return {"base64": value[encoded]}
    return {"json": value[key]} if key in value else None


def grpc_exchange(value: Any, *, where: str = "call", index: Optional[int] = None) -> Json:
    """Turn one gRPC call, as people write it, into a canonical ``protocol: grpc`` exchange.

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
        raise _fail("a gRPC call must be a JSON object", where=where, index=index)
    unknown = sorted(set(value) - set(_CALL_KEYS))
    if unknown:
        raise _fail(f"unknown field `{unknown[0]}`", where=where, index=index)
    if "service" not in value or "method" not in value:
        raise _fail("a gRPC call needs a `service` and a `method`", where=where, index=index)
    exchange: Json = {
        "protocol": PROTOCOL_GRPC,
        "operation": {"service": value["service"], "method": value["method"]},
    }
    request = _message(value, "request", where=where, index=index)
    if request is not None or "metadata" in value:
        exchange["request"] = {"headers": _metadata(value.get("metadata", []), where=f"{where}.metadata", index=index)}
        if request is not None:
            exchange["request"]["body"] = request
    reply = _message(value, "reply", where=where, index=index)
    if reply is not None or "status" in value:
        status = value.get("status", "OK")
        exchange["response"] = {
            "status": status.upper() if isinstance(status, str) else status,
            "headers": _metadata(value.get("replyMetadata", []), where=f"{where}.replyMetadata", index=index),
        }
        if reply is not None:
            exchange["response"]["body"] = reply
    elif "replyMetadata" in value:
        raise _fail("`replyMetadata` describes a reply, and the call has none", where=where, index=index)
    for key in ("name", "expect"):
        if key in value:
            exchange[key] = value[key]
    return normalize_exchange(exchange, where=where, index=index)


def looks_like_grpc_calls(data: Union[bytes, str]) -> bool:
    """Whether an input is gRPC calls rather than exchange JSON.

    Args:
        data: The input.

    Returns:
        True for JSON holding one call (an object with a ``service`` and a ``method`` text and no
        exchange keys) or a non-empty array whose first item is one. False for anything else,
        unreadable input included (the JSON reader then reports what is wrong with it).
    """
    try:
        text = data.decode("utf-8") if isinstance(data, bytes) else data
        value = json.loads(text.lstrip("\ufeff"))
    except (UnicodeDecodeError, ValueError):
        return False
    if isinstance(value, list):
        value = value[0] if value else None
    return (
        isinstance(value, Mapping)
        and isinstance(value.get("service"), str)
        and isinstance(value.get("method"), str)
        and not any(key in value for key in _NOT_A_CALL)
    )


def parse_grpc_calls(data: Union[bytes, str]) -> Json:
    """Read gRPC calls into an exchange document.

    Args:
        data: JSON text (or UTF-8 bytes): one call or an array of calls.

    Returns:
        A canonical document of ``protocol: grpc`` exchanges, in input order.

    Raises:
        ExchangeParseError: ``INPUT_MALFORMED`` with the line for a syntax error and the call's
            index for a field error; ``FORMAT_MISMATCH`` when the JSON is not calls;
            ``LIMIT_EXCEEDED`` over 5,000 calls or a message over 2 MiB.
    """
    if isinstance(data, bytes):
        try:
            data = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ExchangeParseError(f"The input is not UTF-8 text (byte {exc.start})", code="INPUT_MALFORMED") from exc
    try:
        value = json.loads(data.lstrip("\ufeff"))
    except json.JSONDecodeError as exc:
        raise ExchangeParseError(
            f"line {exc.lineno}, column {exc.colno}: not valid JSON ({exc.msg})", line=exc.lineno
        ) from exc
    if not isinstance(value, (list, Mapping)):
        raise ExchangeParseError("gRPC calls must be a JSON object or an array", code="FORMAT_MISMATCH")
    items = value if isinstance(value, list) else [value]
    if len(items) > MAX_EXCHANGES:
        return build_document(items)  # raises LIMIT_EXCEEDED with the count
    return build_document(
        (grpc_exchange(item, where=f"calls[{position}]", index=position) for position, item in enumerate(items)),
        empty_message="The input holds no gRPC calls",
    )
