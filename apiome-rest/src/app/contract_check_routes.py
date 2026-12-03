"""``POST /v1/tenants/{tenant}/contracts/check`` — check exchanges against a version, SCT-2.5 (#7382).

The one door of the check engine (SCT-EPIC-2): the UI's Check page, ``apiome contract check``, CI
and agents all send exchanges here and read the same report. **Nothing is stored**: the check is
counted (:func:`app.contracts_limits.count_contract_check`), not audited.

* Permission ``versions:view`` (a check reads the version); API key scope ``contracts:check``.
* Budgeted per workspace (``contracts_check_rate_limit_per_minute``, ``429``), the body read as a
  stream up to ``contracts_check_max_bytes`` (``413``), the batch checked within
  ``contracts_check_time_budget_seconds`` or refused whole (``413``).
* ``Accept: application/junit+xml``, ``text/markdown`` or ``application/sarif+json`` renders the
  report (:mod:`app.contract_check_report`); anything else answers JSON.

See :mod:`app.contract_check_service` for the request, the reference grammar and the report.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from .auth import validate_authentication
from .config import settings
from .contract_check_batch import check_batch
from .contract_check_report import negotiate_format, render_report
from .contract_settings_service import with_workspace_ignore
from .contract_check_service import (
    CheckError,
    CheckRequestBody,
    build_policy,
    load_spec,
    parse_check_request,
    read_exchanges,
    read_payloads,
)
from .contract_local_spec import load_local_spec
from .contracts_limits import count_contract_check, enforce_contract_check_budget, read_contract_check_body
from .database import db
from .permissions import Action, Resource, enforce_permission

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["contracts"])

_REPORT_SCHEMA: Dict[str, Any] = {"type": "object", "additionalProperties": True}

_EXAMPLE: Dict[str, Any] = {
    "spec": "project/petstore/1.0.0",
    "exchanges": {
        "format": "apiome.contract.exchange/v1",
        "exchanges": [
            {
                "name": "Get one pet",
                "request": {"method": "GET", "url": "https://api.example.com/pets/1"},
                "response": {
                    "status": 200,
                    "headers": [{"name": "Content-Type", "value": "application/json"}],
                    "body": {"contentType": "application/json", "json": {"id": 1, "name": "Rex"}},
                },
            }
        ],
    },
    "profile": "balanced",
    "mode": "provider",
    "ignore": [{"code": "request.header.undeclared", "reason": "The gateway adds X-Trace-Id."}],
}


def _run(body_bytes: bytes, auth_data: Dict[str, Any], fmt: str) -> Response:
    """Everything after the body is read: permission, budget, parse, resolve, check, render.

    Runs in the thread pool (it reads the database and checks up to 5,000 exchanges).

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
    enforce_contract_check_budget(str(tenant_id), "check")
    exchanges = 0
    try:
        body: CheckRequestBody = parse_check_request(body_bytes)
        policy = with_workspace_ignore(build_policy(body), db.execute_query, str(tenant_id))
        items = read_exchanges(body)
        payloads = read_payloads(body)
        exchanges = len(items) + len(payloads)
        # A payload needs a schema, not an operation, so a spec with nothing to call is read for it.
        options: Dict[str, Any] = {"require_operations": False} if payloads else {}
        spec = (
            load_local_spec(body.spec_document, **options)
            if body.spec_document is not None
            else load_spec(str(body.spec), tenant_id=str(tenant_id), database=db, **options)
        )
        report = check_batch(
            spec,
            items,
            payloads,
            policy=policy,
            mode=body.mode,
            base_path=body.base_path,
            time_budget_seconds=settings.contracts_check_time_budget_seconds,
        )
    except CheckError as exc:
        count_contract_check("check", "too-large" if exc.status_code == 413 else "invalid", exchanges)
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    count_contract_check("check", "ok", exchanges)
    text, media_type = render_report(report, fmt)
    return Response(content=text, media_type=media_type)


