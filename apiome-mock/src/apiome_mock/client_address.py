"""Who is calling: the client address limits, audit rows and sequences are keyed by (#7736, RMK-12).

The address is, in order:

1. the one a relay signed. apiome-rest (``/v1/mock/{id}``) and Browse's Try It call the mock on a
   visitor's behalf and name the visitor in ``X-Apiome-Client-Address``;
   :class:`ClientAddressMiddleware` checks the signature and rewrites the ASGI ``client``;
2. the ``X-Forwarded-For`` hop uvicorn read, when the peer is in ``APIOME_MOCK_TRUSTED_PROXIES``;
3. the socket peer.

A relayed request is also marked (:func:`is_relayed`): Apiome's own relays carry anybody's requests,
so a tenant's capture allow-list never applies to them (RMK-6, #7730).

The header's format and its signature are in ``app.mock_client_address`` (apiome-rest).
"""

from __future__ import annotations

import hmac
import ipaddress
import time
from typing import Any, Awaitable, Callable, Mapping, MutableMapping

from app.mock_client_address import CLIENT_ADDRESS_HEADER, client_address_signature

__all__ = [
    "MAX_AGE_SECONDS",
    "ClientAddressMiddleware",
    "client_ip",
    "is_relayed",
    "rate_limit_address",
    "verify_client_address",
]

#: How far a signature's timestamp may be from this host's clock, either way.
MAX_AGE_SECONDS = 300

_IPV6_PREFIX = 64

_RELAYED_SCOPE_KEY = "apiome_mock.relayed"

Scope = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[MutableMapping[str, Any]]]
Send = Callable[[MutableMapping[str, Any]], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def verify_client_address(value: bytes, secret: str, *, now: float | None = None) -> str | None:
    """Return the address a header value names, when its signature and age hold.

    Args:
        value: The raw header value.
        secret: The shared ``APIOME_MOCK_CLIENT_ADDRESS_SECRET``.
        now: Unix time to compare the timestamp with; defaults to the clock.

    Returns:
        The IP address, or ``None`` for a value that is malformed, expired or not signed with
        ``secret``.
    """
    message, _, signature = value.rpartition(b";")
    if not message or not hmac.compare_digest(signature, client_address_signature(message, secret)):
        return None
    stamp, _, address = message.decode("latin-1").partition(";")
    try:
        age = (time.time() if now is None else now) - int(stamp)
        ipaddress.ip_address(address)
    except ValueError:
        return None
    return address if abs(age) <= MAX_AGE_SECONDS else None


def client_ip(address: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse a client address; an IPv4-mapped IPv6 address (``::ffff:192.0.2.1``) is returned as IPv4.

    Args:
        address: The client address (or a placeholder such as ``unknown``).

    Returns:
        The address, or ``None`` when the value is not one.
    """
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def is_relayed(scope: Mapping[str, Any]) -> bool:
    """Whether an Apiome relay sent this request on somebody's behalf (or it claims to be one)."""
    return bool(scope.get(_RELAYED_SCOPE_KEY))


def rate_limit_address(address: str) -> str:
    """The part of an address a rate-limit bucket is keyed by.

    One IPv6 host is normally given a whole /64, so keying by the full address would let it take a
    fresh bucket per request. An IPv4-mapped IPv6 address (``::ffff:192.0.2.1``) is keyed as IPv4;
    otherwise every such caller would share one /64.

    Args:
        address: The client address (or a placeholder such as ``unknown``).

    Returns:
        The IPv4 address, the IPv6 /64 network, or the value itself when it is not an address.
    """
    ip = client_ip(address)
    if ip is None:
        return address
    if isinstance(ip, ipaddress.IPv4Address):
        return str(ip)
    return str(ipaddress.IPv6Network((int(ip), _IPV6_PREFIX), strict=False))


class ClientAddressMiddleware:
    """Pure-ASGI: make a verified relay's caller the request's ``client``, and drop the header.

    A request with the header is marked as relayed even when the signature does not verify: the
    mark only takes something away, and a relay without the shared secret must not pass for a caller.

    The header is removed whether or not it verifies, so no later code can read (or forward to a
    capture upstream) an unchecked claim.
    """

    def __init__(self, app: ASGIApp, *, secret: Callable[[], str | None]) -> None:
        """Wrap an ASGI app.

        Args:
            app: The downstream ASGI application.
            secret: Returns the shared secret; ``None`` means signed addresses are not accepted.
        """
        self.app = app
        self._secret = secret

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        name = CLIENT_ADDRESS_HEADER.lower().encode()
        headers = scope.get("headers", [])
        values = [value for key, value in headers if key.lower() == name]
        if values:
            scope = {**scope, "headers": [(key, value) for key, value in headers if key.lower() != name]}
            scope[_RELAYED_SCOPE_KEY] = True
            secret = self._secret()
            address = verify_client_address(values[0], secret) if secret and len(values) == 1 else None
            if address is not None:
                scope["client"] = (address, 0)
        await self.app(scope, receive, send)
