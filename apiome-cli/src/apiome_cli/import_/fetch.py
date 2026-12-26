"""Fetch documents from URLs the caller named, without ever repeating their secrets (#7673).

A URL given to ``apiome import`` may carry a credential: ``user:password@`` userinfo, a query
token, or a provider API key in its path. CI logs keep what the CLI prints, so every message
shows :func:`redact_url` of a URL, and every fetch goes through :func:`fetch_external`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

#: The largest document fetched: as large as the largest project directory the CLI uploads.
MAX_FETCH_BYTES = 64 * 1024 * 1024

#: Shown in place of the parts of a path that are left out.
_ELIDED = "…"
#: Shown for a URL that cannot be parsed, so no part of it is known to be safe.
_UNREADABLE = "<url>"
#: A path segment no longer than this is taken to be a name (``v3``, ``subjects``), not a key.
_SAFE_SEGMENT_LENGTH = 16
_FILE_NAME = re.compile(r".+\.[A-Za-z][A-Za-z0-9]{1,7}")
_URL_IN_TEXT = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)
_TRAILING_PUNCTUATION = ".,;:)]}"


def is_safe_segment(segment: str) -> bool:
    """Whether a URL path segment may be shown: a short word or a file name, not a key.

    Args:
        segment: One path segment.

    Returns:
        ``True`` for at most 16 characters, or a name with a file extension.
    """
    return len(segment) <= _SAFE_SEGMENT_LENGTH or _FILE_NAME.fullmatch(segment) is not None


def redact_url(url: str) -> str:
    """Return ``url`` in the form that may be printed or forwarded.

    Args:
        url: An absolute URL.

    Returns:
        Scheme, host (with port) and at most the first path segment; userinfo, query and
        fragment are dropped. ``…`` stands for what was left out of the path, including a first
        segment that looks like a key. ``<url>`` when ``url`` cannot be parsed.
    """
    try:
        parts = urlsplit(url.strip())
        parts.port  # noqa: B018 - raises for a password read as a port (an unescaped "/")
    except ValueError:
        return _UNREADABLE
    if not parts.scheme or not parts.netloc:
        return _UNREADABLE
    path = parts.path
    segments = [segment for segment in path.split("/") if segment]
    if segments:
        if not is_safe_segment(segments[0]):
            path = f"/{_ELIDED}"
        elif len(segments) > 1:
            path = f"/{segments[0]}/{_ELIDED}"
        else:
            path = f"/{segments[0]}"
    return f"{parts.scheme}://{parts.netloc.rsplit('@', 1)[-1]}{path}"


def redact_urls(text: str) -> str:
    """Apply :func:`redact_url` to every ``http``/``https`` URL inside ``text``.

    Args:
        text: Free text, such as a library's or a remote service's error message.

    Returns:
        The text with each URL redacted.
    """

    def _redact(match: re.Match[str]) -> str:
        url = match.group(0).rstrip(_TRAILING_PUNCTUATION)
        return redact_url(url) + match.group(0)[len(url) :]

    return _URL_IN_TEXT.sub(_redact, text)


@dataclass(frozen=True)
class FetchedResponse:
    """What a URL answered.

    Attributes:
        status_code: The HTTP status, after redirects.
        content: The body; empty for a status of 400 or above, which is never read.
        content_type: The ``Content-Type`` header, or ``""``.
        encoding: The charset the response declares, or ``None``.
    """

    status_code: int
    content: bytes
    content_type: str = ""
    encoding: str | None = None

    @property
    def text(self) -> str:
        """The body as text, in the declared charset or else UTF-8."""
        try:
            return self.content.decode(self.encoding or "utf-8", errors="replace")
        except LookupError:
            return self.content.decode("utf-8", errors="replace")


def _origin(url: httpx.URL) -> tuple[str, str, int | None]:
    return url.scheme, url.host, url.port


def _failure_detail(exc: Exception, headers: Mapping[str, str]) -> str:
    """The text of a transport error with URLs redacted and sent header values removed."""
    detail = redact_urls(str(exc))
    for value in headers.values():
        detail = detail.replace(value, "***")
    return detail


def fetch_external(
    url: str,
    *,
    max_bytes: int = MAX_FETCH_BYTES,
    timeout: float = 30.0,
    verify: bool = True,
    method: str = "GET",
    json_body: Any = None,
    headers: Mapping[str, str] | None = None,
    accept: str | None = None,
    client: httpx.Client | None = None,
    action: str = "fetch",
) -> FetchedResponse:
    """Request a URL the caller named, following redirects and reading at most ``max_bytes``.

    Args:
        url: The URL. Userinfo in it signs in with HTTP Basic authentication.
        max_bytes: The most (decompressed) body bytes to accept.
        timeout: HTTP timeout, in seconds.
        verify: Whether to verify TLS certificates.
        method: The HTTP method.
        json_body: A JSON request body, or ``None``.
        headers: Extra request headers. They go to the URL's own origin only: a redirect to
            another scheme, host or port is followed without them. An ``Authorization``
            header here replaces the URL's userinfo.
        accept: An ``Accept`` header. It is no secret, so it follows every redirect.
        client: Optional httpx client (tests); one is created and closed otherwise.
        action: The verb of the failure message (``Failed to <action> <url>``).

    Returns:
        The response. An HTTP error status is returned, not raised.

    Raises:
        OSError: On a network failure, an unusable URL, or a body over ``max_bytes``. The
            message never holds the URL's userinfo or query, or a header value.
    """
    sent = dict(headers or {})
    shown = redact_url(url)
    owns_client = client is None
    http = client or httpx.Client(timeout=timeout, verify=verify)
    try:
        target = httpx.URL(url)
        if any(name.lower() == "authorization" for name in sent):
            target = target.copy_with(username=None, password=None)
        if sent:
            origin = _origin(target)

            def _keep_at_origin(request: httpx.Request) -> None:
                if _origin(request.url) != origin:
                    for name in sent:
                        request.headers.pop(name, None)

            http.event_hooks = {**http.event_hooks, "request": [_keep_at_origin]}
        with http.stream(
            method,
            target,
            json=json_body,
            headers={**({"Accept": accept} if accept else {}), **sent},
            follow_redirects=True,
        ) as response:
            body = bytearray()
            if response.status_code < 400:
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > max_bytes:
                        raise OSError(
                            f"Failed to {action} {shown}: the response is more than {max_bytes} bytes"
                        )
            return FetchedResponse(
                status_code=response.status_code,
                content=bytes(body),
                content_type=response.headers.get("content-type", ""),
                encoding=response.charset_encoding,
            )
    except httpx.InvalidURL as exc:
        # Its text quotes the part it could not read, which may be part of a password.
        raise OSError(f"Failed to {action} {shown}: the URL is not valid") from exc
    except httpx.HTTPError as exc:
        raise OSError(f"Failed to {action} {shown}: {_failure_detail(exc, sent)}") from exc
    finally:
        if owns_client:
            http.close()
