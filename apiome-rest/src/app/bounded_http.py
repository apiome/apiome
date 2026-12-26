"""One bounded way to send a request to a user-supplied URL and read the answer (#7544, #7560).

``client.request(...)`` reads the whole body into memory before the caller can look at its size, and
httpx's ``timeout`` bounds each socket read, not the request. :func:`send_bounded` is what the webhook
senders (:mod:`app.webhook_http`) and live import discovery (:mod:`app.live_fetch`) use instead:

* the response is **streamed**, and at most ``max_bytes`` of its body are kept;
* a ``gzip`` or ``deflate`` body is inflated a step at a time, so a compression bomb never expands
  past the cap. Encodings that cannot be bounded that way (``br``, ``zstd``, more than one) are not
  decoded at all;
* redirects, when followed, are followed here: httpx would read each redirect's body in full;
* everything happens under one **total deadline**, measured from the moment the request is sent.
  When it passes while the body is arriving, reading stops and the part read so far is returned.

A server that trickles its **headers** one byte at a time can still outlast the deadline (httpx
cannot bound that phase as a whole).
"""

from __future__ import annotations

import time
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator, List, Mapping, Optional

import httpx

__all__ = ["ACCEPT_ENCODING", "BoundedResponse", "send_bounded"]

#: The ``Accept-Encoding`` naming what :func:`send_bounded` can decode within its cap.
ACCEPT_ENCODING = "gzip, deflate"
#: The most bytes one inflate step produces.
_INFLATE_STEP = 64 * 1024
#: ``Content-Encoding`` tokens that compress; any other token means the body is sent as it is.
_COMPRESSIONS = frozenset({"gzip", "x-gzip", "deflate", "br", "zstd", "compress", "x-compress"})
_INFLATABLE = frozenset({"gzip", "x-gzip", "deflate"})


@dataclass(frozen=True)
class BoundedResponse:
    """The part of an answer a caller keeps.

    Attributes:
        status_code: The HTTP status.
        reason_phrase: The status line's reason (``OK``, ``Not Found``…).
        headers: The response headers.
        content: At most ``max_bytes`` of the body, decoded from gzip or deflate.
        truncated: True when the body was cut: it was longer than ``max_bytes``, the deadline passed
            before it ended, or its encoding is not one that is decoded.
        encoding: The charset the headers name, or ``None``.
        latency_ms: Milliseconds from sending the request to the end of the read.
        unsupported_encoding: The ``Content-Encoding`` that was not decoded (``content`` is then
            empty), or ``None``.
    """

    status_code: int
    reason_phrase: str
    headers: httpx.Headers
    content: bytes
    truncated: bool
    encoding: Optional[str]
    latency_ms: int
    unsupported_encoding: Optional[str] = None

    @property
    def text(self) -> str:
        """The kept body as text; a character cut in half at the limit becomes ``U+FFFD``."""
        try:
            return self.content.decode(self.encoding or "utf-8", errors="replace")
        except LookupError:  # an unknown charset name
            return self.content.decode("utf-8", errors="replace")


def _compressions(headers: Mapping[str, str]) -> List[str]:
    """The compressions a response's ``Content-Encoding`` names, in order.

    Args:
        headers: The response headers.

    Returns:
        The lower-cased tokens of :data:`_COMPRESSIONS`; empty for a body sent as it is.
    """
    value = headers.get("Content-Encoding") or ""
    return [token for token in (part.strip().lower() for part in value.split(",")) if token in _COMPRESSIONS]


def _inflated(chunks: Iterator[bytes], compression: str) -> Iterator[bytes]:
    """Inflate a gzip or deflate stream in steps of at most :data:`_INFLATE_STEP` bytes.

    Every raw chunk yields at least once, possibly ``b""``, so the caller can check its deadline
    while a stream produces no output. Bytes after the end of the compressed stream are ignored.

    Args:
        chunks: The body as received.
        compression: One of :data:`_INFLATABLE`.

    Returns:
        The decoded pieces.

    Raises:
        httpx.DecodingError: The body is not what its ``Content-Encoding`` says.
    """
    deflate = compression == "deflate"
    decoder = zlib.decompressobj(zlib.MAX_WBITS if deflate else zlib.MAX_WBITS | 16)
    first = True
    for data in chunks:
        while True:
            try:
                out = decoder.decompress(data, _INFLATE_STEP)
            except zlib.error as exc:
                if not (deflate and first):
                    raise httpx.DecodingError(str(exc)) from exc
                # Some servers send "deflate" without the zlib wrapper (as httpx allows).
                decoder, first = zlib.decompressobj(-zlib.MAX_WBITS), False
                continue
            first = False
            yield out
            if decoder.eof:
                return
            data = decoder.unconsumed_tail
            if not data and len(out) < _INFLATE_STEP:
                break


