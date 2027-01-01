"""The handler registry: what the worker runs for each job kind, and how (JOB-1.5, #7903).

A :class:`JobHandler` joins a job kind (:class:`app.job_contract.JobKind`) to the code that does
its work and says how the runner (:mod:`app.job_runner`) must run it:

* **mode** — where the handler runs:

  * ``thread``: a plain function on a worker thread. For work that mostly waits on the database.
  * ``async``: a coroutine function on the event loop. For I/O work (webhook delivery, discovery,
    probes); many run side by side.
  * ``process``: a function in a child process of its own, named ``"package.module:function"``.
    For CPU-heavy work (parse, convert, lint, export), so one large document cannot stall the
    other jobs, and so the runner can stop it for real.

* **limits** — a time limit, and for a child process a memory limit; :attr:`JobHandler.on_limit`
  says whether a job stopped at a limit is retried or failed.
* **caps** — :attr:`JobHandler.max_running` bounds the kind in one worker across all tenants, and a
  :attr:`JobHandler.lane` makes kinds that share it run one at a time.

A ``thread`` or ``async`` handler takes one :class:`JobContext` and returns the job's small JSON
result (or nothing). A ``process`` handler takes ``(payload, info)`` — the payload and a dict with
``job_id``, ``kind``, ``tenant_id``, ``attempt`` and ``payload_version`` — and returns the same.
A result over the row limit is stored by the runner (:func:`job_outcome`); a handler that stored
one itself (:func:`app.job_submit.stash_job_result`) returns its reference under
:data:`RESULT_REF_KEY` and the runner keeps it as the job's ``result_ref``. No handler touches
the queue: the runner heartbeats the lease and records the outcome. To fail a job for good, raise
:class:`NonRetryableJobError`; any other exception is retried within the kind's attempts.

The :class:`HandlerRegistry` is also the worker's version tolerance: the runner claims only the
kinds registered here and the payload versions each kind reads, so a job of an unknown kind or a
newer payload version waits for a newer worker.
"""

from __future__ import annotations

import dataclasses
import importlib
import inspect
import logging
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Tuple, Union

from .job_contract import MAX_RESULT_BYTES, JobKind, encode_bounded

log = logging.getLogger(__name__)

__all__ = [
    "HandlerRegistry",
    "JobCancelledError",
    "JobContext",
    "JobHandler",
    "MODES",
    "MODE_ASYNC",
    "MODE_PROCESS",
    "MODE_THREAD",
    "NonRetryableJobError",
    "ON_LIMIT_FAIL",
    "ON_LIMIT_RETRY",
    "RESULT_REF_KEY",
    "default_registry",
    "job_outcome",
    "job_result",
    "resolve_handler",
    "scheduled_handlers",
    "split_result_ref",
]

#: The key of a handler's result that carries a ``result_ref`` instead of a value.
RESULT_REF_KEY = "result_ref"

MODE_THREAD = "thread"
MODE_ASYNC = "async"
MODE_PROCESS = "process"
#: Every way a handler can run.
MODES = frozenset({MODE_THREAD, MODE_ASYNC, MODE_PROCESS})

#: A job stopped at its time or memory limit is tried again, within the kind's attempts.
ON_LIMIT_RETRY = "retry"
#: A job stopped at its time or memory limit fails for good.
ON_LIMIT_FAIL = "fail"

#: The key of a handler's result that holds the object-storage reference of a large outcome.
RESULT_REF_KEY = "result_ref"

#: ``package.module:function`` — how a ``process`` handler is named, so a child can import it.
_HANDLER_PATH = re.compile(r"^[A-Za-z_][\w.]*:[A-Za-z_]\w*$")


class NonRetryableJobError(Exception):
    """Raised by a handler for an error another attempt cannot fix.

    A payload that does not validate, a resource that was deleted, a receiver that refused the
    request for good. The job ends ``failed`` at once, whatever attempts it has left.
    """


class JobCancelledError(Exception):
    """Raised by a handler that will not run a job, and why (its message).

    The work the job stands for is switched off on this server (Contract Agreements while
    ``FEATURE_AGREEMENTS`` is off, SCP-6 #8041). The job ends ``cancelled`` at once, its message
    kept as ``last_error``, and it is never retried.
    """


