"""Which process role runs which background work (JOB-1.3, #7901).

One image starts in one of four roles, chosen by ``APIOME_ROLE`` (``settings.role``) or by the
first argument of ``python -m app``:

* ``api`` — serves the REST API. Starts **no** background sweep and runs no job handler.
* ``worker`` — drains the work queues: the sweeps whose job is to claim rows from an existing
  queue table and do the work (:data:`WORKER_SWEEPS`). Serves only health and metrics.
* ``scheduler`` — runs the timed sweeps that decide what is due, refresh, roll up, expire and
  prune (:data:`SCHEDULER_SWEEPS`). Serves only health and metrics.
* ``all`` — every sweep plus the REST API in one process: today's behaviour, for local development
  and single-container installs.

No sweep moved in this step: each still runs the code in ``app.main``'s startup, and
:func:`start_sweep` decides whether this process starts it. JOB-1.4 (#7902) turns the scheduler's
sweeps into schedule rows and JOB-1.5 (#7903) turns the worker's into job handlers.

One task is not a sweep: the mock data plane's activity flush writes the request counts *this
process* buffered while serving mock requests (#7196), so it runs wherever HTTP is served
(:data:`HTTP_BUFFER_TASKS`) and nowhere else.

The module also holds each role's default connection budget (:data:`ROLE_CONNECTION_BUDGETS`), so
one of each role together uses no more database connections than one ``all`` process did.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass
from typing import Any, Callable, Coroutine, Dict, FrozenSet, List, Optional

from .config import settings

__all__ = [
    "BACKGROUND_ROLES",
    "HTTP_BUFFER_TASKS",
    "HTTP_ROLES",
    "ROLES",
    "ROLE_CONNECTION_BUDGETS",
    "RoleBudget",
    "SCHEDULER_SWEEPS",
    "SWEEP_ROLES",
    "WORKER_SWEEPS",
    "apply_role_connection_budget",
    "current_role",
    "reset_started_tasks",
    "runs_task",
    "start_sweep",
    "started_tasks",
]

#: Every role the image can start in.
ROLES: FrozenSet[str] = frozenset({"api", "worker", "scheduler", "all"})
#: Roles that serve the REST API.
HTTP_ROLES: FrozenSet[str] = frozenset({"api", "all"})
#: Roles that start no REST application, only the health and metrics port.
BACKGROUND_ROLES: FrozenSet[str] = frozenset({"worker", "scheduler"})

#: Sweeps that drain an existing queue table (claim rows, do the work): the worker's.
WORKER_SWEEPS: FrozenSet[str] = frozenset(
    {
        "webhook_delivery",
        "repository_file_scan",
        "mcp_discovery",
        "sdk_regen",
        "export_auto",
    }
)

#: Sweeps that run on a timer to refresh, roll up, expire or prune: the scheduler's.
SCHEDULER_SWEEPS: FrozenSet[str] = frozenset(
    {
        "repository_refresh",
        "url_import_refresh",
        "repository_quality",
        "mcp_health",
        "catalog_refresh",
        "mcp_catalog_digest",
        "catalog_graph",
        "usage_index",
        "lint_waiver_expiry",
        "verification_schedule",
        "contract_automation",
        "pact_remediation",
        "pact_migration_sync",
        "async_job_retention",
        "document_lifecycle",
        "repository_webhook_secret",
        "repository_webhook_ip_range",
        "agreement_lifecycle",
    }
)

#: Process-local write buffers flushed on a timer; they follow HTTP serving, not a background role.
HTTP_BUFFER_TASKS: FrozenSet[str] = frozenset({"mock_activity_flush"})

#: Owning role of each sweep, built from the two sets above.
SWEEP_ROLES: Dict[str, str] = {
    **{name: "worker" for name in WORKER_SWEEPS},
    **{name: "scheduler" for name in SCHEDULER_SWEEPS},
}


@dataclass(frozen=True)
class RoleBudget:
    """Default database budget of one role.

    Attributes:
        db_pool_max_in_use: Most connections the process may have in use at once.
        request_thread_pool_size: Threads for ``run_in_threadpool`` work: request handlers where
            HTTP is served, and any sweep code that hops there in a background role.
    """

    db_pool_max_in_use: int
    request_thread_pool_size: int


#: Each role's defaults. ``api`` + ``worker`` + ``scheduler`` = 50 + 20 + 10 = 80 connections, what
#: one ``all`` process used before the split, so a deployment that adds the two roles next to its
#: API keeps the same ``max_connections`` arithmetic. An explicit ``DB_POOL_MAX_IN_USE`` or
#: ``REQUEST_THREAD_POOL_SIZE`` on the service always wins.
ROLE_CONNECTION_BUDGETS: Dict[str, RoleBudget] = {
    "all": RoleBudget(db_pool_max_in_use=80, request_thread_pool_size=40),
    "api": RoleBudget(db_pool_max_in_use=50, request_thread_pool_size=25),
    "worker": RoleBudget(db_pool_max_in_use=20, request_thread_pool_size=10),
    "scheduler": RoleBudget(db_pool_max_in_use=10, request_thread_pool_size=5),
}

_started: List[str] = []
_started_lock = threading.Lock()


def current_role() -> str:
    """The role this process runs as.

    Returns:
        ``settings.role``, lower-cased; ``all`` when it is not one of :data:`ROLES`.
    """
    role = str(getattr(settings, "role", "all") or "all").strip().lower()
    return role if role in ROLES else "all"


def runs_task(name: str, role: Optional[str] = None) -> bool:
    """Whether a process in ``role`` starts the background task ``name``.

    Args:
        name: A key of :data:`SWEEP_ROLES` or a member of :data:`HTTP_BUFFER_TASKS`.
        role: The role to ask about; defaults to :func:`current_role`.

    Returns:
        ``True`` when the task belongs to this role (``all`` runs everything).

    Raises:
        KeyError: ``name`` is not a known task — every task must be assigned a role.
    """
    role = role or current_role()
    if name in HTTP_BUFFER_TASKS:
        return role in HTTP_ROLES
    owner = SWEEP_ROLES[name]
    return role == "all" or role == owner


def start_sweep(
    name: str,
    factory: Callable[[], Coroutine[Any, Any, None]],
    *,
    role: Optional[str] = None,
) -> Optional["asyncio.Task[None]"]:
    """Start the background task ``name`` when this process's role owns it.

    The coroutine is only built when it will run, so a skipped sweep opens no database handle.

    Args:
        name: The task's name (see :func:`runs_task`).
        factory: Builds the task's coroutine, e.g. ``_webhook_delivery_sweep`` or a lambda that
            passes its interval.
        role: Override for :func:`current_role` (tests).

    Returns:
        The running task, or ``None`` when the role does not run it.
    """
    if not runs_task(name, role):
        return None
    task = asyncio.create_task(factory(), name=f"apiome-sweep:{name}")
    with _started_lock:
        _started.append(name)
    return task


def started_tasks() -> List[str]:
    """Names of the background tasks this process started, in start order."""
    with _started_lock:
        return list(_started)


def reset_started_tasks() -> None:
    """Forget the started tasks (at shutdown, and between tests)."""
    with _started_lock:
        _started.clear()


def apply_role_connection_budget(
    role: Optional[str] = None,
    *,
    target: Any = None,
    log: Optional[logging.Logger] = None,
) -> RoleBudget:
    """Apply the role's default database budget to the settings not set explicitly.

    ``DB_POOL_MAX_IN_USE`` and ``REQUEST_THREAD_POOL_SIZE`` keep their configured values when the
    environment sets them; otherwise they take the role's entry in
    :data:`ROLE_CONNECTION_BUDGETS`. Call it at startup, before the request thread pool is sized.

    Args:
        role: The role; defaults to :func:`current_role`.
        target: The settings object to change (defaults to :data:`app.config.settings`).
        log: Where to report the role and the budget in effect.

    Returns:
        The budget in effect after the call.
    """
    role = role or current_role()
    target = target if target is not None else settings
    explicit = set(getattr(target, "model_fields_set", set()))
    default = ROLE_CONNECTION_BUDGETS[role]
    if "db_pool_max_in_use" not in explicit:
        target.db_pool_max_in_use = default.db_pool_max_in_use
    if "request_thread_pool_size" not in explicit:
        target.request_thread_pool_size = default.request_thread_pool_size
    budget = RoleBudget(
        db_pool_max_in_use=int(target.db_pool_max_in_use),
        request_thread_pool_size=int(target.request_thread_pool_size),
    )
    if log is not None:
        log.info("process role: %s (DB_POOL_MAX_IN_USE=%d)", role, budget.db_pool_max_in_use)
    return budget
