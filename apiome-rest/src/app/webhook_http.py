"""One bounded way to send a webhook request and read its answer (#7544, JOB-1.8 #7906).

The push, export and contract webhook senders used to call ``client.post(...)`` and then read
``response.text``. That read the whole body into memory, and httpx's ``timeout`` bounds each socket
read, not the request: a receiver that answers ``200`` and then drips one byte every 25 seconds, or
streams gigabytes, held a delivery worker forever — and with it the delivery tick of every tenant on
the replica.

:func:`send_bounded` is the one way the three senders talk to a receiver now:

* the response is **streamed**, and at most ``max_bytes`` of its body are kept (the senders only
  ever show the first few thousand characters). The reading itself is
  :func:`app.bounded_http.send_bounded`, shared with live import discovery (#7560);
* the body is read under one **total deadline** (``APIOME_WEBHOOK_DELIVERY_TIMEOUT_SECONDS``, 30 s
  by default), measured from the moment the request is sent. When it passes, reading stops and the
  part read so far is returned. The status line and headers have already arrived by then, so the
  outcome (delivered or not) is known and the attempt is recorded as usual. A body that goes
  silent past the read timeout once the headers are in is cut the same way, keeping its status;
* every connect and socket read is also bounded by that deadline, so the time before the status
  line arrives is bounded by httpx's own timeout.

A receiver that trickles its **headers** one byte at a time can still outlast the deadline (httpx
cannot bound that phase as a whole). The delivery tick's join timeout
(:func:`app.sweep_worker_pool.drain_keyed`) and the queue's lease (#7537) are the backstops for it.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Mapping, Optional

import httpx

from . import bounded_http
from .bounded_http import BoundedResponse

__all__ = [
    "DEFAULT_DEADLINE_SECONDS",
    "MAX_RESPONSE_BYTES",
    "BoundedResponse",
    "delivery_deadline_seconds",
    "delivery_join_timeout_seconds",
    "delivery_lease_seconds",
    "delivery_timeout",
    "send_bounded",
]

#: The total time one attempt may take when no setting says otherwise.
DEFAULT_DEADLINE_SECONDS = 30.0
#: The most response-body bytes kept. The senders show at most 8,296 characters of it.
MAX_RESPONSE_BYTES = 16 * 1024
#: The longest the connection may take to open, whatever the deadline.
_CONNECT_SECONDS = 10.0


def delivery_deadline_seconds() -> float:
    """The configured total time for one webhook attempt (``APIOME_WEBHOOK_DELIVERY_TIMEOUT_SECONDS``).

    Returns:
        The setting, never below one second; :data:`DEFAULT_DEADLINE_SECONDS` when it is unreadable.
    """
    from .config import settings

    try:
        value = float(getattr(settings, "webhook_delivery_timeout_seconds", DEFAULT_DEADLINE_SECONDS))
    except (TypeError, ValueError):
        value = DEFAULT_DEADLINE_SECONDS
    return max(1.0, value)


def delivery_join_timeout_seconds() -> float:
    """How long a delivery tick waits for its attempts in flight (``APIOME_WEBHOOK_DELIVERY_JOIN_TIMEOUT_SECONDS``).

    Returns:
        The setting, never below one attempt's deadline, so an attempt that keeps to its deadline
        is never abandoned.
    """
    from .config import settings

    try:
        value = float(getattr(settings, "webhook_delivery_join_timeout_seconds", 60))
    except (TypeError, ValueError):
        value = 60.0
    return max(value, delivery_deadline_seconds())


def delivery_lease_seconds() -> int:
    """How long a claimed delivery may stay in flight before it is presumed lost (#7537).

    A claimed delivery may wait in the tick's local queue until the tick stops claiming, then run
    one attempt, and the tick waits at most its join timeout for it. The lease is therefore never
    shorter than the tick, its join timeout and two attempt deadlines together, whatever
    ``APIOME_WEBHOOK_DELIVERY_LEASE_SECONDS`` says — a shorter lease would take back deliveries
    that are still being made.

    Returns:
        Seconds.
    """
    from .config import settings

    try:
        configured = int(getattr(settings, "webhook_delivery_lease_seconds", 600))
    except (TypeError, ValueError):
        configured = 600
    try:
        tick = float(getattr(settings, "webhook_delivery_tick_seconds", 60))
    except (TypeError, ValueError):
        tick = 60.0
    floor = tick + delivery_join_timeout_seconds() + 2 * delivery_deadline_seconds()
    return int(max(configured, floor))


def delivery_timeout(deadline_seconds: Optional[float] = None) -> httpx.Timeout:
    """The httpx timeout a webhook client is built with.

    Args:
        deadline_seconds: The attempt's total deadline; default :func:`delivery_deadline_seconds`.

    Returns:
        Every phase bounded by the deadline, the connect also by ten seconds.
    """
    deadline = float(deadline_seconds if deadline_seconds is not None else delivery_deadline_seconds())
    return httpx.Timeout(deadline, connect=min(_CONNECT_SECONDS, deadline))


def send_bounded(
    client: Any,
    method: str,
    url: str,
    *,
    content: bytes,
    headers: Mapping[str, str],
    deadline_seconds: Optional[float] = None,
    max_bytes: int = MAX_RESPONSE_BYTES,
    clock: Callable[[], float] = time.monotonic,
) -> BoundedResponse:
    """Send one request and read at most ``max_bytes`` of the answer within ``deadline_seconds``.

    Args:
        client: An open ``httpx.Client`` (or the SSRF-guarded one); anything with ``stream()``.
        method: The HTTP method.
        url: The destination.
        content: The request body.
        headers: The request headers.
        deadline_seconds: Total time for the attempt; default :func:`delivery_deadline_seconds`.
        max_bytes: The most body bytes kept; values below 0 count as 0.
        clock: Monotonic clock (tests).

    Returns:
        The :class:`BoundedResponse`.

    Raises:
        httpx.HTTPError: No answer arrived (connect error, timeout before the status line…).
        ValueError: The SSRF guard refused the destination.
    """
    return bounded_http.send_bounded(
        client,
        method,
        url,
        content=content,
        headers=headers,
        deadline_seconds=float(deadline_seconds if deadline_seconds is not None else delivery_deadline_seconds()),
        max_bytes=max_bytes,
        clock=clock,
    )