@dataclass
class JobContext:
    """What a ``thread`` or ``async`` handler gets.

    Attributes:
        job_id: The job's id.
        kind: The job kind's name.
        tenant_id: The tenant the work is for, or ``None`` for installation-wide work.
        attempt: The attempt this run is (1 for the first).
        payload: The job's payload.
        payload_version: The payload's version; upgrade an older one at the start of the handler.
        db: A database handle for this run. Its connections go back to the pool when the handler
            returns.
    """

    job_id: str
    kind: str
    tenant_id: Optional[str]
    attempt: int
    payload: Dict[str, Any]
    payload_version: int = 1
    db: Any = None
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False, compare=False)

    @property
    def cancel_requested(self) -> bool:
        """Whether someone asked for the job to stop, or it ran past its time limit.

        A long ``thread`` handler checks this between steps and returns early; the runner then
        ends the job as ``cancelled``.
        """
        return self._cancel.is_set()

    def request_cancel(self) -> None:
        """Mark the run as asked to stop (the runner calls this from the heartbeat)."""
        self._cancel.set()

    def info(self) -> Dict[str, Any]:
        """The job's identity as plain JSON: what a ``process`` handler gets as ``info``."""
        return {
            "job_id": self.job_id,
            "kind": self.kind,
            "tenant_id": self.tenant_id,
            "attempt": self.attempt,
            "payload_version": self.payload_version,
        }


@dataclass(frozen=True)
class JobHandler:
    """How the worker runs one job kind.

    Attributes:
        kind: The job kind (its lease, attempts and back-off come from here).
        handler: The code. A callable taking a :class:`JobContext` for ``thread`` and ``async``; a
            ``"package.module:function"`` string for ``process``.
        mode: ``thread``, ``async`` or ``process``. Left empty it is worked out: a string is
            ``process``, a coroutine function ``async``, anything else ``thread``.
        time_limit_seconds: Longest one attempt may take; ``None`` for no limit. At the limit an
            ``async`` handler is cancelled and a child process is killed. A thread cannot be
            stopped: the outcome is recorded, and the job's slot stays taken until the thread
            returns.
        on_limit: ``retry`` (default) or ``fail``: what happens to a job stopped at its time or
            memory limit.
        memory_limit_mb: Most resident memory a child process may use, in MiB; over it the child
            is killed. ``process`` mode only.
        max_running: Most jobs of this kind one worker runs at once, across all tenants; ``None``
            leaves it to the pool's size.
        lane: Kinds that share a lane never run at the same time in one worker.
        on_end: Called in the worker's own process as ``on_end(state, result)`` once the queue has
            recorded the job's final state (``succeeded``, ``failed`` or ``cancelled``), with what the
            handler returned or ``None``. For counts a child process cannot keep. Not called for an
            attempt that is retried or handed back, nor for a job whose lease ran out.
    """

    kind: JobKind
    handler: Union[Callable[..., Any], str]
    mode: str = ""
    time_limit_seconds: Optional[float] = None
    on_limit: str = ON_LIMIT_RETRY
    memory_limit_mb: Optional[int] = None
    max_running: Optional[int] = None
    lane: str = ""
    on_end: Optional[Callable[[str, Any], None]] = None

    def __post_init__(self) -> None:
        """Work out the mode and validate the settings.

        Raises:
            ValueError: An unknown mode; a ``process`` handler that is not a
                ``"module:function"`` name, or another mode's handler that is not callable; an
                ``async`` mode on a plain function; a limit or cap below its minimum; a memory
                limit outside ``process`` mode.
        """
        name = self.kind.name
        mode = self.mode
        if not mode:
            if isinstance(self.handler, str):
                mode = MODE_PROCESS
            elif inspect.iscoroutinefunction(self.handler):
                mode = MODE_ASYNC
            else:
                mode = MODE_THREAD
            object.__setattr__(self, "mode", mode)
        if mode not in MODES:
            raise ValueError(f"{name}: unknown mode {mode!r} (expected thread, async or process)")
        if mode == MODE_PROCESS:
            if not isinstance(self.handler, str) or not _HANDLER_PATH.match(self.handler):
                raise ValueError(f'{name}: a process handler is named "package.module:function"')
        elif not callable(self.handler):
            raise ValueError(f"{name}: a {mode} handler must be callable")
        elif mode == MODE_ASYNC and not inspect.iscoroutinefunction(self.handler):
            raise ValueError(f"{name}: an async handler must be a coroutine function")
        if self.on_limit not in (ON_LIMIT_RETRY, ON_LIMIT_FAIL):
            raise ValueError(f"{name}: on_limit must be retry or fail")
        if self.time_limit_seconds is not None and float(self.time_limit_seconds) <= 0:
            raise ValueError(f"{name}: time_limit_seconds must be positive")
        if self.memory_limit_mb is not None:
            if mode != MODE_PROCESS:
                raise ValueError(f"{name}: a memory limit needs process mode")
            if int(self.memory_limit_mb) < 1:
                raise ValueError(f"{name}: memory_limit_mb must be at least 1")
        if self.max_running is not None and int(self.max_running) < 1:
            raise ValueError(f"{name}: max_running must be at least 1")

    @property
    def name(self) -> str:
        """The job kind's name."""
        return self.kind.name


