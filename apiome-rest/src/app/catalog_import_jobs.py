"""The ``import.catalog`` job kind: the synchronous catalog imports, run by the worker (JOB-1.13, #7996).

Seven callers import one document onto a catalog item and read the outcome in the same call:

* catalog re-upload (:mod:`app.catalog_upload_reconcile`);
* catalog refresh — the dry run of a discovered document (:mod:`app.catalog_refresh`) and the
  import of a changed one (:mod:`app.catalog_refresh_apply`);
* catalog connector sync (:mod:`app.catalog_connector_sync`);
* catalog migration from Backstage (:mod:`app.catalog_migration_store`);
* OpenAPI upgrade, overlay and lint-fix versions (:mod:`app.openapi_version_import`);
* schema registry registrations (:mod:`app.schema_registry_service`).

They used to run the import pipeline on a private event loop of their own thread, in whatever
process called them — the API's, for a route. Now each calls :func:`run_catalog_import`, which:

1. stashes the document in object storage (:func:`app.job_submit.stash_job_document`);
2. submits one ``import.catalog`` job (:func:`app.job_submit.submit_job`) — the same queue, job
   resource (``GET /v1/jobs/{id}``) and cancel as ``import.spec``;
3. waits for the worker to finish it, at most ``CATALOG_IMPORT_WAIT_SECONDS``, and hands back the
   import's final status, as the pipeline did. A job that failed, was cancelled or did not finish
   in time comes back as a ``failed`` (or ``canceled``) status, so every caller's own failure
   handling applies unchanged.

The worker runs :func:`run_catalog_import_job` in a child process of its own, at most
``CATALOG_IMPORT_MAX_CONCURRENT_WORKERS`` at once, stopped and failed at
``CATALOG_IMPORT_TIME_LIMIT_SECONDS``.

**The payload** (version 1)::

    {"adapter_key", "document": {"tenant_id", "sha256", "size_bytes"}, "pipeline": {…the
     pipeline payload without document_base64…}, "artifacts": bool}

**The result** is ``{"status": <SpecImportJobStatus>}``, plus ``"model"`` and ``"fingerprint"``
when ``artifacts`` was asked for (the refresh dry run). A result over the row limit
(:data:`~app.job_contract.MAX_RESULT_BYTES`) is stored in object storage and the job keeps its
``result_ref`` (:func:`app.job_submit.stash_job_result`).

**Running twice.** The kind has one attempt. An import writes a project, a version and its
reports as it goes; a worker stopped mid-import fails the job (the stuck-job rule) instead of
running the import again, and the caller sees the failure and may submit again. Each caller
already refuses a second write of the same version label, so a submit repeated by the caller does
not duplicate a version either.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import time
from typing import Any, Dict, List, Mapping, Optional

from .config import settings
from .job_contract import (
    MAX_RESULT_BYTES,
    TERMINAL_STATES,
    Job,
    JobKind,
    JobState,
    PayloadTooLargeError,
    encode_bounded,
)
from .job_handlers import ON_LIMIT_FAIL, RESULT_REF_KEY, JobHandler, NonRetryableJobError, job_outcome

__all__ = [
    "IMPORT_CATALOG",
    "PLATFORM_DOCUMENT_OWNER",
    "catalog_import_handlers",
    "run_catalog_import",
    "run_catalog_import_job",
]

log = logging.getLogger(__name__)

#: A catalog import. One attempt: see *Running twice* above.
IMPORT_CATALOG = JobKind("import.catalog", max_attempts=1)

#: The document store segment a document of no tenant is filed under (the refresh dry run of a
#: check that names no tenant).
PLATFORM_DOCUMENT_OWNER = "platform"

#: Payload blocks whose import always lands in the API Library, OpenAPI included (the pipeline
#: re-routes them, :func:`app.import_routing.force_catalog_routing`).
_LIBRARY_ONLY_SOURCES = ("connector_source", "refresh_source", "migration_source")

#: Pauses between reads of the job row while a caller waits: quick at first, then every second.
_WAIT_STEPS = (0.05, 0.1, 0.2, 0.5, 1.0)

#: Test hook (``tests/conftest.py``): play the worker in the calling thread — claim the submitted
#: job and run the same handler body, minus the child process. Never set in production.
_run_inline = False


# -------------------------------------------------------------------------------------------------
# The worker side
# -------------------------------------------------------------------------------------------------


def _bounded_result(result: Dict[str, Any], owner: str, state: str) -> Dict[str, Any]:
    """The handler's result, or a reference to it in object storage when it is over the row limit.

    Args:
        result: The full result.
        owner: The document store segment to file a large result under.
        state: The import's final state, kept in the row beside the reference.

    Returns:
        ``result`` itself, or ``{"state", "result_ref"}``.
    """
    try:
        encode_bounded(result, MAX_RESULT_BYTES, "result")
        return result
    except PayloadTooLargeError:
        pass
    from .job_submit import stash_job_result

    return {"state": state, RESULT_REF_KEY: stash_job_result(owner, result)}


def run_catalog_import_job(payload: Mapping[str, Any], info: Mapping[str, Any]) -> Dict[str, Any]:
    """Run one catalog import to its end (a ``process`` handler).

    Args:
        payload: The job's payload (see the module docstring).
        info: The job's identity (``job_id``, ``tenant_id``, …).

    Returns:
        ``{"status": …}`` (plus ``"model"`` and ``"fingerprint"`` for a dry run with artifacts), or
        ``{"state", "result_ref"}`` when that is over the row limit. An import that fails (a
        document that does not parse, a refused target) is a job that *succeeded* in finding that
        out: the failure is in the status, for the caller.

    Raises:
        NonRetryableJobError: No importer has the payload's key, or the document is gone.
    """
    from .import_source import get_import_source
    from .import_source_pipeline import ImportRunArtifacts, run_adapter_import_job
    from .job_submit import JobDocumentMissingError, load_job_document

    adapter_key = str(payload.get("adapter_key") or "")
    adapter = get_import_source(adapter_key)
    if adapter is None:
        raise NonRetryableJobError(f"no importer is registered for {adapter_key!r}")
    try:
        raw = load_job_document(payload.get("document") or {})
    except JobDocumentMissingError as exc:
        raise NonRetryableJobError(str(exc)) from exc
    pipeline = dict(payload.get("pipeline") or {})
    pipeline["document_base64"] = base64.standard_b64encode(raw).decode("ascii")
    artifacts = ImportRunArtifacts() if payload.get("artifacts") else None
    if artifacts is None:
        final = asyncio.run(run_adapter_import_job(adapter, pipeline))
    else:
        final = asyncio.run(run_adapter_import_job(adapter, pipeline, artifacts=artifacts))
    result: Dict[str, Any] = {"status": final.model_dump(mode="json")}
    if artifacts is not None:
        result["model"] = artifacts.model.model_dump(mode="json") if artifacts.model is not None else None
        result["fingerprint"] = artifacts.fingerprint
    owner = str((payload.get("document") or {}).get("tenant_id") or PLATFORM_DOCUMENT_OWNER)
    return _bounded_result(result, owner, final.state)


def catalog_import_handlers() -> List[JobHandler]:
    """The catalog import handler, for :func:`app.job_handlers.default_registry`.

    Returns:
        ``import.catalog`` in a child process, at most ``CATALOG_IMPORT_MAX_CONCURRENT_WORKERS`` at
        once per worker, stopped and failed at ``CATALOG_IMPORT_TIME_LIMIT_SECONDS`` (``0``: no
        limit).
    """
    limit = float(settings.catalog_import_time_limit_seconds)
    return [
        JobHandler(
            IMPORT_CATALOG,
            "app.catalog_import_jobs:run_catalog_import_job",
            time_limit_seconds=limit if limit > 0 else None,
            on_limit=ON_LIMIT_FAIL,
            max_running=int(settings.catalog_import_max_concurrent_workers),
        )
    ]


# -------------------------------------------------------------------------------------------------
# The caller side
# -------------------------------------------------------------------------------------------------


def _failed(job_id: str, message: str, *, state: str = "failed") -> Any:
    """A final import status for a job that produced none (it failed, was cancelled or timed out).

    Args:
        job_id: The import's job id (the pipeline's ``rest_job_id``, or the queue job's).
        message: Why, in a sentence.
        state: ``failed`` or ``canceled``.

    Returns:
        A :class:`~app.models.SpecImportJobStatus` carrying an ``INTERNAL_WORKER_FAULT`` error.
    """
    from .intake_error_taxonomy import descriptor_for
    from .models import SpecImportJobError, SpecImportJobStatus

    descriptor = descriptor_for("INTERNAL_WORKER_FAULT")
    assert descriptor is not None  # a registered taxonomy code
    error = SpecImportJobError(
        code=descriptor.code,
        category=descriptor.category.value,
        message=message,
        remediation=descriptor.remediation,
        retriable=descriptor.retriable,
        correlation_id=job_id or None,
    )
    return SpecImportJobStatus(job_id=job_id or "catalog-import", state=state, percent=100, error=error)


def _play_worker(job: Job) -> None:
    """Test hook: claim ``job`` from the queue and run it here, as a worker's child would."""
    from .job_submit import job_queue

    queue = job_queue()
    for claimed in queue.claim("inline-catalog-import", [IMPORT_CATALOG], limit=1):
        try:
            result = run_catalog_import_job(
                claimed.job.payload, {"job_id": claimed.job.id, "tenant_id": claimed.job.tenant_id}
            )
        except Exception as exc:  # noqa: BLE001 - recorded on the job, as the runner does
            queue.fail(claimed, exc, retryable=False)
        else:
            kept, ref = job_outcome(result, claimed.job.tenant_id)
            queue.complete(claimed, kept, ref)