@contextmanager
def _open(
    client: Any,
    method: str,
    url: str,
    *,
    content: bytes,
    headers: Mapping[str, str],
    follow_redirects: bool,
    expired: Callable[[], bool],
) -> Iterator[Any]:
    """Send the request and yield its unread response, closing it afterwards.

    Args:
        client: An open ``httpx.Client``; without ``follow_redirects``, anything with ``stream()``.
        method: The HTTP method.
        url: The destination.
        content: The request body.
        headers: The request headers.
        follow_redirects: Follow redirects, leaving each redirect's body unread. The client's
            request hooks (the SSRF guard) run on every hop.
        expired: Says whether the total deadline has passed.

    Yields:
        The streamed response.

    Raises:
        httpx.HTTPError: No answer arrived, too many redirects, or the deadline passed between hops.
        ValueError: The SSRF guard refused a destination.
    """
    if not follow_redirects:
        with client.stream(method, url, content=content, headers=dict(headers)) as response:
            yield response
        return
    request = client.build_request(method, url, content=content, headers=dict(headers))
    hops = 0
    while True:
        response = client.send(request, stream=True, follow_redirects=False)
        try:
            if response.next_request is None:
                yield response
                return
            request = response.next_request
        finally:
            response.close()
        hops += 1
        if hops > client.max_redirects:
            raise httpx.TooManyRedirects("Exceeded maximum allowed redirects.", request=request)
        if expired():
            raise httpx.ReadTimeout("The redirects did not finish in time.", request=request)


def send_bounded(
    client: Any,
    method: str,
    url: str,
    *,
    content: bytes,
    headers: Mapping[str, str],
    deadline_seconds: float,
    max_bytes: int,
    follow_redirects: bool = False,
    clock: Callable[[], float] = time.monotonic,
) -> BoundedResponse:
    """Send one request and read at most ``max_bytes`` of the answer within ``deadline_seconds``.

    Args:
        client: An open ``httpx.Client`` (or the SSRF-guarded one).
        method: The HTTP method.
        url: The destination.
        content: The request body.
        headers: The request headers.
        deadline_seconds: Total time for the request.
        max_bytes: The most body bytes kept; values below 0 count as 0.
        follow_redirects: Whether to follow redirects (the client's own setting is not used).
        clock: Monotonic clock (tests).

    Returns:
        The :class:`BoundedResponse`.

    Raises:
        httpx.HTTPError: No answer arrived (connect error, timeout before the status line…), the
            redirects could not be followed, or the body does not decode.
        ValueError: The SSRF guard refused a destination.
    """
    limit = max(0, int(max_bytes))
    started = clock()

    def expired() -> bool:
        return clock() - started >= deadline_seconds

    with _open(
        client,
        method,
        url,
        content=content,
        headers=headers,
        follow_redirects=follow_redirects,
        expired=expired,
    ) as response:
        kept = bytearray()
        truncated = False
        unsupported = None
        compressions = _compressions(response.headers)
        if not compressions:
            chunks = response.iter_bytes()
        elif len(compressions) == 1 and compressions[0] in _INFLATABLE:
            chunks = _inflated(response.iter_raw(), compressions[0])
        else:
            chunks = iter(())
            truncated = True
            unsupported = ", ".join(compressions)
        try:
            for chunk in chunks:
                room = limit - len(kept)
                if len(chunk) > room:
                    kept += chunk[:room]
                    truncated = True
                    break
                kept += chunk
                if expired():
                    # The answer is still coming: keep what arrived and stop waiting for the rest.
                    truncated = True
                    break
        except httpx.TimeoutException:
            # The status line already arrived; a body that stalls past the read timeout is cut
            # like one that drips past the deadline, so the outcome keeps its status.
            truncated = True
        latency_ms = int((clock() - started) * 1000)
        return BoundedResponse(
            status_code=response.status_code,
            reason_phrase=getattr(response, "reason_phrase", "") or "",
            headers=response.headers,
            content=bytes(kept),
            truncated=truncated,
            encoding=getattr(response, "charset_encoding", None),
            latency_ms=latency_ms,
            unsupported_encoding=unsupported,
        )
