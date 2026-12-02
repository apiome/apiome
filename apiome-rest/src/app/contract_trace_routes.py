"""``POST /v1/tenants/{tenant}/contracts/check-trace`` — check a workflow trace, SCT-4.3 (#7394).

The door of the trace check engine (SCT-4.2): a recorded run of an Arazzo workflow — a trace
document or a HAR — is mapped to the steps of the stored workflow and each step checked (its
operation, its success criteria, the values passed between steps, the order). **Nothing is
stored**: the check is counted (:func:`app.contracts_limits.count_contract_check`), not audited.

* Permission ``versions:view``; API key scope ``contracts:check``.
* Budgeted per workspace and the body read within the check limit, as ``…/contracts/check``.
* ``Accept: application/junit+xml``, ``text/markdown`` or ``application/sarif+json`` renders the
  report (:mod:`app.contract_trace_report`); anything else answers JSON.

See :mod:`app.contract_trace_service` for the request and :mod:`app.contract_trace_check` for the
report.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from .auth import validate_authentication
from .contract_check_report import negotiate_format
from .contract_settings_service import with_workspace_ignore
from .contract_check_service import CheckError, build_policy
from .contract_trace_report import render_trace_report
from .contract_trace_service import TraceCheckRequestBody, check_trace_request, parse_trace_check_request
from .contracts_limits import count_contract_check, enforce_contract_check_budget, read_contract_check_body
from .database import db
from .permissions import Action, Resource, enforce_permission

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["contracts"])

_KIND = "check-trace"
_REPORT_SCHEMA: Dict[str, Any] = {"type": "object", "additionalProperties": True}

_EXAMPLE: Dict[str, Any] = {
    "workflow": "project/checkout-flows/1.0.0",
    "trace": {
        "format": "apiome.contract.trace/v1",
        "workflow": "checkout",
        "inputs": {"sku": "A-1"},
        "steps": [
            {
                "request": {"method": "POST", "path": "/carts"},
                "response": {"status": 201, "body": {"contentType": "application/json", "json": {"id": 7}}},
            },
            {
                "request": {
                    "method": "POST",
                    "path": "/carts/7/items",
                    "body": {"contentType": "application/json", "json": {"sku": "A-1"}},
                },
                "response": {"status": 201},
            },
        ],
    },
    "profile": "balanced",
}


def _run(body_bytes: bytes, auth_data: Dict[str, Any], fmt: str) -> Response:
    """Everything after the body is read: permission, budget, parse, load, check, render.

    Args:
        body_bytes: The request body.
        auth_data: The authenticated principal.
        fmt: The negotiated report format.

    Returns:
        The rendered report.

    Raises:
        HTTPException: 403 without ``versions:view``; 429 over the budget; the :class:`CheckError`
            status (400, 404, 413, 422) with ``detail: {code, message, …}``.
    """
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW)
    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=403, detail="No tenant context for this credential.")
    enforce_contract_check_budget(str(tenant_id), _KIND)
    steps = 0
    try:
        body: TraceCheckRequestBody = parse_trace_check_request(body_bytes)
        policy = with_workspace_ignore(build_policy(body), db.execute_query, str(tenant_id))
        report, steps = check_trace_request(body, tenant_id=str(tenant_id), database=db, policy=policy)
    except CheckError as exc:
        count_contract_check(_KIND, "too-large" if exc.status_code == 413 else "invalid", steps)
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    count_contract_check(_KIND, "ok", steps)
    text, media_type = render_trace_report(report, fmt)
    return Response(content=text, media_type=media_type)


@router.post(
    "/{tenant_slug}/contracts/check-trace",
    summary="Check a workflow trace",
    description=(
        "Check a recorded run of an Arazzo workflow — its calls, in order — against the stored workflow and the "
        "OpenAPI version its steps call, and store nothing.\n\n"
        "- **`workflow`** — the version that stores the workflow: `project/{slug}/{version}` or "
        "`catalog/{item}/{version}`. **`workflow_id`** names the workflow; a trace document names its own.\n"
        "- **The trace** — exactly one of `trace` (an `apiome.contract.trace/v1` document) and `input` (raw "
        "text: trace JSON, or a HAR capture whose entries are the calls; `inputs` and `har_urls`, "
        "`har_methods`, `har_statuses` apply to a HAR). At most 5,000 calls.\n"
        "- **`spec`** — the OpenAPI version to check the steps against; left out, the one version the "
        "workflow's steps resolved to.\n"
        "- **Files not imported yet** (SCT-5.7) — `workflow_document` instead of `workflow` (an Arazzo file), and "
        "`spec_document` instead of `spec` (an OpenAPI or Swagger file), each `{name, content}` or "
        "`{name, archive, root?}` as for `…/contracts/check`. They are read in memory and never stored. A "
        "`workflow_document` needs `spec` or `spec_document`: its steps resolve to no stored version.\n"
        "- **Options** — `profile`, `mode`, `ignore` and `base_path`, as for `…/contracts/check`.\n\n"
        "Each call is mapped to a step (its `stepId`, or the operation it called among the steps that may come "
        "next) and checked: the operation (the same checks as `…/contracts/check`), the step's success criteria "
        "against the recorded response, the values passed between steps, and the declared outputs. The report "
        "has one entry per checked call, an `order` section (calls out of order, extra calls, steps no call "
        "reached) and a `summary`. `Accept: application/junit+xml`, `text/markdown` or "
        "`application/sarif+json` renders the same report with a step table.\n\n"
        "Requires `versions:view`; API keys need `contracts:check`."
    ),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": TraceCheckRequestBody.model_json_schema(), "example": _EXAMPLE},
            },
        }
    },
    response_class=Response,
    responses={
        200: {
            "description": "The trace report, in the format `Accept` asks for.",
            "content": {
                "application/json": {"schema": _REPORT_SCHEMA},
                "application/junit+xml": {"schema": {"type": "string"}},
                "text/markdown": {"schema": {"type": "string"}},
                "application/sarif+json": {"schema": {"type": "object"}},
            },
        },
        400: {"description": "`contracts-check-reference-invalid`: a malformed `workflow` or `spec` reference."},
        404: {
            "description": (
                "`contracts-check-reference-not-found` (the version is not visible) or "
                "`contracts-trace-workflow-not-found` (it stores no such workflow)."
            )
        },
        413: {
            "description": (
                "`contracts-check-too-large`, `contracts-check-limit-exceeded` (over 5,000 calls) or "
                "`contracts-check-spec-too-large` (a sent document over its limit)."
            )
        },
        422: {
            "description": (
                "`contracts-check-spec-document-invalid` (a sent document that cannot be read), "
                "`contracts-check-request-invalid`, `contracts-check-input-unreadable` (with `reason` and "
                "`location`), `contracts-check-policy-invalid`, `contracts-check-spec-unreadable` or "
                "`contracts-trace-spec-required` (name the OpenAPI version with `spec`)."
            )
        },
        429: {"description": "`contracts-check-rate-limited`: over the workspace's budget; see `Retry-After`."},
    },
)
async def check_contract_trace(
    tenant_slug: str,
    body_bytes: bytes = Depends(read_contract_check_body),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
    accept: Optional[str] = Header(default=None),
) -> Response:
    """Check a workflow trace.

    Args:
        tenant_slug: The tenant in the URL (the credential's tenant scopes every lookup).
        body_bytes: The request body, read within the body limit.
        auth_data: The authenticated principal.
        accept: The ``Accept`` header, choosing the report format.

    Returns:
        The report as JSON, JUnit XML, Markdown or SARIF.

    Raises:
        HTTPException: see :func:`_run`.
    """
    del tenant_slug
    return await run_in_threadpool(_run, body_bytes, auth_data, negotiate_format(accept))
