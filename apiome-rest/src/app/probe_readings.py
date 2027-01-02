"""What the outside probe saw, written to the metrics database (OPS-1.14, #8187).

Every other number of the Operations dashboard is measured inside the stack. A script on another
machine (``deploy/probe/outside_probe.py``) asks each public address once a minute and posts what
happened to ``POST /v1/admin/probe-readings`` (:mod:`app.probe_routes`). The metrics database has no
published port (OPS-1.1), so REST writes the readings there, as two metrics:

* ``apiome_outside_probe_level{address}``: 0 answered in time, 1 answered slowly, 2 failed.
* ``apiome_outside_probe_step_seconds{address, step}``: where the time of an answered request went:
  ``lookup``, ``connect``, ``handshake`` and ``wait``.

**The level is decided here, not by the probe** (:func:`level_of`): failed when a step failed, when
nothing answered, or when the answer was not a 2xx or a 3xx; slowly when all steps together took
longer than ``APIOME_PROBE_SLOW_SECONDS``.

**Each reading keeps its own time.** In production the report comes through the proxy the probe
checks, so the minutes the proxy was down arrive later, together. A time more than
:data:`MAX_AGE_SECONDS` back or :data:`MAX_AHEAD_SECONDS` ahead is refused: the probe's clock is
wrong, and a reading must not land on another day.

**No reading is no reading.** Nothing here writes a value for a minute the probe did not report, and
the panels (:mod:`app.monitor_panels`) read the last two minutes only: a probe that stopped is a
gap, never "answered".
"""

from __future__ import annotations

import time
from typing import Any, List, Mapping, Optional, Sequence, Tuple

from .config import settings
from .monitor_metrics import MetricsStore

__all__ = [
    "ADDRESSES",
    "BACKFILL_AFTER_SECONDS",
    "LEVEL_FAILED",
    "LEVEL_IN_TIME",
    "LEVEL_SLOW",
    "MAX_AGE_SECONDS",
    "MAX_AHEAD_SECONDS",
    "METRIC_LEVEL",
    "METRIC_STEP_SECONDS",
    "STEPS",
    "level_of",
    "record_readings",
    "to_lines",
]

#: The public addresses, in the design's order: id and name.
ADDRESSES: Tuple[Tuple[str, str], ...] = (
    ("app", "app"),
    ("browse", "browse"),
    ("api", "api"),
    ("mcp", "mcp"),
    ("mock", "mock"),
    ("docs", "docs"),
)
#: The steps of a request, in order: id and the name the design gives it.
STEPS: Tuple[Tuple[str, str], ...] = (
    ("lookup", "Name lookup"),
    ("connect", "Connect"),
    ("handshake", "Secure handshake"),
    ("wait", "Waiting for Apiome"),
)

METRIC_LEVEL = "apiome_outside_probe_level"
METRIC_STEP_SECONDS = "apiome_outside_probe_step_seconds"

LEVEL_IN_TIME, LEVEL_SLOW, LEVEL_FAILED = 0, 1, 2

#: The oldest reading accepted: the probe keeps a day of what it could not send, and a little more
#: for the time the sending takes.
MAX_AGE_SECONDS = 24 * 3600 + 600
#: How far ahead of this machine's clock a reading may be.
MAX_AHEAD_SECONDS = 120
#: A reading older than this is late: the metrics database has answered queries about its minute
#: already, and is told to forget those answers.
BACKFILL_AFTER_SECONDS = 300

_ADDRESS_IDS = frozenset(address for address, _ in ADDRESSES)
_STEP_IDS = tuple(step for step, _ in STEPS)


def level_of(reading: Mapping[str, Any], slow_seconds: Optional[float] = None) -> int:
    """Whether a request was answered in time (0), slowly (1), or failed (2).

    Args:
        reading: ``status``, ``failed_at`` and the ``<step>_seconds`` of one request.
        slow_seconds: The limit of "in time"; ``APIOME_PROBE_SLOW_SECONDS`` when omitted.
    """
    status = reading.get("status")
    if reading.get("failed_at") or status is None or not 200 <= int(status) < 400:
        return LEVEL_FAILED
    limit = settings.probe_slow_seconds if slow_seconds is None else slow_seconds
    total = sum(float(reading.get(f"{step}_seconds") or 0.0) for step in _STEP_IDS)
    return LEVEL_SLOW if total > limit else LEVEL_IN_TIME


def to_lines(
    readings: Sequence[Mapping[str, Any]], now: float, slow_seconds: Optional[float] = None
) -> Tuple[List[str], int, bool]:
    """The readings as lines for the metrics database.

    Args:
        readings: Each with ``address`` (one of :data:`ADDRESSES`), ``at`` (epoch seconds), ``status``,
            ``failed_at`` and its ``<step>_seconds``.
        now: This machine's time, in epoch seconds.
        slow_seconds: See :func:`level_of`.

    Returns:
        The lines, how many readings were refused for their time or their address, and whether a line
        is late (older than :data:`BACKFILL_AFTER_SECONDS`).
    """
    lines: List[str] = []
    refused = 0
    late = False
    for reading in readings:
        address, at = reading.get("address"), int(reading.get("at") or 0)
        if address not in _ADDRESS_IDS or not now - MAX_AGE_SECONDS <= at <= now + MAX_AHEAD_SECONDS:
            refused += 1
            continue
        late = late or at < now - BACKFILL_AFTER_SECONDS
        stamp = at * 1000
        level = level_of(reading, slow_seconds)
        lines.append(f'{METRIC_LEVEL}{{address="{address}"}} {level} {stamp}')
        if reading.get("status") is None:
            continue  # Nothing answered: the steps that did finish are not a time to a first byte.
        for step in _STEP_IDS:
            seconds = reading.get(f"{step}_seconds")
            if seconds is not None:
                lines.append(f'{METRIC_STEP_SECONDS}{{address="{address}",step="{step}"}} {float(seconds):.6f} {stamp}')
    return lines, refused, late


def record_readings(
    store: MetricsStore, readings: Sequence[Mapping[str, Any]], now: Optional[float] = None
) -> Tuple[int, int]:
    """Write the probe's readings to the metrics database.

    Returns:
        How many readings were recorded, and how many were refused.

    Raises:
        app.monitor_metrics.MetricsUnavailableError: The metrics database did not take them; none
            counts as recorded, and the probe sends them again.
    """
    lines, refused, late = to_lines(readings, time.time() if now is None else now)
    store.write(lines, backfill=late)
    return len(readings) - refused, refused
