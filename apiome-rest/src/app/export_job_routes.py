"""Async export job REST surface — MFX-3.1 (#3844).

The job counterpart of the synchronous export endpoints in :mod:`app.export_routes`:
where ``POST /export/{tenant_slug}/document`` emits inline and ``POST …/preview``
predicts fidelity inline, ``POST /export/{tenant_slug}/jobs`` runs the same pipeline
asynchronously — submit, poll, terminal state — for large or toolchain-backed exports.

The route layout and status contract deliberately mirror the spec-import surface
(:mod:`app.spec_import_routes`):

* ``POST   /v1/export/{tenant_slug}/jobs``          → ``export.run`` job; 200 with the status when it
  finished within the wait, else 202 + ``{job_id, status_path}`` and ``Location: /v1/jobs/{id}``
* ``GET    /v1/export/{tenant_slug}/jobs``          → summary list (shared store, any instance)
* ``GET    /v1/export/{tenant_slug}/jobs/{job_id}`` → ``{job_id, state, percent, events, progress, result, error}``
* ``GET    /v1/export/{tenant_slug}/jobs/{job_id}/download`` → the emitted artifact, streamed (MFX-4.1/4.2; 4.3)
* ``GET    /v1/export/{tenant_slug}/jobs/{job_id}/attestation`` → the delivery attestation (IXH-2.5)
* ``DELETE /v1/export/{tenant_slug}/jobs/{job_id}`` → 204 cancel request

All routes are tenant-scoped (JWT or API key) via :func:`app.auth.validate_authentication`,
like the sibling export endpoints.

The routes are *submit / status / cancel* over the job API (JOB-1.7, :mod:`app.job_api`): the
export runs in a worker (JOB-1.14, :mod:`app.export_jobs`), the same job is
``GET /v1/jobs/{job_id}``, and a status read carries ``ETag`` and, while unfinished,
``Retry-After``.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse

from .auth import validate_authentication
from .database import db
from .download_headers import attachment_headers
from .export_delivery_gate import DeliveryAttestation
from .export_job_engine import (
    ExportJobAccepted,
    ExportJobListResponse,
    ExportJobStartRequest,
    ExportJobStatus,
    iter_download_chunks,
    schedule_export_job,
)
from .export_job_engine import (
    cancel_export_job as engine_cancel_export_job,
)
from .export_job_engine import (
    get_export_job_status as engine_get_export_job_status,
)
from .export_job_engine import (
    list_export_jobs as engine_list_export_jobs,
)
from .export_job_engine import (
    resolve_export_download as engine_resolve_export_download,
)
from .export_preset_routes import expand_job_preset
from .export_service import ExportError
from .job_api import (
    conditional_response,
    prefer_header,
    respond_after_wait,
    status_read_responses,
    submit_responses,
)
from .job_contract import Job
from .keyset_pagination import (
    cursor_query,
    include_total_query,
    limit_query,
    offset_query,
    parse_time_id_cursor,
)
from .permissions import Action, Resource, enforce_permission

router = APIRouter(prefix="/v1/export", tags=["export-jobs"])


def _check_delivery_profiles(auth_data: Dict[str, Any], tenant_id: str, profile_ids: List[str]) -> None:
    """Refuse a job's ``delivery_profiles`` before it runs (MFX-38.4).

    Delivering needs ``versions:publish`` (403 without it), and every profile must exist in the
    tenant (400 naming the unknown ones), so a job never finishes only to find it cannot deliver.

    Args:
        auth_data: The submitter.
        tenant_id: The submitter's tenant.
        profile_ids: The requested profiles.

    Raises:
        HTTPException: 403 without ``versions:publish``; 400 for an unknown profile.
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.PUBLISH)
    unknown = [pid for pid in profile_ids if not db.get_export_delivery_profile(tenant_id, pid)]
    if unknown:
        raise HTTPException(status_code=400, detail={
            "code": "export-delivery-profile-unknown",
            "errors": [f"delivery_profiles: no delivery profile {pid!r} exists in this workspace" for pid in unknown],
        })


