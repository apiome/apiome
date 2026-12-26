"""The one HTTP client the mock uses to reach a URL a tenant chose (#7732, RMK-8).

Callback delivery (:mod:`apiome_mock.callback_dispatch`) and proxy capture
(:mod:`apiome_mock.capture`) both send requests to hosts named in a version's settings. They share
this client so that the same four rules hold for both:

* **Checked address.** The host is resolved once, off the event loop, every address must be public,
  and the socket opens to a checked address (:func:`app.ssrf_guard.build_guarded_async_client`).
  ``Host``, SNI and the certificate check still use the name.
* **The caller's own setting.** Private addresses are allowed only by the feature's setting.
  REST's ``APIOME_SSRF_ALLOW_PRIVATE`` has no effect here.
* **One deadline** covers the lookup, the connection, the request and the whole answer.
* **Bounded body.** Reading stops at the caller's limit.

Redirects are never followed, and outbound proxy variables (``HTTPS_PROXY``) are ignored: a proxy
would resolve the host itself, outside the check.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass

import httpx
from app.ssrf_guard import HostUnresolvedError, SSRFError, build_guarded_async_client

__all__ = ["GuardedOutboundClient", "OutboundError", "OutboundRefusedError", "OutboundResponse"]


class OutboundError(RuntimeError):
    """A request produced no usable answer (DNS, connection, protocol or deadline)."""


class OutboundRefusedError(OutboundError):
    """The network policy refused the destination, so nothing was sent."""


@dataclass(frozen=True)
class OutboundResponse:
    """What the destination answered.

    Attributes:
        status: Response status.
        headers: Response header pairs.
        body: The body, at most the caller's limit.
        complete: ``False`` when the body was longer than the limit and reading stopped there.
    """

    status: int
    headers: tuple[tuple[str, str], ...]
    body: bytes
    complete: bool


class GuardedOutboundClient:
    """Sends single requests under the mock's outbound rules, reusing connections between them."""

    def __init__(self, *, allow_private: bool) -> None:
        """Create the client; nothing is opened until the first request.

        Args:
            allow_private: Permit loopback and private addresses, from the calling feature's own
                setting. The URL's scheme and credential rules always apply.
        """
        self._allow_private = allow_private
        self._client: httpx.AsyncClient | None = None

    async def send(
        self,
        method: str,
        url: str,
        *,
        headers: Sequence[tuple[str, str]],
        content: str | bytes | None,
        timeout_seconds: float,
        max_body_bytes: int,
    ) -> OutboundResponse:
        """Send one request and read its answer.

        Args:
            method: HTTP method.
            url: Absolute destination URL.
            headers: Header pairs to send.
            content: Request body, or ``None``.
            timeout_seconds: Ceiling on the whole exchange, DNS included.
            max_body_bytes: Most body bytes to keep; reading stops there.

        Returns:
            The answer.

        Raises:
            OutboundRefusedError: The URL or its address is not allowed.
            OutboundError: There was no complete answer in time.
        """
        client = self._ensure_client()
        try:
            async with asyncio.timeout(timeout_seconds):
                async with client.stream(
                    method, url, headers=dict(headers), content=content, timeout=timeout_seconds
                ) as response:
                    body, complete = await _read_body(response, max_body_bytes)
        except HostUnresolvedError as exc:  # not a refusal: the next lookup may succeed
            raise OutboundError(str(exc)) from exc
        except SSRFError as exc:
            raise OutboundRefusedError(str(exc)) from exc
        except TimeoutError as exc:
            raise OutboundError(f"no complete answer within {timeout_seconds:g} seconds") from exc
        except Exception as exc:  # httpx transport/timeout errors
            raise OutboundError(f"{type(exc).__name__}: {exc}") from exc
        return OutboundResponse(
            status=response.status_code,
            headers=tuple(response.headers.items()),
            body=body,
            complete=complete,
        )

    def _ensure_client(self) -> httpx.AsyncClient:
        """Build the client on first use, so a feature that never sends costs nothing."""
        if self._client is None:
            # An explicit transport is what makes httpx ignore the proxy variables while still
            # honouring SSL_CERT_FILE, which a receiver with a private CA may rely on.
            self._client = build_guarded_async_client(
                allow_private=self._allow_private,
                transport=httpx.AsyncHTTPTransport(),
                follow_redirects=False,
            )
        return self._client

    async def aclose(self) -> None:
        """Close the connections, if any were ever opened."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None


async def _read_body(response: httpx.Response, limit: int) -> tuple[bytes, bool]:
    """Read a streamed body up to ``limit`` bytes.

    Args:
        response: The open streaming response.
        limit: Most bytes to keep.

    Returns:
        ``(body, complete)``; ``complete`` is ``False`` when there was more than ``limit``.
    """
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body += chunk
        if len(body) > limit:
            return bytes(body[:limit]), False
    return bytes(body), True
