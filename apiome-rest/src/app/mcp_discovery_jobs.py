"""The ``mcp.discovery`` job kind: one MCP endpoint discovery, run by the worker (JOB-1.19, #8002).

``POST /v1/mcp/{tenant}/endpoints/{id}/discover`` used to start the discovery as an ``asyncio`` task
of the API process, and the re-discovery sweep ran its due endpoints inside a worker loop. A deploy,
a crash or a cancelled task left the ``mcp_discovery_jobs`` row ``queued`` or ``running`` for good,
and since a new discover coalesces onto an active row, the endpoint was never discovered again
(#7539). Now every discovery — manual, sweep and registry — is a job of the shared queue:

* :func:`submit_discovery` writes (or coalesces onto) the ``mcp_discovery_jobs`` row, as before, and
  submits one ``mcp.discovery`` job keyed by the row's id. The row stays the endpoint's discovery
  history and what ``GET …/discover/{job_id}`` reads ("wrap", see the admin background-jobs page).
* A worker runs :func:`run_mcp_discovery_job`: the same discovery → diff → version pipeline
  (:func:`app.mcp_discovery_engine.run_discovery_job`), bounded by
  ``APIOME_MCP_DISCOVERY_ENDPOINT_TIMEOUT``.
* The runner's lease, heartbeat and reclaim decide who runs a row. A worker that dies mid-run loses
  its lease and the job's next attempt takes the row up again (``resume``). A job that ended without
  closing its row (its last attempt lost, or stopped at its time limit) leaves an *orphan*; the
  next submit for the endpoint closes it as ``worker_lost`` and starts a fresh row, so an endpoint
  is never blocked.

**The payload** (version 1) — ids only::

    {"tenant_id", "endpoint_id", "discovery_job_id", "trigger"}

**Running twice.** A row already ``completed`` or ``failed`` is not run again. A row whose run
already recorded a version (``discovery_job_id`` on the endpoint's newest version) is closed from
that version without connecting again, so a retried job never writes a second version and never
sends the ``mcp.version.created`` webhooks twice.

**Cancel.** ``POST /v1/jobs/{id}/cancel``: a queued discovery is closed at once (``failed``,
``cancelled``); a running one is stopped and closed the same way. Deleting an endpoint cancels its
discovery's job too (:func:`cancel_deleted_discoveries`).

**The result.** ``{"discovery_job_id", "endpoint_id", "state", …}`` plus the row's own result
(``version_id``, ``changed``, ``counts`` or ``error``) — small; the version itself is in the catalog.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional

from .job_contract import PRIORITY_BACKGROUND, TERMINAL_STATES, Job, JobKind, JobState
from .job_handlers import ON_LIMIT_FAIL, JobContext, JobHandler, NonRetryableJobError

__all__ = [
    "CANCELLED_ERROR",
    "DiscoverySubmission",
    "ENDPOINT_GONE_ERROR",
    "MCP_DISCOVERY",
    "WORKER_LOST_ERROR",
    "cancel_deleted_discoveries",
    "cancel_discovery",
    "cancel_discovery_feature",
    "discovery_handlers",
    "discovery_payload",
    "run_mcp_discovery_job",
    "run_queued_discoveries",
    "submit_discovery",
    "submit_discovery_async",
]

log = logging.getLogger(__name__)

#: One endpoint discovery. Three attempts: a worker lost mid-run is taken up again; discovery only
#: reads from the server, so running it again is safe.
MCP_DISCOVERY = JobKind("mcp.discovery", max_attempts=3, lease_seconds=60)

#: Seconds the job's time limit leaves above the pipeline's own timeout, so the pipeline records
#: its ``budget_exceeded`` failure before the runner stops it.
TIME_LIMIT_MARGIN_SECONDS = 60

#: The error code and message of a row closed because its job ended without finishing it.
WORKER_LOST_CODE = "worker_lost"
WORKER_LOST_ERROR = "the job running this discovery ended without finishing it (worker lost or time limit)"
#: The error code and message of a cancelled discovery.
CANCELLED_CODE = "cancelled"
CANCELLED_ERROR = "the discovery was cancelled before it finished"
#: The error code and message of a discovery whose endpoint was deleted while it was queued.
ENDPOINT_GONE_CODE = "endpoint_deleted"
ENDPOINT_GONE_ERROR = "the endpoint was deleted before the discovery ran"

#: Row states a discovery never leaves.
_FINISHED_ROW_STATES = frozenset({"completed", "failed"})

#: The payload keys a handler cannot run without.
_REQUIRED = ("tenant_id", "endpoint_id", "discovery_job_id")

# Test hook: run a submitted discovery at once, in the submitting process, as a worker would.
# Route tests turn it on; with it off a submitted job waits in the queue.
_run_inline = False


@dataclass(frozen=True)
class DiscoverySubmission:
    """What a discovery submit gave.

    Attributes:
        row: The ``mcp_discovery_jobs`` row (fresh, or the active one it coalesced onto).
        deduplicated: ``True`` when an already-active row was returned.
        job: The ``mcp.discovery`` job that runs the row.
    """

    row: Dict[str, Any]
    deduplicated: bool
    job: Job


def _engine() -> Any:
    """The discovery engine module (imported late: it pulls in the MCP client)."""
    from . import mcp_discovery_engine

    return mcp_discovery_engine


def discovery_payload(row: Mapping[str, Any]) -> Dict[str, Any]:
    """The job payload for one ``mcp_discovery_jobs`` row.

    Args:
        row: The row.

    Returns:
        ``{"tenant_id", "endpoint_id", "discovery_job_id", "trigger"}``.
    """
    return {
        "tenant_id": str(row["tenant_id"]),
        "endpoint_id": str(row["endpoint_id"]),
        "discovery_job_id": str(row["id"]),
        "trigger": str(row.get("trigger") or "manual"),
    }


def _close_row(discovery_job_id: str, code: str, message: str) -> Optional[Dict[str, Any]]:
    """Close a discovery row as ``failed`` with a stable error code.

    Args:
        discovery_job_id: The row.
        code: The error code (``worker_lost``, ``cancelled``, ``endpoint_deleted``).
        message: What happened, for people.

    Returns:
        The row after the change, or ``None`` when there is no such row.
    """
    return _engine().db.finish_mcp_discovery_job(
        discovery_job_id,
        "failed",
        result={"error": {"code": code, "message": message}},
        error=f"{code}: {message}",
    )


def submit_discovery(
    tenant_id: str,
    endpoint: Mapping[str, Any],
    *,
    trigger: str = "manual",
    sweep_run_id: Optional[str] = None,
) -> DiscoverySubmission:
    """Queue a discovery of one endpoint (blocking: call it from a worker thread).

    Writes the row with :meth:`Database.enqueue_mcp_discovery_job` (which coalesces onto an active
    row) and submits its ``mcp.discovery`` job, keyed by the row id so one row is one job. When the
    active row's job has already ended, the row is an orphan its job left behind (#7539): it is
    closed as ``worker_lost`` and a fresh row is queued in its place.

    Args:
        tenant_id: The endpoint's tenant.
        endpoint: The tenant-validated ``mcp_endpoints`` row.
        trigger: ``manual``, ``sweep`` or ``registry``; recorded on the row. Sweep and registry
            jobs take background priority.
        sweep_run_id: The sweep tick creating the row, or ``None``.

    Returns:
        The :class:`DiscoverySubmission`.
    """
    from .job_submit import submit_job

    db = _engine().db
    endpoint_id = str(endpoint["id"])
    priority = None if trigger == "manual" else PRIORITY_BACKGROUND
    submission: Optional[DiscoverySubmission] = None
    # Twice at most: a second orphan right after the first was closed is not possible (the
    # advisory-locked enqueue then inserts a fresh row).
    for _ in range(2):
        if sweep_run_id is None:
            enqueued = db.enqueue_mcp_discovery_job(endpoint_id, tenant_id, trigger)
        else:
            enqueued = db.enqueue_mcp_discovery_job(endpoint_id, tenant_id, trigger, sweep_run_id=sweep_run_id)
        row = dict(enqueued["job"])
        job = submit_job(
            MCP_DISCOVERY, discovery_payload(row), tenant_id=str(tenant_id), key=str(row["id"]), priority=priority
        )
        submission = DiscoverySubmission(row=row, deduplicated=bool(enqueued["deduplicated"]), job=job)
        if not submission.deduplicated or job.state not in TERMINAL_STATES:
            return submission
        log.warning(
            "mcp discovery row %s outlived its job %s (%s); closing it as %s",
            row["id"],
            job.id,
            job.state.value,
            WORKER_LOST_CODE,
        )
        _close_row(str(row["id"]), WORKER_LOST_CODE, WORKER_LOST_ERROR)
    assert submission is not None
    return submission


async def submit_discovery_async(
    tenant_id: str,
    endpoint: Mapping[str, Any],
    *,
    trigger: str = "manual",
    sweep_run_id: Optional[str] = None,
) -> DiscoverySubmission:
    """:func:`submit_discovery` off the event loop (for a route).

    Args:
        tenant_id: The endpoint's tenant.
        endpoint: The tenant-validated endpoint row.
        trigger: ``manual``, ``sweep`` or ``registry``.
        sweep_run_id: The sweep tick, or ``None``.

    Returns:
        The :class:`DiscoverySubmission`.
    """
    submission = await asyncio.to_thread(
        submit_discovery, tenant_id, endpoint, trigger=trigger, sweep_run_id=sweep_run_id
    )
    if _run_inline and submission.job.state is JobState.QUEUED:
        await run_queued_discoveries()
    return submission


async def run_queued_discoveries(db: Any = None) -> int:
    """Test hook: claim the queued ``mcp.discovery`` jobs and run each here, as a worker would.

    Args:
        db: The handle put on each :class:`JobContext`.

    Returns:
        How many jobs ran.
    """
    from .job_contract import truncate_error
    from .job_submit import job_queue

    queue = job_queue()
    claimed_jobs = await asyncio.to_thread(
        queue.claim, "inline-mcp-discovery", [MCP_DISCOVERY], limit=100, per_tenant=100
    )
    for claimed in claimed_jobs:
        context = JobContext(
            job_id=claimed.id,
            kind=MCP_DISCOVERY.name,
            tenant_id=claimed.job.tenant_id,
            attempt=claimed.attempt,
            payload=dict(claimed.job.payload or {}),
            db=db,
        )
        try:
            result = await run_mcp_discovery_job(context)
        except Exception as exc:  # noqa: BLE001 - recorded as the job's failure, as the runner does
            queue.fail(claimed, truncate_error(exc), retryable=False)
            continue
        queue.complete(claimed, result)
    return len(claimed_jobs)


def cancel_discovery(job_id: str) -> Optional[Job]:
    """Cancel a discovery's job, and close its row at once when the job had not started.

    A queued job is cancelled by the queue and never reaches a handler, so its row is closed here.
    A running one is stopped by the runner; its handler closes the row.

    Args:
        job_id: The ``mcp.discovery`` job.

    Returns:
        The job after the change, or ``None`` when there is no such job.
    """
    from .job_submit import cancel_job

    job = cancel_job(job_id)
    if job is not None and job.state is JobState.CANCELLED:
        payload = job.payload or {}
        row_id = str(payload.get("discovery_job_id") or "")
        if row_id:
            _close_row_if_active(str(payload.get("tenant_id") or ""), row_id, CANCELLED_CODE, CANCELLED_ERROR)
    return job


def cancel_deleted_discoveries(rows: List[Mapping[str, Any]]) -> None:
    """Cancel the jobs of discovery rows that went with their deleted endpoint (#7552).

    A queued job never runs; a running one is asked to stop. The rows are gone, so there is
    nothing to close. Submitting under the row's key returns its existing job; for a row whose
    job was not submitted yet, it takes the key, so the late submit finds it already cancelled.

    Args:
        rows: The deleted ``mcp_discovery_jobs`` rows that were still queued or running.
    """
    from .job_submit import cancel_job, submit_job

    for row in rows:
        job = submit_job(
            MCP_DISCOVERY, discovery_payload(row), tenant_id=str(row["tenant_id"]), key=str(row["id"])
        )
        cancel_job(job.id)


def _close_row_if_active(tenant_id: str, row_id: str, code: str, message: str) -> None:
    """Close a discovery row unless it already finished.

    Args:
        tenant_id: The row's tenant.
        row_id: The row.
        code: The error code.
        message: What happened.
    """
    row = _engine().db.get_mcp_discovery_job(tenant_id, row_id) if tenant_id else None
    if row is not None and str(row.get("state")) not in _FINISHED_ROW_STATES:
        _close_row(row_id, code, message)


async def cancel_discovery_feature(tenant_slug: str, job_id: str) -> None:
    """``mcp.discovery``'s entry in :data:`app.job_routes.FEATURE_CANCEL`.

    Args:
        tenant_slug: The job's tenant (already authorized by the job route).
        job_id: The job.
    """
    _ = tenant_slug
    await asyncio.to_thread(cancel_discovery, job_id)


def _result(row: Optional[Mapping[str, Any]], payload: Mapping[str, Any], **flags: bool) -> Dict[str, Any]:
    """The job result: the row's identity and state, its own small result, and any flags."""
    stored = (row or {}).get("result")
    return {
        "discovery_job_id": str(payload.get("discovery_job_id")),
        "endpoint_id": str(payload.get("endpoint_id")),
        "state": (row or {}).get("state"),
        **(dict(stored) if isinstance(stored, Mapping) else {}),
        **{name: True for name, value in flags.items() if value},
    }


def _finish_from_recorded_version(db: Any, row_id: str, version: Mapping[str, Any]) -> Dict[str, Any]:
    """Close a row whose earlier attempt already recorded its version (no second connect).

    Args:
        db: The database.
        row_id: The discovery row.
        version: The endpoint's newest version, whose ``discovery_job_id`` is ``row_id``.

    Returns:
        The row after the change.
    """
    result = {
        "version_id": str(version["id"]),
        "version_seq": int(version["version_seq"]),
        "version_tag": version.get("version_tag"),
        "changed": True,
        "fingerprint": version.get("surface_fingerprint"),
        "recovered": True,
    }
    return db.finish_mcp_discovery_job(row_id, "completed", result=result) or {}


async def run_mcp_discovery_job(context: JobContext) -> Dict[str, Any]:
    """Run one discovery to its end (an ``async`` handler).

    Args:
        context: The job; ``context.payload`` is the payload in the module docstring.

    Returns:
        The job result (see the module docstring).

    Raises:
        NonRetryableJobError: The payload is missing a field it cannot run without.
        asyncio.CancelledError: The runner stopped the job (cancel, time limit, shutdown). A
            cancel closes the row first; otherwise the row stays ``running`` for the next attempt.
    """
    from .config import settings

    engine = _engine()
    db = engine.db
    payload = context.payload or {}
    missing = [name for name in _REQUIRED if not payload.get(name)]
    if missing:
        raise NonRetryableJobError(f"mcp.discovery payload is missing {', '.join(missing)}")
    tenant_id = str(payload["tenant_id"])
    endpoint_id = str(payload["endpoint_id"])
    row_id = str(payload["discovery_job_id"])

    row = await asyncio.to_thread(db.get_mcp_discovery_job, tenant_id, row_id)
    if row is None:
        return _result(None, payload, skipped=True)
    if str(row.get("state")) in _FINISHED_ROW_STATES:
        # An earlier attempt finished it, or it was closed as an orphan or cancelled.
        return _result(row, payload, skipped=True)
    if context.cancel_requested:
        return _result(await asyncio.to_thread(_close_row, row_id, CANCELLED_CODE, CANCELLED_ERROR), payload)

    endpoint = await asyncio.to_thread(db.get_mcp_endpoint, tenant_id, endpoint_id)
    if endpoint is None:
        return _result(await asyncio.to_thread(_close_row, row_id, ENDPOINT_GONE_CODE, ENDPOINT_GONE_ERROR), payload)

    latest = await asyncio.to_thread(db.get_latest_mcp_endpoint_version, endpoint_id)
    if latest is not None and str(latest.get("discovery_job_id") or "") == row_id:
        # An earlier attempt stored this run's version, then stopped before closing the row.
        recovered = await asyncio.to_thread(_finish_from_recorded_version, db, row_id, latest)
        return _result(recovered, payload, resumed=True)

    try:
        await engine.run_discovery_job(
            row_id,
            dict(endpoint),
            timeout_seconds=float(settings.mcp_discovery_endpoint_timeout_seconds),
            resume=True,
        )
    except asyncio.CancelledError:
        if context.cancel_requested:
            # Synchronous on purpose: the task is being cancelled, so nothing more is awaited.
            _close_row(row_id, CANCELLED_CODE, CANCELLED_ERROR)
        raise
    row = await asyncio.to_thread(db.get_mcp_discovery_job, tenant_id, row_id)
    return _result(row, payload, resumed=context.attempt > 1)


def discovery_handlers() -> List[JobHandler]:
    """The discovery family's handlers, for :func:`app.job_handlers.default_registry`.

    Returns:
        ``mcp.discovery`` on the worker's event loop, at most ``APIOME_MCP_DISCOVERY_MAX_CONCURRENCY``
        per worker (the sweep's old per-tick cap), stopped and failed at
        ``APIOME_MCP_DISCOVERY_ENDPOINT_TIMEOUT`` plus :data:`TIME_LIMIT_MARGIN_SECONDS`.
    """
    from .config import settings

    timeout = max(1, int(settings.mcp_discovery_endpoint_timeout_seconds))
    return [
        JobHandler(
            MCP_DISCOVERY,
            run_mcp_discovery_job,
            time_limit_seconds=float(timeout + TIME_LIMIT_MARGIN_SECONDS),
            on_limit=ON_LIMIT_FAIL,
            max_running=max(1, int(settings.mcp_discovery_max_concurrency)),
        )
    ]
