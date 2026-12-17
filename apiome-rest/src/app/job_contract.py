"""The job contract: one way to queue, claim, retry and report background work (JOB-1.1, #7899).

Every kind of background work — a scheduled sweep, an import, an export, a webhook delivery — is a
*job* that follows the rules in this module. The design, the decisions behind it and how each older
queue table maps onto it are on the docs page ``apiome-docs/docs/admin/background-jobs.mdx``; how to
add a kind is on ``apiome-docs/docs/admin/add-a-job-kind.mdx``.

The rules, in short:

* **States.** ``queued → running → succeeded | failed | cancelled``. A failed attempt that may be
  retried goes back to ``queued`` with ``retry_at`` in the future (:data:`TRANSITIONS`).
* **Claim.** A worker claims due jobs of the kinds and payload versions it knows, highest priority
  (lowest number) and oldest first, with at most ``per_tenant`` jobs of one tenant per claim and
  none of the tenants it is already saturated with.
* **Lease.** A claimed job carries ``leased_until``; the worker extends it with :meth:`JobQueue.heartbeat`.
  An expired lease puts the job back to ``queued`` — or ``failed`` once it has used its attempts.
  That is the only stuck-job rule.
* **Fencing.** Every claim adds one to ``attempts``; a :class:`ClaimedJob` remembers the worker and
  the attempt it holds, and every later write checks both, so a worker whose lease was taken over
  cannot overwrite the new attempt (:class:`LeaseLostError`).
* **Retries.** Exponential back-off with jitter (:class:`BackoffPolicy`) up to the kind's
  ``max_attempts``, then a terminal ``failed`` with the last error.
* **Cancellation.** A queued job is cancelled at once; a running one gets ``cancel_requested`` and
  its handler stops at its next safe point (the heartbeat reports the flag).
* **Payloads and results.** Small JSON only (:data:`MAX_PAYLOAD_BYTES`, :data:`MAX_RESULT_BYTES`);
  anything larger goes to object storage and the job keeps a reference (``result_ref``).
* **Idempotency.** Every job has an idempotency key, unique per kind (:func:`idempotency_key`);
  handlers must be safe to run twice.
* **Version tolerance.** A worker only claims ``(kind, payload_version)`` pairs it knows
  (:class:`JobKind`), so a job written by a newer release waits for a newer worker.

The queue itself sits behind :class:`JobQueue`, so a workflow engine can replace PostgreSQL later
without touching handlers. :mod:`app.job_queue_pg` is the PostgreSQL implementation and
:mod:`app.job_queue_memory` an in-process one for tests.
"""

from __future__ import annotations

import enum
import hashlib
import json
import random
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, Optional, Protocol, Sequence, Tuple

__all__ = [
    "BackoffPolicy",
    "ClaimableKind",
    "ClaimedJob",
    "DEFAULT_LEASE_SECONDS",
    "DEFAULT_MAX_ATTEMPTS",
    "HeartbeatResult",
    "InvalidTransitionError",
    "Job",
    "JobContractError",
    "JobKind",
    "JobKindRegistry",
    "JobQueue",
    "JobState",
    "LeaseLostError",
    "MAX_ERROR_CHARS",
    "MAX_IDEMPOTENCY_KEY_CHARS",
    "MAX_PAYLOAD_BYTES",
    "MAX_RESULT_BYTES",
    "NOTIFY_CHANNEL",
    "NewJob",
    "PRIORITY_BACKGROUND",
    "PRIORITY_DEFAULT",
    "PRIORITY_INTERACTIVE",
    "PayloadTooLargeError",
    "TERMINAL_STATES",
    "TRANSITIONS",
    "check_transition",
    "claimable_kinds",
    "encode_bounded",
    "failure_outcome",
    "idempotency_key",
    "truncate_error",
]


