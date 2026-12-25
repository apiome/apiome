"""The budget every open mock stream runs on: SSE, WebSocket and gRPC alike (RMK-34, #7758).

A stream is counted as **one** request when it opens, so what it may cost afterwards is bounded here
rather than by the monthly quota:

* a slot, limited per tenant and per client address (:class:`StreamSlots`);
* a maximum lifetime and a maximum number of messages;
* a re-check of the tenant's monthly quota every N messages, so a stream does not outlive the quota
  that has since run out;
* a token bucket for the frames the client sends.

Counts are held in process, so each replica applies the caps on its own. Every transport runs on
the server's one event loop, which is why the counts need no lock.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable

import structlog
from psycopg_pool import AsyncConnectionPool

from apiome_mock.client_address import rate_limit_address
from apiome_mock.guard import monthly_quota_exceeded
from apiome_mock.rate_limit import TokenBucketRateLimiter
from apiome_mock.settings import Settings

_log = structlog.get_logger(__name__)

ENDED_LIFETIME = "stream lifetime reached"
ENDED_MESSAGES = "stream message limit reached"
ENDED_QUOTA = "monthly quota exceeded"
ENDED_INBOUND_RATE = "too many messages sent"
TOO_MANY_STREAMS = "too many open streams"


class StreamSlots:
    """How many streams are open, per tenant and per client address."""

    def __init__(self) -> None:
        self._tenants: Counter[str] = Counter()
        self._addresses: Counter[str] = Counter()

    def acquire(self, tenant: str, address: str, *, per_tenant: int, per_address: int) -> bool:
        """Take one slot.

        Args:
            tenant: Tenant slug the stream belongs to.
            address: Client address; its streams are counted over all tenants.
            per_tenant: Most streams one tenant may have open.
            per_address: Most streams one address may have open.

        Returns:
            ``False`` (and nothing is taken) when either limit is reached.
        """
        if self._tenants[tenant] >= per_tenant or self._addresses[address] >= per_address:
            # Reading a Counter adds nothing, so refused callers leave no entry behind.
            return False
        self._tenants[tenant] += 1
        self._addresses[address] += 1
        return True

    def release(self, tenant: str, address: str) -> None:
        """Give one slot back, dropping counters that reach zero."""
        for counter, key in ((self._tenants, tenant), (self._addresses, address)):
            counter[key] -= 1
            if counter[key] <= 0:
                del counter[key]

    def open_streams(self) -> int:
        """Streams open in this process."""
        return sum(self._tenants.values())


_slots = StreamSlots()
_inbound_limiter = TokenBucketRateLimiter()


class MockStream:
    """One open stream: holds its slot until :meth:`release` and says when it must end.

    Attributes:
        ended: Why the stream must end (one of the ``ENDED_*`` texts), or ``None`` while it may go on.
    """

    def __init__(
        self,
        *,
        slots: StreamSlots,
        tenant: str,
        address: str,
        pool: AsyncConnectionPool,
        settings: Settings,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ended: str | None = None
        self._slots = slots
        self._tenant = tenant
        self._address = address
        self._pool = pool
        self._settings = settings
        self._clock = clock
        self._deadline = clock() + settings.stream_max_lifetime_seconds
        self._messages = 0
        self._released = False

    def remaining(self) -> float:
        """Seconds of lifetime left (never negative)."""
        return max(0.0, self._deadline - self._clock())

    def expired(self) -> bool:
        """Whether the lifetime is over; sets :attr:`ended` when it is."""
        if self.remaining() > 0:
            return False
        self.ended = self.ended or ENDED_LIFETIME
        return True

    async def admit(self) -> bool:
        """Count one message, in either direction, against the budget.

        Every ``stream_recheck_messages`` messages the tenant's monthly quota is read again. A
        failed read is logged and the stream goes on: the next check, or the lifetime, ends it.

        Returns:
            ``False`` when the stream must end; :attr:`ended` says why.
        """
        if self.expired():
            return False
        if self._messages >= self._settings.stream_max_messages:
            self.ended = ENDED_MESSAGES
            return False
        self._messages += 1
        if self._messages % self._settings.stream_recheck_messages == 0:
            try:
                exceeded = await monthly_quota_exceeded(self._pool, tenant=self._tenant, settings=self._settings)
            except Exception as exc:  # noqa: BLE001 - a database outage must not cut healthy streams
                _log.warning("mock_stream_limits_recheck_failed", tenant=self._tenant, error=str(exc))
                exceeded = False
            if exceeded:
                self.ended = ENDED_QUOTA
                return False
        return True

    def admit_inbound(self) -> bool:
        """Charge one client frame to the token bucket its address shares over this tenant's streams.

        Returns:
            ``False`` when the client sends too fast; :attr:`ended` says so.
        """
        allowed, _ = _inbound_limiter.check(
            f"{self._tenant}:{self._address}", self._settings.stream_inbound_rps, self._clock()
        )
        if not allowed:
            self.ended = ENDED_INBOUND_RATE
        return allowed

    def release(self) -> None:
        """Give the slot back (once, however often it is called)."""
        if not self._released:
            self._released = True
            self._slots.release(self._tenant, self._address)


def open_stream(*, tenant: str, address: str, pool: AsyncConnectionPool, settings: Settings) -> MockStream | None:
    """Open a stream for a caller whose request limits and access were already checked.

    Args:
        tenant: Tenant slug the stream belongs to (an existing one).
        address: Client address; an IPv6 one is counted by its /64, as for the request rate (#7736).
        pool: Pool the quota re-check reads through on a cache miss.
        settings: Supplies the ``stream_*`` limits.

    Returns:
        The stream, which the caller must :meth:`~MockStream.release`; ``None`` when the tenant or
        the address already has as many open as it may.
    """
    address = rate_limit_address(address)
    if not _slots.acquire(
        tenant,
        address,
        per_tenant=settings.stream_max_per_tenant,
        per_address=settings.stream_max_per_address,
    ):
        _log.info("mock_stream_refused", tenant=tenant, open_streams=_slots.open_streams())
        return None
    return MockStream(slots=_slots, tenant=tenant, address=address, pool=pool, settings=settings)


def open_stream_count() -> int:
    """Streams open in this process, over every transport."""
    return _slots.open_streams()


def reset_stream_budget_for_tests() -> None:
    """Forget every open stream and inbound bucket (tests only)."""
    global _slots, _inbound_limiter
    _slots = StreamSlots()
    _inbound_limiter = TokenBucketRateLimiter()
