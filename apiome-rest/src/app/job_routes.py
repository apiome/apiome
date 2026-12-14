"""The job resource: read, list and cancel any background job (JOB-1.7, #7905).

* ``GET /v1/jobs/{job_id}`` — the job's state, progress, attempts, result reference and error, with
  ``ETag`` / ``If-None-Match`` (``304``) and, while unfinished, ``Retry-After``.
* ``GET /v1/jobs/{job_id}/result`` — the answer of an operation whose work ran in a worker
  (``202`` while it runs), read from the row or object storage (JOB-1.16, #7999).
* ``POST /v1/jobs/{job_id}/cancel`` and ``DELETE /v1/jobs/{job_id}`` — cancel it: at once while it is
  queued, at its next safe point while it runs.
* ``GET /v1/tenants/{tenant_slug}/jobs`` — the tenant's jobs, newest first, paged by cursor.

A job belongs to one tenant. A caller reads or cancels it only with access to that tenant (a JWT
member, or an API key of that tenant); for anyone else, and for installation-wide work, the job does
not exist (``404``). Every read goes through apiome-rest to the job row: clients never read the
database, and never call a worker.

The rules every job-creating operation follows (submit-and-wait, polling guidance) are in
:mod:`app.job_api`.
"""

from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .auth import validate_authentication
from .database import db
from .job_api import (
    JobListResponse,
    JobResource,
    conditional_response,
    job_location,
    job_resource,
    job_retry_after,
    status_read_responses,
)
from .job_contract import Job, JobState
from .job_results import job_outcome_response
from .keyset_pagination import (
    cursor_query,
    encode_time_id_cursor,
    limit_query,
    parse_time_id_cursor,
)
from .permissions import Action, Resource, enforce_permission

__all__ = [
    "CANCEL_PERMISSIONS",
    "FEATURE_CANCEL",
    "RESULT_PERMISSIONS",
    "cancel_permission",
    "router",
    "tenant_router",
]

router = APIRouter(prefix="/v1/jobs", tags=["jobs"])
tenant_router = APIRouter(prefix="/v1/tenants", tags=["jobs"])

_NOT_FOUND = "Job not found"

#: The permission a cancel needs, by job family (the kind's name up to its first dot). A family
#: missing here needs ``projects:edit``. Add a family when its first kind moves onto the queue.
CANCEL_PERMISSIONS: Dict[str, tuple[Resource, Action]] = {
    "import": (Resource.IMPORTS, Action.DELETE),
    # Conversion and round-trip (JOB-1.16): the grant a committed conversion needs.
    "convert": (Resource.PROJECTS, Action.CREATE),
    # ``sdk.publish`` (JOB-1.17, #8000): whoever may publish may call a publish off.
    "sdk": (Resource.VERSIONS, Action.PUBLISH),
    # ``contract.run`` (JOB-1.18, #8001): whoever may start a run may call it off.
    "contract": (Resource.CONTRACTS, Action.CREATE),
    # ``pact.commit_status`` (JOB-1.18): whoever may retry a status may call its send off.
    "pact": (Resource.PACTS, Action.EDIT),
    # ``mcp.discovery``, ``mcp.health_check``, ``mcp.probe`` (JOB-1.19, #8002): whoever may start a
    # discovery or a probe may call it off.
    "mcp": (Resource.MCP_CATALOG, Action.EDIT),
}

_DEFAULT_CANCEL_PERMISSION = (Resource.PROJECTS, Action.EDIT)

#: The permission reading a job's result needs, by job kind: the same grant the operation that
#: submitted it checks, so ``GET /v1/jobs/{id}/result`` never shows an answer its own route would
#: refuse. A kind missing here needs only access to the job's tenant, as its route does (a
#: conversion preview and an export round-trip are open to every member; see
#: ``docs/export-permission-matrix.json``). Add a kind when its route checks a grant of its own.
RESULT_PERMISSIONS: Dict[str, tuple[Resource, Action]] = {
    # A committed conversion (JOB-1.16): its route needs ``projects:create``.
    "convert.commit": (Resource.PROJECTS, Action.CREATE),
    # An active MCP probe run (JOB-1.19): its route needs ``mcp_catalog:edit``.
    "mcp.probe": (Resource.MCP_CATALOG, Action.EDIT),
}

