"""``POST /v1/browse/…/versions/{v}/check`` — Check a payload on published API pages, SCT-7.5 (#7416).

Anonymous, like the rest of ``/v1/browse``. What may be checked is decided in
:mod:`app.contract_public_check`; this module spends the budgets and reads the body, cheapest guard
first: the caller's budget, the body limit, the version and the project's switch, the project's
budget, then the check. Nothing is stored and nothing is audited; the check is counted.
"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .config import settings
from .contract_check_service import CheckError
from .contract_payload import is_payload
from .contract_public_check import (
    PublicCheckBody,
    check_public_input,
    find_public_version,
    public_spec,
    read_public_input,
)
from .contracts_limits import (
    KIND_PUBLIC_CHECK,
    count_contract_check,
    enforce_public_check_project_budget,
    read_public_check_body,
)
from .database import db

__all__ = ["router"]

router = APIRouter(prefix="/v1/browse", tags=["browse"])

_EXAMPLE: Dict[str, Any] = {
    "exchange": {
        "operation": {"method": "GET", "path": "/pets/{petId}"},
        "request": {"method": "GET", "path": "/pets/1"},
        "response": {"status": 200, "body": {"contentType": "application/json", "json": {"id": 1, "name": "Rex"}}},
    }
}


def _run(tenant_slug: str, project_slug: str, version_slug: str, body_bytes: bytes) -> Dict[str, Any]:
    """Everything after the body is read. Runs in the thread pool.

    Args:
        tenant_slug: The organization's slug.
        project_slug: The project's slug.
        version_slug: The version's label.
        body_bytes: The request body.

    Returns:
        The public report.

    Raises:
        HTTPException: The :class:`CheckError` status with ``detail: {code, message, …}``; 429 over
            the project's budget.
    """
    try:
        row = find_public_version(db, tenant_slug, project_slug, version_slug)
        enforce_public_check_project_budget(str(row["id"]))
        checked = read_public_input(body_bytes)
        report = check_public_input(
            public_spec(db, row, tenant_slug, for_payload=is_payload(checked)),
            checked,
            time_budget_seconds=settings.contracts_public_check_time_budget_seconds,
        )
    except CheckError as exc:
        count_contract_check(KIND_PUBLIC_CHECK, "too-large" if exc.status_code == 413 else "invalid")
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    count_contract_check(KIND_PUBLIC_CHECK, "ok", 1)
    return report


@router.post(
    "/tenants/{tenant_slug}/projects/{project_slug}/versions/{version_slug}/check",
    summary="Check a payload against a published public version (no auth)",
    description=(
        "Check **one** exchange — a request, a response or both — or **one** payload for a schema against a "
        "published, public version, without an account. Nothing is stored. The anonymous counterpart of "
        "`POST /v1/tenants/{tenant_slug}/contracts/check`; "
        "Browse's **Check a payload** calls it.\n\n"
        "Send exactly one of `exchange` and `payload`. `payload` (SCT-9.11) is an `apiome.contract.payload/v1` "
        "document: the payload and the schema's name or JSON Pointer; the version must be OpenAPI and needs no "
        "operations. Both spend the same limits.\n\n"
        "It is checked against the document `GET /v1/schema` serves (operations marked `x-private` are "
        "not in it), with the `balanced` profile and the `provider` reading. There is no batch, raw text, spec "
        "upload, ignore rule or base path. The report is the check report with `exchanges` (one entry) and "
        "`verdict`, without the summary and coverage.\n\n"
        "Limits: `contracts_public_check_rate_limit_per_minute` checks per address, "
        "`contracts_public_check_project_rate_limit_per_minute` per project, a body of "
        "`contracts_public_check_max_bytes`, and `contracts_public_check_time_budget_seconds` of validation. The "
        "project's owner can turn the check off (`publicPayloadCheck` on the project)."
    ),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": PublicCheckBody.model_json_schema(), "example": _EXAMPLE}},
        }
    },
    response_class=JSONResponse,
    responses={
        200: {
            "description": "The check report of the one exchange or payload.",
            "content": {"application/json": {"schema": {"type": "object", "additionalProperties": True}}},
        },
        403: {"description": "`contracts-public-check-disabled`: the project's owner turned the check off."},
        404: {
            "description": (
                "`contracts-check-reference-not-found`: no published public version matches the slugs (private, "
                "draft and unknown versions are indistinguishable)."
            )
        },
        413: {
            "description": (
                "`contracts-check-too-large` (body over the limit), `contracts-check-limit-exceeded` or "
                "`contracts-check-over-time-budget`."
            )
        },
        422: {
            "description": (
                "`contracts-check-request-invalid` (not one exchange or one payload), "
                "`contracts-check-input-unreadable` or `contracts-check-spec-unreadable` (the version has no HTTP "
                "operations or, for a payload, is not OpenAPI)."
            )
        },
        429: {"description": "`contracts-check-rate-limited`: over a budget; see `Retry-After`."},
    },
)
async def check_public_payload(
    tenant_slug: str,
    project_slug: str,
    version_slug: str,
    body_bytes: bytes = Depends(read_public_check_body),
) -> JSONResponse:
    """Check one exchange, or one payload for a schema, against a published, public version.

    Args:
        tenant_slug: The organization's slug.
        project_slug: The project's slug.
        version_slug: The version's label.
        body_bytes: The request body, within the public limit.

    Returns:
        The report; never cached.

    Raises:
        HTTPException: See :func:`_run`.
    """
    report = await run_in_threadpool(_run, tenant_slug, project_slug, version_slug, body_bytes)
    return JSONResponse(report, headers={"Cache-Control": "no-store"})
