"""HAR 1.2 captures into exchange documents — SCT-1.3 (#7376).

A HAR is what browser devtools (Network → *Save all as HAR*), Charles, Fiddler or mitmproxy write:
``{"log": {"entries": [{request, response, …}, …]}}``. Each entry becomes one exchange.

It reads HAR the way ``app/har_parser.py`` (the HAR import, MFI-32.2) does — ``{name, value}``
pair lists, a ``mimeType`` that may carry parameters, a response ``content.encoding: base64`` —
but keeps what that import throws away, because a check needs the exchange as it was sent:
headers are kept in order (only HTTP/2 pseudo-headers such as ``:authority`` are dropped), nothing
is redacted (SCT-3.7 redacts at storage), and no entry is classified as noise.

**Streaming.** :func:`iter_har_exchanges` walks the text to ``log.entries`` and decodes one entry
at a time, so a large capture never becomes one big tree; entries after the
:data:`~.contract_exchange.MAX_EXCHANGES` limit are only counted.

**Filters** (:class:`HarFilters`) keep the entries whose URL, method and status match, so a
capture of a whole page can be narrowed to the API under test.

**Request bodies.** ``postData.text`` is the body; when a tool wrote only ``postData.params`` (a
form), the body is rebuilt from them — URL-encoded, or ``multipart/form-data`` with the boundary
the ``mimeType`` names. A ``postData.encoding: base64`` (written by some tools and by
:func:`document_to_har`) is decoded.
"""

from __future__ import annotations

import base64
import binascii
import fnmatch
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple, Union
from urllib.parse import parse_qsl, urlencode, urlsplit

from .contract_exchange import (
    ExchangeParseError,
    Json,
    body_bytes,
    build_document,
    make_body,
    media_type,
    normalize_exchange,
)

__all__ = [
    "HarEntry",
    "HarFilters",
    "document_to_har",
    "is_har_text",
    "iter_har_entries",
    "iter_har_exchanges",
    "parse_har",
]

_DECODER = json.JSONDecoder()
_WHITESPACE = re.compile(r"[ \t\n\r]*")
_STATUS_PATTERN = re.compile(r"^(?:[1-5]\d\d|[1-5]xx)$", re.IGNORECASE)
_HAR_START = re.compile(r'^\s*\{\s*"log"\s*:')
#: The boundary used when a multipart form's ``mimeType`` names none.
DEFAULT_BOUNDARY = "apiome-exchange-boundary"


@dataclass(frozen=True)
class HarFilters:
    """Which HAR entries to read. Each filter keeps an entry when any of its values matches; the
    filters together keep an entry when all of them do. Empty filters keep everything.

    Attributes:
        urls: URL patterns. A pattern with ``*`` or ``?`` is a glob over the whole URL
            (``https://api.example.com/v1/*``); any other pattern matches as a substring.
        methods: HTTP methods (any case).
        statuses: Status codes (``201``) or classes (``2xx``). An entry with no response (status
            ``0``, a request the browser blocked) never matches a status filter.
    """

    urls: Tuple[str, ...] = ()
    methods: Tuple[str, ...] = ()
    statuses: Tuple[str, ...] = ()

    def validate(self) -> None:
        """Refuse a malformed status filter.

        Raises:
            ExchangeParseError: ``OPTION_INVALID`` naming the bad value.
        """
        for status in self.statuses:
            if not _STATUS_PATTERN.match(str(status)):
                raise ExchangeParseError(
                    f"status filter {status!r} must be a code such as 200 or a class such as 2xx",
                    code="OPTION_INVALID",
                )

    def matches(self, *, url: str, method: str, status: int) -> bool:
        """True when an entry with this URL, method and status is kept."""
        if self.urls and not any(_url_matches(pattern, url) for pattern in self.urls):
            return False
        if self.methods and method.upper() not in {m.upper() for m in self.methods}:
            return False
        if self.statuses and not any(_status_matches(str(pattern), status) for pattern in self.statuses):
            return False
        return True


def _url_matches(pattern: str, url: str) -> bool:
    """Glob when the pattern has a wildcard, otherwise a substring test."""
    if "*" in pattern or "?" in pattern:
        return fnmatch.fnmatchcase(url, pattern)
    return pattern in url