def cancel_permission(kind: str) -> tuple[Resource, Action]:
    """The permission cancelling a job of ``kind`` needs (see :data:`CANCEL_PERMISSIONS`).

    A feature's own cancel route (``DELETE …/lint/runs/{job_id}``) checks the same one, so both
    ways to cancel a job ask the same of the caller.
    """
    return CANCEL_PERMISSIONS.get(str(kind).split(".", 1)[0], _DEFAULT_CANCEL_PERMISSION)

#: A feature's own cancel, by job kind, for kinds that keep a status record of their own beside the
#: job row (so both settle together). Each takes ``(tenant_slug, job_id)``.
FEATURE_CANCEL: Dict[str, Callable[[str, str], Awaitable[None]]] = {}


async def _cancel_spec_import(tenant_slug: str, job_id: str) -> None:
    """``import.spec``: the import's own cancel, which also settles its poll payload."""
    from .spec_import_engine import cancel_spec_import_job

    await cancel_spec_import_job(tenant_slug, job_id)


async def _cancel_export(tenant_slug: str, job_id: str) -> None:
    """``export.run``: the export's own cancel, which also settles its poll payload (JOB-1.14)."""
    from .export_job_engine import cancel_export_job

    await cancel_export_job(tenant_slug, job_id)


FEATURE_CANCEL["import.spec"] = _cancel_spec_import
FEATURE_CANCEL["export.run"] = _cancel_export


async def _cancel_contract_run(tenant_slug: str, job_id: str) -> None:
    """``contract.run``: cancel the job and close its run when it had not started (JOB-1.18)."""
    from .contract_run_jobs import cancel_contract_run_feature

    await cancel_contract_run_feature(tenant_slug, job_id)


FEATURE_CANCEL["contract.run"] = _cancel_contract_run


async def _cancel_mcp_discovery(tenant_slug: str, job_id: str) -> None:
    """``mcp.discovery``: cancel the job and close its discovery row when it had not started (JOB-1.19)."""
    from .mcp_discovery_jobs import cancel_discovery_feature

    await cancel_discovery_feature(tenant_slug, job_id)


async def _cancel_mcp_probe(tenant_slug: str, job_id: str) -> None:
    """``mcp.probe``: cancel the job and close its probe run when it had not started (JOB-1.19)."""
    from .mcp_probe_jobs import cancel_probe_feature

    await cancel_probe_feature(tenant_slug, job_id)


FEATURE_CANCEL["mcp.discovery"] = _cancel_mcp_discovery
FEATURE_CANCEL["mcp.probe"] = _cancel_mcp_probe


def _queue_get(job_id: str) -> Optional[Job]:
    """The job, read through :mod:`app.job_submit` (so tests' queue applies)."""
    from .job_submit import get_job

    return get_job(job_id)


async def _authorized_job(
    request: Request, job_id: str, authorization: Optional[str], x_api_key: Optional[str]
) -> tuple[Job, str, Dict[str, Any]]:
    """Read a job and check the caller may see it.

    Args:
        request: The request (API key scopes are checked against its path).
        job_id: The job.
        authorization: The ``Authorization`` header.
        x_api_key: The ``X-API-Key`` header.

    Returns:
        ``(job, tenant_slug, auth_data)``.

    Raises:
        HTTPException: ``401`` without credentials; ``404`` when there is no such job, it is
            installation-wide, or the caller has no access to its tenant.
    """
    if not authorization and not x_api_key:
        # Same answer as every tenant route, before anything is read.
        validate_authentication(request, "", authorization, x_api_key)
    job = await asyncio.to_thread(_queue_get, job_id)
    if job is None or job.tenant_id is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    tenant_slug = await asyncio.to_thread(db.get_tenant_slug_by_id, job.tenant_id)
    if not tenant_slug:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    try:
        auth_data = await run_in_threadpool(
            validate_authentication, request, tenant_slug, authorization, x_api_key
        )
    except HTTPException as exc:
        if exc.status_code == 403:
            # Another tenant's job does not exist for this caller.
            raise HTTPException(status_code=404, detail=_NOT_FOUND) from exc
        raise
    return job, tenant_slug, auth_data


