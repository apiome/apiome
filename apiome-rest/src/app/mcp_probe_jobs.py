"""The ``mcp.probe`` job kind: one active MCP probe run, run by the worker (JOB-1.19, #8002).

``POST /v1/mcp/{tenant}/endpoints/{id}/versions/{vid}/probe`` with an active profile used to send
its probes inside the request. A client that went away, or an API process that died, left the
``mcp_probe_runs`` row ``running`` for good, and enough such rows refused every later active probe of
the tenant with ``403`` (#7539). Now the request only decides and records:

1. It passes every safety gate (kill switch, rate and concurrency, consent, isolation) and opens the
   audit row (``running``), exactly as before — a refusal is still answered ``403`` at once.
2. It submits one ``mcp.probe`` job keyed by the run id, waits briefly (the job API's
   submit-and-wait, :func:`app.job_api.respond_after_wait`) and answers ``200`` with the report when
   the run ended in time, else ``202`` with the run id and the job (``GET /v1/jobs/{id}/result``
   gives the report once it ends).
3. A worker runs :func:`run_mcp_probe_job`: it rebuilds the run from its audit row (consent, limits,
   isolation — never a credential), checks the gates again with the worker's settings, builds the
   sandboxed transport with the registered probe runner and runs the probes.

The passive profile sends nothing and reads one stored transcript; it still answers in the request.

**The payload** (version 1)::

    {"tenant_id", "run_id", "endpoint_id", "version_id", "profile"}

**Running twice.** An active probe sends requests to someone's server, so the kind has one attempt
and a run that is no longer ``running`` is never run again: its stored outcome is answered instead.
A run whose worker stopped part-way is closed as ``failed``, not repeated. A ``running`` row older
than :data:`PROBE_RUN_STALE_SECONDS` no longer counts against the tenant's concurrency cap.

**The answer.** The job's result is the response the request used to give (:mod:`app.job_results`):
``200`` with the report and ``run_id``; ``403`` when a gate refused in the worker; ``404`` when the
endpoint or version was deleted; ``502`` when the run failed; ``503`` when the worker has no probe
runner. A report over the row limit is kept in object storage (``result_ref``).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional

from .job_contract import Job, JobKind, JobState
from .job_handlers import ON_LIMIT_FAIL, JobContext, JobHandler, NonRetryableJobError

__all__ = [
    "MCP_PROBE",
    "PROBE_RUN_STALE_SECONDS",
    "PROBE_TIME_LIMIT_SECONDS",
    "ProbeRunnerFactory",
    "cancel_probe",
    "cancel_probe_feature",
    "probe_handlers",
    "probe_payload",
    "probe_runner",
    "register_probe_runner",
    "run_mcp_probe_job",
    "run_queued_probes",
    "submit_probe",
]

log = logging.getLogger(__name__)

#: One active probe run. One attempt: a probe sends requests to a live server and is never repeated.
MCP_PROBE = JobKind("mcp.probe", max_attempts=1, lease_seconds=60)

#: Longest one run may take before the runner stops it (a run's own limits are far smaller).
PROBE_TIME_LIMIT_SECONDS = 300

#: Age after which a ``running`` audit row no longer counts as in flight (#7539): the time limit,
#: plus room for the job to wait in the queue and for a lost lease to be noticed.
PROBE_RUN_STALE_SECONDS = 900

#: Most probe runs one worker runs at once.
MAX_RUNNING = 4

#: What a run cancelled before or while it ran says.
CANCELLED_REASON = "cancelled: the probe run was cancelled before it finished"
#: What a run whose worker stopped part-way says.
INTERRUPTED_REASON = "interrupted: the worker stopped the probe run before it finished"
#: What a run with no probe runner in the worker says.
NO_RUNNER_REASON = (
    "active MCP probing passed all safety gates but the worker has no probe runner configured "
    "(the sandboxed transport is an infrastructure component that is not enabled here)"
)

#: The payload keys a handler cannot run without.
_REQUIRED = ("tenant_id", "run_id", "endpoint_id", "version_id", "profile")

#: The HTTP status a stored run outcome answers with, by the run's status.
_STATUS_HTTP = {"completed": 200, "refused": 403, "failed": 502}

#: Builds the transport for a run, given the endpoint row, the consent and the isolation spec (for
#: stdio). ``None`` (the default) in a deployment with no probe runtime.
ProbeRunnerFactory = Callable[[Dict[str, Any], Any, Optional[Any]], Awaitable[Any]]

_PROBE_RUNNER: Optional[ProbeRunnerFactory] = None

# Test hook: run a submitted probe at once, in the submitting process, as a worker would.
_run_inline = False


def register_probe_runner(factory: Optional[ProbeRunnerFactory]) -> None:
    """Register (or clear, with ``None``) the factory that builds a run's sandboxed transport.

    Whether a deployment can run active probes at all is a property of its infrastructure, not of
    any one request. The API and the worker run one image, so a deployment registers its runner in
    both; with none registered the route answers ``503`` after every safety gate passed.

    Args:
        factory: The factory, or ``None``.
    """
    global _PROBE_RUNNER
    _PROBE_RUNNER = factory


def probe_runner() -> Optional[ProbeRunnerFactory]:
    """The registered probe runner factory, or ``None``."""
    return _PROBE_RUNNER


def probe_payload(
    *, tenant_id: str, run_id: str, endpoint_id: str, version_id: str, profile: str
) -> Dict[str, Any]:
    """The job payload for one opened run (ids only; consent and limits are on the audit row).

    Args:
        tenant_id: The run's tenant.
        run_id: The ``mcp_probe_runs`` row.
        endpoint_id: The endpoint probed.
        version_id: The version snapshot whose surface is probed.
        profile: The active profile id.

    Returns:
        The payload.
    """
    return {
        "tenant_id": str(tenant_id),
        "run_id": str(run_id),
        "endpoint_id": str(endpoint_id),
        "version_id": str(version_id),
        "profile": str(profile),
    }


def submit_probe(payload: Mapping[str, Any]) -> Job:
    """Submit the ``mcp.probe`` job of one opened run (blocking: call it from a worker thread).

    Args:
        payload: From :func:`probe_payload`.

    Returns:
        The job, keyed by the run id so one run is one job.
    """
    from .job_submit import submit_job

    return submit_job(MCP_PROBE, payload, tenant_id=str(payload["tenant_id"]), key=str(payload["run_id"]))


async def run_queued_probes(db: Any = None) -> int:
    """Test hook: claim the queued ``mcp.probe`` jobs and run each here, as a worker would.

    Args:
        db: The handle put on each :class:`JobContext`.

    Returns:
        How many jobs ran.
    """
    from .job_contract import truncate_error
    from .job_submit import job_queue

    queue = job_queue()
    claimed_jobs = await asyncio.to_thread(queue.claim, "inline-mcp-probe", [MCP_PROBE], limit=100, per_tenant=100)
    for claimed in claimed_jobs:
        context = JobContext(
            job_id=claimed.id,
            kind=MCP_PROBE.name,
            tenant_id=claimed.job.tenant_id,
            attempt=claimed.attempt,
            payload=dict(claimed.job.payload or {}),
            db=db,
        )
        try:
            result = await run_mcp_probe_job(context)
        except Exception as exc:  # noqa: BLE001 - recorded as the job's failure, as the runner does
            queue.fail(claimed, truncate_error(exc), retryable=False)
            continue
        queue.complete(claimed, result)
    return len(claimed_jobs)


def cancel_probe(job_id: str, *, db: Any = None) -> Optional[Job]:
    """Cancel a probe run's job, and close the run at once when the job had not started.

    Args:
        job_id: The ``mcp.probe`` job.
        db: The database (the shared handle when ``None``).

    Returns:
        The job after the change, or ``None`` when there is no such job.
    """
    from .database import db as default_db
    from .job_submit import cancel_job

    job = cancel_job(job_id)
    if job is not None and job.state is JobState.CANCELLED:
        run_id = str((job.payload or {}).get("run_id") or "")
        if run_id:
            (db or default_db).fail_mcp_probe_run(run_id, reason=CANCELLED_REASON)
    return job


async def cancel_probe_feature(tenant_slug: str, job_id: str) -> None:
    """``mcp.probe``'s entry in :data:`app.job_routes.FEATURE_CANCEL`.

    Args:
        tenant_slug: The job's tenant (already authorized by the job route).
        job_id: The job.
    """
    _ = tenant_slug
    await asyncio.to_thread(cancel_probe, job_id)


def _answer(tenant_id: str, body: Any, http_status: int) -> Dict[str, Any]:
    """The job's result: the response the route gives (stored in object storage when large)."""
    from .job_results import store_job_result

    return store_job_result(tenant_id, body, http_status=http_status)


