"""Keep search engines out of the REST API: ``/robots.txt`` and ``X-Robots-Tag`` (#8244).

The API is for programs, so nothing on its host belongs in search results. ``robots.txt`` asks
crawlers not to fetch it, and ``X-Robots-Tag`` keeps a response that is fetched anyway out of the
index. Both are requests that well-behaved crawlers follow; neither stops a scraper.

Browse stays open to search engines, and loads a version's content in the visitor's browser from
three paths here. A search engine that renders a Browse page obeys this host's ``robots.txt`` for
those requests, so they stay fetchable (:data:`BROWSE_CONTENT_PATHS`) until Browse renders that
content on its server (#7619).
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable, MutableMapping, Tuple

__all__ = [
    "BROWSE_CONTENT_PATHS",
    "ROBOTS_TAG_HEADER",
    "ROBOTS_TAG_VALUE",
    "RobotsTagMiddleware",
    "robots_txt",
]

#: What Browse's ``SpecViewer.tsx`` fetches from the visitor's browser. Remove with #7619.
BROWSE_CONTENT_PATHS: Tuple[str, ...] = ("/v1/schema/", "/v1/arazzo/", "/v1/json/")

ROBOTS_TAG_HEADER = "X-Robots-Tag"
ROBOTS_TAG_VALUE = "noindex, nofollow"

_RAW_NAME = ROBOTS_TAG_HEADER.lower().encode("latin-1")
_RAW_HEADER = (_RAW_NAME, ROBOTS_TAG_VALUE.encode("latin-1"))

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def robots_txt() -> str:
    """Build the API's ``robots.txt``.

    Returns:
        Rules that disallow every path for every crawler, except :data:`BROWSE_CONTENT_PATHS`.
    """
    allowed = [f"Allow: {path}" for path in BROWSE_CONTENT_PATHS]
    return "\n".join(["User-agent: *", *allowed, "Disallow: /", ""])


class RobotsTagMiddleware:
    """Pure-ASGI: set ``X-Robots-Tag: noindex, nofollow`` on every HTTP response."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap an ASGI app.

        Args:
            app: The downstream ASGI application.
        """
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on, adding the header when its response starts.

        Args:
            scope: The ASGI scope.
            receive: The ASGI receive channel.
            send: The ASGI send channel.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def tagged_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                kept = [(name, value) for name, value in message.get("headers", []) if name.lower() != _RAW_NAME]
                message = {**message, "headers": [*kept, _RAW_HEADER]}
            await send(message)

        await self.app(scope, receive, tagged_send)