@router.get(
    "/{job_id}",
    response_model=JobResource,
    summary="Get a job",
    description=(
        "Any background job's state (`queued`, `running`, `succeeded`, `failed`, `cancelled`), "
        "progress, attempts, result and error. While the job is unfinished the response carries "
        "`Retry-After`; send the `ETag` back in `If-None-Match` and an unchanged job answers `304`. "
        "A job-creating operation's `202` names this resource in its `Location` header."
    ),
    responses=status_read_responses(),
)
async def get_job(
    request: Request,
    job_id: str = Path(..., description="The job id (an import's `job_id` is one)."),
    authorization: Optional[str] = Header(None),
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
) -> Response:
    """Read one job.

    Args:
        request: The request.
        job_id: The job.
        authorization: Bearer token.
        x_api_key: API key.

    Returns:
        The job resource (``200``), or ``304`` when ``If-None-Match`` still matches.

    Raises:
        HTTPException: ``401`` / ``404`` (see :func:`_authorized_job`).
    """
    job, _slug, _auth = await _authorized_job(request, job_id, authorization, x_api_key)
    return conditional_response(request, job_resource(job), retry_after=job_retry_after(job))


@router.get(
    "/{job_id}/result",
    response_model=None,
    summary="Get a job's result",
    description=(
        "The answer of a job-creating operation whose work ran in a worker (conversion and "
        "round-trip, JOB-1.16): `202` with the job resource and `Retry-After` while the job is "
        "unfinished; once it succeeded, the response the operation would have given, with its own "
        "status (a `200` result, or a refusal such as `404` or `422`), read from the job row or, "
        "for a large result, from object storage (`result_ref`). A failed or cancelled job answers "
        "`409` with its error; a large result no longer stored answers `410`. A kind that keeps "
        "its own status (`import.spec`) answers `200` with the job's small result. Reading the "
        "result needs the grant its operation needs: `projects:create` for a committed conversion "
        "(`convert.commit`); a preview or a round-trip needs only access to the job's tenant."
    ),
    responses={
        202: {"model": JobResource, "description": "The job is unfinished; poll again after `Retry-After`."},
        403: {
            "description": (
                "The caller lacks the grant the job's operation needs "
                "(`projects:create` for `convert.commit`)."
            )
        },
        409: {"description": "The job failed or was cancelled: `detail`, `job_id`, `state`."},
        410: {"description": "The job's large result is no longer stored; submit the work again."},
    },
)
async def get_job_result(
    request: Request,
    job_id: str = Path(..., description="The job id."),
    authorization: Optional[str] = Header(None),
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
) -> Response:
    """Read one job's answer.

    Args:
        request: The request.
        job_id: The job.
        authorization: Bearer token.
        x_api_key: API key.

    Returns:
        ``202`` with the job resource while it runs; then its answer (see the route description).

    Raises:
        HTTPException: ``401`` / ``404`` (see :func:`_authorized_job`); ``403`` without the
            grant :data:`RESULT_PERMISSIONS` names for the job's kind.
    """
    job, _slug, auth_data = await _authorized_job(request, job_id, authorization, x_api_key)
    permission = RESULT_PERMISSIONS.get(job.kind)
    if permission is not None:
        resource, action = permission
        await run_in_threadpool(enforce_permission, db, auth_data, resource, action)
    outcome =await asyncio.to_thread(job_outcome_response, job)
    if outcome is not None:
        return outcome
    location = job_location(job.id)
    headers = {
        "Location": location,
        "Retry-After": str(job_retry_after(job) or 1),
        "Cache-Control": "private, no-cache",
    }
    return JSONResponse(job_resource(job).model_dump(mode="json"), status_code=202, headers=headers)


async def _cancel(
    request: Request, job_id: str, authorization: Optional[str], x_api_key: Optional[str]
) -> JobResource:
    """Cancel one job and return it as it is now.

    A queued job is cancelled at once; a running one gets ``cancel_requested`` and stops at its
    next safe point; a finished job is returned unchanged. A kind with a status record of its own
    (:data:`FEATURE_CANCEL`) is cancelled through its feature, so both records agree.

    Raises:
        HTTPException: ``401`` / ``403`` / ``404``.
    """
    job, tenant_slug, auth_data = await _authorized_job(request, job_id, authorization, x_api_key)
    resource, action = cancel_permission(job.kind)
    await run_in_threadpool(enforce_permission, db, auth_data, resource, action)
    feature_cancel = FEATURE_CANCEL.get(job.kind)
    if feature_cancel is not None:
        await feature_cancel(tenant_slug, job.id)
    else:
        from .job_submit import job_queue

        await asyncio.to_thread(job_queue().request_cancel, job.id, job.tenant_id)
    current = await asyncio.to_thread(_queue_get, job.id)
    return job_resource(current or job)