def _stored_outcome(tenant_id: str, run: Mapping[str, Any]) -> Dict[str, Any]:
    """The answer of a run that already ended (it is never run twice)."""
    status = str(run.get("status") or "")
    if status == "completed" and isinstance(run.get("report"), Mapping):
        body = dict(run["report"])
        body["run_id"] = str(run["id"])
        return _answer(tenant_id, body, 200)
    reason = run.get("refusal_reason") or status
    return _answer(tenant_id, {"detail": f"probe run {status}: {reason}", "run_id": str(run["id"])},
                   _STATUS_HTTP.get(status, 409))


def _close(
    db: Any, tenant_id: str, run_id: str, reason: str, http_status: int, *, refuse: bool = False
) -> Dict[str, Any]:
    """Close a run as ``failed`` (or ``refused``) and build the matching answer."""
    if refuse:
        db.refuse_mcp_probe_run(run_id, reason=reason)
    else:
        db.fail_mcp_probe_run(run_id, reason=reason[:500])
    return _answer(tenant_id, {"detail": reason, "run_id": run_id}, http_status)


def _rebuild(run: Mapping[str, Any]) -> tuple:
    """The consent, limits and isolation the request recorded on the audit row.

    Args:
        run: The ``mcp_probe_runs`` row.

    Returns:
        ``(ConsentRecord, ProbeLimits, IsolationSpec | None)``.
    """
    from .mcp_probe import ConsentRecord, IsolationSpec, ProbeLimits

    consent = ConsentRecord(**dict(run.get("consent") or {}))
    limits = ProbeLimits(**dict(run.get("limits") or {}))
    isolation_row = run.get("isolation")
    isolation = None
    if isinstance(isolation_row, Mapping):
        fields = dict(isolation_row)
        fields["egress_allowlist"] = tuple(fields.get("egress_allowlist") or ())
        isolation = IsolationSpec(**fields)
    return consent, limits, isolation


