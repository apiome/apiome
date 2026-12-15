"""The ``convert.*`` job kinds: format conversion and round-trip checks, run by the worker (JOB-1.16, #7999).

Converting a catalog item to OpenAPI and round-tripping an export call parsers, emitters and
external converters (a conversion pack's tool, ``tsp``). They used to run inside the request. Now
the routes submit a job and a worker's child process runs it, under the runner's time limit:

* ``POST /v1/catalog/{tenant}/{item}/convert?dryRun=true`` → ``convert.preview``
* ``POST /v1/catalog/{tenant}/{item}/convert?dryRun=false`` → ``convert.commit``
* ``POST /v1/export/{tenant}/roundtrip`` → ``convert.roundtrip``

The routes are *submit / status / cancel* (:mod:`app.job_api`): a job that finishes within the
submit wait answers ``200`` with the same body as before; otherwise ``202`` with
:class:`~app.job_api.JobAccepted`. ``GET /v1/jobs/{id}`` is the status, ``GET /v1/jobs/{id}/result``
the answer and ``POST /v1/jobs/{id}/cancel`` the cancel.

**Payloads** (version 1) — ids and options only:

* ``convert.preview`` / ``convert.commit``: ``{"tenant_slug", "tenant_id", "user_id", "item_id",
  "defaults": {"title", "version", "servers"} | null}``
* ``convert.roundtrip``: ``{"tenant_id", "request": <ExportRoundtripRequest as JSON>}``

**Results.** A handler returns the answer the request used to give — status and body — through
:func:`app.job_results.store_job_result`: in the row up to 64 KiB, in object storage
(``result_ref``) above it. A preview carries the whole OpenAPI document and a round-trip both
texts, so either often goes there. A conversion that cannot be done (no captured source, an
unknown item) is an answer too (``404``/``422``), so its job *succeeds*; the job fails only when the
work could not run (crash, time limit, lost worker).

**Running twice.**

* ``convert.preview`` and ``convert.roundtrip`` write nothing but their answer, which is
  content-addressed: a retried or reclaimed run stores the same object again, and nothing is
  duplicated. They get two attempts.
* ``convert.commit`` creates a Project (or a new version) and a provenance row. A second run would
  write them again, so the kind has **one attempt**: a run the worker lost ends ``failed`` and the
  caller submits again. The handler also refuses an attempt past the first.

**Nested work.** A commit imports the emitted document through ``import.spec`` and waits for it,
so at most one commit runs per worker (``max_running=1``): with a pool share of two per tenant, a
slot is always left for the import it waits on.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Mapping, Optional, Tuple

from fastapi import HTTPException, Response

from .config import settings
from .conversion_job import (
    ConversionDefaults,
    ConversionError,
    default_ports,
    preview_conversion,
    run_conversion,
)
from .conversion_projection import summarize_conversion_manifest
from .database import db
from .job_api import JobAccepted, respond_after_wait
from .job_contract import Job, JobKind, PayloadTooLargeError
from .job_handlers import (
    ON_LIMIT_FAIL,
    JobHandler,
    NonRetryableJobError,
    job_outcome,
    resolve_handler,
)
from .job_results import job_outcome_response, store_job_result
from .job_submit import job_queue, submit_job
from .payload_analysis_store import load_analysis_for_item

__all__ = [
    "CONVERSION_KINDS",
    "CONVERT_COMMIT",
    "CONVERT_PREVIEW",
    "CONVERT_ROUNDTRIP",
    "conversion_defaults_payload",
    "conversion_handlers",
    "load_conversion_source",
    "run_convert_commit_job",
    "run_convert_preview_job",
    "run_convert_roundtrip_job",
    "submit_and_respond",
    "submit_conversion_job",
]

logger = logging.getLogger(__name__)

#: A dry-run conversion: emit, analyze, report. Writes nothing; safe to run again.
CONVERT_PREVIEW = JobKind("convert.preview", max_attempts=2)
#: A committed conversion: mints a Project or a new version. One attempt (see *Running twice*).
CONVERT_COMMIT = JobKind("convert.commit", max_attempts=1)
#: An export round-trip: emit, re-import, diff, reconcile. Writes nothing; safe to run again.
CONVERT_ROUNDTRIP = JobKind("convert.roundtrip", max_attempts=2)

#: Every kind of the family.
CONVERSION_KINDS: Tuple[JobKind, ...] = (CONVERT_PREVIEW, CONVERT_COMMIT, CONVERT_ROUNDTRIP)

#: The ``process`` handler of each kind.
_HANDLER_PATHS: Dict[str, str] = {
    CONVERT_PREVIEW.name: "app.conversion_jobs:run_convert_preview_job",
    CONVERT_COMMIT.name: "app.conversion_jobs:run_convert_commit_job",
    CONVERT_ROUNDTRIP.name: "app.conversion_jobs:run_convert_roundtrip_job",
}

#: Tests turn this on: an accepted job is run at once, in the calling thread, by the same handler
#: the worker runs (minus the child process). See ``tests/conftest.py``.
_run_inline = False


# -------------------------------------------------------------------------------------------------
# Shared by the routes and the handlers
# -------------------------------------------------------------------------------------------------


def conversion_defaults_payload(defaults: Optional[ConversionDefaults]) -> Optional[Dict[str, Any]]:
    """The payload form of a conversion's gap-filling defaults.

    Args:
        defaults: The defaults the caller sent, or ``None``.

    Returns:
        ``{"title", "version", "servers"}``, or ``None``.
    """
    if defaults is None:
        return None
    return {"title": defaults.title, "version": defaults.version, "servers": list(defaults.servers)}


def _defaults_from_payload(raw: Optional[Mapping[str, Any]]) -> Optional[ConversionDefaults]:
    """Rebuild the defaults :func:`conversion_defaults_payload` wrote."""
    if not raw:
        return None
    return ConversionDefaults(
        title=raw.get("title"), version=raw.get("version"), servers=list(raw.get("servers") or [])
    )


def load_conversion_source(tenant_id: str, item: Dict[str, Any]):
    """Rebuild the conversion source for a catalog item, with its payload analysis attached.

    The analysis read is best-effort by design: a store fault must not make a catalog item
    unconvertible, and the manifest already has a truthful way to say an analysis was not available
    (:class:`~app.conversion_projection.ConversionAnalysisRef`).

    Args:
        tenant_id: The owning tenant.
        item: The catalog item row.

    Returns:
        ``(source, source_version_id)``: the source, and the revision id it was built from.

    Raises:
        ConversionError: The item has no reconstructable source.
    """
    from .catalog_conversion import build_conversion_source

    item_id = str(item["id"])
    source_version_id = db.get_latest_revision_id_for_project(item_id, tenant_id)
    try:
        analysis = load_analysis_for_item(tenant_id, item, version_record_id=source_version_id).analysis
    except Exception:  # noqa: BLE001 - a missing analysis must never block a conversion
        logger.warning("Payload analysis unreadable for catalog item %s", item_id, exc_info=True)
        analysis = None
    source = build_conversion_source(item, source_version_id=source_version_id, analysis=analysis)
    return source, source_version_id


def submit_conversion_job(kind: JobKind, payload: Mapping[str, Any], *, tenant_id: str) -> Job:
    """Queue one job of the family (blocks on the database: call it from a worker thread).

    Args:
        kind: One of :data:`CONVERSION_KINDS`.
        payload: The kind's payload (see the module docstring).
        tenant_id: The tenant the work is for.

    Returns:
        The queued job (already finished when :data:`_run_inline` is on).

    Raises:
        PayloadTooLargeError: The payload is over 64 KiB.
    """
    job = submit_job(kind, payload, tenant_id=tenant_id)
    if _run_inline:
        _run_now(kind)
        return job_queue().get(job.id) or job
    return job


async def submit_and_respond(
    kind: JobKind, payload: Mapping[str, Any], *, tenant_id: str, prefer: Optional[str]
) -> Response:
    """Submit one job of the family and answer the request (submit-and-wait, :mod:`app.job_api`).

    Args:
        kind: One of :data:`CONVERSION_KINDS`.
        payload: The kind's payload.
        tenant_id: The tenant the work is for.
        prefer: The request's ``Prefer`` header.

    Returns:
        The job's answer (its own status and body) when it finished within the wait, else ``202``
        with a :class:`~app.job_api.JobAccepted`, ``Location`` and ``Retry-After``.

    Raises:
        HTTPException: ``413`` when the payload is too large to queue.
    """
    try:
        job = await asyncio.to_thread(submit_conversion_job, kind, payload, tenant_id=tenant_id)
    except PayloadTooLargeError as exc:
        raise HTTPException(status_code=413, detail=f"The request is too large to queue: {exc}") from exc

    async def _finished(done: Job) -> Optional[Response]:
        return await asyncio.to_thread(job_outcome_response, done)

    return await respond_after_wait(
        job.id, prefer=prefer, accepted=JobAccepted.for_job(job), finished=_finished
    )


def _run_now(kind: JobKind) -> None:
    """Test hook: claim the oldest job of ``kind`` and run its handler here, as the worker would."""
    queue = job_queue()
    claimed_jobs = queue.claim("inline", [kind], limit=1)
    if not claimed_jobs:
        return
    claimed = claimed_jobs[0]
    info = {
        "job_id": claimed.id,
        "kind": kind.name,
        "tenant_id": claimed.job.tenant_id,
        "attempt": claimed.attempt,
        "payload_version": claimed.job.payload_version,
    }
    try:
        value = resolve_handler(_HANDLER_PATHS[kind.name])(dict(claimed.job.payload), info)
    except Exception as exc:  # noqa: BLE001 - recorded on the job, as the runner would
        queue.fail(claimed, exc, retryable=False)
        return
    result, result_ref = job_outcome(value, claimed.job.tenant_id)
    queue.complete(claimed, result, result_ref)


def _detail_answer(tenant_id: str, status: int, detail: Any) -> Dict[str, Any]:
    """An error answer, shaped as FastAPI's ``HTTPException`` would have sent it."""
    return store_job_result(tenant_id, {"detail": detail}, http_status=status)