def _wait(job_id: str, seconds: float) -> Optional[Job]:
    """Read the job row until the job is finished or ``seconds`` have passed (blocking).

    Returns:
        The job as last read, or ``None`` when there is no such job.
    """
    from .job_submit import get_job

    deadline = time.monotonic() + max(0.0, float(seconds))
    step = 0
    while True:
        job = get_job(job_id)
        if job is None or job.state in TERMINAL_STATES:
            return job
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return job
        time.sleep(min(_WAIT_STEPS[min(step, len(_WAIT_STEPS) - 1)], remaining))
        step += 1


def _status_of(job: Job, label: str, artifacts: Any, adapter_key: str) -> Any:
    """The import's final status from a finished job; fills ``artifacts`` when asked.

    Args:
        job: The finished job.
        label: The import's own job id, for a status built here.
        artifacts: An :class:`~app.import_source_pipeline.ImportRunArtifacts` to fill, or ``None``.
        adapter_key: The importer's key.

    Returns:
        A :class:`~app.models.SpecImportJobStatus`.
    """
    from .job_submit import JobDocumentMissingError, load_job_result
    from .models import SpecImportJobStatus

    if job.state is JobState.CANCELLED:
        return _failed(label, "The import was cancelled before it finished.", state="canceled")
    if job.state is JobState.FAILED:
        return _failed(label, f"The import job failed: {job.last_error or 'no reason was recorded'}.")
    try:
        if job.result_ref:
            result = load_job_result(job.result_ref)
        else:
            result = dict(job.result or {})
        status = SpecImportJobStatus.model_validate(result["status"])
    except (JobDocumentMissingError, KeyError, ValueError) as exc:
        return _failed(label, f"The import job's result could not be read: {exc}")
    if artifacts is not None:
        from .canonical_model import CanonicalApi

        artifacts.adapter_key = adapter_key
        model = result.get("model")
        artifacts.model = CanonicalApi.model_validate(model) if model is not None else None
        artifacts.fingerprint = result.get("fingerprint")
    return status