class JobState(str, enum.Enum):
    """The one state vocabulary every job kind uses."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


#: States a job never leaves.
TERMINAL_STATES: FrozenSet[JobState] = frozenset({JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED})

#: Allowed moves. ``running → queued`` is a retry, an expired lease or a worker handing a job back
#: on shutdown; ``running → failed`` is the last attempt failing or its lease running out.
TRANSITIONS: Mapping[JobState, FrozenSet[JobState]] = {
    JobState.QUEUED: frozenset({JobState.RUNNING, JobState.CANCELLED}),
    JobState.RUNNING: frozenset({JobState.QUEUED, JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED}),
    JobState.SUCCEEDED: frozenset(),
    JobState.FAILED: frozenset(),
    JobState.CANCELLED: frozenset(),
}

#: Channel the database's insert trigger (JOB-1.2) notifies with the job kind; workers ``LISTEN`` on
#: it and fall back to a slow scan, so a lost notification only delays a job.
NOTIFY_CHANNEL = "apiome_jobs"

#: Priorities: lower runs first. A person waiting on the answer is interactive.
PRIORITY_INTERACTIVE = 0
PRIORITY_DEFAULT = 100
PRIORITY_BACKGROUND = 200

#: Largest encoded payload kept in the row (bytes of compact JSON).
MAX_PAYLOAD_BYTES = 64 * 1024
#: Largest encoded result kept in the row; larger results go to object storage (``result_ref``).
MAX_RESULT_BYTES = 64 * 1024
#: The last error is truncated to this many characters.
MAX_ERROR_CHARS = 4000
#: Longest idempotency key.
MAX_IDEMPOTENCY_KEY_CHARS = 200

#: Defaults for a kind that does not set its own.
DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_LEASE_SECONDS = 60


class JobContractError(Exception):
    """Base class for contract violations."""


class InvalidTransitionError(JobContractError):
    """A state change :data:`TRANSITIONS` does not allow."""


class PayloadTooLargeError(JobContractError):
    """A payload or result over its size limit; store it in object storage and keep a reference."""


class LeaseLostError(JobContractError):
    """The worker no longer holds the job: its lease expired and the job was reclaimed or finished.

    The handler must stop; whatever it was going to write belongs to the attempt that holds the job
    now.
    """


def check_transition(current: JobState, target: JobState) -> None:
    """Raise :class:`InvalidTransitionError` unless ``current → target`` is allowed.

    Args:
        current: The job's state now.
        target: The state it would move to.

    Raises:
        InvalidTransitionError: The move is not in :data:`TRANSITIONS`.
    """
    if JobState(target) not in TRANSITIONS[JobState(current)]:
        raise InvalidTransitionError(f"a {JobState(current).value} job cannot become {JobState(target).value}")


def encode_bounded(value: Any, limit: int, what: str) -> str:
    """Encode ``value`` as compact JSON and check it fits in ``limit`` bytes.

    Args:
        value: A JSON-serialisable value.
        limit: The most UTF-8 bytes allowed.
        what: Names the value in the error ("payload", "result").

    Returns:
        The JSON text.

    Raises:
        PayloadTooLargeError: The encoding is longer than ``limit`` bytes.
        TypeError: ``value`` is not JSON-serialisable.
    """
    text = json.dumps(value, separators=(",", ":"), sort_keys=True, default=_reject)
    size = len(text.encode("utf-8"))
    if size > limit:
        raise PayloadTooLargeError(f"{what} is {size} bytes; the limit is {limit}. Store it in object storage instead.")
    return text


def _reject(value: Any) -> Any:
    """``json.dumps`` default hook: refuse anything that is not plain JSON."""
    raise TypeError(f"{type(value).__name__} is not JSON-serialisable")


def truncate_error(error: Any) -> str:
    """The text kept as ``last_error``: ``str(error)`` cut to :data:`MAX_ERROR_CHARS` characters.

    Args:
        error: An exception or a message.

    Returns:
        The message, with ``…`` at the end when it was cut. An exception with an empty message is
        named by its type.
    """
    text = str(error) if error is not None else ""
    if not text and isinstance(error, BaseException):
        text = type(error).__name__
    if len(text) > MAX_ERROR_CHARS:
        text = text[: MAX_ERROR_CHARS - 1] + "…"
    return text


def idempotency_key(kind: str, *parts: Any) -> str:
    """A stable idempotency key for ``kind`` built from the values that make the work unique.

    Two enqueues with the same key for the same kind create one job. Pick the parts that identify
    the *work*, not the request: ``idempotency_key("export.webhook", run_id)``, or for a schedule
    ``idempotency_key("sweep.lint_waivers", "2026-12-07T10:00Z")``.

    Args:
        kind: The job kind.
        *parts: Values that identify the work; ``None`` and ``""`` are distinct, order matters.

    Returns:
        ``"<kind>:<sha256 hex of the parts>"``, at most :data:`MAX_IDEMPOTENCY_KEY_CHARS` characters.

    Raises:
        ValueError: No parts were given (a key built from the kind alone would collapse every job).
    """
    if not parts:
        raise ValueError("an idempotency key needs at least one part besides the kind")
    digest = hashlib.sha256(json.dumps([str(kind), *parts], default=str).encode("utf-8")).hexdigest()
    return f"{kind}:{digest}"[:MAX_IDEMPOTENCY_KEY_CHARS]


@dataclass(frozen=True)
class BackoffPolicy:
    """Exponential back-off with jitter between attempts.

    The delay after attempt ``n`` (1-based) is ``min(max_seconds, base_seconds * factor ** (n - 1))``,
    of which a random share up to ``jitter`` is taken off, so many jobs failing together do not all
    come back together.

    Attributes:
        base_seconds: Delay after the first failed attempt, before jitter.
        factor: Growth per attempt.
        max_seconds: Longest delay.
        jitter: Share of the delay that is random, from 0 (none) to 1 (anywhere between 0 and the delay).
    """

    base_seconds: float = 5.0
    factor: float = 2.0
    max_seconds: float = 3600.0
    jitter: float = 0.5

    def delay_seconds(self, attempt: int, rng: Optional[random.Random] = None) -> float:
        """Seconds to wait before the attempt after ``attempt``.

        Args:
            attempt: The attempt that just failed (1 for the first); values below 1 count as 1.
            rng: Random source (tests pass a seeded one).

        Returns:
            The delay, between ``(1 - jitter) * d`` and ``d`` where ``d`` is the capped exponential.
        """
        n = max(1, int(attempt))
        capped = min(float(self.max_seconds), float(self.base_seconds) * float(self.factor) ** (n - 1))
        share = min(1.0, max(0.0, float(self.jitter)))
        draw = (rng or random).random()
        return max(0.0, capped * (1.0 - share * draw))


@dataclass(frozen=True)
class JobKind:
    """What the contract needs to know about one kind of job.

    Attributes:
        name: The kind, ``<area>.<action>`` (``export.webhook_delivery``). Stored in the row.
        payload_version: The payload version this release writes.
        min_payload_version: The oldest payload version this release can still read. Keep reading an
            old version until no queued job of it can remain (one release after the change).
        max_attempts: Attempts before the job fails for good.
        lease_seconds: Lease taken at claim and on every heartbeat. Heartbeat at least three times
            per lease.
        backoff: Delay between attempts.
        priority: Default priority for new jobs of this kind.
    """

    name: str
    payload_version: int = 1
    min_payload_version: int = 1
    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    lease_seconds: int = DEFAULT_LEASE_SECONDS
    backoff: BackoffPolicy = field(default_factory=BackoffPolicy)
    priority: int = PRIORITY_DEFAULT

    def __post_init__(self) -> None:
        """Validate the settings.

        Raises:
            ValueError: An empty name, a version range that is empty or starts below 1, fewer than
                one attempt, or a lease under five seconds.
        """
        if not str(self.name or "").strip():
            raise ValueError("a job kind needs a name")
        if self.min_payload_version < 1 or self.payload_version < self.min_payload_version:
            raise ValueError(f"{self.name}: payload versions must satisfy 1 <= min <= current")
        if self.max_attempts < 1:
            raise ValueError(f"{self.name}: max_attempts must be at least 1")
        if self.lease_seconds < 5:
            raise ValueError(f"{self.name}: lease_seconds must be at least 5")

    def reads(self, payload_version: int) -> bool:
        """Whether this release can run a job written with ``payload_version``."""
        return self.min_payload_version <= int(payload_version) <= self.payload_version


class JobKindRegistry:
    """The job kinds one process knows. A worker claims only these (version tolerance)."""

    def __init__(self, kinds: Iterable[JobKind] = ()) -> None:
        """Create a registry.

        Args:
            kinds: Kinds to register now.
        """
        self._kinds: Dict[str, JobKind] = {}
        for kind in kinds:
            self.register(kind)

    def register(self, kind: JobKind) -> JobKind:
        """Add ``kind``.

        Args:
            kind: The kind.

        Returns:
            The registered kind (the earlier one when an equal kind was already registered).

        Raises:
            ValueError: A different kind with that name is already registered.
        """
        existing = self._kinds.get(kind.name)
        if existing is not None:
            if existing != kind:
                raise ValueError(f"job kind {kind.name!r} is already registered with other settings")
            return existing
        self._kinds[kind.name] = kind
        return kind

    def get(self, name: str) -> Optional[JobKind]:
        """The kind named ``name``, or ``None`` when this process does not know it."""
        return self._kinds.get(name)

    def __contains__(self, name: object) -> bool:
        return name in self._kinds

    def __iter__(self):
        return iter(self._kinds.values())

    def __len__(self) -> int:
        return len(self._kinds)


@dataclass(frozen=True)
class NewJob:
    """A job to enqueue.

    Attributes:
        kind: The job kind's name.
        idempotency_key: Unique per kind; an enqueue with a key that exists returns the existing job.
        payload: Small JSON describing the work (at most :data:`MAX_PAYLOAD_BYTES` encoded).
        tenant_id: The tenant the work is for; ``None`` for installation-wide work. Fairness is per tenant.
        priority: Lower runs first; ``None`` takes the kind's default.
        payload_version: The payload's version; ``None`` takes the kind's current one.
        delay_seconds: Do not run before this many seconds from now.
    """

    kind: str
    idempotency_key: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    tenant_id: Optional[str] = None
    priority: Optional[int] = None
    payload_version: Optional[int] = None
    delay_seconds: float = 0.0


@dataclass(frozen=True)
class Job:
    """A job as stored.

    Attributes:
        id: Job id.
        kind: Job kind.
        state: Current state.
        tenant_id: Tenant, or ``None`` for installation-wide work.
        priority: Lower runs first.
        payload: The payload.
        payload_version: The payload's version.
        idempotency_key: Unique per kind.
        attempts: Claims so far (the current one included while running).
        max_attempts: Attempts before it fails for good.
        retry_at: Not claimed before this time.
        leased_by: The worker holding it while running.
        leased_until: When that lease runs out.
        cancel_requested: Someone asked for it to stop.
        last_error: The error of the last failed attempt, or why the job was cancelled when the
            handler gave a reason (:class:`app.job_handlers.JobCancelledError`).
        result: Small JSON result, once succeeded.
        result_ref: Object-storage reference for a large result.
        created_at: When it was enqueued.
        finished_at: When it reached a terminal state.
    """

    id: str
    kind: str
    state: JobState
    tenant_id: Optional[str]
    priority: int
    payload: Dict[str, Any]
    payload_version: int
    idempotency_key: str
    attempts: int
    max_attempts: int
    retry_at: Optional[datetime] = None
    leased_by: Optional[str] = None
    leased_until: Optional[datetime] = None
    cancel_requested: bool = False
    last_error: Optional[str] = None
    result: Optional[Dict[str, Any]] = None
    result_ref: Optional[str] = None
    created_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


@dataclass(frozen=True)
class ClaimedJob:
    """A job a worker holds. Pass it back to every queue call for that job.

    Attributes:
        job: The job as claimed (state ``running``).
        worker_id: The worker holding it.
        attempt: The attempt number this claim is; with ``worker_id`` it fences every later write.
    """

    job: Job
    worker_id: str
    attempt: int

    @property
    def id(self) -> str:
        """The job id."""
        return self.job.id


@dataclass(frozen=True)
class HeartbeatResult:
    """What a heartbeat found.

    Attributes:
        leased_until: The new end of the lease.
        cancel_requested: Someone asked for the job to stop; stop at the next safe point and call
            :meth:`JobQueue.cancelled`.
    """

    leased_until: datetime
    cancel_requested: bool


def failure_outcome(attempt: int, max_attempts: int, *, retryable: bool = True) -> JobState:
    """Where a failed attempt goes: back to ``queued`` for another try, or ``failed`` for good.

    Args:
        attempt: The attempt that failed (1-based).
        max_attempts: The job's attempt budget.
        retryable: False for an error another attempt cannot fix (bad payload, missing resource).

    Returns:
        :attr:`JobState.QUEUED` or :attr:`JobState.FAILED`.
    """
    if retryable and int(attempt) < int(max_attempts):
        return JobState.QUEUED
    return JobState.FAILED


#: ``(kind, min_payload_version, max_payload_version, lease_seconds)`` rows a claim passes to the queue.
ClaimableKind = Tuple[str, int, int, int]


def claimable_kinds(kinds: Iterable[JobKind]) -> List[ClaimableKind]:
    """The rows :meth:`JobQueue.claim` needs for ``kinds``."""
    return [(k.name, k.min_payload_version, k.payload_version, k.lease_seconds) for k in kinds]


class JobQueue(Protocol):
    """The queue interface every job goes through. Handlers and runners depend on this, not on SQL.

    Every method that takes a :class:`ClaimedJob` raises :class:`LeaseLostError` when the worker no
    longer holds that attempt of the job.
    """

    def enqueue(self, new_job: NewJob, kind: JobKind) -> Tuple[Job, bool]:
        """Add a job, or return the one that already has its idempotency key — in whatever state, so
        work that already ran is not run again.

        Args:
            new_job: The job.
            kind: Its kind (defaults for priority, version, attempts).

        Returns:
            ``(job, created)``; ``created`` is False when the key already existed.

        Raises:
            PayloadTooLargeError: The payload is over :data:`MAX_PAYLOAD_BYTES`.
            ValueError: ``new_job.kind`` is not ``kind.name``.
        """
        ...

    def claim(
        self,
        worker_id: str,
        kinds: Sequence[JobKind],
        *,
        limit: int,
        per_tenant: int = 1,
        exclude_tenants: Iterable[str] = (),
    ) -> List[ClaimedJob]:
        """Claim up to ``limit`` due jobs of ``kinds`` whose payload version each kind reads.

        Args:
            worker_id: Identifies the worker (host and process).
            kinds: The kinds this worker runs.
            limit: The most jobs claimed.
            per_tenant: The most jobs of one tenant in this claim.
            exclude_tenants: Tenants to skip this time (the worker's saturated tenants).

        Returns:
            The claimed jobs, highest priority and oldest first.
        """
        ...

    def heartbeat(self, claimed: ClaimedJob, lease_seconds: int) -> HeartbeatResult:
        """Extend the lease by ``lease_seconds`` from now and report ``cancel_requested``."""
        ...

    def complete(
        self, claimed: ClaimedJob, result: Optional[Mapping[str, Any]] = None, result_ref: Optional[str] = None
    ) -> Job:
        """Finish the job as ``succeeded`` with a small result and/or an object-storage reference.

        Raises:
            PayloadTooLargeError: ``result`` is over :data:`MAX_RESULT_BYTES`.
        """
        ...

    def fail(
        self, claimed: ClaimedJob, error: Any, *, retryable: bool = True, backoff: Optional[BackoffPolicy] = None
    ) -> Job:
        """Record a failed attempt: back to ``queued`` with ``retry_at`` set, or ``failed`` for good."""
        ...

    def release(self, claimed: ClaimedJob) -> Job:
        """Hand the job back unrun (shutdown, or a payload it turned out not to read): ``queued``,
        and the attempt is not counted."""
        ...

    def cancelled(self, claimed: ClaimedJob, reason: Optional[str] = None) -> Job:
        """Finish a running job as ``cancelled`` after its handler stopped on ``cancel_requested``,
        or refused to run it (:class:`app.job_handlers.JobCancelledError`).

        Args:
            claimed: The job and the attempt the worker holds.
            reason: Why it was cancelled, kept as ``last_error``; ``None`` leaves ``last_error`` as is.
        """
        ...

    def request_cancel(self, job_id: str, tenant_id: Optional[str] = None) -> Optional[Job]:
        """Cancel a queued job now, or ask a running one to stop. A finished job is returned as is.

        Args:
            job_id: The job.
            tenant_id: When given, only a job of this tenant is touched.

        Returns:
            The job after the change, or ``None`` when there is no such job.
        """
        ...

    def recover_expired_leases(self, limit: int = 500) -> int:
        """Put running jobs whose lease ran out back to ``queued`` (or ``failed``, or ``cancelled``
        when a cancel was asked for). Returns how many it moved."""
        ...

    def get(self, job_id: str) -> Optional[Job]:
        """The job, or ``None``."""
        ...

    def list_jobs(
        self,
        tenant_id: str,
        *,
        limit: int,
        states: Optional[Sequence[JobState]] = None,
        kind: Optional[str] = None,
        before: Optional[Tuple[datetime, str]] = None,
    ) -> List[Job]:
        """One tenant's jobs, newest first (``created_at DESC, id DESC``) — JOB-1.7 (#7905).

        Args:
            tenant_id: The tenant; installation-wide jobs are never listed.
            limit: Most jobs returned (a caller pages by reading ``limit + 1``).
            states: Only jobs in one of these states; ``None`` for every state.
            kind: Only jobs of this kind; ``None`` for every kind.
            before: ``(created_at, id)`` of the last job of the previous page; ``None`` for the
                first page.

        Returns:
            The jobs, newest first.
        """
        ...
