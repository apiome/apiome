"""The exchange document, ``apiome.contract.exchange/v1`` — SCT-1.3 (#7376).

One shape for every payload a contract check reads. A user's payload arrives as a JSON body copied
from a log, a HAR from browser devtools, a raw HTTP message from a proxy or a curl command from a
ticket; the parsers beside this module (``contract_exchange_har``, ``contract_exchange_http``,
``contract_exchange_curl``) turn each into this document, so the check engine, the CLI and saved
contracts read one thing.

A **document** is ``{"format": "apiome.contract.exchange/v1", "exchanges": [...]}``. An
**exchange** is::

    {
      "name": "Get one pet",                       # optional
      "protocol": "http",                          # "http" (the default), "message", "graphql" or "grpc"
      "operation": {"operationId": "getPet"},      # optional hint, or {"method", "path"} (a template)
      "expect": "valid",                           # "valid" | "invalid" (a negative case)
      "request": {                                 # optional
        "method": "GET",
        "url": "https://api.example.com/pets/1",   # or "path": "/pets/1" + "query": [{name, value}]
        "headers": [{"name": "Accept", "value": "application/json"}],
        "body": {"contentType": "application/json", "json": {...}}   # or "text" / "base64"
      },
      "response": {"status": 200, "headers": [...], "body": {...}}  # optional
    }

An exchange with ``"protocol": "message"`` (SCT-8.1) is an event message instead of an HTTP call.
It has a ``message`` and no ``request``, ``response`` or ``operation``::

    {
      "name": "Order created",
      "protocol": "message",
      "expect": "valid",
      "message": {
        "channel": "orders/42/created",            # the address or topic it travelled on, or a channel id
        "messageId": "OrderCreated",               # optional: the message's name in the spec
        "key": "42",                               # optional: the record key (Kafka)
        "correlationId": "c-7781",                 # optional
        "headers": [{"name": "trace-id", "value": "abc"}],
        "payload": {"contentType": "application/json", "json": {...}}   # or "text" / "base64"
      }
    }

An exchange with ``"protocol": "graphql"`` (SCT-8.2) is a GraphQL call over HTTP. It is written like
an HTTP exchange — the request carries the document, the variables and the operation name, the
response the ``data`` and ``errors`` — and is checked against the version's GraphQL schema::

    {
      "name": "One user",
      "protocol": "graphql",
      "request": {"headers": [], "body": {"json": {"query": "query U($id: ID!) { user(id: $id) { name } }",
                                                     "variables": {"id": "1"}, "operationName": "U"}}},
      "response": {"status": 200, "headers": [], "body": {"json": {"data": {"user": {"name": "Ada"}}}}}
    }

It needs a ``request`` (a response is read against what its document selects), has no ``operation``
hint, and a request with no ``method``, ``url`` and ``path`` is a ``POST``.

An exchange with ``"protocol": "grpc"`` (SCT-8.3) is a unary gRPC call, checked against the version's
protobuf descriptors. Its ``operation`` names the service and the method, ``headers`` are the call's
metadata, a body is the message — ``json`` in the proto3 JSON mapping, or the wire bytes as
``base64`` — and the response's ``status`` is a gRPC status::

    {
      "name": "One order",
      "protocol": "grpc",
      "operation": {"service": "acme.orders.v1.Orders", "method": "GetOrder"},
      "request": {"headers": [], "body": {"json": {"orderId": "42"}}},
      "response": {"status": "OK", "headers": [], "body": {"base64": "CgI0Mg=="}}
    }

Its request has no ``method``, ``url``, ``path`` or ``query``; a status number is written as its name.

A message needs a ``channel``, a ``messageId`` or both. Its header names are free text (a transport
header is not an HTTP token), and its ``payload`` is a body like any other.

Rules every parser keeps:

* **Headers are ordered name / value pairs**, never a map, so a repeated header (two
  ``Set-Cookie``) survives, in the order it was sent, with its original case.
* **A body is stored decoded**: chunked transfer coding and gzip / deflate content coding are
  undone, and the message's own ``Transfer-Encoding`` / ``Content-Encoding`` headers are kept as
  they were. A body is ``json`` when its media type is JSON and it parses, ``text`` when it is
  UTF-8 without NUL characters, and ``base64`` otherwise. ``contentType`` is the message's own
  ``Content-Type``; it is left out when the source does not say, never guessed.
* **Limits**: a body holds at most :data:`MAX_BODY_BYTES` (2 MiB, decoded) and a document at most
  :data:`MAX_EXCHANGES` (5,000) exchanges. A larger input is refused with the count.
* **Nothing is redacted here.** Credentials are stripped when an exchange is *stored* (SCT-3.7);
  a check needs the headers as they were sent.

The module is pure (no I/O). ``apiome_cli/contract_exchange*.py`` and
``apiome-rest/src/app/contract_exchange*.py`` hold the same code (a parity test in apiome-rest
fails when they drift), and both read the shared golden files in
``apiome-rest/tests/golden/contract_exchange/``.
"""