#: Export job states after which a status read stops carrying ``Retry-After``.
_EXPORT_SETTLED_STATES = frozenset({"completed", "failed", "canceled"})

_SUBMIT_AND_WAIT = (
    "\n\n**Job API (JOB-1.7, JOB-1.14):** the export runs in a worker as an `export.run` job. The "
    "request waits briefly for it to finish: `200` with the job's status (as `GET …/jobs/{job_id}` "
    "returns it) when it finished in the wait, else `202` with the job id, a `Location` header "
    "naming `/v1/jobs/{id}` and `Retry-After`. Send `Prefer: wait=N` to wait longer (up to the "
    "server's maximum) or `Prefer: respond-async` for an immediate `202`."
)


async def _answer_submitted_export(
    tenant_slug: str, accepted: ExportJobAccepted, prefer: Optional[str]
) -> Response:
    """Wait briefly for an accepted export, then answer ``200`` with its status or ``202``.

    Args:
        tenant_slug: The exporting tenant.
        accepted: The accepted job.
        prefer: The request's ``Prefer`` header.

    Returns:
        The response (see :func:`app.job_api.respond_after_wait`).
    """

    async def finished(_job: Job) -> Optional[ExportJobStatus]:
        # The job is accepted either way: a status that cannot be read yet is a 202, not an error.
        try:
            status = await engine_get_export_job_status(tenant_slug, accepted.job_id)
        except HTTPException:
            return None
        return status if status.state in _EXPORT_SETTLED_STATES else None

    return await respond_after_wait(accepted.job_id, prefer=prefer, accepted=accepted, finished=finished)