def run_catalog_import(
    adapter_key: str,
    payload: Mapping[str, Any],
    *,
    artifacts: Any = None,
    wait_seconds: Optional[float] = None,
) -> Any:
    """Import one document through the worker and return the import's final status (blocking).

    Call it from a thread, never from the event loop: it blocks on the database and the store
    while the worker runs the import.

    Args:
        adapter_key: The importer's registry key (``openapi``, ``graphql``, ``avro``, …).
        payload: The pipeline payload the caller used to hand the pipeline: ``document_base64``,
            ``tenant_id``, ``user_id``, ``filename``, ``rest_job_id``, ``metadata`` and any
            provenance block.
        artifacts: An :class:`~app.import_source_pipeline.ImportRunArtifacts` to fill with the
            run's model and fingerprint (the refresh dry run), or ``None``.
        wait_seconds: The longest wait, queue time included; ``None`` takes
            ``CATALOG_IMPORT_WAIT_SECONDS``. When it runs out the job is cancelled.

    Returns:
        The import's final :class:`~app.models.SpecImportJobStatus` — ``completed``, ``failed`` or
        ``canceled`` — exactly what the pipeline returned, or a ``failed`` one built here when the
        job could not be submitted, failed, or did not finish in time.

    Raises:
        PlanLimitReached: The import would add a library item (or project) the plan of its
            ``user_id`` has no room for (#8118): refused before the job is submitted, or by the
            worker when another import took the last place meanwhile.
    """
    from .document_store import DocumentStoreError, DocumentTooLarge
    from .job_submit import stash_job_document, submit_job
    from .plan_limits import PLAN_LIMIT_REACHED, PlanLimitReached, refuse_import_without_room

    label = str(payload.get("rest_job_id") or "")
    tenant_id = str(payload.get("tenant_id") or "") or None
    try:
        raw = base64.standard_b64decode(str(payload.get("document_base64") or ""))
    except (binascii.Error, ValueError):
        return _failed(label, "The document to import is not valid base64.")
    pipeline = {key: value for key, value in payload.items() if key != "document_base64"}
    if tenant_id:
        refuse_import_without_room(
            tenant_id=tenant_id,
            user_id=str(payload.get("user_id") or "") or None,
            metadata=payload.get("metadata") or {},
            filename=payload.get("filename"),
            force_library=any(isinstance(payload.get(key), dict) for key in _LIBRARY_ONLY_SOURCES),
        )
    try:
        document = stash_job_document(tenant_id or PLATFORM_DOCUMENT_OWNER, raw)
        job = submit_job(
            IMPORT_CATALOG,
            {
                "adapter_key": adapter_key,
                "document": document,
                "pipeline": pipeline,
                "artifacts": artifacts is not None,
            },
            tenant_id=tenant_id,
        )
    except (DocumentTooLarge, DocumentStoreError, PayloadTooLargeError, ValueError) as exc:
        log.warning("catalog import %s could not be submitted: %s", label, exc)
        return _failed(label, f"The import could not be queued: {exc}")
    if _run_inline:
        _play_worker(job)
    seconds = float(settings.catalog_import_wait_seconds) if wait_seconds is None else float(wait_seconds)
    finished = _wait(job.id, seconds)
    if finished is None:
        return _failed(label, "The import job is gone from the queue.")
    if finished.state not in TERMINAL_STATES:
        return _cancel_after_timeout(job.id, label, seconds, artifacts, adapter_key)
    status = _status_of(finished, label, artifacts, adapter_key)
    if status.error is not None and status.error.code == PLAN_LIMIT_REACHED:
        raise PlanLimitReached(status.error.message)
    return status


