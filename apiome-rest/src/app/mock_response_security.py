"""Response headers that stop mock content from running on the origin serving it (#7735, RMK-11).

A specification chooses the media type and body of its mock responses, so a publisher can declare
``text/html`` or ``image/svg+xml`` with script in the example. Opened in a browser, that script would
run with the origin of whatever host serves the mock. These headers make the browser treat such a
response as an opaque, script-less document; ``fetch`` callers are not affected.

Shared by apiome-mock (every HTTP response of the hosted, portable and serverless runtimes) and by
apiome-rest, which rebuilds the mock's answers on its own origin at ``/v1/mock/{id}``.
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable, MutableMapping, Tuple

__all__ = [
    "MOCK_SECURITY_HEADERS",
    "MockResponseSecurityMiddleware",
]

#: Header names (lower case) and values every mock response carries.
MOCK_SECURITY_HEADERS: Tuple[Tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"content-security-policy", b"sandbox; default-src 'none'"),
)

_NAMES = frozenset(name for name, _ in MOCK_SECURITY_HEADERS)

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


class MockResponseSecurityMiddleware:
    """Pure-ASGI: set :data:`MOCK_SECURITY_HEADERS` on every HTTP response under a path prefix.

    A header of the same name from further in is replaced: scenarios set response headers too, and a
    publisher must not be able to relax the policy.
    """

    def __init__(self, app: ASGIApp, *, path_prefix: str = "/") -> None:
        """Wrap an ASGI app.

        Args:
            app: The downstream ASGI application.
            path_prefix: Only responses to paths starting with this get the headers. The default
                covers every path.
        """
        self.app = app
        self._prefix = path_prefix

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on, adding the headers when its response starts.

        Args:
            scope: The ASGI scope.
            receive: The ASGI receive channel.
            send: The ASGI send channel.
        """
        if scope["type"] != "http" or not scope.get("path", "").startswith(self._prefix):
            await self.app(scope, receive, send)
            return

        async def guarded_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                kept = [(name, value) for name, value in message.get("headers", []) if name.lower() not in _NAMES]
                message = {**message, "headers": [*kept, *MOCK_SECURITY_HEADERS]}
            await send(message)

        await self.app(scope, receive, guarded_send)
