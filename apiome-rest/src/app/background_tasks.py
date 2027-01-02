"""Start and stop this process's background tasks (JOB-1.4, #7902).

``app.main``'s startup used to define and start 24 sweep loops. It now calls
:func:`start_background_tasks`, which starts what the process's role owns
(:mod:`app.process_role`):

* ``worker`` — the three queue drains (:mod:`app.worker_loops`) and the job runner
  (:mod:`app.job_runner`);
* ``scheduler`` — the scheduler loop (:mod:`app.job_scheduler`), which only enqueues;
* ``api`` — nothing but the mock request-count flush, when the mock server is on;
* ``all`` — all of them.

:func:`stop_background_tasks` cancels them and waits for each to end; the runner lets its running
jobs finish first and the scheduler gives up its leader lock.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Coroutine, Dict, List, Optional

from .config import settings
from .process_role import runs_task, start_sweep, started_tasks

__all__ = ["background_task_factories", "start_background_tasks", "stop_background_tasks"]

_tasks: List["asyncio.Task[None]"] = []
#: Whether this process started the mock flush (its buffer is written once more at shutdown).
_flushes_mock_activity = False
#: Whether this process started the workspace activity flush (OPS-1.24, #8199), and so flushes at shutdown.
_flushes_workspace_activity = False


def background_task_factories(apiome_version: str = "") -> Dict[str, Callable[[], Coroutine[Any, Any, None]]]:
    """Every background task by name, as a coroutine factory, in start order.

    Args:
        apiome_version: The REST application's version, stamped on what the ``sweep.sdk_regen`` job
            publishes (recorded here, where the worker starts).

    Returns:
        ``{name: factory}``; the names are the ones :mod:`app.process_role` assigns to roles.
    """
    from .job_runner import runner_loop
    from .job_scheduler import scheduler_loop
    from .mock_data_plane import activity_flush_loop
    from .sdk_regen_worker import set_worker_apiome_version
    from .worker_loops import worker_loop_factories
    from .workspace_activity import activity_flush_loop as workspace_activity_flush_loop

    set_worker_apiome_version(apiome_version)
    factories: Dict[str, Callable[[], Coroutine[Any, Any, None]]] = dict(worker_loop_factories())
    factories["job_runner"] = runner_loop
    factories["job_scheduler"] = scheduler_loop
    if settings.mock_server_enabled:
        factories["mock_activity_flush"] = activity_flush_loop
    factories["workspace_activity_flush"] = workspace_activity_flush_loop
    return factories


def start_background_tasks(
    apiome_version: str = "", *, role: Optional[str] = None, log: Optional[logging.Logger] = None
) -> List[str]:
    """Start the background tasks this process's role owns. Call it from a running event loop.

    Args:
        apiome_version: The REST application's version.
        role: Override for the process role (tests).
        log: Where to report the names started.

    Returns:
        The names started, in start order (empty for ``api`` with the mock server off).

    Raises:
        ValueError: This process runs jobs and ``APIOME_JOB_POOLS`` or ``APIOME_JOB_WORKER_POOLS``
            is not valid.
    """
    global _flushes_mock_activity, _flushes_workspace_activity
    if runs_task("job_runner", role):
        # A typo in the pool settings stops start-up here, where it is seen, not inside the task.
        from .job_runner import validate_runner_settings

        validate_runner_settings()
    for name, factory in background_task_factories(apiome_version).items():
        task = start_sweep(name, factory, role=role)
        if task is not None:
            _tasks.append(task)
            if name == "mock_activity_flush":
                _flushes_mock_activity = True
            if name == "workspace_activity_flush":
                _flushes_workspace_activity = True
    names = started_tasks()
    if log is not None:
        log.info("background tasks started: %s", ", ".join(names) or "none")
    return names


async def stop_background_tasks(db: Any = None) -> None:
    """Cancel every started task and wait for each to end.

    Args:
        db: The process's shared database handle; when this process flushed mock request counts,
            what was served since the last flush is written through it before it closes.
    """
    global _flushes_mock_activity, _flushes_workspace_activity
    tasks, _tasks[:] = list(_tasks), []
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    if _flushes_mock_activity:
        _flushes_mock_activity = False
        if db is not None:
            from .mock_data_plane import flush_activity

            await asyncio.to_thread(flush_activity, db)
    if _flushes_workspace_activity:
        _flushes_workspace_activity = False
        if db is not None:
            from .workspace_activity import flush_activity_days

            await asyncio.to_thread(flush_activity_days, db)