class HandlerRegistry:
    """The handlers one worker has, by job kind."""

    def __init__(self, handlers: Iterable[JobHandler] = ()) -> None:
        """Create a registry.

        Args:
            handlers: Handlers to register now.
        """
        self._handlers: Dict[str, JobHandler] = {}
        for handler in handlers:
            self.register(handler)

    def register(self, handler: JobHandler) -> JobHandler:
        """Add a handler.

        Args:
            handler: The handler.

        Returns:
            The handler.

        Raises:
            ValueError: The kind already has a handler.
        """
        if handler.name in self._handlers:
            raise ValueError(f"job kind {handler.name!r} already has a handler")
        self._handlers[handler.name] = handler
        return handler

    def get(self, kind_name: str) -> Optional[JobHandler]:
        """The handler of ``kind_name``, or ``None`` when this worker has none."""
        return self._handlers.get(kind_name)

    def kinds(self) -> List[JobKind]:
        """Every registered job kind, in registration order."""
        return [handler.kind for handler in self._handlers.values()]

    def __contains__(self, kind_name: object) -> bool:
        return kind_name in self._handlers

    def __iter__(self) -> Iterator[JobHandler]:
        return iter(self._handlers.values())

    def __len__(self) -> int:
        return len(self._handlers)


def resolve_handler(path: str) -> Callable[..., Any]:
    """Import the function a ``process`` handler names.

    Args:
        path: ``"package.module:function"``.

    Returns:
        The function.

    Raises:
        ValueError: ``path`` is not of that form, or the name is not a callable in the module.
        ImportError: The module cannot be imported.
    """
    if not _HANDLER_PATH.match(str(path or "")):
        raise ValueError(f'not a handler name: {path!r} (expected "package.module:function")')
    module_name, _, function_name = path.partition(":")
    function = getattr(importlib.import_module(module_name), function_name, None)
    if not callable(function):
        raise ValueError(f"{path}: no such function")
    return function


def _as_result(value: Any) -> Optional[Dict[str, Any]]:
    """A handler's return value as a dict, or ``None`` when it is nothing a result can be."""
    if value is None:
        return None
    if isinstance(value, (bool, int, float)):
        return {"count": value}
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    if isinstance(value, Mapping):
        return dict(value)
    return None


def job_result(value: Any) -> Optional[Dict[str, Any]]:
    """What a handler returned, as the job's small JSON result.

    Args:
        value: A count, a dict of counts, a dataclass of counts, or nothing.

    Returns:
        A dict, or ``None`` when there is nothing to keep or it is not small JSON (a result is a
        convenience for whoever reads the job, never worth failing the job over).
    """
    result = _as_result(value)
    if result is None:
        return None
    try:
        encode_bounded(result, MAX_RESULT_BYTES, "result")
    except Exception:
        return None
    return result