@router.post(
    "/{tenant_slug}/jobs",
    status_code=202,
    response_model=ExportJobAccepted,
    responses=submit_responses(ExportJobStatus, ExportJobAccepted),
    summary="Start an asynchronous export job",
    description=(
        "Submit an export of one artifact/version to one target through the async job "
        "pipeline: load source → fidelity report → emit → validate → package. "
        "``dry_run: true`` stops after the fidelity report (no artifact), the async twin "
        "of ``POST …/preview``. Poll the returned ``status_path`` for progress; the "
        "status contract matches the spec-import job surface.\n\n"
        "**Multi-target (MFX-39.1):** send a ``targets`` list (each entry ``{target, options?, "
        "acknowledged_snapshot?}``) instead of ``target`` to emit the version to every listed "
        "target in one job. The download is one zip with a subdirectory per target plus a root "
        "``manifest.json``; ``result.targets`` carries each target's fidelity report, guard, "
        "validation and delivery decision, and ``result.fidelity_rollup`` the merged summary. The "
        "job is all-or-nothing: the first target that fails fails the job, naming it in "
        "``error.context.target``.\n\n"
        "**Batch (MFX-39.2):** send ``versions`` (a list of revision ids or version labels) or "
        "``all_versions: true`` instead of ``version`` to export several versions of the artifact "
        "to the target(s) in one job. The download is one zip (``export-batch.zip``) with a "
        "``<version>/<target>/`` folder per completed item plus a root ``manifest.json`` listing "
        "every item. Failures are per item: ``result.batch.items[]`` carries each item's state "
        "and, for a failed one, its structured ``error``; the job only fails "
        "(``EXPORT_BATCH_FAILED``) when every item failed. At most 100 version × target items; "
        "``acknowledged_snapshot`` is not accepted on a batch.\n\n"
        "**Several items (E1-3):** send ``items`` (a list of ``{artifact, version?}``; a missing "
        "``version`` exports the item's latest) instead of ``artifact`` to export several artifacts "
        "— say catalog items picked together — to the target(s) in one batch job. Each item's files "
        "land under ``<item>/<target>/`` (``<item>`` is its slug, plus the version label when one "
        "was named) and ``manifest.json`` names each item's ``artifact``. ``items`` cannot be "
        "combined with ``version``, ``versions`` or ``all_versions``; entries must be distinct; at "
        "most 100 item × target pairs.\n\n"
        "**Overlays (GVM-4.2):** send ``overlays`` (a list of ``{name, document}``, 1–10 Overlay "
        "1.0 / 1.1 / 1.2 documents, each at most 1 MiB) to apply them, in order, to the source's "
        "OpenAPI document before the export runs: fidelity, the emitter, validation and the export "
        "quality policy all judge the post-overlay document. ``result.overlay`` lists every changed "
        "leaf with the overlay that changed it (500 rows, then a truncation row) and every action "
        "that could not be applied — an action whose target matches nothing is an "
        "``overlay.unmatched-target`` finding and changes nothing. A version not imported from "
        "OpenAPI fails with ``OVERLAY_SOURCE_UNSUPPORTED``; an unreadable overlay with "
        "``OVERLAY_INVALID``. Overlays apply to one source, so they cannot be combined with a batch. "
        "Send the same ``overlays`` to ``POST …/verify`` so its snapshot matches the job's.\n\n"
        "**Presets (MFX-39.3):** ``preset`` names a saved export preset (by id or name): its targets and "
        "their options stand in for ``target`` / ``targets`` / ``options``, and its delivery profile is "
        "added to ``delivery_profiles``. ``400`` for an unknown preset or one whose targets no longer "
        "validate.\n\n"
        "**Delivery (MFX-38.4):** ``delivery_profiles`` lists delivery profiles the export is "
        "delivered with as soon as it completes — each through its channel, recorded on the job "
        "(``GET …/jobs/{job_id}/deliveries``) and as an ``EXPORT_DELIVERED`` / "
        "``EXPORT_DELIVERY_FAILED`` event. It needs ``versions:publish`` (403) and existing profiles "
        "(400).\n\n"
        "**Limits (X5):** each refusal names the limit it hit. A tenant runs at most "
        "``APIOME_EXPORT_MAX_CONCURRENT_JOBS_PER_TENANT`` (default 5) queued or running export jobs; "
        "a submit past it is refused with **429**. A job running longer than "
        "``APIOME_EXPORT_JOB_TIMEOUT_SECONDS`` (default 1800) fails with ``EXPORT_JOB_TIMED_OUT``; an "
        "artifact over ``APIOME_EXPORT_ARTIFACT_MAX_BYTES`` (default 32 MiB) fails with "
        "``EXPORT_ARTIFACT_TOO_LARGE``; the download is kept for "
        "``APIOME_EXPORT_ARTIFACT_RETENTION_HOURS`` (default 24) and is **410** after that. ``0`` "
        "turns a limit off." + _SUBMIT_AND_WAIT
    ),
)
async def start_export_job(
    tenant_slug: str,
    request: ExportJobStartRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
    prefer: Optional[str] = prefer_header(),
) -> Response:
    """Accept an export job for background execution.

    Args:
        tenant_slug: The tenant slug (scopes the job and the artifact lookup).
        request: Source coordinates + target + options + dry-run flag.
        auth_data: Authenticated tenant context (JWT or API key).

    Returns:
        ``200`` with the job's status when it finished within the wait, else ``202`` with the
        acceptance payload (job id + poll path), ``Location`` and ``Retry-After``.

    Raises:
        HTTPException: 400 when a target is unknown or two targets of a multi-target job
            resolve to the same format; 422 when the emit options are invalid for a target or
            the request mixes ``target`` and ``targets``; 429 when the tenant already runs
            ``export_max_concurrent_jobs_per_tenant`` export jobs (X5); 503 when the request or
            the job's ``queued`` poll row could not be stored (the job is not left queued). Source-related failures
            (unknown artifact/version, no reconstructable source) surface asynchronously in the
            job status.
    """
    tenant_id = str(auth_data["tenant_id"])
    if request.preset is not None:
        request = await asyncio.to_thread(expand_job_preset, request, tenant_id)
    if request.delivery_profiles:
        await asyncio.to_thread(_check_delivery_profiles, auth_data, tenant_id, request.delivery_profiles)
    try:
        accepted = await schedule_export_job(tenant_slug, tenant_id, request, auth_data=auth_data)
    except ExportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return await _answer_submitted_export(tenant_slug, accepted, prefer)


