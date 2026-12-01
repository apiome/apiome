"""Raw HTTP/1.1 messages into exchange documents — SCT-1.3 (#7376).

What a proxy, ``curl -i``, Burp or a ``tcpdump`` shows: a start line, header lines, a blank line
and a body. The input may hold

* one request, one response, or a request followed by its response (one exchange);
* several of those in a row (one exchange per request; a response that follows a request belongs
  to it, a response on its own is a response-only exchange).

**Framing.** A body is read by ``Transfer-Encoding: chunked`` (chunks are joined, trailers are
added to the headers), else by ``Content-Length``, else — a message pasted by hand often has
neither — up to the next start line that follows a blank line, or the end of the input; such an
unframed body loses its trailing line breaks.

**Content coding.** ``Content-Encoding: gzip`` (``x-gzip``) and ``deflate`` are decoded;
``identity`` is ignored; any other coding (``br``, ``zstd``) is refused as ``INPUT_UNSUPPORTED``.
The message's own headers are kept as they were (see :mod:`.contract_exchange`).

Header lines continued with leading whitespace (obsolete line folding) are joined with a space.
Every error names the line it is on.
"""

from __future__ import annotations

import gzip
import re
import zlib
from http import HTTPStatus
from typing import List, Mapping, Optional, Sequence, Tuple, Union
from urllib.parse import parse_qsl, urlencode

from .contract_exchange import (
    ExchangeParseError,
    Json,
    body_bytes,
    build_document,
    header_value,
    make_body,
    normalize_exchange,
)

__all__ = [
    "looks_like_http",
    "parse_http_messages",
    "render_http_exchange",
    "render_http_request",
    "render_http_response",
]

_REQUEST_LINE = re.compile(rb"^([!#$%&'*+.^_`|~0-9A-Za-z-]+) +(\S+)(?: +HTTP/(\d(?:\.\d)?))?\s*$")
_FULL_REQUEST_LINE = re.compile(rb"^[!#$%&'*+.^_`|~0-9A-Za-z-]+ +\S+ +HTTP/\d(?:\.\d)?\s*$")
_STATUS_LINE = re.compile(rb"^HTTP/(\d(?:\.\d)?) +(\d{3})(?: +(.*))?\s*$")
_HEADER_LINE = re.compile(rb"^([!#$%&'*+.^_`|~0-9A-Za-z-]+):[ \t]*(.*?)[ \t]*$")
#: Where an unframed body ends: the start line of the next message (after a blank line).
_NEXT_MESSAGE = re.compile(rb"^(?:HTTP/\d(?:\.\d)? +\d{3}\b.*|[!#$%&'*+.^_`|~0-9A-Za-z-]+ +\S+ +HTTP/\d(?:\.\d)?\s*)$")


