"""Which process role runs which background work (JOB-1.3, #7901; JOB-1.4, #7902).

One image starts in one of four roles, chosen by ``APIOME_ROLE`` (``settings.role``) or by the
first argument of ``python -m app``:

* ``api`` — serves the REST API. Starts **no** sweep, scheduler or job handler.
* ``worker`` — does the work: the loops that drain an existing queue table
  (:data:`WORKER_SWEEPS`, :mod:`app.worker_loops`) and the runner for scheduled jobs
  (``job_runner``, :mod:`app.job_runner`). Serves only health and metrics.
* ``scheduler`` — decides what is due and enqueues it (``job_scheduler``,
  :mod:`app.job_scheduler`); it runs no handler. Serves only health and metrics.
* ``all`` — every task plus the REST API in one process, for local development and
  single-container installs.

Since JOB-1.4 no sweep lives in ``app.main``: each timed sweep is a schedule row and a job kind
(:mod:`app.scheduled_jobs`), and :mod:`app.background_tasks` starts this process's tasks through
:func:`start_sweep`.

One task is not background work in that sense: the mock data plane's activity flush writes the
request counts *this process* buffered while serving mock requests (#7196), so it runs wherever
HTTP is served (:data:`HTTP_BUFFER_TASKS`) and nowhere else.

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
    "SCHEDULER_TASKS",
    "SWEEP_ROLES",
    "WORKER_SWEEPS",
    "WORKER_TASKS",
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

#: Loops that drain an existing queue table (claim rows, do the work): the worker's.
WORKER_SWEEPS: FrozenSet[str] = frozenset(
    {
        "webhook_delivery",
        "repository_file_scan",
        "mcp_discovery",
        "sdk_regen",
        "export_auto",
    }
)

#: Everything the worker starts: the queue drains and the runner for scheduled jobs.
WORKER_TASKS: FrozenSet[str] = WORKER_SWEEPS | frozenset({"job_runner"})

#: Everything the scheduler starts: the loop that enqueues due schedules. The timed sweeps
#: themselves are schedule rows and job kinds (``app.scheduled_jobs``), run by the worker.
SCHEDULER_TASKS: FrozenSet[str] = frozenset({"job_scheduler"})

#: Process-local write buffers flushed on a timer; they follow HTTP serving, not a background role.
HTTP_BUFFER_TASKS: FrozenSet[str] = frozenset({"mock_activity_flush"})

#: Owning role of each background task, built from the two sets above.
SWEEP_ROLES: Dict[str, str] = {
    **{name: "worker" for name in WORKER_TASKS},
    **{name: "scheduler" for name in SCHEDULER_TASKS},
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


#: Each role's defaults. ``api`` + ``worker`` + ``scheduler`` = 50 + 25 + 5 = 80 connections, what
#: one ``all`` process used before the split, so a deployment that adds the two roles next to its
#: API keeps the same ``max_connections`` arithmetic. The worker runs the queue drains and the
#: scheduled jobs (JOB-1.4), so it has the larger share; the scheduler only reads the schedule
#: table and enqueues, on one connection. An explicit ``DB_POOL_MAX_IN_USE`` or
#: ``REQUEST_THREAD_POOL_SIZE`` on the service always wins.
ROLE_CONNECTION_BUDGETS: Dict[str, RoleBudget] = {
    "all": RoleBudget(db_pool_max_in_use=80, request_thread_pool_size=40),
    "api": RoleBudget(db_pool_max_in_use=50, request_thread_pool_size=25),
    "worker": RoleBudget(db_pool_max_in_use=25, request_thread_pool_size=12),
    "scheduler": RoleBudget(db_pool_max_in_use=5, request_thread_pool_size=2),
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
        factory: Builds the task's coroutine, e.g. ``webhook_delivery_loop``.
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