@router.post(
    "/{tenant_slug}/contracts/check",
    summary="Check exchanges against a version",
    description=(
        "Check recorded HTTP exchanges — requests, responses or both — event messages, GraphQL calls "
        "and gRPC calls against one version of a spec, and store nothing.\n\n"
        "- **`spec`** — `project/{slug}/{version}` or `catalog/{item}/{version}`; `{version}` is a version "
        "label (drafts included), a revision id, `latest` (the newest revision) or `latest-published` (a "
        "project's newest published revision).\n"
        "- **`spec_document`** — instead of `spec`, a spec file not imported yet (SCT-5.7): `{name, content}` for "
        "one OpenAPI 3.x or Swagger file, or `{name, archive, root?}` with a base64 zip or tar of a spec split "
        "across files. It is normalized in memory by the import's normalizer, checked as a version would be, "
        "and never stored; at most `contracts_check_spec_max_bytes` (5 MiB) — "
        "`413 contracts-check-spec-too-large`, `422 contracts-check-spec-document-invalid`.\n"
        "- **Exchanges** — at most one of `exchanges` (an `apiome.contract.exchange/v1` document, one "
        "exchange or an array) and `input` (raw text: exchange JSON, a HAR capture, HTTP messages, a curl "
        "command, event messages, GraphQL calls or gRPC calls; `source` says which, detected otherwise). At "
        "most 5,000 exchanges, 2 MiB per body. One of them is required unless `payloads` is sent.\n"
        "- **Payloads** (SCT-9.7) — `payloads` is a list of `apiome.contract.payload/v1` documents (`schema`, `body`, "
        "optional `name` and `expect`), alone or beside the exchanges. Each is checked against the schema it names "
        "(`payload.*` codes) as a schema case of a saved contract is: a schema the version does not have fails with "
        "`payload.target`. The report lists them after the exchanges with `kind: schema` and `target`. With "
        "`payloads` a version that declares nothing to call is read for its schemas, and its exchanges are "
        "`unchecked`. Exchanges and payloads together are at most 5,000.\n"
        "- **Event messages** (SCT-8.1) — an exchange with `protocol: message` carries a `message` (`channel`, "
        "`messageId`, `key`, `correlationId`, `headers`, `payload`) instead of a request and response, and is "
        "checked against the version's AsyncAPI document: it is resolved to a channel (by id or address "
        "template) and one of its messages (by `messageId`, correlation id or payload), then its content type, "
        "headers, Kafka key, correlation id and payload — JSON Schema, Avro or Protobuf — are checked "
        "(`message.*` codes). `source: message` reads messages written plainly: one, an array or "
        "`{messages: [...]}` of `{channel, messageId, key, correlationId, headers, contentType, payload | "
        "payloadBase64}`. A message that lands on no single message of the version is `unchecked`.\n"
        "- **GraphQL calls** (SCT-8.2) — an exchange with `protocol: graphql` is an HTTP exchange whose request "
        "carries a GraphQL document, and is checked against the version's GraphQL schema: the document (unknown "
        "fields and arguments, argument types; deprecated fields are warnings), `operationName`, the variables, "
        "and the response — its `data` against what the document selects, and the shape of its `errors` "
        "(`graphql.*` codes). `source: graphql` reads calls written plainly: one or an array of `{query, "
        "variables, operationName, response, status}`. A version without a GraphQL schema, or a request without "
        "a readable document, leaves the call `unchecked`.\n"
        "- **gRPC calls** (SCT-8.3) — an exchange with `protocol: grpc` names its `operation` as `{service, "
        "method}`, and its `request` and `response` carry `headers` (the metadata), a `body` (the message as "
        "proto3 JSON, or its wire bytes as `base64`) and, on the response, a gRPC `status`. Both messages are "
        "checked against the version's protobuf descriptors (`grpc.*` codes). `source: grpc` reads calls written "
        "plainly: one or an array of `{service, method, request, reply, status}`. A streaming method is "
        "`unsupported`, and descriptors that cannot be built leave the call `unchecked`.\n"
        "- **Options** — `profile` (`strict`, `balanced`, `lenient`), `mode` (`provider` or `consumer` "
        "reading of responses), `ignore` rules (`code`, `pointer`, `operation`, a required `reason`, an "
        "optional `expires`) and `base_path` (replaces the spec's servers).\n\n"
        "The report has one entry per exchange (verdict `passed`, `failed` or `unchecked`, the resolved "
        "operation and the findings), a `summary` (counts by verdict, by operation and by code), `coverage` "
        "(every operation, message, root field and unary method of the version and how many exchanges reached "
        "it) and the expired "
        "ignore rules. "
        "`Accept: application/junit+xml`, `text/markdown` or `application/sarif+json` renders the same report "
        "in that format.\n\n"
        "A batch is checked whole within the time budget or refused (`413 contracts-check-over-time-budget`) — "
        "never answered in part. Requires `versions:view`; API keys need `contracts:check`."
    ),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": CheckRequestBody.model_json_schema(), "example": _EXAMPLE},
            },
        }
    },
    response_class=Response,
    responses={
        200: {
            "description": "The check report, in the format `Accept` asks for.",
            "content": {
                "application/json": {"schema": _REPORT_SCHEMA},
                "application/junit+xml": {"schema": {"type": "string"}},
                "text/markdown": {"schema": {"type": "string"}},
                "application/sarif+json": {"schema": {"type": "object"}},
            },
        },
        400: {"description": "`contracts-check-reference-invalid`: a malformed, registry or type-qualified reference."},
        404: {"description": "`contracts-check-reference-not-found`: the project, item or version is not visible."},
        413: {
            "description": (
                "`contracts-check-too-large` (body over the limit), `contracts-check-limit-exceeded` (over 5,000 "
                "exchanges or a body over 2 MiB), `contracts-check-spec-too-large` (a `spec_document` over its limit) "
                "or `contracts-check-over-time-budget` (split the batch)."
            )
        },
        422: {
            "description": (
                "`contracts-check-spec-document-invalid` (a `spec_document` that is not OpenAPI or Swagger, or "
                "cannot be read), `contracts-check-request-invalid`, `contracts-check-input-unreadable` (with "
                "`reason`, `line`, `index`, `location`), `contracts-check-policy-invalid` or "
                "`contracts-check-spec-unreadable` (the version has no HTTP operations, no AsyncAPI "
                "channels and no GraphQL schema, and is not protobuf)."
            )
        },
        429: {"description": "`contracts-check-rate-limited`: over the workspace's budget; see `Retry-After`."},
    },
)
async def check_contract_exchanges(
    tenant_slug: str,
    body_bytes: bytes = Depends(read_contract_check_body),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
    accept: Optional[str] = Header(default=None),
) -> Response:
    """Check exchanges against a version.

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
