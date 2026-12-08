"""Request-body size guard and early internal-token gate (#7729, RMK-5).

Everything the mock reads from a request body (``await request.body()``, FastAPI model parsing,
capture queueing) used to be unbounded, and the internal ``/__sandbox__`` / ``/__preview__``
routes parsed a whole bundle *before* their handler checked the shared token. This pure-ASGI
middleware fixes both in one layer that sits in front of every route, on the hosted, portable
and serverless runtimes alike:

* a request whose ``Content-Length`` exceeds the limit is refused with ``413`` before a single
  body byte is read;
* a request with no (or a lying) ``Content-Length`` is counted as it streams, and refused with
  ``413`` the moment it crosses the limit;
* for the internal routes the token is verified first (``503`` disabled, ``401`` absent,
  ``403`` wrong), so an unauthenticated caller can make the process parse nothing.
"""

from __future__ import annotations

import hmac
import json
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping, MutableMapping

from apiome_mock.problems import PROBLEM_BASE, PROBLEM_CONTENT_TYPE

__all__ = [
    "BodyLimitMiddleware",
    "BodyTooLargeError",
    "DEFAULT_MAX_REQUEST_BODY_BYTES",
    "InternalRoute",
    "INTERNAL_TOKEN_HEADER",
]

#: Default ceiling on one request body (1 MiB).
DEFAULT_MAX_REQUEST_BODY_BYTES = 1_048_576

#: Header carrying the shared internal token, matching apiome-rest's convention.
INTERNAL_TOKEN_HEADER = "X-Internal-Service-Token"

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


class BodyTooLargeError(Exception):
    """Raised from the wrapped ``receive`` when a streamed body crosses the limit."""


@dataclass(frozen=True)
class InternalRoute:
    """An internal route gated on the shared token before its body is read.

    Attributes:
        disabled_detail: ``503`` detail when no token is configured.
        max_body_bytes: Body ceiling for this route (a bundle is larger than an ordinary call).
    """

    disabled_detail: str
    max_body_bytes: int


def _problem(
    status: int, title: str, detail: str, problem_type: str, instance: str
) -> tuple[bytes, list[tuple[bytes, bytes]]]:
    """Encode one problem+json body and its headers."""
    body = json.dumps(
        {
            "type": f"{PROBLEM_BASE}/{problem_type}",
            "title": title,
            "status": status,
            "detail": detail,
            "instance": instance,
        }
    ).encode()
    headers = [
        (b"content-type", PROBLEM_CONTENT_TYPE.encode()),
        (b"content-length", str(len(body)).encode()),
    ]
    return body, headers


async def _respond(send: Send, status: int, title: str, detail: str, problem_type: str, instance: str) -> None:
    """Send a complete problem+json response."""
    body, headers = _problem(status, title, detail, problem_type, instance)
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class BodyLimitMiddleware:
    """Pure-ASGI guard: internal-token gate, then ``Content-Length`` and streamed-byte caps."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_body_bytes: int | Callable[[], int] = DEFAULT_MAX_REQUEST_BODY_BYTES,
        internal_routes: Mapping[str, InternalRoute] | None = None,
        internal_token: Callable[[], str | None] = lambda: None,
    ) -> None:
        """Wrap an ASGI app.

        Args:
            app: The downstream ASGI application.
            max_body_bytes: Ceiling for ordinary routes, or a callable returning it per request.
            internal_routes: Exact path -> gate for token-gated internal routes.
            internal_token: Returns the configured shared token (``None``/empty = disabled).
        """
        self.app = app
        self._max = max_body_bytes
        self._internal = dict(internal_routes or {})
        self._token = internal_token

    def _limit(self) -> int:
        return self._max() if callable(self._max) else self._max

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        limit = self._limit()
        route = self._internal.get(path) if scope.get("method") == "POST" else None
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        if route is not None:
            limit = route.max_body_bytes
            configured = (self._token() or "").strip().encode()
            if not configured:
                await _respond(send, 503, "Service Unavailable", route.disabled_detail, "internal-disabled", path)
                return
            presented = headers.get(INTERNAL_TOKEN_HEADER.lower().encode(), b"")
            if not presented:
                await _respond(
                    send, 401, "Unauthorized", "Internal service authentication required.", "unauthorized", path
                )
                return
            if not hmac.compare_digest(presented, configured):
                await _respond(send, 403, "Forbidden", "Internal service token is not valid.", "forbidden", path)
                return

        declared = headers.get(b"content-length")
        if declared is not None:
            try:
                too_big = int(declared) > limit
            except ValueError:
                too_big = False
            if too_big:
                await _respond(send, 413, "Payload Too Large", _detail(limit), "payload-too-large", path)
                return

        seen = 0
        started = False

        async def counting_receive() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > limit:
                    raise BodyTooLargeError
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except BodyTooLargeError:
            if started:
                raise
            await _respond(send, 413, "Payload Too Large", _detail(limit), "payload-too-large", path)


def _detail(limit: int) -> str:
    """The 413 detail naming the limit and the knob."""
    return f"The request body may be at most {limit} bytes (APIOME_MOCK_MAX_REQUEST_BODY_BYTES)."
