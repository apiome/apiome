"""The worker's runner for scheduled jobs (JOB-1.4, #7902).

The scheduler (:mod:`app.job_scheduler`) enqueues one job per due schedule; this runner claims those
jobs under the job contract (:mod:`app.job_contract`) and calls each one's handler
(:mod:`app.scheduled_jobs`).

It is deliberately small — the full runner (wake-up by ``NOTIFY``, per-kind time limits, child
processes, per-tenant caps, worker pools) is JOB-1.5 (#7903), which replaces this module. What it
does:

* **Polls** every ``APIOME_JOB_RUNNER_POLL_SECONDS`` and claims the due jobs of the lanes that are
  free. A *lane* (:attr:`app.scheduled_jobs.ScheduledJob.lane_name`) runs one job at a time on its
  own database handle, as each sweep loop did; different lanes run side by side, at most
  ``APIOME_JOB_RUNNER_CONCURRENCY`` at once — so a worker that starts with every schedule due
  (after downtime) works through them within its connection budget instead of all at once.
* **Runs** a plain handler on a worker thread and an ``async`` one on the event loop, inside
  :func:`app.sweep_runtime.sweep_tick`, so the long statement ceiling, the connection reuse and the
  shutdown wait all apply as before.
* **Heartbeats** the lease three times per lease while the handler works. A job whose lease was
  taken over (:class:`~app.job_contract.LeaseLostError`) is left to its new holder.
* **Reports** the outcome: ``succeeded`` with the handler's small result, or ``failed`` with its
  error. Scheduled kinds have one attempt — the next slot is the retry. Recording is tried
  :data:`FINISH_ATTEMPTS` times; if the database stays away the lease runs out and the stuck-job
  rule ends the job.
* **Stops** cleanly: on cancellation it claims nothing more, lets running jobs finish for up to
  ``APIOME_SHUTDOWN_GRACE_SECONDS``, and hands back the ones still running (their attempt is not
  counted).
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import os
import socket
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional, Sequence, Set

from .config import settings
from .job_contract import (
    MAX_RESULT_BYTES,
    ClaimedJob,
    JobQueue,
    LeaseLostError,
    encode_bounded,
)
from .scheduled_jobs import SCHEDULED_JOBS, ScheduledJob
from .sweep_runtime import async_sweep_tick, sweep_database, sweep_tick

__all__ = ["JobRunner", "job_result", "new_worker_id", "runner_loop", "runner_status"]

log = logging.getLogger(__name__)

#: Times the runner tries to record a job's outcome before leaving it to the lease.
FINISH_ATTEMPTS = 3
#: Pause between those tries, in seconds.
FINISH_RETRY_SECONDS = 1.0


def new_worker_id() -> str:
    """A worker id unique to this process: ``host:pid:random``."""
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


def job_result(value: Any) -> Optional[Dict[str, Any]]:
    """What a handler returned, as the job's small JSON result.

    Args:
        value: A count, a dict of counts, a dataclass of counts, or nothing.

    Returns:
        A dict, or ``None`` when there is nothing to keep or it is not small JSON (a result is a
        convenience for whoever reads the job, never worth failing the job over).
    """
    if value is None:
        return None
    if isinstance(value, bool) or isinstance(value, (int, float)):
        result: Any = {"count": value}
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        result = dataclasses.asdict(value)
    elif isinstance(value, dict):
        result = value
    else:
        return None
    try:
        encode_bounded(result, MAX_RESULT_BYTES, "result")
    except Exception:
        return None
    return result


_status_lock = threading.Lock()
_status: Dict[str, Any] = {"running": [], "succeeded_total": 0, "failed_total": 0}


def runner_status() -> Dict[str, Any]:
    """This process's runner state, for the role's ``/metrics``.

    Returns:
        ``running`` (kinds at work now), ``succeeded_total`` and ``failed_total`` since start.
    """
    with _status_lock:
        return {**_status, "running": list(_status["running"])}


def _count(key: str) -> None:
    """Add one to a :func:`runner_status` counter."""
    with _status_lock:
        _status[key] += 1


class JobRunner:
    """Claims and runs scheduled jobs.

    Args:
        queue: The job queue.
        jobs: The scheduled jobs this worker handles.
        worker_id: This worker's id in ``leased_by``; generated when ``None``.
        handle_factory: Builds a lane's database handle (``sweep_database``).
        release_queue_connection: Called on the worker thread after every queue call, to give that
            thread's queue connection back (``None`` for a queue without connections).
        max_running: Most jobs at work at once (``APIOME_JOB_RUNNER_CONCURRENCY`` when ``None``).
    """

    def __init__(
        self,
        queue: JobQueue,
        *,
        jobs: Sequence[ScheduledJob] = tuple(SCHEDULED_JOBS),
        worker_id: Optional[str] = None,
        handle_factory: Callable[[], Any] = sweep_database,
        release_queue_connection: Optional[Callable[[], Any]] = None,
        max_running: Optional[int] = None,
    ) -> None:
        self._queue = queue
        self._max_running = max(1, int(settings.job_runner_concurrency if max_running is None else max_running))
        self._by_kind: Dict[str, ScheduledJob] = {job.kind_name: job for job in jobs}
        self._worker_id = worker_id or new_worker_id()
        self._handle_factory = handle_factory
        self._release = release_queue_connection
        self._handles: Dict[str, Any] = {}
        self._busy: Set[str] = set()
        self._tasks: Set["asyncio.Task[None]"] = set()

    @property
    def worker_id(self) -> str:
        """This worker's id."""
        return self._worker_id

    @property
    def running(self) -> int:
        """Jobs at work now."""
        return len(self._tasks)

    async def _q(self, call: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Run one blocking queue call on a worker thread and give its connection back."""

        def run() -> Any:
            try:
                return call(*args, **kwargs)
            finally:
                if self._release is not None:
                    self._release()

        return await asyncio.to_thread(run)

    def _handle(self, lane: str) -> Any:
        """The lane's database handle, built on first use and kept."""
        handle = self._handles.get(lane)
        if handle is None:
            handle = self._handles[lane] = self._handle_factory()
        return handle

    async def run_once(self) -> int:
        """Claim the due jobs of the free lanes and start them.

        Returns:
            How many jobs were started.
        """
        capacity = self._max_running - len(self._tasks)
        free = [job for job in self._by_kind.values() if job.lane_name not in self._busy]
        if not free or capacity <= 0:
            return 0
        # Scheduled jobs have no tenant, so the per-tenant bound must not hold them to one a claim.
        limit = min(len(free), capacity)
        claimed: List[ClaimedJob] = await self._q(
            self._queue.claim,
            self._worker_id,
            [job.kind for job in free],
            limit=limit,
            per_tenant=limit,
        )
        started = 0
        for item in claimed:
            job = self._by_kind.get(item.job.kind)
            if job is None or job.lane_name in self._busy:
                # A second job of a lane already taken in this claim: back it goes, uncounted.
                await self._hand_back(item)
                continue
            self._busy.add(job.lane_name)
            task = asyncio.create_task(self._run(item, job), name=f"apiome-job:{job.kind_name}")
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            started += 1
        return started

    async def _hand_back(self, claimed: ClaimedJob) -> None:
        """Release a claim this worker will not run; never raises."""
        try:
            await self._q(self._queue.release, claimed)
        except Exception:
            log.warning("job %s (%s): could not be handed back; its lease will expire", claimed.id, claimed.job.kind)

    async def _heartbeat(self, claimed: ClaimedJob, lease_seconds: int, state: Dict[str, bool]) -> None:
        """Extend the lease three times per lease until cancelled or the lease is lost."""
        pause = max(1.0, lease_seconds / 3.0)
        while True:
            await asyncio.sleep(pause)
            try:
                beat = await self._q(self._queue.heartbeat, claimed, lease_seconds)
            except LeaseLostError:
                state["lost"] = True
                log.warning("job %s (%s): lease lost; another worker has it", claimed.id, claimed.job.kind)
                return
            except Exception:
                log.exception("job %s (%s): heartbeat", claimed.id, claimed.job.kind)
                continue
            if beat.cancel_requested:
                state["cancel"] = True

    async def _execute(self, job: ScheduledJob) -> Any:
        """Call the job's handler on its lane's handle and return what it returned."""
        handle = self._handle(job.lane_name)
        if job.is_async:
            async with async_sweep_tick(handle) as db:
                return await job.handler(db)

        def work() -> Any:
            with sweep_tick(handle) as db:
                return job.handler(db)

        return await asyncio.to_thread(work)

    async def _run(self, claimed: ClaimedJob, job: ScheduledJob) -> None:
        """Run one claimed job to its outcome."""
        state = {"lost": False, "cancel": False}
        lease = job.kind.lease_seconds
        beat = asyncio.create_task(self._heartbeat(claimed, lease, state))
        with _status_lock:
            _status["running"].append(job.kind_name)
        try:
            try:
                value = await self._execute(job)
            except asyncio.CancelledError:
                # Shutdown ran out of grace: hand the job back so it runs again elsewhere.
                await asyncio.shield(self._hand_back(claimed))
                raise
            except Exception as exc:
                log.exception("job %s (%s) attempt %d failed", claimed.id, job.kind_name, claimed.attempt)
                _count("failed_total")
                if not state["lost"]:
                    await self._finish(claimed, self._queue.fail, exc)
                return
            if state["lost"]:
                return
            if state["cancel"]:
                await self._finish(claimed, self._queue.cancelled)
                return
            _count("succeeded_total")
            await self._finish(claimed, self._queue.complete, job_result(value))
        finally:
            beat.cancel()
            self._busy.discard(job.lane_name)
            with _status_lock:
                if job.kind_name in _status["running"]:
                    _status["running"].remove(job.kind_name)

    async def _finish(self, claimed: ClaimedJob, call: Callable[..., Any], *args: Any) -> None:
        """Record a job's outcome; a lost lease or a database fault is logged, never raised.

        A fault (the database away, no connection free) is tried again :data:`FINISH_ATTEMPTS`
        times. After that the job stays ``running`` until its lease runs out and the stuck-job rule
        ends it; the next slot runs the work again.
        """
        for attempt in range(1, FINISH_ATTEMPTS + 1):
            try:
                await self._q(call, claimed, *args)
                return
            except LeaseLostError:
                log.warning("job %s (%s): lease lost before its outcome was recorded", claimed.id, claimed.job.kind)
                return
            except Exception:
                if attempt == FINISH_ATTEMPTS:
                    log.exception("job %s (%s): recording the outcome", claimed.id, claimed.job.kind)
                    return
                await asyncio.sleep(FINISH_RETRY_SECONDS)

    async def drain(self, grace_seconds: float) -> None:
        """Let running jobs finish for up to ``grace_seconds``, then cancel the rest.

        Args:
            grace_seconds: Longest wait; ``0`` cancels at once.
        """
        tasks = set(self._tasks)
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=max(0.0, float(grace_seconds)))
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


