"""Who may have a tagged call recorded for a consumer — RMK-6 (#7730).

``X-Mock-Capture: <consumer>@<version>`` names a session but proves nothing about who sends it, so
on a public mock anybody could write into a real consumer's session or use up the workspace's. A
tag now counts when

1. the call carries a valid API key of the mock's workspace; or
2. it carries no key and its address is on the workspace's capture allow-list, which is empty by
   default (``mock_consumer_capture_settings.capture_allowed_cidrs``, V511).

Anything else is still served, and answered ``X-Mock-Capture: refused; reason=not-allowed``. A
capture URL needs neither: its token is its permission.

The address is the one limits use (:mod:`apiome_mock.client_address`): the socket peer, or the hop a
trusted proxy reports. A request relayed by Apiome itself (REST, Browse's Try It) carries anybody's
call, so the allow-list never applies to it.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from starlette.requests import HTTPConnection

from apiome_mock.api_key import ValidatedApiKey
from apiome_mock.client_address import client_ip, is_relayed, rate_limit_address
from apiome_mock.tenant_limits import IpNetwork, TenantLimits

__all__ = ["CaptureCaller"]


@dataclass(frozen=True)
class CaptureCaller:
    """What the mock knows about the sender of a call.

    Attributes:
        api_key_id: The caller's validated key of the mock's workspace, if it sent one.
        address: The client address, or ``unknown``.
        key_sent: Whether any key was sent; one that did not validate is never treated as no key.
        relayed: Whether an Apiome relay sent the call for somebody else.
        allowed: The workspace's capture allow-list.
    """

    api_key_id: UUID | None = None
    address: str = "unknown"
    key_sent: bool = False
    relayed: bool = False
    allowed: tuple[IpNetwork, ...] = ()

    @classmethod
    def of(
        cls, connection: HTTPConnection, *, api_key: ValidatedApiKey | None, limits: TenantLimits | None
    ) -> CaptureCaller:
        """The sender of an HTTP request or WebSocket.

        Args:
            connection: The request or WebSocket.
            api_key: Its validated key, if any.
            limits: The tenant's limits, which hold the allow-list; ``None`` allows no address.

        Returns:
            The caller.
        """
        client = connection.client
        return cls(
            api_key_id=api_key.id if api_key is not None else None,
            address=client.host if client and client.host else "unknown",
            key_sent=bool(connection.headers.get("X-Api-Key")),
            relayed=is_relayed(connection.scope),
            allowed=limits.capture_allowed if limits is not None else (),
        )

    @property
    def may_record(self) -> bool:
        """Whether this caller's tag counts."""
        if self.api_key_id is not None:
            return True
        if self.key_sent or self.relayed:
            return False
        ip = client_ip(self.address)
        return ip is not None and any(ip in network for network in self.allowed)

    @property
    def bucket_address(self) -> str:
        """The address sessions opened without a key are counted by: as in rate limits, an IPv6 /64."""
        return rate_limit_address(self.address)