def _decode(raw: bytes) -> str:
    """Header bytes as text: UTF-8 when valid, else Latin-1 (what HTTP/1.1 historically allowed)."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def looks_like_http(text: Union[bytes, str]) -> bool:
    """True when the first non-blank line is an HTTP request line (with a version) or status line."""
    data = text.encode("utf-8", "replace") if isinstance(text, str) else text
    for line in data[:8192].splitlines():
        line = line.strip()
        if line:
            return bool(_STATUS_LINE.match(line) or _FULL_REQUEST_LINE.match(line))
    return False


class _Reader:
    """A cursor over the input bytes that knows the line it is on."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0
        self.index = 0  # the exchange being read, for errors

    @property
    def line(self) -> int:
        """The 1-based line of the cursor."""
        return self.data.count(b"\n", 0, self.pos) + 1

    def error(self, message: str, *, line: Optional[int] = None, code: str = "INPUT_MALFORMED") -> ExchangeParseError:
        at = self.line if line is None else line
        return ExchangeParseError(f"line {at}: {message}", code=code, line=at, index=self.index)

    @property
    def eof(self) -> bool:
        return self.pos >= len(self.data)

    def peek_line(self) -> bytes:
        """The line at the cursor without its line break, not consumed."""
        end = self.data.find(b"\n", self.pos)
        line = self.data[self.pos : len(self.data) if end < 0 else end]
        return line[:-1] if line.endswith(b"\r") else line

    def read_line(self) -> bytes:
        """Consume and return the line at the cursor without its line break."""
        line = self.peek_line()
        end = self.data.find(b"\n", self.pos)
        self.pos = len(self.data) if end < 0 else end + 1
        return line

    def skip_blank_lines(self) -> None:
        while not self.eof and not self.peek_line().strip():
            self.read_line()

    def read_bytes(self, size: int, what: str) -> bytes:
        """Consume exactly ``size`` bytes, or fail naming what was being read."""
        start_line = self.line
        if self.pos + size > len(self.data):
            available = len(self.data) - self.pos
            raise self.error(f"{what} says {size:,} bytes but only {available:,} follow", line=start_line)
        chunk = self.data[self.pos : self.pos + size]
        self.pos += size
        return chunk

    # -------------------------------------------------------------------------------- messages

    def read_headers(self) -> List[Json]:
        """Header lines up to the blank line (or the end of the input)."""
        headers: List[Json] = []
        while not self.eof:
            line_no = self.line
            line = self.read_line()
            if not line.strip():
                break
            if line[:1] in (b" ", b"\t"):
                if not headers:
                    raise self.error("a continuation line comes before any header", line=line_no)
                headers[-1]["value"] = f"{headers[-1]['value']} {_decode(line.strip())}".strip()
                continue
            match = _HEADER_LINE.match(line)
            if not match:
                raise self.error(f"not a header line: {_decode(line)[:60]!r}", line=line_no)
            headers.append({"name": _decode(match.group(1)), "value": _decode(match.group(2))})
        return headers

    def _chunked(self, headers: List[Json]) -> bytes:
        """Read a chunked body; trailer fields are appended to ``headers``."""
        chunks: List[bytes] = []
        while True:
            line_no = self.line
            if self.eof:
                raise self.error("the chunked body ends before its last (0-size) chunk", line=line_no)
            size_text = self.read_line().split(b";", 1)[0].strip()
            try:
                size = int(size_text, 16)
            except ValueError:
                raise self.error(f"not a chunk size: {_decode(size_text)[:20]!r}", line=line_no) from None
            if size == 0:
                headers.extend(self.read_headers())
                return b"".join(chunks)
            chunks.append(self.read_bytes(size, "a chunk size line"))
            if self.read_line().strip():
                raise self.error("a chunk is longer than its size line says", line=self.line - 1)

    def _unframed(self) -> bytes:
        """A body with no length: up to the next start line after a blank line, or the end."""
        start = self.pos
        if _NEXT_MESSAGE.match(self.peek_line()):
            return b""  # The blank line ending the headers is followed by the next message.
        cursor = start
        end = len(self.data)
        while cursor < len(self.data):
            newline = self.data.find(b"\n", cursor)
            if newline < 0:
                break
            line = self.data[cursor:newline].rstrip(b"\r")
            following_end = self.data.find(b"\n", newline + 1)
            following = self.data[newline + 1 : len(self.data) if following_end < 0 else following_end].rstrip(b"\r")
            if not line.strip() and _NEXT_MESSAGE.match(following):
                end = cursor
                break
            cursor = newline + 1
        self.pos = end
        return self.data[start:end].rstrip(b"\r\n")

    def read_body(self, headers: List[Json], *, header_line: int) -> bytes:
        """Read and decode the body that follows ``headers``."""
        encoding = (header_value(headers, "Transfer-Encoding") or "").lower()
        length = header_value(headers, "Content-Length")
        if "chunked" in encoding:
            raw = self._chunked(headers)
        elif length is not None:
            try:
                size = int(length.strip())
                if size < 0:
                    raise ValueError(length)
            except ValueError:
                raise self.error(f"Content-Length {length!r} is not a number of bytes", line=header_line) from None
            raw = self.read_bytes(size, "Content-Length")
        else:
            raw = self._unframed()
        return self._decode_content(raw, header_value(headers, "Content-Encoding"), header_line=header_line)

    def _decode_content(self, raw: bytes, codings: Optional[str], *, header_line: int) -> bytes:
        """Undo the content codings, last applied first."""
        if not codings or not raw:
            return raw
        for coding in reversed([c.strip().lower() for c in codings.split(",") if c.strip()]):
            try:
                if coding in ("gzip", "x-gzip"):
                    raw = gzip.decompress(raw)
                elif coding == "deflate":
                    try:
                        raw = zlib.decompress(raw)
                    except zlib.error:
                        raw = zlib.decompress(raw, -zlib.MAX_WBITS)
                elif coding != "identity":
                    raise self.error(
                        f"Content-Encoding {coding!r} cannot be decoded; save the message uncompressed",
                        line=header_line,
                        code="INPUT_UNSUPPORTED",
                    )
            except (OSError, EOFError, zlib.error) as exc:
                raise self.error(f"the body is not valid {coding} data ({exc})", line=header_line) from exc
        return raw

    def read_request(self) -> Json:
        """A request message: start line, headers, body."""
        line_no = self.line
        match = _REQUEST_LINE.match(self.read_line().strip())
        if not match:
            raise self.error("not an HTTP request line", line=line_no)
        method, target = _decode(match.group(1)), _decode(match.group(2))
        request: Json = {"method": method}
        if target.startswith("http://") or target.startswith("https://"):
            request["url"] = target
        elif target.startswith("/"):
            path, _, query = target.partition("?")
            request["path"] = path
            if query:
                request["query"] = [{"name": n, "value": v} for n, v in parse_qsl(query, keep_blank_values=True)]
        else:
            raise self.error(f"the request target {target!r} is not a path or an http(s) URL", line=line_no)
        header_line = self.line
        request["headers"] = self.read_headers()
        raw = self.read_body(request["headers"], header_line=header_line)
        if raw:
            request["body"] = make_body(
                raw, header_value(request["headers"], "Content-Type"), where=f"line {line_no}", index=self.index
            )
        return request

    def read_response(self) -> Json:
        """A response message: status line, headers, body."""
        line_no = self.line
        match = _STATUS_LINE.match(self.read_line().strip())
        if not match:
            raise self.error("not an HTTP status line", line=line_no)
        status = int(match.group(2))
        if not 100 <= status <= 599:
            raise self.error(f"status {status} is not an HTTP status code", line=line_no)
        header_line = self.line
        response: Json = {"status": status, "headers": self.read_headers()}
        raw = self.read_body(response["headers"], header_line=header_line)
        if raw:
            response["body"] = make_body(
                raw, header_value(response["headers"], "Content-Type"), where=f"line {line_no}", index=self.index
            )
        return response