def _governor() -> Any:
    """The governor policy from the worker's settings (an operator may flip the kill switch)."""
    from .config import settings
    from .mcp_probe import GovernorPolicy

    return GovernorPolicy(
        enabled=bool(settings.mcp_probe_enabled),
        max_concurrent_per_tenant=int(settings.mcp_probe_max_concurrent_per_tenant),
        max_runs_per_hour_per_tenant=int(settings.mcp_probe_max_runs_per_hour_per_tenant),
    )


def _usage_without_this_run(db: Any, tenant_id: str) -> Any:
    """The tenant's usage, less this run (it is counted from the moment the request opened it)."""
    from .mcp_probe import TenantUsage

    row = db.get_mcp_probe_tenant_usage(tenant_id, running_stale_seconds=PROBE_RUN_STALE_SECONDS)
    return TenantUsage(
        active_runs=max(0, int(row["active_runs"]) - 1),
        runs_last_hour=max(0, int(row["runs_last_hour"]) - 1),
    )


async def run_mcp_probe_job(context: JobContext) -> Dict[str, Any]:
    """Run one opened active probe run to its end (an ``async`` handler).

    Args:
        context: The job; ``context.payload`` is :func:`probe_payload`'s.

    Returns:
        The route's answer (see the module docstring).

    Raises:
        NonRetryableJobError: The payload is missing a field it cannot run without.
        asyncio.CancelledError: The runner stopped the job; the run is closed first.
    """
    from .database import db as default_db
    from .mcp_discovery_engine import reconstruct_surface
    from .mcp_probe import (
        ConsentError,
        IsolationError,
        KillSwitchError,
        RateLimitError,
        run_active_probes,
    )

    payload = context.payload or {}
    missing = [name for name in _REQUIRED if not payload.get(name)]
    if missing:
        raise NonRetryableJobError(f"mcp.probe payload is missing {', '.join(missing)}")
    db = context.db or default_db
    tenant_id, run_id = str(payload["tenant_id"]), str(payload["run_id"])
    endpoint_id, version_id = str(payload["endpoint_id"]), str(payload["version_id"])

    run = await asyncio.to_thread(db.get_mcp_probe_run, run_id)
    if run is None:
        return _answer(tenant_id, {"detail": "probe run not found", "run_id": run_id}, 404)
    if str(run.get("status")) != "running":
        return _stored_outcome(tenant_id, run)
    if context.cancel_requested:
        return await asyncio.to_thread(_close, db, tenant_id, run_id, CANCELLED_REASON, 409)
    runner = probe_runner()
    if runner is None:
        return await asyncio.to_thread(_close, db, tenant_id, run_id, NO_RUNNER_REASON, 503)
    endpoint = await asyncio.to_thread(db.get_mcp_endpoint, tenant_id, endpoint_id)
    version = await asyncio.to_thread(db.get_mcp_endpoint_version, endpoint_id, version_id) if endpoint else None
    if endpoint is None or version is None:
        return await asyncio.to_thread(
            _close, db, tenant_id, run_id, "the endpoint or version was deleted before the run started", 404
        )
    items = await asyncio.to_thread(db.get_mcp_capability_items, version_id)
    surface = reconstruct_surface(version, items)
    consent, limits, isolation = _rebuild(run)
    usage = await asyncio.to_thread(_usage_without_this_run, db, tenant_id)

    try:
        transport = await runner(endpoint, consent, isolation)
        report = await run_active_probes(
            surface,
            transport,
            profile=str(payload["profile"]),
            consent=consent,
            policy=_governor(),
            usage=usage,
            limits=limits,
            isolation=isolation,
            probe_run_id=run_id,
        )
    except (KillSwitchError, RateLimitError, ConsentError, IsolationError) as exc:
        # A gate the engine re-checks with the worker's settings refused; record it.
        return await asyncio.to_thread(_close, db, tenant_id, run_id, str(exc), 403, refuse=True)
    except asyncio.CancelledError:
        # Synchronous on purpose: the task is being cancelled, so nothing more is awaited.
        db.fail_mcp_probe_run(run_id, reason=CANCELLED_REASON if context.cancel_requested else INTERRUPTED_REASON)
        raise
    except Exception as exc:  # noqa: BLE001 - audit any failure, then answer it
        log.warning("mcp.probe run %s failed: %s", run_id, exc)
        return await asyncio.to_thread(_close, db, tenant_id, run_id, f"probe run failed: {exc}", 502)

    await asyncio.to_thread(
        db.complete_mcp_probe_run,
        run_id,
        report=report.as_dict(),
        requests_sent=report.requests_sent,
        observed_count=report.classification_counts.get("observed", 0),
        exploited_count=report.exploited_count,
        report_fingerprint=report.report_fingerprint,
    )
    body = report.as_dict()
    body["run_id"] = run_id
    return _answer(tenant_id, body, 200)


def probe_handlers() -> List[JobHandler]:
    """The probe family's handlers, for :func:`app.job_handlers.default_registry`.

    Returns:
        ``mcp.probe`` on the worker's event loop, at most :data:`MAX_RUNNING` per worker, stopped
        and failed at :data:`PROBE_TIME_LIMIT_SECONDS`.
    """
    return [
        JobHandler(
            MCP_PROBE,
            run_mcp_probe_job,
            time_limit_seconds=float(PROBE_TIME_LIMIT_SECONDS),
            on_limit=ON_LIMIT_FAIL,
            max_running=MAX_RUNNING,
        )
    ]