def build_runner() -> JobRunner:
    """The runner on the PostgreSQL queue, with its own handle for queue calls."""
    from .job_queue_pg import PostgresJobQueue

    queue_db = sweep_database()
    return JobRunner(
        PostgresJobQueue(queue_db.connect),
        release_queue_connection=lambda: queue_db.release_connections(this_thread_only=True),
    )


async def runner_loop(
    runner: Optional[JobRunner] = None,
    *,
    poll_seconds: Optional[float] = None,
    grace_seconds: Optional[float] = None,
) -> None:
    """Claim and run scheduled jobs until cancelled, then drain.

    Args:
        runner: The runner (tests pass one on an in-memory queue); built when ``None``.
        poll_seconds: Pause between claims (``APIOME_JOB_RUNNER_POLL_SECONDS``).
        grace_seconds: How long running jobs get at shutdown (``APIOME_SHUTDOWN_GRACE_SECONDS``).
    """
    runner = runner or build_runner()
    poll = max(0.05, float(settings.job_runner_poll_seconds if poll_seconds is None else poll_seconds))
    grace = float(settings.shutdown_grace_seconds if grace_seconds is None else grace_seconds)
    try:
        while True:
            try:
                await runner.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("job runner claim")
            await asyncio.sleep(poll)
    finally:
        try:
            await runner.drain(grace)
        except asyncio.CancelledError:
            pass