# -------------------------------------------------------------------------------------------------
# Handlers (``process`` mode: ``(payload, info) -> small JSON``)
# -------------------------------------------------------------------------------------------------


def _load_item(tenant_id: str, item_id: str) -> Optional[Dict[str, Any]]:
    """The catalog item, or ``None`` when it was deleted after the job was submitted."""
    return db.get_catalog_item_by_id(item_id, tenant_id)


def run_convert_preview_job(payload: Mapping[str, Any], info: Mapping[str, Any]) -> Dict[str, Any]:
    """Run a dry-run conversion: the fidelity report and the would-be OpenAPI document.

    Args:
        payload: The job's payload (see the module docstring).
        info: The job's identity (unused: the run writes nothing but its answer).

    Returns:
        The answer (:func:`app.job_results.store_job_result`): ``200`` with the
        :class:`~app.models.ConvertDryRunResponse`, ``404`` when the item is gone, or the
        conversion's own refusal (``422`` for an item with no captured source).
    """
    from .models import ConvertDryRunResponse

    _ = info
    tenant_id = str(payload["tenant_id"])
    item_id = str(payload["item_id"])
    item = _load_item(tenant_id, item_id)
    if not item:
        return _detail_answer(tenant_id, 404, f"Library item not found: {item_id}")
    try:
        source, _version_id = load_conversion_source(tenant_id, item)
        preview = preview_conversion(source, _defaults_from_payload(payload.get("defaults")))
    except ConversionError as exc:
        return _detail_answer(tenant_id, exc.status_code, str(exc))
    body = ConvertDryRunResponse(
        report=preview.fidelity.model_dump(mode="json"),
        openapi=preview.document,
        source_format=source.source_format,
        target="openapi",
        conversion_mode=preview.conversion_mode,
        projection=summarize_conversion_manifest(preview.manifest).model_dump(mode="json"),
        conversion_pack=preview.pack.model_dump(mode="json") if preview.pack is not None else None,
        maturity=preview.maturity,
        warnings=preview.warnings,
    )
    return store_job_result(tenant_id, body.model_dump(mode="json", by_alias=True))