from __future__ import annotations

import base64
import binascii
import json
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Union

__all__ = [
    "DIRECTIONS",
    "EXPECTATIONS",
    "ExchangeParseError",
    "FORMAT",
    "GRPC_STATUSES",
    "MAX_BODY_BYTES",
    "MAX_EXCHANGES",
    "PROTOCOLS",
    "PROTOCOL_GRAPHQL",
    "PROTOCOL_GRPC",
    "PROTOCOL_HTTP",
    "PROTOCOL_MESSAGE",
    "body_bytes",
    "build_document",
    "dump_document",
    "exchange_from_body",
    "header_value",
    "is_json_media_type",
    "make_body",
    "media_type",
    "normalize_exchange",
    "parse_exchange_json",
]

#: The document's ``format`` value; a later, incompatible shape gets a new one.
FORMAT = "apiome.contract.exchange/v1"

#: The largest body an exchange may carry, in decoded bytes (2 MiB).
MAX_BODY_BYTES = 2 * 1024 * 1024

#: The most exchanges one document may hold.
MAX_EXCHANGES = 5000

#: The protocol of an HTTP call (the default).
PROTOCOL_HTTP = "http"

#: The protocol of an event message, checked against an AsyncAPI channel and message (SCT-8.1).
PROTOCOL_MESSAGE = "message"

#: The protocol of a GraphQL call over HTTP, checked against a GraphQL schema (SCT-8.2).
PROTOCOL_GRAPHQL = "graphql"

#: The protocol of a unary gRPC call, checked against protobuf descriptors (SCT-8.3).
PROTOCOL_GRPC = "grpc"

#: Protocols an exchange may name.
PROTOCOLS = (PROTOCOL_HTTP, PROTOCOL_MESSAGE, PROTOCOL_GRAPHQL, PROTOCOL_GRPC)

#: The gRPC status names, each at the position of its number (``GRPC_STATUSES[5]`` is ``NOT_FOUND``).
GRPC_STATUSES = (
    "OK",
    "CANCELLED",
    "UNKNOWN",
    "INVALID_ARGUMENT",
    "DEADLINE_EXCEEDED",
    "NOT_FOUND",
    "ALREADY_EXISTS",
    "PERMISSION_DENIED",
    "RESOURCE_EXHAUSTED",
    "FAILED_PRECONDITION",
    "ABORTED",
    "OUT_OF_RANGE",
    "UNIMPLEMENTED",
    "INTERNAL",
    "UNAVAILABLE",
    "DATA_LOSS",
    "UNAUTHENTICATED",
)

#: What a case expects of the spec: ``valid`` (the payload fits) or ``invalid`` (it is rejected).
EXPECTATIONS = ("valid", "invalid")

#: The side a body-only input belongs to.
DIRECTIONS = ("request", "response")

_EXCHANGE_KEYS = ("name", "protocol", "operation", "expect", "request", "response", "message")
_MESSAGE_KEYS = ("channel", "messageId", "key", "correlationId", "headers", "payload")
_REQUEST_KEYS = ("method", "url", "path", "query", "headers", "body")
_RESPONSE_KEYS = ("status", "headers", "body")
_GRPC_REQUEST_KEYS = ("headers", "body")
_BODY_FORMS = ("json", "text", "base64")
_TOKEN_CHARS = frozenset("!#$%&'*+-.^_`|~0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")

Json = Dict[str, Any]


