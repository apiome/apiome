"""Worker pools: how one worker shares its capacity between job kinds and tenants (JOB-1.5, #7903).

A **pool** is a set of job kinds (glob patterns over the kind name) with a number of slots. A job
takes one slot of its kind's pool while it runs, so heavy exports in one pool cannot use up the
slots webhook deliveries need in another. A kind belongs to the first pool whose pattern matches.

Two pools always exist:

* ``scheduled`` — ``sweep.*`` and ``retention.*``, ``APIOME_JOB_RUNNER_CONCURRENCY`` slots, no
  tenant cap (a scheduled job is installation-wide and has no tenant);
* ``default`` — every other kind, ``APIOME_JOB_POOL_DEFAULT_SIZE`` slots, of which one tenant may
  hold ``APIOME_JOB_POOL_DEFAULT_PER_TENANT``.

``APIOME_JOB_POOLS`` adds pools or changes those two. It is a JSON object of pool name to
``{"kinds": [...], "size": n, "per_tenant": n}``; ``per_tenant`` may be ``null`` for no tenant
cap, and ``kinds`` may be left out when changing ``scheduled`` or ``default``::

    APIOME_JOB_POOLS={"heavy": {"kinds": ["export.*", "import.*"], "size": 2, "per_tenant": 1}}

Pools named there are matched first, in the order written, then ``scheduled``, then ``default``.
``APIOME_JOB_WORKER_POOLS`` (comma-separated names) makes a worker run only those pools — a
deployment can keep one worker for ``heavy`` and another for the rest.

:class:`PoolState` is the worker's running count: per pool, per kind, per lane and per tenant. The
runner asks it what may be claimed and whether a claimed job may start.

**The fairness bound.** One tenant holds at most ``per_tenant`` of a pool's slots in one worker.
While ``per_tenant`` is below ``size``, a slot is always open to other tenants, so another
tenant's due job is claimed at the worker's next wake-up — at the latest one slow scan
(``APIOME_JOB_RUNNER_POLL_SECONDS``) after it was queued — however many jobs the first tenant has
waiting.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .config import settings
from .job_handlers import HandlerRegistry, JobHandler

__all__ = [
    "DEFAULT_POOL",
    "SCHEDULED_POOL",
    "JobPool",
    "PoolState",
    "active_pool_names",
    "configured_pools",
    "default_pools",
    "pool_for",
]

#: The pool of the scheduled jobs.
SCHEDULED_POOL = "scheduled"
#: The pool of every kind no other pool names.
DEFAULT_POOL = "default"

_POOL_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")


@dataclass(frozen=True)
class JobPool:
    """One pool of slots.

    Attributes:
        name: The pool's name (lower-case letters, digits, ``_`` and ``-``).
        kinds: Glob patterns over the job kind's name (``export.*``); ``*`` matches every kind.
        size: Slots: the most jobs of this pool one worker runs at once.
        per_tenant: The most of those slots one tenant holds; ``None`` for no tenant cap. Jobs
            without a tenant are never held to it.
    """

    name: str
    kinds: Tuple[str, ...]
    size: int
    per_tenant: Optional[int] = None

    def __post_init__(self) -> None:
        """Validate the pool.

        Raises:
            ValueError: A bad name, no patterns, a size below 1 or a tenant cap below 1.
        """
        if not _POOL_NAME.match(str(self.name or "")):
            raise ValueError(f"not a pool name: {self.name!r}")
        object.__setattr__(self, "kinds", tuple(str(k).strip() for k in self.kinds))
        if not self.kinds or not all(self.kinds):
            raise ValueError(f"pool {self.name}: kinds must be a list of patterns")
        if int(self.size) < 1:
            raise ValueError(f"pool {self.name}: size must be at least 1")
        if self.per_tenant is not None and int(self.per_tenant) < 1:
            raise ValueError(f"pool {self.name}: per_tenant must be at least 1, or null")

    def matches(self, kind_name: str) -> bool:
        """Whether ``kind_name`` belongs to this pool by one of its patterns."""
        return any(fnmatchcase(kind_name, pattern) for pattern in self.kinds)


def default_pools(source: Any = None) -> List[JobPool]:
    """The two pools every worker has, sized from the settings.

    Args:
        source: The settings object (defaults to :data:`app.config.settings`).

    Returns:
        ``scheduled`` then ``default``.
    """
    source = source if source is not None else settings
    return [
        JobPool(SCHEDULED_POOL, ("sweep.*", "retention.*"), int(source.job_runner_concurrency), None),
        JobPool(
            DEFAULT_POOL,
            ("*",),
            int(source.job_pool_default_size),
            int(source.job_pool_default_per_tenant),
        ),
    ]


def _pool_from_entry(name: str, entry: Any, base: Optional[JobPool]) -> JobPool:
    """Build one pool from its ``APIOME_JOB_POOLS`` entry, on top of ``base`` when it changes a default."""
    if not isinstance(entry, dict):
        raise ValueError(f"pool {name}: expected an object with kinds, size and per_tenant")
    unknown = set(entry) - {"kinds", "size", "per_tenant"}
    if unknown:
        raise ValueError(f"pool {name}: unknown setting {sorted(unknown)[0]!r}")
    kinds = entry.get("kinds", base.kinds if base else None)
    if not isinstance(kinds, (list, tuple)) or not kinds:
        raise ValueError(f"pool {name}: kinds must be a list of patterns")
    size = entry.get("size", base.size if base else None)
    if isinstance(size, bool) or not isinstance(size, int):
        raise ValueError(f"pool {name}: size must be a whole number")
    per_tenant = entry["per_tenant"] if "per_tenant" in entry else (base.per_tenant if base else None)
    if per_tenant is not None and (isinstance(per_tenant, bool) or not isinstance(per_tenant, int)):
        raise ValueError(f"pool {name}: per_tenant must be a whole number or null")
    return JobPool(name, tuple(kinds), size, per_tenant)


def configured_pools(source: Any = None) -> List[JobPool]:
    """Every pool: the ones ``APIOME_JOB_POOLS`` names, then ``scheduled``, then ``default``.

    Args:
        source: The settings object (defaults to :data:`app.config.settings`).

    Returns:
        The pools in matching order.

    Raises:
        ValueError: ``APIOME_JOB_POOLS`` is not a JSON object of valid pools.
    """
    source = source if source is not None else settings
    defaults = {pool.name: pool for pool in default_pools(source)}
    text = str(getattr(source, "job_pools", "") or "").strip()
    named: List[JobPool] = []
    if text:
        try:
            entries = json.loads(text)
        except ValueError as exc:
            raise ValueError(f"APIOME_JOB_POOLS is not JSON: {exc}") from exc
        if not isinstance(entries, dict):
            raise ValueError("APIOME_JOB_POOLS must be a JSON object of pool name to settings")
        for name, entry in entries.items():
            if name in defaults:
                defaults[name] = _pool_from_entry(name, entry, defaults[name])
            else:
                named.append(_pool_from_entry(name, entry, None))
    return [*named, defaults[SCHEDULED_POOL], defaults[DEFAULT_POOL]]


def active_pool_names(pools: Sequence[JobPool], source: Any = None) -> Set[str]:
    """The pools this worker runs: all of them, or the ones ``APIOME_JOB_WORKER_POOLS`` names.

    Args:
        pools: Every pool (:func:`configured_pools`).
        source: The settings object (defaults to :data:`app.config.settings`).

    Returns:
        Pool names.

    Raises:
        ValueError: ``APIOME_JOB_WORKER_POOLS`` names a pool that does not exist.
    """
    source = source if source is not None else settings
    known = {pool.name for pool in pools}
    wanted = [n.strip() for n in str(getattr(source, "job_worker_pools", "") or "").split(",") if n.strip()]
    if not wanted:
        return known
    for name in wanted:
        if name not in known:
            raise ValueError(f"APIOME_JOB_WORKER_POOLS names an unknown pool: {name!r}")
    return set(wanted)


def pool_for(kind_name: str, pools: Iterable[JobPool]) -> Optional[JobPool]:
    """The first pool whose pattern matches ``kind_name``, or ``None``."""
    for pool in pools:
        if pool.matches(kind_name):
            return pool
    return None


class PoolState:
    """What one worker is running, counted per pool, kind, lane and tenant.

    Args:
        pools: Every pool, in matching order.
        handlers: The worker's handlers; each is assigned to the first pool that matches its kind.
        active: Names of the pools this worker runs (all when ``None``). A kind whose pool is not
            active is not this worker's to claim.
    """

    def __init__(
        self,
        pools: Sequence[JobPool],
        handlers: HandlerRegistry,
        active: Optional[Iterable[str]] = None,
    ) -> None:
        names = [pool.name for pool in pools]
        if len(set(names)) != len(names):
            raise ValueError("two pools share a name")
        active_names = set(names) if active is None else set(active)
        self._pools: List[JobPool] = [pool for pool in pools if pool.name in active_names]
        self._members: Dict[str, List[JobHandler]] = {pool.name: [] for pool in self._pools}
        self._pool_of: Dict[str, JobPool] = {}
        for handler in handlers:
            pool = pool_for(handler.name, pools)
            if pool is not None and pool.name in active_names:
                self._members[pool.name].append(handler)
                self._pool_of[handler.name] = pool
        self._running: Dict[str, int] = {pool.name: 0 for pool in self._pools}
        self._by_kind: Dict[str, int] = {}
        self._by_tenant: Dict[Tuple[str, str], int] = {}
        self._lanes: Set[str] = set()

    @property
    def pools(self) -> List[JobPool]:
        """The pools this worker runs."""
        return list(self._pools)

    def pool_of(self, kind_name: str) -> Optional[JobPool]:
        """The active pool ``kind_name`` runs in, or ``None`` when this worker does not run it."""
        return self._pool_of.get(kind_name)

    def handles(self, kind_name: str) -> bool:
        """Whether this worker runs ``kind_name`` (it has a handler in an active pool)."""
        return kind_name in self._pool_of

    def free_slots(self, pool: JobPool) -> int:
        """Slots of ``pool`` not taken."""
        return max(0, int(pool.size) - self._running.get(pool.name, 0))

    def claimable(self, pool: JobPool) -> List[JobHandler]:
        """The pool's handlers that may take another job now: under their cap, lane free."""
        return [
            handler
            for handler in self._members.get(pool.name, [])
            if (handler.max_running is None or self._by_kind.get(handler.name, 0) < int(handler.max_running))
            and (not handler.lane or handler.lane not in self._lanes)
        ]

    def saturated_tenants(self, pool: JobPool) -> List[str]:
        """Tenants that already hold ``per_tenant`` of the pool's slots (left out of the claim)."""
        if pool.per_tenant is None:
            return []
        return sorted(
            tenant
            for (pool_name, tenant), count in self._by_tenant.items()
            if pool_name == pool.name and count >= int(pool.per_tenant)
        )

    def admits(self, handler: JobHandler, tenant_id: Optional[str]) -> bool:
        """Whether a claimed job of ``handler`` for ``tenant_id`` may start now.

        A claim can return more than the caps leave (two jobs of one lane, a third job of a tenant
        that had one slot left); the runner hands those back.
        """
        pool = self._pool_of.get(handler.name)
        if pool is None or self.free_slots(pool) <= 0:
            return False
        if handler.max_running is not None and self._by_kind.get(handler.name, 0) >= int(handler.max_running):
            return False
        if handler.lane and handler.lane in self._lanes:
            return False
        if tenant_id is not None and pool.per_tenant is not None:
            if self._by_tenant.get((pool.name, str(tenant_id)), 0) >= int(pool.per_tenant):
                return False
        return True

    def start(self, handler: JobHandler, tenant_id: Optional[str]) -> None:
        """Count a job as running. Call :meth:`admits` first."""
        pool = self._pool_of[handler.name]
        self._running[pool.name] += 1
        self._by_kind[handler.name] = self._by_kind.get(handler.name, 0) + 1
        if handler.lane:
            self._lanes.add(handler.lane)
        if tenant_id is not None:
            key = (pool.name, str(tenant_id))
            self._by_tenant[key] = self._by_tenant.get(key, 0) + 1

    def finish(self, handler: JobHandler, tenant_id: Optional[str]) -> None:
        """Count a job started with :meth:`start` as done."""
        pool = self._pool_of[handler.name]
        self._running[pool.name] = max(0, self._running[pool.name] - 1)
        left = self._by_kind.get(handler.name, 0) - 1
        if left > 0:
            self._by_kind[handler.name] = left
        else:
            self._by_kind.pop(handler.name, None)
        if handler.lane:
            self._lanes.discard(handler.lane)
        if tenant_id is not None:
            key = (pool.name, str(tenant_id))
            left = self._by_tenant.get(key, 0) - 1
            if left > 0:
                self._by_tenant[key] = left
            else:
                self._by_tenant.pop(key, None)

    def snapshot(self) -> Dict[str, Dict[str, int]]:
        """``{pool: {"size": n, "running": n}}`` for the role's ``/status`` and ``/metrics``."""
        return {pool.name: {"size": int(pool.size), "running": self._running.get(pool.name, 0)} for pool in self._pools}