def run_convert_commit_job(payload: Mapping[str, Any], info: Mapping[str, Any]) -> Dict[str, Any]:
    """Run a committed conversion: mint a Project (or a new version) from the converted document.

    Args:
        payload: The job's payload (see the module docstring).
        info: The job's identity; ``info["attempt"]`` past 1 is refused.

    Returns:
        The answer: ``200`` with the :class:`~app.models.ConvertCommitResponse`, ``404`` when the
        item is gone, or the conversion's own refusal.

    Raises:
        NonRetryableJobError: This is not the first attempt — an earlier one may have written the
            Project already, and writing it twice is worse than asking again.
    """
    from .models import ConvertCommitResponse

    if int(info.get("attempt") or 1) > 1:
        raise NonRetryableJobError(
            "an earlier run of this conversion was interrupted and may have written part of it; "
            "check the library item's conversions, then convert again"
        )
    tenant_id = str(payload["tenant_id"])
    item_id = str(payload["item_id"])
    item = _load_item(tenant_id, item_id)
    if not item:
        return _detail_answer(tenant_id, 404, f"Library item not found: {item_id}")
    try:
        source, _version_id = load_conversion_source(tenant_id, item)
        result = asyncio.run(
            run_conversion(
                tenant_slug=str(payload["tenant_slug"]),
                tenant_id=tenant_id,
                user_id=payload.get("user_id"),
                source=source,
                defaults=_defaults_from_payload(payload.get("defaults")),
                **default_ports(),
            )
        )
    except ConversionError as exc:
        return _detail_answer(tenant_id, exc.status_code, str(exc))
    body = ConvertCommitResponse(
        project_id=result.project_id,
        project_slug=result.project_slug,
        version_id=result.version_id,
        version_record_id=result.version_record_id,
        created_project=result.created_project,
        reconverted=result.reconverted,
        provenance_id=result.provenance_id,
        report=result.fidelity.model_dump(mode="json"),
        conversion_mode=result.conversion_mode,
        projection=result.projection.model_dump(mode="json"),
        maturity=result.maturity,
        warnings=result.warnings,
    )
    return store_job_result(tenant_id, body.model_dump(mode="json", by_alias=True))


