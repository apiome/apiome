"""An in-process :class:`~app.job_contract.JobQueue` for tests (JOB-1.1, #7899).

It follows the same contract as :class:`app.job_queue_pg.PostgresJobQueue` — the shared test suite
``tests/test_job_queue.py`` runs both — so a handler or runner can be unit-tested without a
database. It is thread-safe but not durable: never use it to run real work.
"""

from __future__ import annotations

import json
import random
import threading
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from app.job_contract import (
    MAX_PAYLOAD_BYTES,
    MAX_RESULT_BYTES,
    BackoffPolicy,
    ClaimedJob,
    HeartbeatResult,
    Job,
    JobKind,
    JobState,
    LeaseLostError,
    NewJob,
    check_transition,
    encode_bounded,
    failure_outcome,
    truncate_error,
)

__all__ = ["InMemoryJobQueue"]


def _utcnow() -> datetime:
    """The current UTC time."""
    return datetime.now(timezone.utc)


class InMemoryJobQueue:
    """A :class:`~app.job_contract.JobQueue` kept in a dict.

    Args:
        clock: Returns the current time (tests move it forward to expire leases).
        rng: Random source for back-off jitter.
    """

    def __init__(self, clock: Callable[[], datetime] = _utcnow, rng: Optional[random.Random] = None) -> None:
        self._clock = clock
        self._rng = rng
        self._lock = threading.Lock()
        self._jobs: Dict[str, Job] = {}
        self._kinds: Dict[str, JobKind] = {}
        self._order: Dict[str, int] = {}

    # -- writes -------------------------------------------------------------------------------

    def enqueue(self, new_job: NewJob, kind: JobKind) -> Tuple[Job, bool]:
        """See :meth:`app.job_contract.JobQueue.enqueue`."""
        if new_job.kind != kind.name:
            raise ValueError(f"job kind {new_job.kind!r} does not match {kind.name!r}")
        payload = json.loads(encode_bounded(dict(new_job.payload), MAX_PAYLOAD_BYTES, "payload"))
        with self._lock:
            for job in self._jobs.values():
                if job.kind == new_job.kind and job.idempotency_key == new_job.idempotency_key:
                    return job, False
            now = self._clock()
            job = Job(
                id=str(uuid.uuid4()),
                kind=kind.name,
                state=JobState.QUEUED,
                tenant_id=new_job.tenant_id,
                priority=kind.priority if new_job.priority is None else int(new_job.priority),
                payload=payload,
                payload_version=kind.payload_version
                if new_job.payload_version is None
                else int(new_job.payload_version),
                idempotency_key=new_job.idempotency_key,
                attempts=0,
                max_attempts=kind.max_attempts,
                retry_at=now + timedelta(seconds=max(0.0, float(new_job.delay_seconds))),
                created_at=now,
            )
            self._jobs[job.id] = job
            self._order[job.id] = len(self._order)
            return job, True

    def claim(
        self,
        worker_id: str,
        kinds: Sequence[JobKind],
        *,
        limit: int,
        per_tenant: int = 1,
        exclude_tenants: Iterable[str] = (),
    ) -> List[ClaimedJob]:
        """See :meth:`app.job_contract.JobQueue.claim`."""
        known = {k.name: k for k in kinds}
        excluded = {str(t) for t in exclude_tenants}
        limit = max(1, int(limit))
        per_tenant = max(1, int(per_tenant))
        with self._lock:
            now = self._clock()
            due = [
                j
                for j in self._jobs.values()
                if j.state is JobState.QUEUED
                and j.kind in known
                and known[j.kind].reads(j.payload_version)
                and (j.retry_at is None or j.retry_at <= now)
                and (j.tenant_id is None or str(j.tenant_id) not in excluded)
            ]
            due.sort(key=lambda j: (j.priority, j.retry_at or now, j.created_at or now, self._order[j.id]))
            taken: List[ClaimedJob] = []
            per: Dict[Optional[str], int] = {}
            for job in due:
                if len(taken) >= limit:
                    break
                if per.get(job.tenant_id, 0) >= per_tenant:
                    continue
                per[job.tenant_id] = per.get(job.tenant_id, 0) + 1
                attempt = job.attempts + 1
                running = replace(
                    job,
                    state=JobState.RUNNING,
                    attempts=attempt,
                    leased_by=worker_id,
                    leased_until=now + timedelta(seconds=known[job.kind].lease_seconds),
                )
                self._jobs[job.id] = running
                taken.append(ClaimedJob(job=running, worker_id=worker_id, attempt=attempt))
            return taken

    def heartbeat(self, claimed: ClaimedJob, lease_seconds: int) -> HeartbeatResult:
        """See :meth:`app.job_contract.JobQueue.heartbeat`."""
        with self._lock:
            job = self._held(claimed)
            until = self._clock() + timedelta(seconds=max(1, int(lease_seconds)))
            self._jobs[job.id] = replace(job, leased_until=until)
            return HeartbeatResult(leased_until=until, cancel_requested=job.cancel_requested)

    def complete(
        self, claimed: ClaimedJob, result: Optional[Mapping[str, Any]] = None, result_ref: Optional[str] = None
    ) -> Job:
        """See :meth:`app.job_contract.JobQueue.complete`."""
        stored = None if result is None else json.loads(encode_bounded(dict(result), MAX_RESULT_BYTES, "result"))
        with self._lock:
            job = self._held(claimed)
            return self._finish(job, JobState.SUCCEEDED, result=stored, result_ref=result_ref)

    def fail(
        self, claimed: ClaimedJob, error: Any, *, retryable: bool = True, backoff: Optional[BackoffPolicy] = None
    ) -> Job:
        """See :meth:`app.job_contract.JobQueue.fail`."""
        message = truncate_error(error)
        with self._lock:
            job = self._held(claimed)
            outcome = failure_outcome(claimed.attempt, job.max_attempts, retryable=retryable)
            if outcome is JobState.FAILED:
                return self._finish(job, JobState.FAILED, last_error=message)
            delay = (backoff or BackoffPolicy()).delay_seconds(claimed.attempt, self._rng)
            return self._requeue(job, retry_at=self._clock() + timedelta(seconds=delay), last_error=message)

    def release(self, claimed: ClaimedJob) -> Job:
        """See :meth:`app.job_contract.JobQueue.release`."""
        with self._lock:
            job = self._held(claimed)
            return self._requeue(replace(job, attempts=max(0, job.attempts - 1)), retry_at=job.retry_at)

    def cancelled(self, claimed: ClaimedJob, reason: Optional[str] = None) -> Job:
        """See :meth:`app.job_contract.JobQueue.cancelled`."""
        with self._lock:
            changes = {} if reason is None else {"last_error": truncate_error(reason)}
            return self._finish(self._held(claimed), JobState.CANCELLED, **changes)

    def request_cancel(self, job_id: str, tenant_id: Optional[str] = None) -> Optional[Job]:
        """See :meth:`app.job_contract.JobQueue.request_cancel`."""
        with self._lock:
            job = self._jobs.get(str(job_id))
            if job is None or (tenant_id is not None and str(job.tenant_id) != str(tenant_id)):
                return None
            if job.state is JobState.QUEUED:
                return self._finish(job, JobState.CANCELLED)
            if job.state is JobState.RUNNING:
                job = replace(job, cancel_requested=True)
                self._jobs[job.id] = job
            return job

    def recover_expired_leases(self, limit: int = 500) -> int:
        """See :meth:`app.job_contract.JobQueue.recover_expired_leases`."""
        moved = 0
        with self._lock:
            now = self._clock()
            for job in list(self._jobs.values()):
                if moved >= max(1, int(limit)):
                    break
                if job.state is not JobState.RUNNING or job.leased_until is None or job.leased_until >= now:
                    continue
                if job.cancel_requested:
                    self._finish(job, JobState.CANCELLED)
                elif job.attempts >= job.max_attempts:
                    self._finish(job, JobState.FAILED, last_error="lease expired")
                else:
                    self._requeue(job, retry_at=now, last_error="lease expired")
                moved += 1
        return moved

    # -- reads --------------------------------------------------------------------------------

    def get(self, job_id: str) -> Optional[Job]:
        """See :meth:`app.job_contract.JobQueue.get`."""
        with self._lock:
            return self._jobs.get(str(job_id))

    def list_jobs(
        self,
        tenant_id: str,
        *,
        limit: int,
        states: Optional[Sequence[JobState]] = None,
        kind: Optional[str] = None,
        before: Optional[Tuple[datetime, str]] = None,
    ) -> List[Job]:
        """See :meth:`app.job_contract.JobQueue.list_jobs`."""
        wanted = {JobState(s) for s in states} if states else None
        with self._lock:
            jobs = [
                j
                for j in self._jobs.values()
                if j.tenant_id is not None
                and str(j.tenant_id) == str(tenant_id)
                and (wanted is None or j.state in wanted)
                and (not kind or j.kind == kind)
            ]
        jobs.sort(key=lambda j: (j.created_at, j.id), reverse=True)
        if before is not None:
            jobs = [j for j in jobs if (j.created_at, j.id) < (before[0], str(before[1]))]
        return jobs[: max(1, int(limit))]

    # -- helpers (call with the lock held) ----------------------------------------------------

    def _held(self, claimed: ClaimedJob) -> Job:
        """The job ``claimed`` still holds.

        Raises:
            LeaseLostError: The job is not running under this worker and attempt.
        """
        job = self._jobs.get(claimed.id)
        if (
            job is None
            or job.state is not JobState.RUNNING
            or job.leased_by != claimed.worker_id
            or job.attempts != claimed.attempt
        ):
            raise LeaseLostError(f"job {claimed.id} attempt {claimed.attempt} is no longer held by {claimed.worker_id}")
        return job

    def _finish(self, job: Job, state: JobState, **changes: Any) -> Job:
        """Move ``job`` to the terminal ``state``."""
        check_transition(job.state, state)
        done = replace(job, state=state, leased_by=None, leased_until=None, finished_at=self._clock(), **changes)
        self._jobs[job.id] = done
        return done

    def _requeue(self, job: Job, *, retry_at: Optional[datetime], **changes: Any) -> Job:
        """Move running ``job`` back to ``queued``."""
        check_transition(job.state, JobState.QUEUED)
        queued = replace(job, state=JobState.QUEUED, leased_by=None, leased_until=None, retry_at=retry_at, **changes)
        self._jobs[job.id] = queued
        return queued