def _cancel_settle_seconds() -> float:
    """How long to wait for a running job to stop after its cancel is requested.

    The runner sees the request at its next heartbeat (every third of the lease), then gives the
    child its kill grace; a few seconds more cover the outcome's write.
    """
    heartbeat = max(1.0, IMPORT_CATALOG.lease_seconds / 3.0)
    return heartbeat + float(settings.job_child_kill_grace_seconds) + 5.0


def _cancel_after_timeout(job_id: str, label: str, seconds: float, artifacts: Any, adapter_key: str) -> Any:
    """Cancel a job the caller stopped waiting for, and report what it really ended as.

    A queued job is cancelled at once. A running one is only asked to stop: the worker kills its
    child at the next heartbeat, so this waits (:func:`_cancel_settle_seconds`) for the outcome. A
    job that finished before the cancel took hold keeps its real result.

    Returns:
        The job's own status when it ended other than cancelled; otherwise a ``failed`` status
        saying whether the import may have written part of its work.
    """
    from .job_submit import cancel_job

    after = cancel_job(job_id)
    was_running = after is not None and after.state is JobState.RUNNING
    if was_running:
        after = _wait(job_id, _cancel_settle_seconds())
    if after is not None and after.state in TERMINAL_STATES and after.state is not JobState.CANCELLED:
        log.info("catalog import %s (job %s) ended as %s as it was cancelled", label, job_id, after.state.value)
        return _status_of(after, label, artifacts, adapter_key)
    if after is not None and after.state not in TERMINAL_STATES:
        log.warning("catalog import %s (job %s) did not stop after its cancel was requested", label, job_id)
        return _failed(
            label,
            f"The import did not finish within {seconds:g} s. It was asked to stop but is still "
            f"running, and may still write a version: check job {job_id} before trying again.",
        )
    log.warning("catalog import %s (job %s) did not finish in %g s; cancelled", label, job_id, seconds)
    if was_running:
        return _failed(
            label,
            f"The import did not finish within {seconds:g} s and was stopped. It may have written "
            "part of its work before it stopped: check the item's versions before trying again.",
        )
    return _failed(
        label,
        f"The import did not finish within {seconds:g} s and was cancelled. "
        "Check that a worker is running, then try again.",
    )