def _status_matches(pattern: str, status: int) -> bool:
    """``2xx`` matches 200–299; ``204`` matches 204 only; status 0 matches nothing."""
    if status <= 0:
        return False
    if pattern.lower().endswith("xx"):
        return str(status)[0] == pattern[0]
    return str(status) == pattern


def is_har_text(text: str) -> bool:
    """True when the text starts like a HAR capture (``{"log": …``)."""
    return bool(_HAR_START.match(text[:4096].lstrip("﻿")))


# ---------------------------------------------------------------------------------------- walking


def _line_of(text: str, position: int) -> int:
    """The 1-based line of a character offset."""
    return text.count("\n", 0, position) + 1


class _Walker:
    """Reads a JSON text member by member without decoding the members it skips into a tree it
    keeps (each skipped value is decoded and dropped)."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0

    def _error(self, message: str, position: Optional[int] = None) -> ExchangeParseError:
        line = _line_of(self.text, self.pos if position is None else position)
        return ExchangeParseError(f"line {line}: {message}", line=line)

    def skip_ws(self) -> None:
        match = _WHITESPACE.match(self.text, self.pos)
        self.pos = match.end() if match else self.pos

    def peek(self) -> str:
        self.skip_ws()
        return self.text[self.pos : self.pos + 1]

    def expect(self, char: str) -> None:
        if self.peek() != char:
            found = self.text[self.pos : self.pos + 1] or "the end of the input"
            raise self._error(f"expected `{char}` but found `{found}` (is the capture cut off?)")
        self.pos += 1

    def value(self) -> Tuple[Any, int]:
        """Decode the value at the cursor; returns it with its start offset."""
        self.skip_ws()
        start = self.pos
        try:
            value, self.pos = _DECODER.raw_decode(self.text, self.pos)
        except json.JSONDecodeError as exc:
            raise self._error(f"not valid JSON ({exc.msg})", exc.pos) from exc
        return value, start

    def members(self) -> Iterator[str]:
        """Yield each key of the object at the cursor, leaving the cursor on its value. The caller
        must consume the value (``value()`` or a nested walk) before asking for the next key."""
        self.expect("{")
        if self.peek() == "}":
            self.pos += 1
            return
        while True:
            key, _ = self.value()
            if not isinstance(key, str):
                raise self._error("an object key must be a string")
            self.expect(":")
            yield key
            if self.peek() == ",":
                self.pos += 1
                continue
            self.expect("}")
            return


def _iter_entries(text: str) -> Iterator[Tuple[int, Any, int]]:
    """Yield ``(index, entry, start offset)`` for each member of ``log.entries``.

    Raises:
        ExchangeParseError: ``FORMAT_MISMATCH`` without a ``log`` object; ``INPUT_MALFORMED``
            with the line for a syntax error or a ``log`` without an ``entries`` list.
    """
    walker = _Walker(text)
    if walker.peek() != "{":
        raise ExchangeParseError("Not a HAR capture: a HAR file is a JSON object with a `log`", code="FORMAT_MISMATCH")
    for key in walker.members():
        if key != "log":
            walker.value()
            continue
        if walker.peek() != "{":
            raise ExchangeParseError("Not a HAR capture: `log` must be an object", code="FORMAT_MISMATCH")
        for log_key in walker.members():
            if log_key != "entries":
                walker.value()
                continue
            if walker.peek() != "[":
                raise walker._error("`log.entries` must be a list")
            walker.pos += 1
            index = 0
            if walker.peek() == "]":
                return
            while True:
                entry, start = walker.value()
                yield index, entry, start
                index += 1
                if walker.peek() == ",":
                    walker.pos += 1
                    continue
                walker.expect("]")
                return
        raise ExchangeParseError("The HAR capture's `log` has no `entries` list")
    raise ExchangeParseError("Not a HAR capture: a HAR file is a JSON object with a `log`", code="FORMAT_MISMATCH")


# ------------------------------------------------------------------------------------- converting


def _pairs(value: Any) -> List[Json]:
    """A HAR ``[{name, value}]`` list as exchange pairs; HTTP/2 pseudo-headers are dropped."""
    out: List[Json] = []
    if not isinstance(value, list):
        return out
    for item in value:
        if isinstance(item, Mapping) and isinstance(item.get("name"), str) and item["name"]:
            if item["name"].startswith(":"):
                continue
            raw = item.get("value")
            out.append(
                {"name": item["name"], "value": raw if isinstance(raw, str) else ("" if raw is None else str(raw))}
            )
    return out


def _content_type(mime: Any) -> Optional[str]:
    """A HAR ``mimeType`` as a content type; empty and ``x-unknown`` (Chrome's "none") are ``None``."""
    if not isinstance(mime, str) or not mime.strip() or mime.strip().lower() == "x-unknown":
        return None
    return mime.strip()


def _boundary(content_type: str) -> Optional[str]:
    """The ``boundary`` parameter of a multipart content type."""
    match = re.search(r';\s*boundary="?([^";]+)"?', content_type, re.IGNORECASE)
    return match.group(1) if match else None


def _params_body(params: Sequence[Mapping[str, Any]], content_type: Optional[str]) -> Tuple[bytes, str]:
    """Rebuild a form body from ``postData.params``.

    Returns:
        The body bytes and the content type to record (a multipart type gains a boundary when the
        ``mimeType`` named none).
    """
    if media_type(content_type) == "multipart/form-data":
        assert content_type is not None
        boundary = _boundary(content_type)
        if boundary is None:
            boundary = DEFAULT_BOUNDARY
            content_type = f"{content_type.split(';', 1)[0].strip()}; boundary={boundary}"
        parts: List[str] = []
        for param in params:
            disposition = f'Content-Disposition: form-data; name="{param.get("name", "")}"'
            if isinstance(param.get("fileName"), str):
                disposition += f'; filename="{param["fileName"]}"'
            lines = [f"--{boundary}", disposition]
            if isinstance(param.get("contentType"), str) and param["contentType"]:
                lines.append(f"Content-Type: {param['contentType']}")
            lines += ["", str(param.get("value") or "")]
            parts.append("\r\n".join(lines))
        return ("\r\n".join(parts) + f"\r\n--{boundary}--\r\n").encode("utf-8"), content_type
    pairs = [(str(p.get("name", "")), str(p.get("value") or "")) for p in params]
    return urlencode(pairs).encode("utf-8"), content_type or "application/x-www-form-urlencoded"


def _decoded(text: str, encoding: Any, *, where: str, index: int) -> bytes:
    """``text`` as bytes, decoding base64 when ``encoding`` says so."""
    if str(encoding or "").lower() != "base64":
        return text.encode("utf-8")
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ExchangeParseError(
            f"{where}: `encoding` is base64 but the text is not base64", index=index, location=where
        ) from exc


def _request_body(post: Mapping[str, Any], *, where: str, index: int) -> Optional[Json]:
    """The exchange body of a ``postData``, or ``None`` when it is empty."""
    content_type = _content_type(post.get("mimeType"))
    text = post.get("text")
    params = post.get("params")
    if isinstance(text, str) and text:
        raw = _decoded(text, post.get("encoding") or post.get("_encoding"), where=f"{where}.text", index=index)
    elif isinstance(params, list) and params:
        raw, content_type = _params_body([p for p in params if isinstance(p, Mapping)], content_type)
    else:
        return None
    return make_body(raw, content_type, where=f"{where}", index=index)


def _response_side(response: Mapping[str, Any], *, where: str, index: int) -> Optional[Json]:
    """The response side of an entry, or ``None`` for status 0 (no response was received)."""
    status = response.get("status")
    if isinstance(status, bool) or not isinstance(status, int) or status <= 0:
        return None
    side: Json = {"status": status, "headers": _pairs(response.get("headers"))}
    content = response.get("content") if isinstance(response.get("content"), Mapping) else {}
    text = content.get("text")
    if isinstance(text, str) and text:
        raw = _decoded(text, content.get("encoding"), where=f"{where}.content", index=index)
        side["body"] = make_body(raw, _content_type(content.get("mimeType")), where=f"{where}.content", index=index)
    return side


def _entry_parts(entry: Any, index: int) -> Tuple[Mapping[str, Any], str, str, Mapping[str, Any], int]:
    """The request, method, URL, response and status of an entry (for filtering before converting)."""
    where = f"log.entries[{index}]"
    if not isinstance(entry, Mapping):
        raise ExchangeParseError(f"{where} must be an object", index=index, location=where)
    request = entry.get("request")
    if not isinstance(request, Mapping) or not isinstance(request.get("url"), str) or not request["url"].strip():
        raise ExchangeParseError(f"{where} has no `request.url`", index=index, location=f"{where}.request.url")
    method = request.get("method")
    if not isinstance(method, str) or not method.strip():
        raise ExchangeParseError(f"{where} has no `request.method`", index=index, location=f"{where}.request.method")
    response = entry.get("response") if isinstance(entry.get("response"), Mapping) else {}
    status = response.get("status")
    status = status if isinstance(status, int) and not isinstance(status, bool) else 0
    return request, method.strip(), request["url"].strip(), response, status


def _entry_exchange(request: Mapping[str, Any], method: str, url: str, response: Mapping[str, Any], index: int) -> Json:
    """Convert one HAR entry into a canonical exchange."""
    where = f"log.entries[{index}]"
    if not (url.startswith("http://") or url.startswith("https://")):
        raise ExchangeParseError(
            f"{where}.request.url is not an http(s) URL", index=index, location=f"{where}.request.url"
        )
    side: Json = {"method": method, "url": url, "headers": _pairs(request.get("headers"))}
    post = request.get("postData")
    if isinstance(post, Mapping):
        body = _request_body(post, where=f"{where}.request.postData", index=index)
        if body is not None:
            side["body"] = body
    exchange: Json = {"request": side}
    answer = _response_side(response, where=f"{where}.response", index=index)
    if answer is not None:
        exchange["response"] = answer
    return normalize_exchange(exchange, where=where, index=index)


def _text(data: Union[bytes, str]) -> str:
    """Decode the capture as UTF-8, dropping a byte-order mark."""
    if isinstance(data, bytes):
        try:
            data = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ExchangeParseError(f"The HAR capture is not UTF-8 text (byte {exc.start})") from exc
    return data[1:] if data.startswith("﻿") else data


def iter_har_exchanges(data: Union[bytes, str], filters: Optional[HarFilters] = None) -> Iterator[Json]:
    """Yield one canonical exchange per kept HAR entry, reading entries one at a time.

    Args:
        data: The HAR text (or UTF-8 bytes).
        filters: Which entries to keep (all when ``None``).

    Yields:
        Canonical exchanges, in capture order.

    Raises:
        ExchangeParseError: With the line for a syntax error, or the entry index for an entry that
            cannot be read.
    """
    filters = filters or HarFilters()
    filters.validate()
    text = _text(data)
    for index, entry, start in _iter_entries(text):
        try:
            request, method, url, response, status = _entry_parts(entry, index)
            if filters.matches(url=url, method=method, status=status):
                yield _entry_exchange(request, method, url, response, index)
        except ExchangeParseError as exc:
            if exc.line is None:
                exc.line = _line_of(text, start)
            raise


@dataclass(frozen=True)
class HarEntry:
    """What became of one HAR entry (see :func:`iter_har_entries`).

    Attributes:
        index: The entry's 0-based position in ``log.entries``.
        exchange: The canonical exchange, or ``None`` when the entry was skipped.
        skipped: Why it was skipped: ``filtered`` (the filters left it out), ``too-large`` (a body
            over 2 MiB) or ``unreadable`` (not a readable http(s) entry); ``None`` when it was read.
        message: The reader's sentence for a ``too-large`` or ``unreadable`` entry.
    """

    index: int
    exchange: Optional[Json] = None
    skipped: Optional[str] = None
    message: Optional[str] = None


def iter_har_entries(data: Union[bytes, str], filters: Optional[HarFilters] = None) -> Iterator[HarEntry]:
    """Yield every HAR entry with its exchange or the reason it was skipped, one at a time.

    Unlike :func:`iter_har_exchanges`, an entry that cannot be read does not end the walk: a
    capture of a whole browser session holds ``data:`` URLs, blocked requests and oversized
    downloads beside the API calls, and a reader that seeds cases from it must be able to count
    them and go on.

    Args:
        data: The HAR text (or UTF-8 bytes).
        filters: Which entries to keep (all when ``None``).

    Yields:
        One :class:`HarEntry` per member of ``log.entries``, in capture order.

    Raises:
        ExchangeParseError: For a text that is not a HAR capture, or a JSON syntax error (with the
            line) — the walk cannot go past either.
    """
    filters = filters or HarFilters()
    filters.validate()
    text = _text(data)
    for index, entry, _start in _iter_entries(text):
        try:
            request, method, url, response, status = _entry_parts(entry, index)
            if not filters.matches(url=url, method=method, status=status):
                yield HarEntry(index=index, skipped="filtered")
                continue
            yield HarEntry(index=index, exchange=_entry_exchange(request, method, url, response, index))
        except ExchangeParseError as exc:
            reason = "too-large" if exc.code == "LIMIT_EXCEEDED" else "unreadable"
            yield HarEntry(index=index, skipped=reason, message=str(exc))


def parse_har(data: Union[bytes, str], filters: Optional[HarFilters] = None) -> Json:
    """Read a HAR capture into a document.

    Args:
        data: The HAR text (or UTF-8 bytes).
        filters: Which entries to keep (all when ``None``).

    Returns:
        A canonical document.

    Raises:
        ExchangeParseError: As :func:`iter_har_exchanges`; ``LIMIT_EXCEEDED`` with the count when
            more than 5,000 entries are kept; ``INPUT_MALFORMED`` when no entry is kept.
    """
    filtered = filters is not None and bool(filters.urls or filters.methods or filters.statuses)
    return build_document(
        iter_har_exchanges(data, filters),
        empty_message="No HAR entry matched the filters" if filtered else "The HAR capture has no entries",
    )


# -------------------------------------------------------------------------------------- rendering


def _har_pairs(pairs: Sequence[Mapping[str, str]]) -> List[Json]:
    return [{"name": pair["name"], "value": pair["value"]} for pair in pairs]


def _har_text(body: Mapping[str, Any]) -> Dict[str, Any]:
    """The ``text`` (and ``encoding``) a body is written as in a HAR."""
    if "base64" in body:
        return {"text": body["base64"], "encoding": "base64"}
    return {"text": body_bytes(body).decode("utf-8")}


def document_to_har(document: Mapping[str, Any]) -> Json:
    """Write a document as a HAR 1.2 capture (the inverse of :func:`parse_har`).

    Every exchange needs a request with a ``method`` and an absolute ``url``. An exchange without
    a response is written with status 0, which :func:`parse_har` reads back as no response.

    Args:
        document: A canonical document.

    Returns:
        The HAR object.

    Raises:
        ValueError: When an exchange has no request ``url``.
    """
    entries: List[Json] = []
    for position, exchange in enumerate(document.get("exchanges", [])):
        request = exchange.get("request") or {}
        if "url" not in request or "method" not in request:
            raise ValueError(f"exchanges[{position}] needs a request method and url to be written as HAR")
        har_request: Json = {
            "method": request["method"],
            "url": request["url"],
            "httpVersion": "HTTP/1.1",
            "cookies": [],
            "headers": _har_pairs(request.get("headers", [])),
            "queryString": [{"name": n, "value": v} for n, v in parse_qsl(urlsplit(request["url"]).query, True)],
            "headersSize": -1,
            "bodySize": len(body_bytes(request["body"])) if "body" in request else 0,
        }
        if "body" in request:
            har_request["postData"] = {"mimeType": request["body"].get("contentType", ""), **_har_text(request["body"])}
        response = exchange.get("response")
        content: Json = {"size": 0, "mimeType": ""}
        if response and "body" in response:
            content = {
                "size": len(body_bytes(response["body"])),
                "mimeType": response["body"].get("contentType", ""),
                **_har_text(response["body"]),
            }
        entries.append(
            {
                "startedDateTime": "1970-01-01T00:00:00.000Z",
                "time": 0,
                "request": har_request,
                "response": {
                    "status": response["status"] if response else 0,
                    "statusText": "",
                    "httpVersion": "HTTP/1.1",
                    "cookies": [],
                    "headers": _har_pairs(response.get("headers", [])) if response else [],
                    "content": content,
                    "redirectURL": "",
                    "headersSize": -1,
                    "bodySize": content["size"],
                },
                "cache": {},
                "timings": {"send": 0, "wait": 0, "receive": 0},
            }
        )
    return {"log": {"version": "1.2", "creator": {"name": "apiome", "version": "1"}, "entries": entries}}
