"""Naming the caller to apiome-mock, signed (#7736, RMK-12).

A service that relays a request to the mock is the mock's socket peer, so without this every caller
behind it would share one rate-limit bucket and one scenario sequence. The relay names the caller in
:data:`CLIENT_ADDRESS_HEADER`; the mock (``apiome_mock.client_address``) believes it only when the
signature and its age hold.

Header value: ``<unix seconds>;<address>;<hex HMAC-SHA256 of "<unix seconds>;<address>">``, keyed
with ``APIOME_MOCK_CLIENT_ADDRESS_SECRET``. ``apiome-browse/lib/tryit/clientAddress.ts`` signs the
same way; the tests of both assert one test vector.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import time
from typing import Dict, Optional

from .config import settings

__all__ = [
    "CLIENT_ADDRESS_HEADER",
    "client_address_headers",
    "client_address_signature",
    "sign_client_address",
]

#: Header a trusted relay names its caller in.
CLIENT_ADDRESS_HEADER = "X-Apiome-Client-Address"


def client_address_signature(message: bytes, secret: str) -> bytes:
    """Sign the ``<unix seconds>;<address>`` part of the header.

    Args:
        message: The part to sign.
        secret: The shared ``APIOME_MOCK_CLIENT_ADDRESS_SECRET``.

    Returns:
        The HMAC-SHA256 in lower-case hex.
    """
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest().encode()


def sign_client_address(address: str, secret: str, *, now: Optional[float] = None) -> str:
    """Build the header value that names ``address`` as the caller.

    Args:
        address: The caller's IP address.
        secret: The shared ``APIOME_MOCK_CLIENT_ADDRESS_SECRET``.
        now: Unix time to sign with; defaults to the clock.

    Returns:
        The :data:`CLIENT_ADDRESS_HEADER` value.
    """
    message = f"{int(time.time() if now is None else now)};{address}"
    return f"{message};{client_address_signature(message.encode(), secret).decode()}"


def client_address_headers(address: Optional[str]) -> Dict[str, str]:
    """The header to add to a request relayed to the mock for a caller.

    Args:
        address: The caller's address as this service resolved it.

    Returns:
        The signed header, or an empty dict when no secret is configured or ``address`` is not an
        IP address (``unknown``). The mock then uses this service's own address.
    """
    secret = (settings.mock_client_address_secret or "").strip()
    if not secret or not address:
        return {}
    try:
        ipaddress.ip_address(address)
    except ValueError:
        return {}
    return {CLIENT_ADDRESS_HEADER: sign_client_address(address, secret)}