def parse_http_messages(data: Union[bytes, str]) -> Json:
    """Read raw HTTP/1.1 messages into a document.

    Args:
        data: The messages (bytes keep a binary or compressed body intact; text is UTF-8 encoded).

    Returns:
        A canonical document.

    Raises:
        ExchangeParseError: With the line of the problem and the exchange index.
    """
    raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    reader = _Reader(raw)
    exchanges: List[Json] = []
    while True:
        reader.skip_blank_lines()
        if reader.eof:
            break
        reader.index = len(exchanges)
        start = reader.line
        line = reader.peek_line().strip()
        if not (_STATUS_LINE.match(line) or _REQUEST_LINE.match(line)):
            raise reader.error("not an HTTP request line or status line", line=start)
        exchange: Json = {}
        try:
            if _STATUS_LINE.match(line):
                exchange["response"] = reader.read_response()
            else:
                exchange["request"] = reader.read_request()
                reader.skip_blank_lines()
                if not reader.eof and _STATUS_LINE.match(reader.peek_line().strip()):
                    exchange["response"] = reader.read_response()
            exchanges.append(normalize_exchange(exchange, where=f"exchanges[{reader.index}]", index=reader.index))
        except ExchangeParseError as exc:
            # A body or field error carries no line of its own: name the message's start line.
            exc.line = exc.line or start
            raise
    return build_document(exchanges)


# -------------------------------------------------------------------------------------- rendering


def _encode_content(raw: bytes, codings: Optional[str]) -> bytes:
    """Apply the content codings in order (gzip with a zero timestamp, so output is stable)."""
    if not codings or not raw:
        return raw
    for coding in [c.strip().lower() for c in codings.split(",") if c.strip()]:
        if coding in ("gzip", "x-gzip"):
            raw = gzip.compress(raw, mtime=0)
        elif coding == "deflate":
            raw = zlib.compress(raw)
        elif coding != "identity":
            raise ValueError(f"cannot encode a body as {coding}")
    return raw


def _render(start_line: str, headers: Sequence[Mapping[str, str]], body: Optional[Mapping]) -> Tuple[bytes, bool]:
    """A message's bytes, and whether its body is unframed (needs a blank line before the next)."""
    raw = body_bytes(body) if body is not None else b""
    payload = _encode_content(raw, header_value(headers, "Content-Encoding"))
    chunked = "chunked" in (header_value(headers, "Transfer-Encoding") or "").lower()
    lines = [start_line]
    for header in headers:
        value = header["value"]
        if header["name"].lower() == "content-length" and not chunked:
            value = str(len(payload))
        lines.append(f"{header['name']}: {value}")
    head = ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8")
    if chunked:
        framed = (f"{len(payload):x}\r\n".encode("ascii") + payload + b"\r\n" if payload else b"") + b"0\r\n\r\n"
        return head + framed, False
    unframed = bool(payload) and header_value(headers, "Content-Length") is None
    return head + payload, unframed


def render_http_request(request: Mapping) -> Tuple[bytes, bool]:
    """Write a request side as an HTTP/1.1 message (the inverse of the request reader).

    Content-Length is rewritten to the length of the (re-encoded) body.

    Returns:
        The bytes and whether the body is unframed.

    Raises:
        ValueError: When the request has no method, or no path or URL.
    """
    if "method" not in request or ("url" not in request and "path" not in request):
        raise ValueError("a request needs a method and a path or URL to be written as HTTP")
    target = request.get("url") or request["path"]
    if request.get("query"):
        target += "?" + urlencode([(q["name"], q["value"]) for q in request["query"]])
    return _render(f"{request['method']} {target} HTTP/1.1", request.get("headers", []), request.get("body"))


def render_http_response(response: Mapping) -> Tuple[bytes, bool]:
    """Write a response side as an HTTP/1.1 message (the reason phrase is the standard one)."""
    try:
        reason = HTTPStatus(response["status"]).phrase
    except ValueError:
        reason = ""
    start = f"HTTP/1.1 {response['status']} {reason}".rstrip()
    return _render(start, response.get("headers", []), response.get("body"))


def render_http_exchange(exchange: Mapping) -> bytes:
    """Write one exchange as its request message followed by its response message."""
    out = b""
    if exchange.get("request"):
        message, unframed = render_http_request(exchange["request"])
        out += message + (b"\r\n\r\n" if unframed else b"")
    if exchange.get("response"):
        if out and not out.endswith(b"\r\n\r\n"):
            out += b"\r\n"
        message, _ = render_http_response(exchange["response"])
        out += message
    return out
