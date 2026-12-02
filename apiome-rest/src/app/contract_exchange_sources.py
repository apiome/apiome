"""One entry point for every exchange source — SCT-1.3 (#7376).

:func:`parse_exchange_input` reads any supported input into an ``apiome.contract.exchange/v1``
document, either from a named source or by looking at the input:

========  ===========================================================  ==============================
Source    Input                                                         Reader
========  ===========================================================  ==============================
``json``  A document, one exchange object, or an array of exchanges    :func:`parse_exchange_json`
``har``   A HAR 1.2 capture (``{"log": {"entries": …}}``)              :func:`parse_har`
``http``  Raw HTTP/1.1 request and / or response messages               :func:`parse_http_messages`
``curl``  One curl command                                              :func:`parse_curl`
``message``  Event messages: one, an array, or ``{"messages": […]}``   :func:`parse_messages`
``graphql``  GraphQL calls: ``{"query", "variables", …}``, or an array :func:`parse_graphql_calls`
``grpc``  gRPC calls: ``{"service", "method", …}``, or an array          :func:`parse_grpc_calls`
========  ===========================================================  ==============================

A body on its own is not detected — it needs the operation and direction, so it goes through
:func:`~.contract_exchange.exchange_from_body`.
"""

from __future__ import annotations

from typing import Optional, Union

from .contract_exchange import ExchangeParseError, Json, parse_exchange_json
from .contract_exchange_curl import looks_like_curl, parse_curl
from .contract_exchange_graphql import looks_like_graphql_calls, parse_graphql_calls
from .contract_exchange_grpc import looks_like_grpc_calls, parse_grpc_calls
from .contract_exchange_har import HarFilters, is_har_text, parse_har
from .contract_exchange_http import looks_like_http, parse_http_messages
from .contract_exchange_message import looks_like_messages, parse_messages

__all__ = ["SOURCES", "detect_source", "parse_exchange_input"]

#: Every source :func:`parse_exchange_input` reads.
SOURCES = ("json", "har", "http", "curl", "message", "graphql", "grpc")


def detect_source(data: Union[bytes, str]) -> str:
    """Name the source an input looks like.

    Args:
        data: The input (text or bytes; only its start is looked at).

    Returns:
        One of :data:`SOURCES`.

    Raises:
        ExchangeParseError: ``FORMAT_MISMATCH`` when it looks like none of them.
    """
    head = data[:8192].decode("utf-8", "replace") if isinstance(data, bytes) else data[:8192]
    head = head.lstrip("﻿")
    stripped = head.lstrip()
    if is_har_text(stripped):
        return "har"
    if stripped[:1] in ("{", "["):
        # Messages, GraphQL calls and gRPC calls are JSON too; the whole input is read to tell them apart.
        if looks_like_messages(data):
            return "message"
        if looks_like_grpc_calls(data):
            return "grpc"
        return "graphql" if looks_like_graphql_calls(data) else "json"
    if looks_like_curl(stripped):
        return "curl"
    if looks_like_http(data[:8192] if isinstance(data, bytes) else head):
        return "http"
    raise ExchangeParseError(
        "The input is not exchange JSON, a HAR capture, an HTTP message or a curl command",
        code="FORMAT_MISMATCH",
    )


def parse_exchange_input(
    data: Union[bytes, str], *, source: Optional[str] = None, har_filters: Optional[HarFilters] = None
) -> Json:
    """Read an input into a document.

    Args:
        data: The input. Pass bytes for a raw HTTP message with a binary or compressed body.
        source: One of :data:`SOURCES`, or ``None`` to detect it.
        har_filters: Entry filters, for a HAR (refused for any other source).

    Returns:
        A canonical document.

    Raises:
        ExchangeParseError: ``OPTION_INVALID`` for an unknown source or filters on a non-HAR
            input; otherwise whatever the source's reader raises.
    """
    if source is None:
        source = detect_source(data)
    if source not in SOURCES:
        raise ExchangeParseError(f"source must be one of {', '.join(SOURCES)}", code="OPTION_INVALID")
    if har_filters is not None and source != "har":
        raise ExchangeParseError("entry filters apply to a HAR capture only", code="OPTION_INVALID")
    if source == "json":
        return parse_exchange_json(data)
    if source == "har":
        return parse_har(data, har_filters)
    if source == "http":
        return parse_http_messages(data)
    if source == "message":
        return parse_messages(data)
    if source == "graphql":
        return parse_graphql_calls(data)
    if source == "grpc":
        return parse_grpc_calls(data)
    return parse_curl(data)