def split_result_ref(result: Optional[Mapping[str, Any]]) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Take the ``result_ref`` out of a handler's result.

    Args:
        result: The handler's result, as :func:`job_result` made it.

    Returns:
        ``(result without the reference, reference)``; the reference is ``None`` when the result
        names none (or names one that is not a non-empty string).
    """
    if result is None:
        return None, None
    rest = dict(result)
    ref = rest.pop(RESULT_REF_KEY, None)
    if not isinstance(ref, str) or not ref:
        return dict(result), None
    return rest, ref


def job_outcome(
    value: Any,
    tenant_id: Optional[str],
    stash: Optional[Callable[[str, Mapping[str, Any]], str]] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """What a handler returned, as the job's ``(result, result_ref)`` (JOB-1.17, #8000).

    A result that fits the row (:data:`~app.job_contract.MAX_RESULT_BYTES`) is kept in it. A larger
    one goes to object storage and the job keeps the reference, so a handler whose outcome carries
    a log or a file list never loses it.

    Blocks on the object store: call it from a worker thread.

    Args:
        value: What the handler returned (see :func:`job_result`).
        tenant_id: The job's tenant. An installation-wide job (``None``) has no owner to store
            under, so its oversized result is dropped as before.
        stash: Stores a result and returns its reference (defaults to
            :func:`app.job_submit.stash_job_result`; tests pass a fake).

    A handler that stored its result itself returns the reference under :data:`RESULT_REF_KEY`
    (JOB-1.13, #7996: the catalog import files a result of no tenant under ``platform``); that
    reference is kept as it is, beside whatever else the result holds.

    Returns:
        ``(result, None)`` when it fits; ``(None, result_ref)`` when it was stored; ``(rest,
        result_ref)`` when the handler stored it; ``(None, None)`` when there is nothing to keep,
        or it could not be stored (a result is never worth failing a job over).
    """
    result = _as_result(value)
    if result is None:
        return None, None
    rest, ref = split_result_ref(result)
    if ref is not None:
        return rest, ref
    try:
        encode_bounded(result, MAX_RESULT_BYTES, "result")
        return result, None
    except Exception:
        pass
    if not tenant_id:
        return None, None
    if stash is None:
        from .job_submit import stash_job_result as stash
    try:
        return None, stash(str(tenant_id), result)
    except Exception:
        log.warning("job result over the row limit could not be stored", exc_info=True)
        return None, None


def _scheduled_call(job: Any) -> Callable[[JobContext], Any]:
    """Wrap a scheduled job's ``handler(db)`` as a ``handler(context)``, plain or ``async`` alike."""
    if job.is_async:

        async def run_async(context: JobContext) -> Any:
            return await job.handler(context.db)

        return run_async

    def run(context: JobContext) -> Any:
        return job.handler(context.db)

    return run


def scheduled_handlers(jobs: Iterable[Any]) -> List[JobHandler]:
    """The handlers of scheduled jobs (:class:`app.scheduled_jobs.ScheduledJob`).

    A scheduled handler takes a database handle and does one pass; it runs on a thread, or on the
    event loop when it is ``async``, one at a time per lane, with no time limit.

    Args:
        jobs: The scheduled jobs.

    Returns:
        One handler per job, in order.
    """
    return [
        JobHandler(
            kind=job.kind,
            handler=_scheduled_call(job),
            mode=MODE_ASYNC if job.is_async else MODE_THREAD,
            lane=job.lane_name,
        )
        for job in jobs
    ]


def default_registry() -> HandlerRegistry:
    """Every handler this release has.

    The scheduled jobs (:mod:`app.scheduled_jobs`) and the on-demand kinds that have moved onto
    the queue (JOB-1.6, #7904): specification import (:mod:`app.spec_import_jobs`), the
    synchronous catalog imports (:mod:`app.catalog_import_jobs`, JOB-1.13, #7996) and SDK package
    publish (:mod:`app.sdk_publish_jobs`, JOB-1.17, #8000), export (:mod:`app.export_jobs`,
    JOB-1.14, #7997), whole-document lint (:mod:`app.lint_jobs`, JOB-1.15, #7998) and conversion
    and round-trip (:mod:`app.conversion_jobs`, JOB-1.16, #7999), and contract runs and pact
    commit-status sends (:mod:`app.contract_run_jobs`, :mod:`app.pact_commit_status_jobs`, JOB-1.18,
    #8001), and MCP discovery, health checks and active probes (:mod:`app.mcp_discovery_jobs`,
    :mod:`app.mcp_health_sweep`, :mod:`app.mcp_probe_jobs`, JOB-1.19, #8002), and the
    notification, e-mail and publish follow-ups (:mod:`app.notification_jobs`, JOB-1.20, #8003);
    SDK regeneration is the scheduled ``sweep.sdk_regen``. The rest register here as each engine moves.
    """
    from .catalog_import_jobs import catalog_import_handlers
    from .contract_run_jobs import contract_run_handlers
    from .conversion_jobs import conversion_handlers
    from .export_jobs import export_handlers
    from .lint_jobs import lint_handlers
    from .mcp_discovery_jobs import discovery_handlers
    from .mcp_health_sweep import health_check_handlers
    from .mcp_probe_jobs import probe_handlers
    from .notification_jobs import follow_up_handlers
    from .pact_commit_status_jobs import commit_status_handlers
    from .scheduled_jobs import SCHEDULED_JOBS
    from .sdk_publish_jobs import publish_handlers
    from .spec_import_jobs import import_handlers

    return HandlerRegistry(
        [
            *scheduled_handlers(SCHEDULED_JOBS),
            *import_handlers(),
            *catalog_import_handlers(),
            *publish_handlers(),
            *export_handlers(),
            *lint_handlers(),
            *conversion_handlers(),
            *commit_status_handlers(),
            *contract_run_handlers(),
            *discovery_handlers(),
            *health_check_handlers(),
            *probe_handlers(),
            *follow_up_handlers(),
        ]
    )