@router.post(
    "/{job_id}/cancel",
    response_model=JobResource,
    summary="Cancel a job",
    description=(
        "Cancel a queued job at once, or ask a running one to stop at its next safe point "
        "(`cancel_requested` turns true; poll until `done`). A finished job is returned unchanged."
    ),
)
async def cancel_job(
    request: Request,
    job_id: str = Path(..., description="The job id."),
    authorization: Optional[str] = Header(None),
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
) -> JobResource:
    """``POST /v1/jobs/{job_id}/cancel`` — see :func:`_cancel`."""
    return await _cancel(request, job_id, authorization, x_api_key)


@router.delete(
    "/{job_id}",
    response_model=JobResource,
    summary="Cancel a job (DELETE)",
    description="The same as `POST /v1/jobs/{job_id}/cancel`.",
)
async def delete_job(
    request: Request,
    job_id: str = Path(..., description="The job id."),
    authorization: Optional[str] = Header(None),
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
) -> JobResource:
    """``DELETE /v1/jobs/{job_id}`` — see :func:`_cancel`."""
    return await _cancel(request, job_id, authorization, x_api_key)


def _parse_states(state: Optional[List[str]]) -> Optional[List[JobState]]:
    """The ``state`` filter as job states.

    Raises:
        HTTPException: ``422`` naming the states allowed.
    """
    if not state:
        return None
    parsed: List[JobState] = []
    for raw in state:
        for part in str(raw).split(","):
            value = part.strip()
            if not value:
                continue
            try:
                parsed.append(JobState(value))
            except ValueError as exc:
                allowed = ", ".join(s.value for s in JobState)
                raise HTTPException(
                    status_code=422, detail=f"Unknown job state {value!r}; use one of: {allowed}."
                ) from exc
    return parsed or None


@tenant_router.get(
    "/{tenant_slug}/jobs",
    response_model=JobListResponse,
    summary="List the tenant's jobs",
    description=(
        "The tenant's background jobs, newest first. Filter by `state` (repeat it, or separate "
        "states with commas) and `kind`. Pages by `cursor`: pass the previous page's `next_cursor` "
        "until `has_more` is false. Finished jobs are kept for `APIOME_JOB_RETENTION_HOURS`."
    ),
)
async def list_jobs(
    tenant_slug: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
    limit: int = limit_query(),
    cursor: Optional[str] = cursor_query(),
    state: Optional[List[str]] = Query(
        None, description="Only jobs in these states: queued, running, succeeded, failed, cancelled."
    ),
    kind: Optional[str] = Query(None, max_length=200, description="Only jobs of this kind, such as `import.spec`."),
) -> JobListResponse:
    """List one page of the tenant's jobs.

    Args:
        tenant_slug: The tenant.
        auth_data: The caller, with access to the tenant.
        limit: Page size.
        cursor: Where the page starts.
        state: State filter.
        kind: Kind filter.

    Returns:
        The page.

    Raises:
        HTTPException: ``400`` for a malformed cursor, ``422`` for an unknown state.
    """
    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=403, detail="Tenant id missing from authentication context.")
    states = _parse_states(state)
    before = parse_time_id_cursor(cursor)
    from .job_submit import job_queue

    jobs = await asyncio.to_thread(
        lambda: job_queue().list_jobs(
            str(tenant_id), limit=limit + 1, states=states, kind=kind, before=before
        )
    )
    page = jobs[:limit]
    has_more = len(jobs) > limit
    next_cursor = (
        encode_time_id_cursor(page[-1].created_at, page[-1].id) if has_more and page else None
    )
    return JobListResponse(
        jobs=[job_resource(j) for j in page], limit=limit, has_more=has_more, next_cursor=next_cursor
    )
