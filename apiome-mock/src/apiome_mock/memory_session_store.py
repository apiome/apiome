"""In-process session store with sliding TTL and size caps (#4453)."""

from __future__ import annotations

import threading
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from apiome_mock.session_store import (
    CreateBuilder,
    SeedCollections,
    SessionCapacityError,
    SessionCaps,
    SessionKey,
    UpdateBuilder,
    check_session_count,
    resource_byte_size,
)


@dataclass
class _SessionData:
    collections: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    next_ids: dict[str, int] = field(default_factory=dict)
    total_bytes: int = 0
    resource_count: int = 0
    expires_at: float = 0.0
    last_activity: float = 0.0


class InMemorySessionStore:
    """Thread-safe dict-backed session store for single-node / dev deployments."""

    def __init__(self, caps: SessionCaps, *, clock: Any | None = None) -> None:
        self._caps = caps
        self._clock = clock if clock is not None else time.monotonic
        self._lock = threading.Lock()
        self._sessions: dict[SessionKey, _SessionData] = {}
        # What the sessions above add up to; kept by _add, _drop and _charge.
        self._total_bytes = 0
        self._tenant_bytes: Counter[str] = Counter()
        self._tenant_sessions: Counter[str] = Counter()
        self._version_sessions: Counter[tuple[str, str, str]] = Counter()

    def _now(self) -> float:
        return float(self._clock())

    def _purge_expired(self, now: float) -> None:
        expired = [k for k, s in self._sessions.items() if s.expires_at <= now]
        for k in expired:
            self._drop(k)

    @staticmethod
    def _count(counter: Counter[Any], key: Any, delta: int) -> None:
        """Add ``delta`` to one tally, forgetting it at zero so idle tenants cost no memory."""
        counter[key] += delta
        if counter[key] <= 0:
            del counter[key]

    def _charge(self, key: SessionKey, delta: int) -> None:
        """Record that ``key``'s session grew by ``delta`` bytes (negative when it shrank)."""
        self._total_bytes += delta
        self._count(self._tenant_bytes, key.tenant, delta)

    def _check_growth(self, key: SessionKey, delta: int) -> None:
        """Refuse a write that would take the tenant or the process past its byte cap (#7731).

        Args:
            key: The session that would grow.
            delta: By how many bytes; a write that adds nothing is always allowed.

        Raises:
            SessionCapacityError: The write does not fit.
        """
        if delta <= 0:
            return
        tenant_cap, total_cap = self._caps.max_bytes_per_tenant, self._caps.max_total_bytes
        if tenant_cap is not None and self._tenant_bytes[key.tenant] + delta > tenant_cap:
            raise SessionCapacityError(
                f"The mock sessions of this workspace may store {tenant_cap} bytes together; "
                "reset a session or retry later.",
            )
        if total_cap is not None and self._total_bytes + delta > total_cap:
            raise SessionCapacityError(
                f"This mock server's sessions may store {total_cap} bytes together; retry later.",
            )

    def _add(self, key: SessionKey, session: _SessionData, now: float) -> None:
        """Insert a session that is not there yet, if the session caps leave room for it.

        Args:
            key: The session namespace.
            session: The new session, with its size already set.
            now: The clock reading of this operation.

        Raises:
            SessionLimitError: The version, the tenant or the process has no session left.
        """
        version = (key.tenant, key.project, key.version)
        check_session_count(
            self._caps,
            total=len(self._sessions) + 1,
            tenant=self._tenant_sessions[key.tenant] + 1,
            version=self._version_sessions[version] + 1,
        )
        self._touch(session, now)
        self._sessions[key] = session
        self._count(self._tenant_sessions, key.tenant, 1)
        self._count(self._version_sessions, version, 1)
        self._charge(key, session.total_bytes)

    def _drop(self, key: SessionKey) -> None:
        """Remove a session and give back its slot and its bytes."""
        session = self._sessions.pop(key)
        self._count(self._tenant_sessions, key.tenant, -1)
        self._count(self._version_sessions, (key.tenant, key.project, key.version), -1)
        self._charge(key, -session.total_bytes)

    def live_bytes(self) -> int:
        """Return the JSON bytes stored by sessions that have not expired (and drop the others)."""
        with self._lock:
            self._purge_expired(self._now())
            return self._total_bytes

    def _touch(self, session: _SessionData, now: float) -> None:
        session.last_activity = now
        session.expires_at = now + self._caps.ttl_seconds

    def _get_live(self, key: SessionKey, now: float) -> _SessionData | None:
        self._purge_expired(now)
        session = self._sessions.get(key)
        if session is None:
            return None
        self._touch(session, now)
        return session

    @contextmanager
    def _writing(self, key: SessionKey, now: float) -> Iterator[_SessionData]:
        """Lock the store and yield ``key``'s session, created when missing.

        A session created for a write that then fails is removed again, so refused writes do not
        use up session slots (#7731).
        """
        with self._lock:
            session = self._get_live(key, now)
            created = session is None
            if session is None:
                session = _SessionData()
                self._add(key, session, now)
            try:
                yield session
            except BaseException:
                if created:
                    self._drop(key)
                raise

    async def list_resources(
        self,
        key: SessionKey,
        collection_path: str,
    ) -> list[dict[str, Any]]:
        now = self._now()
        with self._lock:
            session = self._get_live(key, now)
            if session is None:
                return []
            items = session.collections.get(collection_path, {})
            return [dict(v) for v in items.values()]

    async def get_resource(
        self,
        key: SessionKey,
        collection_path: str,
        resource_id: str,
    ) -> dict[str, Any] | None:
        now = self._now()
        with self._lock:
            session = self._get_live(key, now)
            if session is None:
                return None
            resource = session.collections.get(collection_path, {}).get(resource_id)
            return dict(resource) if resource is not None else None

    async def put_resource(
        self,
        key: SessionKey,
        collection_path: str,
        resource_id: str,
        resource: dict[str, Any],
        *,
        replace: bool,
    ) -> dict[str, Any]:
        del replace  # create and replace store the same way (an existing id is overwritten)
        now = self._now()
        with self._writing(key, now) as session:
            return self._store(key, session, collection_path, resource_id, resource, now)

    def _store(
        self,
        key: SessionKey,
        session: _SessionData,
        collection_path: str,
        resource_id: str,
        resource: dict[str, Any],
        now: float,
    ) -> dict[str, Any]:
        """Store ``resource`` under the lock after checking the session caps.

        Args:
            key: The session's namespace.
            session: The live session (from :meth:`_writing`).
            collection_path: The collection the resource goes into.
            resource_id: The resource's id; an existing resource with it is overwritten.
            resource: The resource to store (copied).
            now: The clock reading of this operation.

        Returns:
            A copy of the stored resource.

        Raises:
            SessionCapacityError: The write would exceed a resource or byte cap.
        """
        payload = dict(resource)
        new_size = resource_byte_size(payload)
        bucket = session.collections.get(collection_path, {})
        existing = bucket.get(resource_id)
        old_size = resource_byte_size(existing) if existing is not None else 0
        delta_count = 0 if existing is not None else 1
        projected_count = session.resource_count + delta_count
        projected_bytes = session.total_bytes - old_size + new_size
        if projected_count > self._caps.max_resources:
            raise SessionCapacityError(
                f"Session resource limit of {self._caps.max_resources} exceeded.",
            )
        if projected_bytes > self._caps.max_bytes:
            raise SessionCapacityError(
                f"Session size limit of {self._caps.max_bytes} bytes exceeded.",
            )
        self._check_growth(key, new_size - old_size)
        session.collections.setdefault(collection_path, {})[resource_id] = payload
        self._charge(key, new_size - old_size)
        session.resource_count = projected_count
        session.total_bytes = projected_bytes
        self._touch(session, now)
        return dict(payload)

    async def create_resource(
        self,
        key: SessionKey,
        collection_path: str,
        build: CreateBuilder,
    ) -> dict[str, Any]:
        """Allocate an id and store the built resource under one lock (#7209)."""
        now = self._now()
        with self._writing(key, now) as session:
            next_int = self._allocate(session, collection_path)
            resource_id, resource = build(next_int)
            return self._store(key, session, collection_path, resource_id, resource, now)

    async def update_resource(
        self,
        key: SessionKey,
        collection_path: str,
        resource_id: str,
        build: UpdateBuilder,
    ) -> dict[str, Any]:
        """Read, rebuild and store one resource under one lock (#7209)."""
        now = self._now()
        with self._writing(key, now) as session:
            current = session.collections.get(collection_path, {}).get(resource_id)
            resource = build(dict(current) if current is not None else None)
            return self._store(key, session, collection_path, resource_id, resource, now)

    async def delete_resource(
        self,
        key: SessionKey,
        collection_path: str,
        resource_id: str,
    ) -> bool:
        now = self._now()
        with self._lock:
            session = self._get_live(key, now)
            if session is None:
                return False
            bucket = session.collections.get(collection_path)
            if bucket is None or resource_id not in bucket:
                return False
            existing = bucket.pop(resource_id)
            session.resource_count = max(0, session.resource_count - 1)
            size = resource_byte_size(existing)
            session.total_bytes -= size
            self._charge(key, -size)
            if not bucket:
                del session.collections[collection_path]
            self._touch(session, now)
            return True

    async def replace_session(
        self,
        key: SessionKey,
        collections: SeedCollections,
    ) -> tuple[int, int]:
        """Swap in a fully built session snapshot; see the protocol for semantics (#4745)."""
        # Build and cap-check the candidate state before taking the lock, so a failed seed
        # never leaves the session half-replaced.
        built: dict[str, dict[str, dict[str, Any]]] = {}
        total_bytes = 0
        resource_count = 0
        for collection_path, items in collections.items():
            bucket: dict[str, dict[str, Any]] = {}
            for resource_id, resource in items:
                bucket[resource_id] = dict(resource)
            if not bucket:
                continue
            built[collection_path] = bucket
            resource_count += len(bucket)
            total_bytes += sum(resource_byte_size(item) for item in bucket.values())
        if resource_count > self._caps.max_resources:
            raise SessionCapacityError(
                f"Session resource limit of {self._caps.max_resources} exceeded.",
            )
        if total_bytes > self._caps.max_bytes:
            raise SessionCapacityError(
                f"Session size limit of {self._caps.max_bytes} bytes exceeded.",
            )

        now = self._now()
        with self._lock:
            self._purge_expired(now)
            existing = self._sessions.get(key)
            if not built:
                if existing is not None:
                    self._drop(key)
                return 0, 0
            self._check_growth(key, total_bytes - (existing.total_bytes if existing is not None else 0))
            if existing is not None:
                self._drop(key)
            session = _SessionData(
                collections=built,
                total_bytes=total_bytes,
                resource_count=resource_count,
            )
            # Cannot be refused after a drop: the session takes back the slot it just gave up.
            self._add(key, session, now)
            return resource_count, total_bytes

    async def next_integer_id(
        self,
        key: SessionKey,
        collection_path: str,
    ) -> int:
        now = self._now()
        with self._writing(key, now) as session:
            current = self._allocate(session, collection_path)
            self._touch(session, now)
            return current

    @staticmethod
    def _allocate(session: _SessionData, collection_path: str) -> int:
        """Return and persist the next integer id of ``collection_path`` (caller holds the lock).

        The id is one past the last one allocated, and at least one past the highest numeric
        resource id stored in the collection.
        """
        current = session.next_ids.get(collection_path, 0) + 1
        for rid in session.collections.get(collection_path, {}):
            if rid.isascii() and rid.isdigit():
                current = max(current, int(rid) + 1)
        session.next_ids[collection_path] = current
        return current