@router.get(
    "/{tenant_slug}/jobs",
    response_model=ExportJobListResponse,
    summary="List export jobs",
    description=(
        "Paginated tenant export jobs from the shared store (IXH-6.3), newest first. "
        "Supports ``state`` and ``created_after`` / ``created_before`` filters. "
        "Default page size is 50 (max 200). Pages by `cursor`: pass the previous page's `next_cursor` "
        "until `has_more` is false; the `total` is counted only when `include_total` is set."
    ),
)
async def list_export_jobs(
    tenant_slug: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
    limit: int = limit_query(),
    cursor: Optional[str] = cursor_query(),
    include_total: bool = include_total_query(),
    offset: int = offset_query(),
    state: Optional[str] = Query(
        None, description="Exact job state filter (e.g. completed, failed, running)."
    ),
    created_after: Optional[datetime] = Query(
        None, description="Inclusive lower bound on job created_at (ISO-8601)."
    ),
    created_before: Optional[datetime] = Query(
        None, description="Inclusive upper bound on job created_at (ISO-8601)."
    ),
) -> ExportJobListResponse:
    """List the tenant's export jobs (paginated summary rows).

    Args:
        tenant_slug: The tenant slug the jobs were submitted under.
        auth_data: Authenticated tenant context (JWT or API key).
        limit: Page size.
        cursor: Where the page starts (``next_cursor`` of the previous page).
        include_total: Also count the matches.
        offset: Rows to skip (deprecated).
        state: Optional exact state filter.
        created_after: Optional created_at lower bound.
        created_before: Optional created_at upper bound.

    Returns:
        Summary rows (state, percent, progress) without event logs or fidelity envelopes,
        plus ``has_more`` / ``next_cursor`` for paging and ``total`` when asked for.

    Raises:
        HTTPException: 400 for a malformed cursor.
    """
    _ = auth_data
    return await engine_list_export_jobs(
        tenant_slug,
        limit=limit,
        offset=offset,
        state=state,
        created_after=created_after,
        created_before=created_before,
        cursor=parse_time_id_cursor(cursor),
        include_total=include_total,
    )


