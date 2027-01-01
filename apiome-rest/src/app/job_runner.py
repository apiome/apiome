"""The worker's job runner: claim, run, heartbeat, limit, retry, share fairly, stop (JOB-1.5, #7903).

The runner is the one place background work is executed. It claims jobs under the job contract
(:mod:`app.job_contract`) and runs each one's handler (:mod:`app.job_handlers`). Handlers never
touch the queue; the runner does all of this for them:

* **Wakes up** when the database notifies that a job was queued (:mod:`app.job_listener`) and when
  one of its own jobs ends. A slow scan every ``APIOME_JOB_RUNNER_POLL_SECONDS`` is the safety
  net: it finds retries that came due and jobs whose notification was lost, and it applies the
  stuck-job rule (``recover_expired_leases``), so a job whose worker died is handed out again
  without waiting for the scheduler.
* **Claims** per pool (:mod:`app.job_pools`): as many jobs as the pool has free slots, only of the
  kinds and payload versions this worker has a handler for, leaving out kinds at their cap, lanes
  that are busy and tenants that already hold their share. A job of an unknown kind or a newer
  payload version is never claimed — it waits for a newer worker.
* **Runs** a ``thread`` handler on a worker thread, an ``async`` one on the event loop and a
  ``process`` one in a child process of its own (:mod:`app.job_child`).
* **Heartbeats** each lease three times per lease. The heartbeat also brings back a cancel request
  (the handler is stopped and the job ends ``cancelled``) and a lost lease (the handler is stopped
  and nothing is written: the job belongs to its new holder).
* **Enforces limits.** At a kind's time limit an ``async`` handler is cancelled and a child process
  is killed; a child over its memory limit is killed too. The job is retried or failed as the
  handler's ``on_limit`` says. A thread cannot be stopped: its outcome is recorded at the limit and
  its slot and lane stay taken until it returns.
* **Reports** the outcome: ``succeeded`` with the handler's small result; a failed attempt back to
  ``queued`` with the kind's back-off, or ``failed`` once the attempts are used or the handler
  raised :class:`~app.job_handlers.NonRetryableJobError`. Recording is tried
  :data:`FINISH_ATTEMPTS` times; if the database stays away the lease runs out and the stuck-job
  rule ends the job.
* **Logs** every line of a job with ``job_id``, ``kind``, ``tenant_id`` and ``attempt``.
* **Stops** cleanly: on cancellation it claims nothing more, lets running jobs finish for up to
  ``APIOME_SHUTDOWN_GRACE_SECONDS``, then stops what is left and hands those jobs back (their
  attempt is not counted).
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import logging
import os
import socket
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set

from .config import settings
from .job_child import CHILD_ERROR, CHILD_OK, ChildJob
from .job_contract import ClaimedJob, JobQueue, JobState, LeaseLostError
from .job_handlers import (
    MODE_ASYNC,
    MODE_PROCESS,
    MODE_THREAD,
    ON_LIMIT_RETRY,
    HandlerRegistry,
    JobCancelledError,
    JobContext,
    JobHandler,
    NonRetryableJobError,
    default_registry,
    job_outcome,
    job_result,
)
from .job_pools import JobPool, PoolState, active_pool_names, configured_pools
from .logging_config import bind_contextvars
from .sweep_runtime import async_sweep_tick, sweep_database, sweep_tick

__all__ = [
    "ChildJobError",
    "JobRunner",
    "build_runner",
    "job_result",
    "new_worker_id",
    "runner_loop",
    "runner_status",
    "validate_runner_settings",
]

log = logging.getLogger(__name__)

#: Times the runner tries to record a job's outcome before leaving it to the lease.
FINISH_ATTEMPTS = 3
#: Pause between those tries, in seconds.
FINISH_RETRY_SECONDS = 1.0
#: How often a child process's memory is read, in seconds.
MEMORY_CHECK_SECONDS = 1.0
#: Threads for the runner's own short database calls (claim, heartbeat, outcome). They are apart
#: from the threads handlers run on, so long jobs can never keep a heartbeat waiting.
QUEUE_THREADS = 4
#: Most claims one pool gets per pass. A claim can return jobs the caps do not admit (they are
#: handed back); the next round leaves their kind, lane or tenant out.
CLAIM_ROUNDS = 8


class ChildJobError(Exception):
    """A ``process`` handler raised, or its child ended without a result. The job is retried."""


def new_worker_id() -> str:
    """A worker id unique to this process: ``host:pid:random``."""
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


_COUNTERS = (
    "succeeded_total",
    "failed_total",
    "cancelled_total",
    "timed_out_total",
    "memory_killed_total",
    "released_total",
)
_status_lock = threading.Lock()
_status: Dict[str, Any] = {"running": [], **{name: 0 for name in _COUNTERS}}
#: The runner and listener :func:`runner_loop` is driving in this process, for :func:`runner_status`.
_live: Dict[str, Any] = {"runner": None, "listener": None}


def runner_status() -> Dict[str, Any]:
    """This process's runner state, for the role's ``/status`` and ``/metrics``.

    Returns:
        ``running`` (kinds at work now); since start: ``succeeded_total``, ``failed_total``,
        ``cancelled_total``, ``timed_out_total``, ``memory_killed_total`` and ``released_total``;
        ``pools`` (``{name: {"size", "running"}}``) and ``listening`` (whether the wake-up
        connection is up) once the runner's loop has started.
    """
    with _status_lock:
        status = {**_status, "running": list(_status["running"])}
    runner, listener = _live["runner"], _live["listener"]
    status["pools"] = runner.pool_status() if runner is not None else {}
    status["listening"] = bool(listener is not None and listener.listening)
    return status


def _count(key: str) -> None:
    """Add one to a :func:`runner_status` counter."""
    with _status_lock:
        _status[key] += 1


def _mark_running(kind_name: str, running: bool) -> None:
    """Add a kind to, or take it off, the list of kinds at work."""
    with _status_lock:
        if running:
            _status["running"].append(kind_name)
        elif kind_name in _status["running"]:
            _status["running"].remove(kind_name)


@dataclass
class _Run:
    """One job at work.

    Attributes:
        claimed: The claim.
        spec: The kind's handler.
        context: What the handler was given.
        stop: Set when the work must be stopped now (lost lease, cancel request, memory limit).
            Never set for a ``thread`` handler, which cannot be stopped.
        lost: The lease was taken over; nothing more may be written for this attempt.
        over_memory: The child went over its memory limit.
        rss_mb: The child's resident memory when it went over.
        child: The child process, for a ``process`` handler.
        value: What the handler returned, once it has.
    """

    claimed: ClaimedJob
    spec: JobHandler
    context: JobContext
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    lost: bool = False
    over_memory: bool = False
    rss_mb: float = 0.0
    child: Optional[ChildJob] = None
    value: Any = None


class JobRunner:
    """Claims jobs and runs their handlers.

    Args:
        queue: The job queue.
        handlers: The handlers this worker has; :func:`app.job_handlers.default_registry` when ``None``.
        pools: Every pool, in matching order; :func:`app.job_pools.configured_pools` when ``None``.
        active_pools: Names of the pools this worker runs; all of ``pools`` when ``None``.
        worker_id: This worker's id in ``leased_by``; generated when ``None``.
        handle_factory: Builds a database handle for a running job (``sweep_database``). Handles
            are kept and reused, so there are never more than jobs running at once.
        release_queue_connection: Called on the worker thread after every queue call, to give that
            thread's queue connection back (``None`` for a queue without connections).
        kill_grace_seconds: Seconds a child process gets between ``SIGTERM`` and ``SIGKILL``
            (``APIOME_JOB_CHILD_KILL_GRACE_SECONDS`` when ``None``).
    """

    def __init__(
        self,
        queue: JobQueue,
        *,
        handlers: Optional[HandlerRegistry] = None,
        pools: Optional[Sequence[JobPool]] = None,
        active_pools: Optional[Iterable[str]] = None,
        worker_id: Optional[str] = None,
        handle_factory: Callable[[], Any] = sweep_database,
        release_queue_connection: Optional[Callable[[], Any]] = None,
        kill_grace_seconds: Optional[float] = None,
    ) -> None:
        self._queue = queue
        self._handlers = handlers if handlers is not None else default_registry()
        self._state = PoolState(list(pools) if pools is not None else configured_pools(), self._handlers, active_pools)
        self._worker_id = worker_id or new_worker_id()
        self._handle_factory = handle_factory
        self._release = release_queue_connection
        self._kill_grace = float(
            settings.job_child_kill_grace_seconds if kill_grace_seconds is None else kill_grace_seconds
        )
        self._idle_handles: List[Any] = []
        self._tasks: Set["asyncio.Task[None]"] = set()
        self._wake = asyncio.Event()
        # One thread per slot for handlers (a thread handler, or the wait for a child process), and
        # a few for queue calls. asyncio's shared pool is sized by CPU count: on a small container
        # running jobs would fill it and heartbeats would queue behind them until leases expired.
        slots = sum(int(pool.size) for pool in self._state.pools)
        self._work_threads = ThreadPoolExecutor(max_workers=max(1, slots), thread_name_prefix="apiome-job")
        self._queue_threads = ThreadPoolExecutor(max_workers=QUEUE_THREADS, thread_name_prefix="apiome-job-queue")

    @property
    def worker_id(self) -> str:
        """This worker's id."""
        return self._worker_id

    @property
    def running(self) -> int:
        """Jobs at work now."""
        return len(self._tasks)

    def pool_status(self) -> Dict[str, Dict[str, int]]:
        """``{pool: {"size": n, "running": n}}`` for the pools this worker runs."""
        return self._state.snapshot()

    # -- wake-up --------------------------------------------------------------------------------

    def wake(self) -> None:
        """Ask the loop to claim again now (a job was queued, or one of ours ended)."""
        self._wake.set()

    def notified(self, kind_name: str) -> None:
        """A job of ``kind_name`` was queued: wake up if this worker runs that kind.

        Args:
            kind_name: The notification's payload; empty means "look at everything".
        """
        if not kind_name or self._state.handles(kind_name):
            self.wake()

    def clear_wake(self) -> None:
        """Forget wake-ups received so far (call it just before claiming)."""
        self._wake.clear()

    async def wait_for_wake(self, timeout: float) -> bool:
        """Wait for a wake-up for up to ``timeout`` seconds.

        Returns:
            ``True`` when woken, ``False`` when the time ran out.
        """
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=max(0.0, float(timeout)))
            return True
        except asyncio.TimeoutError:
            return False

    # -- threads --------------------------------------------------------------------------------

    @staticmethod
    async def _in_thread(threads: ThreadPoolExecutor, call: Callable[..., Any], *args: Any) -> Any:
        """Run a blocking call on one of ``threads``, with this task's context (the log fields)."""
        context = contextvars.copy_context()
        return await asyncio.get_running_loop().run_in_executor(threads, functools.partial(context.run, call, *args))

    def close(self) -> None:
        """Let the runner's threads end once their current call returns (after :meth:`drain`)."""
        self._work_threads.shutdown(wait=False)
        self._queue_threads.shutdown(wait=False)

    # -- queue calls ----------------------------------------------------------------------------

    async def _q(self, call: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Run one blocking queue call on a worker thread and give its connection back."""

        def run() -> Any:
            try:
                return call(*args, **kwargs)
            finally:
                if self._release is not None:
                    self._release()

        return await self._in_thread(self._queue_threads, run)

    async def recover(self) -> int:
        """Apply the stuck-job rule: jobs whose lease ran out go back to the queue (or fail).

        Returns:
            How many jobs were moved.
        """
        moved = int(await self._q(self._queue.recover_expired_leases) or 0)
        if moved:
            log.warning("job runner: %d job(s) with an expired lease were put back", moved)
        return moved

    async def _hand_back(self, claimed: ClaimedJob) -> None:
        """Release a claim this worker will not finish; never raises."""
        try:
            await self._q(self._queue.release, claimed)
            _count("released_total")
        except LeaseLostError:
            pass
        except Exception:
            log.warning("job %s (%s): could not be handed back; its lease will expire", claimed.id, claimed.job.kind)

    async def _hand_back_all(self, claims: Sequence[ClaimedJob]) -> None:
        """Release several claims, one after another."""
        for claimed in claims:
            await self._hand_back(claimed)

    # -- claiming -------------------------------------------------------------------------------

    async def run_once(self) -> int:
        """Claim what every pool has room for and start it.

        Returns:
            How many jobs were started.
        """
        started = 0
        for pool in self._state.pools:
            started += await self._claim_pool(pool)
        return started

    async def _claim_pool(self, pool: JobPool) -> int:
        """Fill ``pool``'s free slots; returns how many jobs were started."""
        started = 0
        for _ in range(CLAIM_ROUNDS):
            free = self._state.free_slots(pool)
            handlers = self._state.claimable(pool)
            if free <= 0 or not handlers:
                break
            # No tenant cap: a claim may take every free slot for one tenant (or for none).
            per_tenant = free if pool.per_tenant is None else min(free, int(pool.per_tenant))
            claim = asyncio.ensure_future(
                self._q(
                    self._queue.claim,
                    self._worker_id,
                    [handler.kind for handler in handlers],
                    limit=free,
                    per_tenant=per_tenant,
                    exclude_tenants=self._state.saturated_tenants(pool),
                )
            )
            try:
                claimed: List[ClaimedJob] = await asyncio.shield(claim)
            except asyncio.CancelledError:
                # Stopping mid-claim: the statement still runs, so give back what it took.
                try:
                    await self._hand_back_all(await claim)
                except BaseException:  # noqa: BLE001 - the leases expire instead
                    pass
                raise
            if not claimed:
                break
            rejected: List[ClaimedJob] = []
            for item in claimed:
                spec = self._handlers.get(item.job.kind)
                if (
                    spec is None
                    or not spec.kind.reads(item.job.payload_version)
                    or not self._state.admits(spec, item.job.tenant_id)
                ):
                    rejected.append(item)
                    continue
                self._state.start(spec, item.job.tenant_id)
                task = asyncio.create_task(self._run(item, spec), name=f"apiome-job:{spec.name}")
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
                started += 1
            if rejected:
                # Over a cap (a second job of a lane, one more than a tenant's share): back they
                # go, uncounted; the next round leaves that kind, lane or tenant out.
                await asyncio.shield(self._hand_back_all(rejected))
            if len(rejected) == len(claimed):
                break
        return started

    # -- running one job ------------------------------------------------------------------------

    def _take_handle(self) -> Any:
        """A database handle no running job is using (a kept one, or a new one)."""
        try:
            return self._idle_handles.pop()
        except IndexError:
            return self._handle_factory()

    async def _execute(self, run: _Run) -> Any:
        """Call the job's handler the way its mode says and return what it returned.

        Raises:
            NonRetryableJobError: The handler said another attempt cannot help.
            ChildJobError: A ``process`` handler raised or its child ended without a result.
            Exception: Whatever a ``thread`` or ``async`` handler raised.
        """
        spec, context = run.spec, run.context
        if spec.mode == MODE_PROCESS:
            run.child = ChildJob(
                str(spec.handler),
                context.payload,
                context.info(),
                kill_grace_seconds=self._kill_grace,
                log_level=int(getattr(settings, "effective_log_level", logging.INFO)),
                log_json=bool(getattr(settings, "log_json", True)),
            )
            result = await self._in_thread(self._work_threads, run.child.run)
            if result.status == CHILD_OK:
                return result.value
            if result.status == CHILD_ERROR and not result.retryable:
                raise NonRetryableJobError(result.error)
            raise ChildJobError(result.error)

        handle = self._take_handle()
        if spec.mode == MODE_ASYNC:
            try:
                async with async_sweep_tick(handle) as db:
                    context.db = db
                    return await spec.handler(context)  # type: ignore[operator]
            finally:
                self._idle_handles.append(handle)

        def work() -> Any:
            try:
                with sweep_tick(handle) as db:
                    context.db = db
                    return spec.handler(context)  # type: ignore[operator]
            finally:
                # On the worker thread, when the handler has really returned: a thread that ran
                # past its time limit keeps its handle until then.
                self._idle_handles.append(handle)

        return await self._in_thread(self._work_threads, work)

    async def _work(self, run: _Run) -> Any:
        """:meth:`_execute`, keeping what the handler returned on ``run``."""
        run.value = await self._execute(run)
        return run.value

    async def _heartbeat(self, run: _Run) -> None:
        """Extend the lease three times per lease; pass on a cancel request or a lost lease."""
        claimed, lease = run.claimed, run.spec.kind.lease_seconds
        pause = max(1.0, lease / 3.0)
        while True:
            await asyncio.sleep(pause)
            try:
                beat = await self._q(self._queue.heartbeat, claimed, lease)
            except LeaseLostError:
                run.lost = True
                log.warning("job lease lost; another worker has it")
                if run.spec.mode != MODE_THREAD:
                    run.stop.set()
                return
            except Exception:
                log.exception("job heartbeat")
                continue
            if beat.cancel_requested and not run.context.cancel_requested:
                log.info("job cancel requested")
                run.context.request_cancel()
                if run.spec.mode != MODE_THREAD:
                    run.stop.set()

    async def _watch_memory(self, run: _Run) -> None:
        """Stop a child process that uses more resident memory than its kind allows."""
        limit = float(run.spec.memory_limit_mb or 0)
        while True:
            await asyncio.sleep(MEMORY_CHECK_SECONDS)
            child = run.child
            if child is None:
                continue
            rss = await self._in_thread(self._queue_threads, child.rss_mb)
            if rss is not None and rss > limit:
                run.over_memory, run.rss_mb = True, float(rss)
                run.stop.set()
                return

    async def _stop_work(self, run: _Run, work: "asyncio.Task[Any]") -> None:
        """Stop a job's work as far as its mode allows and wait for it to end.

        A child process is killed and an ``async`` handler cancelled; a thread is only let go of
        (it runs on until it returns).
        """
        if run.spec.mode == MODE_PROCESS and run.child is not None:
            run.child.kill()
        else:
            work.cancel()
        await asyncio.gather(work, return_exceptions=True)

    async def _run(self, claimed: ClaimedJob, spec: JobHandler) -> None:
        """Run one claimed job to its outcome."""
        job = claimed.job
        # A task has its own copy of the context, so these fields are on this job's lines only —
        # also on lines its handler logs from a worker thread.
        bind_contextvars(job_id=job.id, kind=job.kind, tenant_id=job.tenant_id, attempt=claimed.attempt)
        context = JobContext(
            job_id=job.id,
            kind=job.kind,
            tenant_id=job.tenant_id,
            attempt=claimed.attempt,
            payload=dict(job.payload),
            payload_version=job.payload_version,
        )
        run = _Run(claimed=claimed, spec=spec, context=context)
        watchers = [asyncio.create_task(self._heartbeat(run))]
        if spec.mode == MODE_PROCESS and spec.memory_limit_mb is not None:
            watchers.append(asyncio.create_task(self._watch_memory(run)))
        _mark_running(spec.name, True)
        began = time.monotonic()
        log.debug("job started")
        work = asyncio.create_task(self._work(run))
        stopper = asyncio.create_task(run.stop.wait())
        try:
            try:
                await asyncio.wait(
                    {work, stopper}, timeout=spec.time_limit_seconds, return_when=asyncio.FIRST_COMPLETED
                )
            except asyncio.CancelledError:
                # Shutdown ran out of grace: stop the work and hand the job back so it runs again.
                await asyncio.shield(self._abandon(run, work))
                raise
            if work.done():
                await self._record_finished(run, work, began)
            else:
                await self._record_stopped(run, work, watchers)
        finally:
            stopper.cancel()
            for watcher in watchers:
                watcher.cancel()
            self._state.finish(spec, job.tenant_id)
            _mark_running(spec.name, False)
            self.wake()

    async def _abandon(self, run: _Run, work: "asyncio.Task[Any]") -> None:
        """Shutdown: stop the work and release the job (its attempt is not counted)."""
        await self._stop_work(run, work)
        if not run.lost:
            await self._hand_back(run.claimed)
        log.info("job handed back at shutdown")

    async def _record_finished(self, run: _Run, work: "asyncio.Task[Any]", began: float) -> None:
        """Record the outcome of work that ended by itself."""
        claimed, spec = run.claimed, run.spec
        seconds = round(time.monotonic() - began, 3)
        error: Optional[BaseException] = asyncio.CancelledError() if work.cancelled() else work.exception()
        if run.lost:
            log.warning("job ended after its lease was lost; its outcome is the new holder's")
            return
        if error is None:
            if run.context.cancel_requested:
                _count("cancelled_total")
                log.info("job cancelled after %.3f s", seconds)
                await self._finish(run, self._queue.cancelled)
                return
            _count("succeeded_total")
            log.info("job succeeded in %.3f s", seconds)
            # A result over the row's limit goes to object storage (``result_ref``), off the loop.
            result, result_ref = await self._in_thread(
                self._queue_threads, job_outcome, work.result(), claimed.job.tenant_id
            )
            await self._finish(run, self._queue.complete, result, result_ref)
            return
        if isinstance(error, JobCancelledError):
            # The handler refused the job (its work is switched off here): cancelled, never retried.
            _count("cancelled_total")
            log.info("job cancelled by its handler: %s", error)
            await self._finish(run, self._queue.cancelled, str(error))
            return
        _count("failed_total")
        retryable = not isinstance(error, NonRetryableJobError)
        log.error("job attempt failed after %.3f s: %s", seconds, error, exc_info=error)
        await self._finish(run, self._queue.fail, error, retryable=retryable, backoff=spec.kind.backoff)

    async def _record_stopped(
        self, run: _Run, work: "asyncio.Task[Any]", watchers: Sequence["asyncio.Task[None]"]
    ) -> None:
        """Stop work that hit a limit, was cancelled or lost its lease, and record the outcome."""
        spec = run.spec
        if spec.mode != MODE_THREAD:
            await self._stop_work(run, work)
        await self._record_stop_outcome(run)
        if spec.mode == MODE_THREAD:
            # A thread cannot be stopped. The outcome is recorded; the slot and the lane stay taken
            # until the handler returns, so the worker never runs more than its pools allow.
            for watcher in watchers:
                watcher.cancel()
            run.context.request_cancel()
            log.warning("job handler is still running past its time limit; its slot stays taken until it returns")
            await asyncio.gather(work, return_exceptions=True)

    async def _record_stop_outcome(self, run: _Run) -> None:
        """Write what a stopped job ends as: nothing (lost lease), a failure at a limit, or cancelled."""
        spec = run.spec
        if run.lost:
            return
        retryable = spec.on_limit == ON_LIMIT_RETRY
        if run.over_memory:
            _count("memory_killed_total")
            _count("failed_total")
            message = (
                f"memory limit of {int(spec.memory_limit_mb or 0)} MiB exceeded (the job used {run.rss_mb:.0f} MiB)"
            )
            log.error("job stopped: %s", message)
            await self._finish(run, self._queue.fail, message, retryable=retryable, backoff=spec.kind.backoff)
            return
        if run.context.cancel_requested:
            _count("cancelled_total")
            log.info("job cancelled")
            await self._finish(run, self._queue.cancelled)
            return
        _count("timed_out_total")
        _count("failed_total")
        message = f"time limit of {float(spec.time_limit_seconds or 0):g} s exceeded"
        log.error("job stopped: %s", message)
        await self._finish(run, self._queue.fail, message, retryable=retryable, backoff=spec.kind.backoff)

    async def _finish(self, run: _Run, call: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        """Record a job's outcome; a lost lease or a database fault is logged, never raised.

        A fault (the database away, no connection free) is tried again :data:`FINISH_ATTEMPTS`
        times. After that the job stays ``running`` until its lease runs out and the stuck-job
        rule ends it. Once a final state is recorded, the handler's ``on_end`` is told.
        """
        for attempt in range(1, FINISH_ATTEMPTS + 1):
            try:
                job = await self._q(call, run.claimed, *args, **kwargs)
                break
            except LeaseLostError:
                log.warning("job lease lost before its outcome was recorded")
                return
            except Exception:
                if attempt == FINISH_ATTEMPTS:
                    log.exception("job outcome could not be recorded; its lease will expire")
                    return
                await asyncio.sleep(FINISH_RETRY_SECONDS)
        if run.spec.on_end is None or job.state not in (JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED):
            return
        try:
            run.spec.on_end(job.state.value, run.value)
        except Exception:
            log.warning("job end hook failed", exc_info=True)

    # -- shutdown -------------------------------------------------------------------------------

    async def drain(self, grace_seconds: float) -> None:
        """Let running jobs finish for up to ``grace_seconds``, then stop and hand back the rest.

        Args:
            grace_seconds: Longest wait; ``0`` stops them at once.
        """
        tasks = set(self._tasks)
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=max(0.0, float(grace_seconds)))
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


def validate_runner_settings() -> List[str]:
    """Check the pool settings before the worker starts, so a typo stops start-up and is seen.

    Returns:
        The names of the pools this worker runs.

    Raises:
        ValueError: ``APIOME_JOB_POOLS`` or ``APIOME_JOB_WORKER_POOLS`` is not valid.
    """
    pools = configured_pools()
    active = active_pool_names(pools)
    return [pool.name for pool in pools if pool.name in active]


def build_runner() -> JobRunner:
    """The runner on the PostgreSQL queue, with its own handle for queue calls."""
    from .job_queue_pg import PostgresJobQueue

    pools = configured_pools()
    queue_db = sweep_database()
    return JobRunner(
        PostgresJobQueue(queue_db.connect),
        pools=pools,
        active_pools=active_pool_names(pools),
        release_queue_connection=lambda: queue_db.release_connections(this_thread_only=True),
    )


async def runner_loop(
    runner: Optional[JobRunner] = None,
    *,
    poll_seconds: Optional[float] = None,
    grace_seconds: Optional[float] = None,
    listener: Any = None,
) -> None:
    """Claim and run jobs until cancelled, then drain.

    Args:
        runner: The runner (tests pass one on an in-memory queue); built when ``None``, together
            with the wake-up listener unless ``APIOME_JOB_LISTEN`` is off.
        poll_seconds: The slow scan's interval (``APIOME_JOB_RUNNER_POLL_SECONDS``).
        grace_seconds: How long running jobs get at shutdown (``APIOME_SHUTDOWN_GRACE_SECONDS``).
        listener: A :class:`app.job_listener.JobListener` to wake the runner (tests).
    """
    if runner is None:
        runner = build_runner()
        if listener is None and settings.job_listen:
            from .job_listener import JobListener

            listener = JobListener()
    poll = max(0.05, float(settings.job_runner_poll_seconds if poll_seconds is None else poll_seconds))
    grace = float(settings.shutdown_grace_seconds if grace_seconds is None else grace_seconds)
    _live["runner"], _live["listener"] = runner, listener
    if listener is not None:
        listener.start(runner.notified)
    next_scan = 0.0
    try:
        while True:
            scan = time.monotonic() >= next_scan
            if scan:
                next_scan = time.monotonic() + poll
            runner.clear_wake()
            if scan:
                try:
                    await runner.recover()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception("job runner lease recovery")
            try:
                await runner.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("job runner claim")
            await runner.wait_for_wake(next_scan - time.monotonic())
    finally:
        try:
            await runner.drain(grace)
        except asyncio.CancelledError:
            pass
        if listener is not None:
            listener.stop(timeout=0.0)
        runner.close()