class ExchangeParseError(ValueError):
    """An input that cannot be read into an exchange document.

    Attributes:
        code: ``INPUT_MALFORMED`` (unreadable), ``FORMAT_MISMATCH`` (not the named source),
            ``INPUT_UNSUPPORTED`` (readable, but uses something no parser reads, such as a curl
            ``@file`` or a ``br`` content coding), ``LIMIT_EXCEEDED`` (a body or the exchange count
            is over the limit) or ``OPTION_INVALID`` (a filter or argument is wrong).
        line: The 1-based line of the input the problem is on, when the source has lines.
        index: The 0-based index of the exchange (or HAR entry) the problem is in, when known.
        location: A path to the offending value, e.g. ``exchanges[3].request.headers[1]``.
    """

    def __init__(
        self,
        message: str,
        *,
        code: str = "INPUT_MALFORMED",
        line: Optional[int] = None,
        index: Optional[int] = None,
        location: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.line = line
        self.index = index
        self.location = location

    def as_dict(self) -> Json:
        """The error as a JSON object (``code``, ``message`` and whichever of ``line``, ``index``,
        ``location`` are known) — the shape the shared golden files record."""
        out: Json = {"code": self.code, "message": str(self)}
        if self.line is not None:
            out["line"] = self.line
        if self.index is not None:
            out["index"] = self.index
        if self.location is not None:
            out["location"] = self.location
        return out


def _fail(message: str, *, where: str, index: Optional[int], code: str = "INPUT_MALFORMED") -> ExchangeParseError:
    """An error about the value at ``where`` (prefixed to the message)."""
    return ExchangeParseError(f"{where}: {message}", code=code, index=index, location=where)


# --------------------------------------------------------------------------------------------- bodies


def media_type(content_type: Optional[str]) -> Optional[str]:
    """The bare, lower-cased media type of a ``Content-Type`` value (no parameters), or ``None``.

    Args:
        content_type: A header value such as ``application/json; charset=utf-8``.

    Returns:
        ``application/json`` for the example; ``None`` for ``None`` or a blank value.
    """
    if not isinstance(content_type, str):
        return None
    bare = content_type.split(";", 1)[0].strip().lower()
    return bare or None


def is_json_media_type(value: Optional[str]) -> bool:
    """True for ``application/json``, any ``…+json`` suffix type, and any ``…/json`` type."""
    bare = media_type(value)
    return bare is not None and (bare.endswith("/json") or bare.endswith("+json"))


def _check_size(size: int, *, where: str, index: Optional[int]) -> None:
    """Refuse a body over :data:`MAX_BODY_BYTES`, naming its size."""
    if size > MAX_BODY_BYTES:
        raise _fail(
            f"the body is {size:,} bytes; a body holds at most {MAX_BODY_BYTES:,} bytes (2 MiB)",
            where=where,
            index=index,
            code="LIMIT_EXCEEDED",
        )


def make_body(
    data: Union[bytes, str],
    content_type: Optional[str],
    *,
    where: str = "body",
    index: Optional[int] = None,
) -> Json:
    """Classify a decoded body into its exchange form.

    Args:
        data: The body, already decoded from any transfer or content coding.
        content_type: The message's ``Content-Type`` (kept as given), or ``None`` when it has none.
        where: The location used in an error message.
        index: The exchange index used in an error.

    Returns:
        ``{"contentType"?, "json": value}`` when the media type is JSON and the text parses;
        ``{"contentType"?, "text": str}`` for UTF-8 text without NUL characters;
        ``{"contentType"?, "base64": str}`` otherwise.

    Raises:
        ExchangeParseError: ``LIMIT_EXCEEDED`` when the body is over 2 MiB.
    """
    raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    _check_size(len(raw), where=where, index=index)
    body: Json = {}
    if isinstance(content_type, str) and content_type.strip():
        body["contentType"] = content_type.strip()
    try:
        text: Optional[str] = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    if text is not None and "\x00" not in text:
        if is_json_media_type(content_type):
            try:
                body["json"] = json.loads(text)
                return body
            except ValueError:
                pass  # Declared JSON but not JSON: keep the text, so the check can say so.
        body["text"] = text
        return body
    body["base64"] = base64.b64encode(raw).decode("ascii")
    return body


def body_bytes(body: Mapping[str, Any]) -> bytes:
    """The bytes a body stands for: compact JSON, UTF-8 text or the decoded base64.

    Args:
        body: A normalized body (one of ``json``, ``text``, ``base64``).

    Returns:
        The body as it would be sent on the wire (before any content coding).
    """
    if "json" in body:
        return json.dumps(body["json"], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if "text" in body:
        return str(body["text"]).encode("utf-8")
    return base64.b64decode(str(body.get("base64") or ""))


def header_value(headers: Sequence[Mapping[str, str]], name: str) -> Optional[str]:
    """The value of the first header called ``name`` (any case), or ``None``."""
    wanted = name.lower()
    for header in headers:
        if str(header.get("name", "")).lower() == wanted:
            return str(header.get("value", ""))
    return None


# ------------------------------------------------------------------------------------- normalizing


def _string(value: Any, *, where: str, index: Optional[int], required: bool = False) -> Optional[str]:
    """A non-empty string, or ``None`` when absent and not required."""
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise _fail("must be a non-empty string", where=where, index=index)
    return value


def _pairs(value: Any, *, where: str, index: Optional[int]) -> List[Json]:
    """Ordered ``[{name, value}]`` pairs (headers or query parameters)."""
    if not isinstance(value, list):
        raise _fail("must be a list of {name, value} pairs", where=where, index=index)
    out: List[Json] = []
    for position, item in enumerate(value):
        at = f"{where}[{position}]"
        if not isinstance(item, Mapping) or set(item) != {"name", "value"}:
            raise _fail("must be an object with exactly `name` and `value`", where=at, index=index)
        if not isinstance(item["name"], str) or not item["name"]:
            raise _fail("`name` must be a non-empty string", where=at, index=index)
        if not isinstance(item["value"], str):
            raise _fail("`value` must be a string", where=at, index=index)
        out.append({"name": item["name"], "value": item["value"]})
    return out


def _header_pairs(value: Any, *, where: str, index: Optional[int]) -> List[Json]:
    """Header pairs whose names are HTTP tokens."""
    pairs = _pairs(value, where=where, index=index)
    for position, pair in enumerate(pairs):
        if not set(pair["name"]) <= _TOKEN_CHARS:
            raise _fail(f"`{pair['name']}` is not a valid header name", where=f"{where}[{position}]", index=index)
    return pairs


def _normalize_body(value: Any, *, where: str, index: Optional[int]) -> Json:
    """A body with exactly one of ``json`` / ``text`` / ``base64`` and an optional ``contentType``."""
    if not isinstance(value, Mapping):
        raise _fail("must be an object", where=where, index=index)
    unknown = sorted(set(value) - {"contentType", *_BODY_FORMS})
    if unknown:
        raise _fail(f"unknown field `{unknown[0]}`", where=where, index=index)
    forms = [form for form in _BODY_FORMS if form in value]
    if len(forms) != 1:
        raise _fail("must have exactly one of `json`, `text` or `base64`", where=where, index=index)
    body: Json = {}
    if "contentType" in value:
        body["contentType"] = _string(value["contentType"], where=f"{where}.contentType", index=index, required=True)
    form = forms[0]
    if form == "json":
        body["json"] = value["json"]
    elif form == "text":
        if not isinstance(value["text"], str):
            raise _fail("`text` must be a string", where=where, index=index)
        body["text"] = value["text"]
    else:
        if not isinstance(value["base64"], str):
            raise _fail("`base64` must be a string", where=where, index=index)
        try:
            base64.b64decode(value["base64"], validate=True)
        except (binascii.Error, ValueError) as exc:
            raise _fail("`base64` is not valid base64", where=where, index=index) from exc
        body["base64"] = value["base64"]
    _check_size(len(body_bytes(body)), where=where, index=index)
    return body


def _method(value: Any, *, where: str, index: Optional[int]) -> str:
    """An HTTP method (a token), upper-cased."""
    method = _string(value, where=where, index=index, required=True) or ""
    if not set(method) <= _TOKEN_CHARS:
        raise _fail(f"`{method}` is not an HTTP method", where=where, index=index)
    return method.upper()


def _operation(value: Any, *, where: str, index: Optional[int]) -> Json:
    """An operation hint: ``{"operationId"}`` or ``{"method", "path"}`` (a path template)."""
    if not isinstance(value, Mapping):
        raise _fail("must be an object", where=where, index=index)
    if set(value) == {"operationId"}:
        return {"operationId": _string(value["operationId"], where=f"{where}.operationId", index=index, required=True)}
    if set(value) == {"method", "path"}:
        path = _string(value["path"], where=f"{where}.path", index=index, required=True) or ""
        if not path.startswith("/"):
            raise _fail("`path` must start with `/`", where=f"{where}.path", index=index)
        return {"method": _method(value["method"], where=f"{where}.method", index=index), "path": path}
    raise _fail("must be {operationId} or {method, path}", where=where, index=index)


def _request(value: Any, *, where: str, index: Optional[int], has_operation: bool) -> Json:
    """A request side: method, url or path + query, headers, body."""
    if not isinstance(value, Mapping):
        raise _fail("must be an object", where=where, index=index)
    unknown = sorted(set(value) - set(_REQUEST_KEYS))
    if unknown:
        raise _fail(f"unknown field `{unknown[0]}`", where=where, index=index)
    if "url" in value and ("path" in value or "query" in value):
        raise _fail("give `url`, or `path` with an optional `query` — not both", where=where, index=index)
    if "query" in value and "path" not in value:
        raise _fail("`query` needs a `path`", where=where, index=index)
    request: Json = {}
    if "method" in value:
        request["method"] = _method(value["method"], where=f"{where}.method", index=index)
    if "url" in value:
        url = _string(value["url"], where=f"{where}.url", index=index, required=True) or ""
        if not (url.startswith("http://") or url.startswith("https://")):
            raise _fail(
                "`url` must be an absolute http(s) URL; use `path` for a path", where=f"{where}.url", index=index
            )
        request["url"] = url
    if "path" in value:
        path = _string(value["path"], where=f"{where}.path", index=index, required=True) or ""
        if not path.startswith("/"):
            raise _fail("`path` must start with `/`", where=f"{where}.path", index=index)
        request["path"] = path
    if "query" in value:
        request["query"] = _pairs(value["query"], where=f"{where}.query", index=index)
    if ("url" in request or "path" in request) and "method" not in request:
        raise _fail("a request with a `url` or `path` needs a `method`", where=where, index=index)
    if "method" not in request and not has_operation:
        raise _fail("a request without a `method` needs the exchange's `operation`", where=where, index=index)
    request["headers"] = _header_pairs(value.get("headers", []), where=f"{where}.headers", index=index)
    if "body" in value:
        request["body"] = _normalize_body(value["body"], where=f"{where}.body", index=index)
    return request


def _response(value: Any, *, where: str, index: Optional[int]) -> Json:
    """A response side: status, headers, body."""
    if not isinstance(value, Mapping):
        raise _fail("must be an object", where=where, index=index)
    unknown = sorted(set(value) - set(_RESPONSE_KEYS))
    if unknown:
        raise _fail(f"unknown field `{unknown[0]}`", where=where, index=index)
    status = value.get("status")
    if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
        raise _fail("`status` must be an HTTP status code (100-599)", where=f"{where}.status", index=index)
    response: Json = {"status": status}
    response["headers"] = _header_pairs(value.get("headers", []), where=f"{where}.headers", index=index)
    if "body" in value:
        response["body"] = _normalize_body(value["body"], where=f"{where}.body", index=index)
    return response


def _message(value: Any, *, where: str, index: Optional[int]) -> Json:
    """A message: channel and / or messageId, key, correlation id, headers, payload."""
    if not isinstance(value, Mapping):
        raise _fail("must be an object", where=where, index=index)
    unknown = sorted(set(value) - set(_MESSAGE_KEYS))
    if unknown:
        raise _fail(f"unknown field `{unknown[0]}`", where=where, index=index)
    if "channel" not in value and "messageId" not in value:
        raise _fail("a message needs a `channel`, a `messageId` or both", where=where, index=index)
    message: Json = {}
    for key in ("channel", "messageId", "key", "correlationId"):
        if key in value:
            message[key] = _string(value[key], where=f"{where}.{key}", index=index, required=True)
    message["headers"] = _pairs(value.get("headers", []), where=f"{where}.headers", index=index)
    if "payload" in value:
        message["payload"] = _normalize_body(value["payload"], where=f"{where}.payload", index=index)
    return message


def _normalize_message_exchange(value: Mapping[str, Any], *, where: str, index: Optional[int]) -> Json:
    """Validate an exchange whose ``protocol`` is ``message`` (see :func:`normalize_exchange`)."""
    for key in ("operation", "request", "response"):
        if key in value:
            raise _fail(
                f"a message exchange has no `{key}`; describe the message in `message`", where=where, index=index
            )
    if "message" not in value:
        raise _fail("a message exchange needs a `message`", where=where, index=index)
    exchange: Json = {}
    if "name" in value:
        exchange["name"] = _string(value["name"], where=f"{where}.name", index=index, required=True)
    exchange["protocol"] = PROTOCOL_MESSAGE
    expect = value.get("expect", "valid")
    if expect not in EXPECTATIONS:
        raise _fail("`expect` must be `valid` or `invalid`", where=f"{where}.expect", index=index)
    exchange["expect"] = expect
    exchange["message"] = _message(value["message"], where=f"{where}.message", index=index)
    return exchange


def _graphql_sides(value: Mapping[str, Any], *, where: str, index: Optional[int]) -> Mapping[str, Any]:
    """Check what only a ``protocol: graphql`` exchange asks for, and fill its ``method`` with ``POST``."""
    if "operation" in value:
        raise _fail(
            "a graphql exchange has no `operation`; its document names the fields it calls", where=where, index=index
        )
    request = value.get("request")
    if request is None:
        raise _fail(
            "a graphql exchange needs a `request`: the response is read against what its document selects",
            where=where,
            index=index,
        )
    if isinstance(request, Mapping) and not {"method", "url", "path"} & set(request):
        return {**value, "request": {"method": "POST", **request}}
    return value


def _grpc_status(value: Any, *, where: str, index: Optional[int]) -> str:
    """A gRPC status, by name or by number, as its name."""
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(GRPC_STATUSES):
        return GRPC_STATUSES[value]
    if isinstance(value, str) and value in GRPC_STATUSES:
        return value
    raise _fail("`status` must be a gRPC status: a name such as `NOT_FOUND`, or 0-16", where=where, index=index)


def _grpc_side(value: Any, keys: Sequence[str], *, where: str, index: Optional[int]) -> Json:
    """One side of a gRPC call: the status (a response's), the metadata and the message."""
    if not isinstance(value, Mapping):
        raise _fail("must be an object", where=where, index=index)
    unknown = sorted(set(value) - set(keys))
    if unknown:
        raise _fail(f"unknown field `{unknown[0]}` on a gRPC call", where=where, index=index)
    side: Json = {}
    if "status" in keys:
        side["status"] = _grpc_status(value.get("status"), where=f"{where}.status", index=index)
    side["headers"] = _header_pairs(value.get("headers", []), where=f"{where}.headers", index=index)
    if "body" in value:
        side["body"] = _normalize_body(value["body"], where=f"{where}.body", index=index)
    return side


def _normalize_grpc_exchange(value: Mapping[str, Any], *, where: str, index: Optional[int]) -> Json:
    """Validate an exchange whose ``protocol`` is ``grpc`` (see :func:`normalize_exchange`)."""
    if "message" in value:
        raise _fail("`message` needs `protocol: message`", where=where, index=index)
    if "request" not in value and "response" not in value:
        raise _fail("an exchange needs a `request`, a `response` or both", where=where, index=index)
    operation = value.get("operation")
    if not isinstance(operation, Mapping) or set(operation) != {"service", "method"}:
        raise _fail("a grpc exchange needs an `operation` of {service, method}", where=where, index=index)
    exchange: Json = {}
    if "name" in value:
        exchange["name"] = _string(value["name"], where=f"{where}.name", index=index, required=True)
    exchange["protocol"] = PROTOCOL_GRPC
    exchange["operation"] = {
        key: _string(operation[key], where=f"{where}.operation.{key}", index=index, required=True)
        for key in ("service", "method")
    }
    expect = value.get("expect", "valid")
    if expect not in EXPECTATIONS:
        raise _fail("`expect` must be `valid` or `invalid`", where=f"{where}.expect", index=index)
    exchange["expect"] = expect
    for side, keys in (("request", _GRPC_REQUEST_KEYS), ("response", _RESPONSE_KEYS)):
        if side in value:
            exchange[side] = _grpc_side(value[side], keys, where=f"{where}.{side}", index=index)
    return exchange


def normalize_exchange(value: Any, *, where: str = "exchange", index: Optional[int] = None) -> Json:
    """Validate one exchange and return it in canonical form.

    Canonical form: keys in a fixed order, ``protocol`` and ``expect`` filled with their defaults,
    ``headers`` always present (possibly empty), methods upper-cased, nothing else changed. A
    ``protocol: message`` exchange holds a ``message`` instead of a request and a response; a
    ``protocol: graphql`` request that names no method, URL or path gets ``POST``; a
    ``protocol: grpc`` response's ``status`` is written as its name.

    Args:
        value: The exchange as read from JSON or built by a parser.
        where: Its location, used in error messages (``exchanges[3]``).
        index: Its position in the document, carried on an error.

    Returns:
        The canonical exchange.

    Raises:
        ExchangeParseError: Naming the offending field.
    """
    if not isinstance(value, Mapping):
        raise _fail("an exchange must be a JSON object", where=where, index=index)
    unknown = sorted(set(value) - set(_EXCHANGE_KEYS))
    if unknown:
        raise _fail(f"unknown field `{unknown[0]}`", where=where, index=index)
    if value.get("protocol") == PROTOCOL_MESSAGE:
        return _normalize_message_exchange(value, where=where, index=index)
    if value.get("protocol") == PROTOCOL_GRPC:
        return _normalize_grpc_exchange(value, where=where, index=index)
    if "message" in value:
        raise _fail("`message` needs `protocol: message`", where=where, index=index)
    if value.get("protocol") == PROTOCOL_GRAPHQL:
        value = _graphql_sides(value, where=where, index=index)
    if "request" not in value and "response" not in value:
        raise _fail("an exchange needs a `request`, a `response` or both", where=where, index=index)
    exchange: Json = {}
    if "name" in value:
        exchange["name"] = _string(value["name"], where=f"{where}.name", index=index, required=True)
    protocol = value.get("protocol", "http")
    if protocol not in PROTOCOLS:
        raise _fail(f"`protocol` must be one of {', '.join(PROTOCOLS)}", where=f"{where}.protocol", index=index)
    exchange["protocol"] = protocol
    if "operation" in value:
        exchange["operation"] = _operation(value["operation"], where=f"{where}.operation", index=index)
    expect = value.get("expect", "valid")
    if expect not in EXPECTATIONS:
        raise _fail("`expect` must be `valid` or `invalid`", where=f"{where}.expect", index=index)
    exchange["expect"] = expect
    if "request" in value:
        exchange["request"] = _request(
            value["request"], where=f"{where}.request", index=index, has_operation="operation" in exchange
        )
    if "response" in value:
        exchange["response"] = _response(value["response"], where=f"{where}.response", index=index)
    return exchange


# -------------------------------------------------------------------------------------- documents


def build_document(
    exchanges: Iterable[Mapping[str, Any]], *, empty_message: str = "The input holds no exchanges"
) -> Json:
    """Wrap canonical exchanges in a document, enforcing :data:`MAX_EXCHANGES`.

    Args:
        exchanges: Canonical exchanges (from :func:`normalize_exchange` or a parser). The whole
            iterable is counted, so a refusal can say how many there were.
        empty_message: The refusal when there are none.

    Returns:
        ``{"format": FORMAT, "exchanges": [...]}``.

    Raises:
        ExchangeParseError: ``LIMIT_EXCEEDED`` with the count, or ``INPUT_MALFORMED`` when empty.
    """
    kept: List[Json] = []
    count = 0
    for exchange in exchanges:
        count += 1
        if count <= MAX_EXCHANGES:
            kept.append(dict(exchange))
    if count > MAX_EXCHANGES:
        raise ExchangeParseError(
            f"The input holds {count:,} exchanges; a document holds at most {MAX_EXCHANGES:,}. "
            "Split it, or filter it down.",
            code="LIMIT_EXCEEDED",
        )
    if count == 0:
        raise ExchangeParseError(empty_message, code="INPUT_MALFORMED")
    return {"format": FORMAT, "exchanges": kept}


def dump_document(document: Mapping[str, Any]) -> str:
    """The canonical JSON text of a document: two-space indent, UTF-8, a trailing newline."""
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def _text(data: Union[bytes, str]) -> str:
    """Decode an input as UTF-8 (a byte-order mark is dropped)."""
    if isinstance(data, bytes):
        try:
            data = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ExchangeParseError(f"The input is not UTF-8 text (byte {exc.start})", code="INPUT_MALFORMED") from exc
    return data[1:] if data.startswith("﻿") else data


def parse_exchange_json(data: Union[bytes, str]) -> Json:
    """Read exchange JSON: a document, one exchange, or an array of exchanges.

    Args:
        data: The JSON text (or UTF-8 bytes).

    Returns:
        A canonical document.

    Raises:
        ExchangeParseError: ``INPUT_MALFORMED`` with the line for a syntax error and the exchange
            index for a field error; ``FORMAT_MISMATCH`` for another ``format`` or a HAR;
            ``LIMIT_EXCEEDED`` over 5,000 exchanges.
    """
    text = _text(data)
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ExchangeParseError(
            f"line {exc.lineno}, column {exc.colno}: not valid JSON ({exc.msg})", line=exc.lineno
        ) from exc
    items: Sequence[Any]
    if isinstance(value, Mapping) and "format" in value:
        if value["format"] != FORMAT:
            raise ExchangeParseError(
                f"`format` is {value['format']!r}; this reader reads {FORMAT!r}", code="FORMAT_MISMATCH"
            )
        unknown = sorted(set(value) - {"format", "exchanges"})
        if unknown:
            raise ExchangeParseError(f"unknown document field `{unknown[0]}`", location=unknown[0])
        if not isinstance(value.get("exchanges"), list):
            raise ExchangeParseError("`exchanges` must be a list", location="exchanges")
        items = value["exchanges"]
    elif isinstance(value, Mapping) and isinstance(value.get("log"), Mapping):
        raise ExchangeParseError("This is a HAR capture; read it as `har`", code="FORMAT_MISMATCH")
    elif isinstance(value, list):
        items = value
    elif isinstance(value, Mapping):
        items = [value]
    else:
        raise ExchangeParseError("Exchange JSON must be an object or an array", code="FORMAT_MISMATCH")
    if len(items) > MAX_EXCHANGES:
        return build_document(items)  # raises LIMIT_EXCEEDED with the count
    return build_document(
        normalize_exchange(item, where=f"exchanges[{position}]", index=position) for position, item in enumerate(items)
    )


def exchange_from_body(
    data: Union[bytes, str],
    *,
    direction: str,
    operation: Mapping[str, Any],
    status: Optional[int] = None,
    content_type: Optional[str] = None,
    name: Optional[str] = None,
    expect: str = "valid",
) -> Json:
    """Build an exchange from a body alone (``--request-body`` / ``--response-body``).

    A body says nothing about where it was sent, so the caller names the operation and the
    direction, and a response body needs its status.

    Args:
        data: The body.
        direction: ``request`` or ``response``.
        operation: ``{"operationId"}`` or ``{"method", "path"}``.
        status: The response status (required for ``response``).
        content_type: The body's media type. When ``None``, a body that parses as JSON is
            ``application/json`` (the caller gave a JSON file) and anything else has none.
        name: An optional exchange name.
        expect: ``valid`` or ``invalid``.

    Returns:
        A canonical exchange with only that side.

    Raises:
        ExchangeParseError: ``OPTION_INVALID`` for a bad direction, a missing status or operation.
    """
    if direction not in DIRECTIONS:
        raise ExchangeParseError("direction must be `request` or `response`", code="OPTION_INVALID")
    if not isinstance(operation, Mapping) or not operation:
        raise ExchangeParseError(
            "a body on its own needs the operation (an operationId, or a method and path)", code="OPTION_INVALID"
        )
    if direction == "response" and status is None:
        raise ExchangeParseError("a response body needs its status", code="OPTION_INVALID")
    if content_type is None:
        try:
            json.loads(_text(data))
            content_type = "application/json"
        except (ValueError, ExchangeParseError):
            content_type = None
    body = make_body(data, content_type, where=f"{direction}.body")
    exchange: Json = {"operation": dict(operation), "expect": expect}
    if name is not None:
        exchange["name"] = name
    if direction == "request":
        exchange["request"] = {"body": body}
    else:
        exchange["response"] = {"status": status, "body": body}
    return normalize_exchange(exchange)