def run_convert_roundtrip_job(payload: Mapping[str, Any], info: Mapping[str, Any]) -> Dict[str, Any]:
    """Run an export round-trip: emit, re-import, diff, reconcile with the fidelity report.

    Args:
        payload: The job's payload (see the module docstring).
        info: The job's identity (unused: the run writes nothing but its answer).

    Returns:
        The answer: ``200`` with the :class:`~app.export_roundtrip.ExportRoundtripResponse`, or the
        refusal the request used to send (``404`` unknown artifact, ``400`` unknown target,
        ``422`` no reconstructable source or invalid options).
    """
    from .export_roundtrip import ExportRoundtripRequest, run_export_roundtrip
    from .export_service import ExportError
    from .export_source import ExportSourceError, load_export_source

    _ = info
    tenant_id = str(payload["tenant_id"])
    request = ExportRoundtripRequest.model_validate(payload["request"])
    try:
        source = load_export_source(tenant_id, request.artifact, request.version)
    except ExportSourceError as exc:
        return _detail_answer(tenant_id, exc.status_code, exc.http_detail())
    try:
        response = run_export_roundtrip(
            source,
            request.target,
            version=request.version,
            options=request.options,
            min_severity=request.min_severity,
        )
    except ExportError as exc:
        return _detail_answer(tenant_id, exc.status_code, str(exc))
    return store_job_result(tenant_id, response.model_dump(mode="json", by_alias=True))


def conversion_handlers() -> list[JobHandler]:
    """The family's handlers, for :func:`app.job_handlers.default_registry`.

    Returns:
        One ``process`` handler per kind, each stopped and failed at
        ``CONVERSION_TIME_LIMIT_SECONDS`` (``0``: no limit). A worker runs at most
        ``CONVERSION_MAX_CONCURRENT_WORKERS`` previews and as many round-trips at once, and one
        commit (see *Nested work*).
    """
    seconds = float(settings.conversion_time_limit_seconds)
    limit = seconds if seconds > 0 else None
    cap = int(settings.conversion_max_concurrent_workers)
    return [
        JobHandler(
            CONVERT_PREVIEW,
            _HANDLER_PATHS[CONVERT_PREVIEW.name],
            time_limit_seconds=limit,
            on_limit=ON_LIMIT_FAIL,
            max_running=cap,
        ),
        JobHandler(
            CONVERT_COMMIT,
            _HANDLER_PATHS[CONVERT_COMMIT.name],
            time_limit_seconds=limit,
            on_limit=ON_LIMIT_FAIL,
            max_running=1,
        ),
        JobHandler(
            CONVERT_ROUNDTRIP,
            _HANDLER_PATHS[CONVERT_ROUNDTRIP.name],
            time_limit_seconds=limit,
            on_limit=ON_LIMIT_FAIL,
            max_running=cap,
        ),
    ]