@router.get(
    "/{tenant_slug}/jobs/{job_id}",
    response_model=ExportJobStatus,
    summary="Get export job status",
    description=(
        "Poll payload for one export job: state, percent, structured events, and coarse "
        "progress. A terminal job is self-describing — a completed real export carries a "
        "``result`` (resolved coordinates, fidelity envelope, transcode guard, emitted-file "
        "manifest, and a ``download_path`` for the artifact bytes); a dry-run carries the "
        "report only (no ``download_path``); a failed job carries a structured ``error``. "
        "While the job is unfinished the response carries `Retry-After`; send the `ETag` back in "
        "`If-None-Match` and an unchanged status answers `304` (JOB-1.7). The same job is "
        "`GET /v1/jobs/{job_id}`."
    ),
    responses=status_read_responses(),
)
async def get_export_job_status(
    request: Request,
    tenant_slug: str,
    job_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Response:
    """Return the current status of one export job.

    Args:
        tenant_slug: The tenant slug the job was submitted under.
        job_id: The job id from the 202 acceptance payload.
        auth_data: Authenticated tenant context (JWT or API key).

    Returns:
        The job's poll payload, with ``ETag`` (``304`` when ``If-None-Match`` still matches) and,
        while unfinished, ``Retry-After``.

    Raises:
        HTTPException: 404 when the job is unknown for this tenant.
    """
    from .config import settings

    _ = auth_data
    status = await engine_get_export_job_status(tenant_slug, job_id)
    retry_after = (
        None if status.state in _EXPORT_SETTLED_STATES else int(settings.job_poll_retry_after_seconds)
    )
    return conditional_response(request, status, retry_after=retry_after)


@router.get(
    "/{tenant_slug}/jobs/{job_id}/download",
    summary="Download a completed export job's artifact",
    description=(
        "Serve the artifact a completed export job produced — the target the poller was handed "
        "via ``result.download_path``. The bytes come from the shared artifact store the worker "
        "wrote them to (no re-emit) and are **streamed** in fixed-size chunks with an up-front ``Content-Length`` "
        "(MFX-4.3), so a large bundle is not buffered whole. A **single-file** export (MFX-4.1) "
        "is served inline with the emitted file's content type and a ``Content-Disposition`` "
        "filename, byte-identical to the size the job manifest reported. A **multi-file** export "
        "(protobuf packages, WSDL+XSD, per-subject Avro) is served as an ``application/zip`` "
        "bundle (MFX-4.2) carrying every emitted file plus a root ``manifest.json``. A job that "
        "is not completed or is a dry-run (no artifact) is rejected with 409; a completed job "
        "whose retained artifact has passed its retention window (MFX-4.3) is 410 Gone."
    ),
    response_class=StreamingResponse,
)
def download_export_job_artifact(
    tenant_slug: str,
    job_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> StreamingResponse:
    """Stream a completed export job's emitted artifact as a download.

    The body is streamed in fixed-size chunks (:func:`iter_download_chunks`) with an explicit
    ``Content-Length`` so a client can show progress without the response layer buffering a
    large bundle whole (MFX-4.3).

    Args:
        tenant_slug: The tenant slug the job was submitted under.
        job_id: The job id from the 202 acceptance payload.
        auth_data: Authenticated tenant context (JWT or API key).

    Returns:
        The emitted artifact — a single document, or an ``application/zip`` bundle for a
        multi-file target — streamed with its content type and a ``Content-Disposition``
        filename.

    Raises:
        HTTPException: 404 when the job is unknown for this tenant; 409 when the job has no
            downloadable artifact (not completed, or a dry-run that emitted nothing); 410 when
            the retained artifact has passed its retention window (MFX-4.3).
    """
    _ = auth_data
    artifact = engine_resolve_export_download(tenant_slug, job_id)
    headers = {
        **attachment_headers(artifact.filename, "export"),
        "Content-Length": str(artifact.content_length),
    }
    if artifact.content_sha256:
        from .export_artifact_store import content_sha256_hex_only, digest_header_value

        headers["Digest"] = digest_header_value(artifact.content_sha256)
        headers["X-Content-SHA256"] = content_sha256_hex_only(artifact.content_sha256)
    # The delivery attestation (IXH-2.5) is a JSON document of its own, so the download points at
    # it rather than inlining it: a consumer fetches the envelope, verifies the signature offline,
    # and matches its subject digest against the ``Digest`` header above.
    headers["X-Apiome-Delivery-Attestation-Path"] = _attestation_path(tenant_slug, job_id)
    return StreamingResponse(
        iter_download_chunks(artifact),
        media_type=artifact.media_type,
        headers=headers,
    )


def _attestation_path(tenant_slug: str, job_id: str) -> str:
    """Relative URL of a completed job's delivery attestation (IXH-2.5)."""
    return f"/v1/export/{tenant_slug}/jobs/{job_id}/attestation"


@router.get(
    "/{tenant_slug}/jobs/{job_id}/attestation",
    response_model=DeliveryAttestation,
    summary="Fetch a delivered artifact's signed delivery attestation",
    description=(
        "The delivery attestation for a completed export job (IXH-2.5): an **in-toto Statement "
        "v1** in a **DSSE envelope**, HMAC-SHA256 signed with the shared attestation secret "
        "(``APIOME_LINT_ATTESTATION_SIGNING_SECRET`` — the same key the CLX-4.2 lint gate "
        "attestations use, so a verifier needs no new configuration).\n\n"
        "The statement's subject is the delivered artifact, digested with a plain ``sha256`` "
        "over the exact bytes the download route serves, so ``sha256sum`` on the downloaded "
        "file is enough to tie the two together. Its predicate records the delivery identity, "
        "the tool versions, the source lint fingerprint, the policy version and content "
        "fingerprint that were applied, any waiver the decision honoured, and the delivery "
        "decision with its named reasons — everything needed to reproduce the verdict offline. "
        "``apiome lint verify-attestation`` verifies it as-is.\n\n"
        "A multi-target job (MFX-39.1) attests each target separately against the combined "
        "bundle: pass ``target`` (the resolved format key from ``result.targets[].target``) to "
        "pick one. A batch export (MFX-39.2) attests each completed item against the archive: "
        "pass ``version`` (an item's requested version, revision id, or version label) and "
        "``target``.\n\n"
        "404 when the job is unknown for this tenant; 409 when the job produced no attested "
        "delivery (still running, canceled, failed, or a dry-run), when a multi-target job is "
        "asked without a ``target`` or for a target it did not export, or when a batch export is "
        "asked for an item it did not complete."
    ),
)
async def get_export_job_attestation(
    tenant_slug: str,
    job_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
    target: Optional[str] = Query(
        None,
        description="Multi-target and batch jobs only: the resolved target format key whose "
        "attestation to return. Ignored for a single-target job.",
    ),
    version: Optional[str] = Query(
        None,
        description="Batch jobs only: the item's version — as requested, its revision id, or its "
        "version label. Ignored for any other job.",
    ),
) -> DeliveryAttestation:
    """Return the signed delivery attestation for a completed export job.

    Args:
        tenant_slug: The tenant slug the job was submitted under.
        job_id: The job id from the 202 acceptance payload.
        auth_data: Authenticated tenant context (JWT or API key).
        target: For a multi-target or batch job, the resolved target format key to return
            the attestation of; ignored for a single-target job.
        version: For a batch job, the item's version (requested reference, revision id, or
            version label); ignored otherwise.

    Returns:
        The job's (or the selected target's) :class:`~app.export_delivery_gate.DeliveryAttestation`.

    Raises:
        HTTPException: 404 when the job is unknown for this tenant; 409 when the job carries no
            attestation (not completed, a dry-run, or a server with attestation disabled), or a
            multi-target job is asked without a known ``target``.
    """
    _ = auth_data
    status = await engine_get_export_job_status(tenant_slug, job_id)
    result = status.result
    if result is not None and result.batch is not None:
        selected_item = next(
            (
                item
                for item in result.batch.items
                if item.state == "completed"
                and item.target == target
                and version in (item.version, item.version_record_id, item.version_label)
            ),
            None,
        )
        if selected_item is None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Export job {job_id} is a batch export; pass ?version= and ?target= naming "
                    "one of its completed items (result.batch.items[])."
                ),
            )
        delivery = selected_item.delivery
    elif result is not None and result.targets is not None:
        exported = [entry.target for entry in result.targets]
        selected = next((entry for entry in result.targets if entry.target == target), None)
        if selected is None:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Export job {job_id} exported several targets; pass ?target= with one of: "
                    f"{', '.join(exported)}."
                ),
            )
        delivery = selected.delivery
    else:
        delivery = result.delivery if result else None
    attestation = delivery.attestation if delivery else None
    if attestation is None:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Export job {job_id} has no delivery attestation: only a completed, non-dry-run "
                "export delivers an attested artifact."
            ),
        )
    return attestation


@router.delete(
    "/{tenant_slug}/jobs/{job_id}",
    status_code=204,
    summary="Cancel an export job",
    description=(
        "Request cancellation. A job no worker has started is cancelled at once; a running "
        "one stops at its next stage boundary (or when its worker stops it). A job already in a "
        "terminal state is left unchanged (the request is a no-op). Same as "
        "`POST /v1/jobs/{job_id}/cancel`."
    ),
)
async def cancel_export_job(
    tenant_slug: str,
    job_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Response:
    # NB: return a Response (not `-> None`) — under `from __future__ import annotations`
    # FastAPI evaluates a `None` return annotation to NoneType and asserts that a 204
    # cannot carry a body. Mirrors the spec-import cancel route.
    _ = auth_data
    await engine_cancel_export_job(tenant_slug, job_id)
    return Response(status_code=204)
