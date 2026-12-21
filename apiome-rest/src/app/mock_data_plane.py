"""Keeping the mock data plane's hot path off the database (DBP-1.13, #7196).

Every request to ``/mock/{id}/…`` used to read the instance's frozen ``spec`` document and then
write the row to bump its request counter. Two small in-process pieces take both off the request:

* :class:`SpecCache` — the spec never changes after an instance is provisioned, so it is read once
  and kept for a short while. A request then runs one narrow statement
  (:meth:`app.database.Database.get_mock_serving_row`).
* :class:`ActivityBuffer` — served requests are counted in memory and added to their rows in one
  ``UPDATE`` every few seconds (and at shutdown), by the sweep in :mod:`app.main`.

Both are per process. A count is therefore up to one flush interval behind in the management
views and in the monthly quota sum; a process killed without a shutdown loses at most that
interval's counts. Neither affects what a mock serves.

RCH-42 (#7565) took the rest of the per-request work off the hot path, with two more caches of the
same kind:

* ``serving_row_cache`` — the serving row itself, kept for :data:`SERVING_ROW_TTL_SECONDS`, so a
  warm request runs no statement at all and a miss is read on a worker thread, not the event loop.
  A settings change or a delete in this process drops the entry at once; another process sees it
  within the TTL.
* ``bundle_cache`` — the portable bundle built from the row and its spec (canonical JSON plus a
  SHA-256 of the whole document), kept per instance together with the :func:`bundle_cache_key` it
  was built from, so it is rebuilt only when the instance's settings or identity change.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

__all__ = [
    "activity_flush_loop",
    "ACTIVITY_FLUSH_SECONDS",
    "ActivityBuffer",
    "SpecCache",
    "activity_buffer",
    "bundle_cache",
    "bundle_cache_key",
    "flush_activity",
    "serving_row_cache",
    "spec_cache",
]

logger = logging.getLogger(__name__)

#: How long a cached spec is served before it is read again.
SPEC_TTL_SECONDS = 300.0
#: How many instances' specs one process keeps (least recently used are dropped first).
SPEC_CACHE_ENTRIES = 64
#: How long a cached serving row is trusted before it is read again (RCH-42, #7565). Short, because
#: a settings change or delete made by another process is only seen once it runs out.
SERVING_ROW_TTL_SECONDS = 5.0
#: How many instances' serving rows one process keeps (each is a few hundred bytes).
SERVING_ROW_CACHE_ENTRIES = 1024
#: How many instances' built bundles one process keeps (each is about the size of its spec).
BUNDLE_CACHE_ENTRIES = SPEC_CACHE_ENTRIES
#: How often buffered request counts are written.
ACTIVITY_FLUSH_SECONDS = 5.0
#: Above this many distinct instances the buffer stops taking new ones until the next flush.
ACTIVITY_MAX_INSTANCES = 10_000


class SpecCache:
    """A small time-bounded, size-bounded cache keyed by instance id.

    Built for frozen mock specs; the serving rows and built bundles (RCH-42, #7565) use the same
    class through :meth:`peek` and :meth:`put`, so their loads can run off the event loop.
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = SPEC_TTL_SECONDS,
        max_entries: int = SPEC_CACHE_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create an empty cache.

        Args:
            ttl_seconds: How long an entry is served.
            max_entries: How many entries are kept.
            clock: A monotonic clock (replaceable in tests).
        """
        self._ttl = float(ttl_seconds)
        self._max = max(1, int(max_entries))
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: "OrderedDict[str, Tuple[float, Dict[str, Any]]]" = OrderedDict()
        #: Bumped by every :meth:`forget` and :meth:`clear`, so a load that started before one can
        #: tell, through :meth:`put`'s ``generation``, that what it read may be stale.
        self._generation = 0

    def get(
        self, mock_id: str, load: Callable[[str], Optional[Dict[str, Any]]]
    ) -> Optional[Dict[str, Any]]:
        """Return an instance's spec, reading it through ``load`` on a miss.

        Args:
            mock_id: The instance id.
            load: Reads the spec from the database; ``None`` when the instance is gone.

        Returns:
            The spec, or ``None`` when ``load`` found none (a miss is not cached).
        """
        key = str(mock_id)
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and entry[0] > now:
                self._entries.move_to_end(key)
                return entry[1]
        spec = load(key)
        if spec is None:
            self.forget(key)
            return None
        self.put(key, spec)
        return spec

    def peek(self, mock_id: str) -> Optional[Dict[str, Any]]:
        """Return an instance's cached value without loading anything.

        Args:
            mock_id: The instance id.

        Returns:
            The cached value, or ``None`` when there is none or it has aged out.
        """
        key = str(mock_id)
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None or entry[0] <= now:
                return None
            self._entries.move_to_end(key)
            return entry[1]

    def generation(self) -> int:
        """Return the cache's invalidation counter; read it before a load, pass it to :meth:`put`.

        Returns:
            How many :meth:`forget` / :meth:`clear` calls this cache has seen.
        """
        with self._lock:
            return self._generation

    def put(
        self, mock_id: str, value: Dict[str, Any], *, generation: Optional[int] = None
    ) -> None:
        """Store an instance's value for the cache's TTL, dropping the least recently used.

        Args:
            mock_id: The instance id.
            value: What to keep.
            generation: What :meth:`generation` returned before ``value`` was loaded. When an
                entry was forgotten since, ``value`` may predate that change and is not stored.
        """
        key = str(mock_id)
        with self._lock:
            if generation is not None and generation != self._generation:
                return
            self._entries[key] = (self._clock() + self._ttl, value)
            self._entries.move_to_end(key)
            while len(self._entries) > self._max:
                self._entries.popitem(last=False)

    def forget(self, mock_id: str) -> None:
        """Drop one instance's entry (it was deleted or expired).

        Args:
            mock_id: The instance id.
        """
        with self._lock:
            self._generation += 1
            self._entries.pop(str(mock_id), None)

    def clear(self) -> None:
        """Drop every entry."""
        with self._lock:
            self._generation += 1
            self._entries.clear()

    def __len__(self) -> int:
        """How many specs are cached."""
        with self._lock:
            return len(self._entries)


class ActivityBuffer:
    """Counts served requests per instance until the next flush."""

    def __init__(self, *, max_instances: int = ACTIVITY_MAX_INSTANCES) -> None:
        """Create an empty buffer.

        Args:
            max_instances: How many distinct instances are tracked between two flushes.
        """
        self._max = max(1, int(max_instances))
        self._lock = threading.Lock()
        self._pending: Dict[str, Tuple[int, datetime]] = {}

    def record(self, mock_id: str, *, at: Optional[datetime] = None) -> None:
        """Count one served request. Never touches the database and never raises.

        Args:
            mock_id: The instance that served.
            at: When it served; now when omitted.
        """
        key = str(mock_id)
        stamp = at or datetime.now(timezone.utc)
        with self._lock:
            current = self._pending.get(key)
            if current is None:
                if len(self._pending) >= self._max:
                    return
                self._pending[key] = (1, stamp)
            else:
                self._pending[key] = (current[0] + 1, max(current[1], stamp))

    def drain(self) -> List[Tuple[str, int, datetime]]:
        """Take everything counted so far.

        Returns:
            ``(mock_id, requests, last_activity_at)`` per instance; the buffer is left empty.
        """
        with self._lock:
            pending, self._pending = self._pending, {}
        return [(mock_id, count, stamp) for mock_id, (count, stamp) in pending.items()]

    def restore(self, batch: List[Tuple[str, int, datetime]]) -> None:
        """Put back a batch whose write failed, so the next flush retries it.

        Args:
            batch: What :meth:`drain` returned.
        """
        with self._lock:
            for mock_id, count, stamp in batch:
                current = self._pending.get(mock_id)
                if current is None:
                    if len(self._pending) < self._max:
                        self._pending[mock_id] = (count, stamp)
                else:
                    self._pending[mock_id] = (current[0] + count, max(current[1], stamp))

    def __len__(self) -> int:
        """How many instances have unflushed requests."""
        with self._lock:
            return len(self._pending)


#: The process-wide spec cache the data plane reads through.
spec_cache = SpecCache()
#: The process-wide request counter the data plane records into.
activity_buffer = ActivityBuffer()
#: The process-wide serving-row cache (RCH-42, #7565).
serving_row_cache = SpecCache(
    ttl_seconds=SERVING_ROW_TTL_SECONDS, max_entries=SERVING_ROW_CACHE_ENTRIES
)
#: The process-wide built-bundle cache (RCH-42, #7565): ``{"key": …, "bundle": …}`` per instance.
bundle_cache = SpecCache(ttl_seconds=SPEC_TTL_SECONDS, max_entries=BUNDLE_CACHE_ENTRIES)

#: The row columns that go into a bundle besides the frozen spec (see ``sandbox_bundle``).
_BUNDLE_ROW_FIELDS = ("id", "tenant_slug", "project_slug", "version_slug", "version_id", "settings")


def bundle_cache_key(instance: Dict[str, Any]) -> str:
    """Digest of everything in a serving row that a bundle is built from, except the spec.

    The spec never changes after provisioning, so an instance's bundle only has to be rebuilt when
    this key does: its settings (a scenario switch) or its identity (a renamed project).

    Args:
        instance: A serving row.

    Returns:
        A hex SHA-256 over the canonical JSON of those fields.
    """
    material = {name: instance.get(name) for name in _BUNDLE_ROW_FIELDS}
    canonical = json.dumps(material, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def flush_activity(database: Any, buffer: Optional[ActivityBuffer] = None) -> int:
    """Write the buffered request counts in one statement.

    Best effort, as the per-request write it replaces was: a failure is logged and the batch is
    kept for the next flush.

    Args:
        database: The database handle to write through.
        buffer: The buffer to flush; the process-wide one when omitted.

    Returns:
        How many instances were updated.
    """
    target = buffer if buffer is not None else activity_buffer
    batch = target.drain()
    if not batch:
        return 0
    try:
        return int(database.add_mock_instance_activity(batch) or 0)
    except Exception as exc:  # accounting must never raise
        logger.warning("Failed to flush mock activity for %d instance(s): %s", len(batch), exc)
        target.restore(batch)
        return 0


async def activity_flush_loop() -> None:
    """Write this process's buffered mock request counts every few seconds (#7196).

    Served requests are counted in memory so the data plane does not write a row per request; each
    pass adds the counts in one ``UPDATE``. An idle pass (nothing served) touches neither a thread
    nor the database. The buffer is this process's own, so the loop runs wherever HTTP is served
    (``app.process_role.HTTP_BUFFER_TASKS``) and is not a scheduled job.
    """
    import asyncio

    from .sweep_runtime import sweep_database, sweep_tick

    sweep_db = sweep_database()
    while True:
        await asyncio.sleep(ACTIVITY_FLUSH_SECONDS)
        if not len(activity_buffer):
            continue
        try:

            def _flush() -> int:
                with sweep_tick(sweep_db) as thread_db:
                    return flush_activity(thread_db)

            await asyncio.to_thread(_flush)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("mock activity flush")
