"""The ``export.run`` job kind: an export job, run by the worker (JOB-1.14, #7997).

``POST /v1/export/{tenant}/jobs`` (and the MCP export tool and the auto-export sweep, through
:func:`app.export_job_engine.schedule_export_job`) no longer run the export in the API process.
They validate the request, enqueue one ``export.run`` job and answer; the worker runs
:func:`run_export_job_process` in a child process of its own, so:

* loading the source, the fidelity walk, emitting, validating and packaging never run on the
  API's event loop, and one large export cannot stall the worker's other jobs;
* a worker runs at most ``APIOME_EXPORT_MAX_CONCURRENT_WORKERS`` exports at once, and the pool's
  per-tenant share applies;
* the API keeps no export record or artifact in memory (#7547): the poll payload lives in
  ``apiome.async_job``, the artifact in the export artifact store (object storage past the
  database threshold, with its retention), and the job's ``result_ref`` names it.

**The payload** (version 1) — ids and options; a large request (inline overlays) by reference::

    {"tenant_slug", "tenant_id", "request" | "request_document": {"tenant_id", "sha256",
     "size_bytes"}, "correlation_id", "principal", "created_at"}

``principal`` is the submitter's identity without credentials
(:func:`app.export_job_engine.job_principal`), so the job's ``delivery_profiles`` deliver, and are
audited, as them.

**Running twice.** The export job id *is* the queue job id, and the shared poll payload records
how far the job got. A second run (the worker stopped mid-job and the job was handed back, or a
retry) is safe:

* a job already ``completed`` is not emitted again; only its deliveries that have no attempt yet
  are made — a delivery is never repeated;
* a job already ``failed`` or ``canceled`` does nothing;
* a job left ``running`` is run again from the start: the artifact is stored under the job id
  (an upsert, not a second object), the export history row is written once per job, and
  deliveries start only after the job completed.

So the kind allows a second attempt: a crashed worker costs one re-run, not a failed export.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, Mapping, Optional

from .config import settings
from .job_contract import JobKind
from .job_handlers import ON_LIMIT_FAIL, JobHandler

__all__ = ["EXPORT_RUN", "export_handlers", "export_time_limit_seconds", "run_export_job_process"]

#: An export job: single target, multi-target or batch. Two attempts: see *Running twice* above.
EXPORT_RUN = JobKind("export.run", max_attempts=2)

#: Time the worker allows past ``APIOME_EXPORT_JOB_TIMEOUT_SECONDS`` before it stops the child:
#: the job's deliveries run after the export's own clock has stopped, and the export fails itself
#: with ``EXPORT_JOB_TIMED_OUT`` at its cap, so this is only the backstop for a stuck child.
DELIVERY_GRACE_SECONDS = 600


def export_time_limit_seconds() -> Optional[float]:
    """The worker's time limit for one ``export.run`` job.

    Returns:
        ``APIOME_EXPORT_JOB_TIMEOUT_SECONDS`` plus :data:`DELIVERY_GRACE_SECONDS`, or ``None``
        (no limit) when the export timeout is off.
    """
    seconds = int(settings.export_job_timeout_seconds)
    return float(seconds + DELIVERY_GRACE_SECONDS) if seconds > 0 else None


def run_export_job_process(payload: Mapping[str, Any], info: Mapping[str, Any]) -> Dict[str, Any]:
    """Run one export job to its end (a ``process`` handler).

    Args:
        payload: The job's payload (see the module docstring).
        info: The job's identity; ``info["job_id"]`` is the export job id callers poll.

    Returns:
        ``{"state": <the export's final state>}``, plus ``"result_ref"`` naming the stored
        artifact of a completed real export (the runner records it as the job's ``result_ref``) and
        ``"replayed": True`` when the job had already ended and nothing was emitted. An export that
        fails (a source that does not load, a blocked delivery) is a job that *succeeded* in
        finding that out: the failure is in the poll payload, for the caller.
    """
    from .export_job_engine import run_export_job

    return asyncio.run(run_export_job(str(info["job_id"]), dict(payload)))


def export_handlers() -> list[JobHandler]:
    """The export family's handlers, for :func:`app.job_handlers.default_registry`.

    Returns:
        ``export.run`` in a child process, at most ``APIOME_EXPORT_MAX_CONCURRENT_WORKERS`` at once
        per worker, stopped and failed at :func:`export_time_limit_seconds`.
    """
    return [
        JobHandler(
            EXPORT_RUN,
            "app.export_jobs:run_export_job_process",
            time_limit_seconds=export_time_limit_seconds(),
            on_limit=ON_LIMIT_FAIL,
            max_running=int(settings.export_max_concurrent_workers),
        )
    ]
