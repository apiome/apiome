"""``POST /v1/tenants/{tenant_slug}/schemas/{schema_ref}/validate`` — IXH-5.1 (#5113).

The REST surface of the instance-validation service (:mod:`app.schema_instance_service`).

``schema_ref`` is a **path-shaped** reference (``project/petstore/1.0.0/Pet``), so the route
declares it with the ``:path`` converter and the whole tail up to ``/validate`` is the reference.
That is deliberate: an ASGI server percent-decodes ``scope["path"]`` before routing, so a
``%2F``-encoded reference in a single segment would be split back apart and never match. The
grammar avoids ``#`` for the same class of reason — a fragment is never transmitted to a server.

The endpoint is read-only and gated on ``types:view``: validating a payload reads a schema and
writes nothing at all — no job, no revision, no audit row. A Contracts report (SCT-9.3, #7478) needs no
other role: ``profile``, ``mode`` or ``ignore`` adds it to the same answer (:mod:`app.schema_check_service`).
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from .auth import validate_authentication
from .contract_check_report import negotiate_format, render_report
from .contract_check_service import CheckError
from .database import db
from .gate_report_emit import GATE_FORMAT_JSON
from .permissions import Action, Resource, enforce_permission
from .schema_check_service import check_schema_instance
from .schema_instance_service import (
    SchemaInstanceValidationRequest,
    SchemaInstanceValidationResponse,
    SchemaReferenceError,
)

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["schema-validation"])


@router.post(
    "/{tenant_slug}/schemas/{schema_ref:path}/validate",
    response_model=SchemaInstanceValidationResponse,
    summary="Validate a JSON or XML payload against a cataloged schema",
    description=(
        "Answer 'does this payload satisfy this schema?' for any schema Apiome holds "
        "(IXH-5.1). Nothing is persisted.\n\n"
        "**Addressing.** ``schema_ref`` is a path-shaped reference naming one of three "
        "sources:\n\n"
        "* ``project/{project_slug}/{version}[/{type}]`` — a publishable Project's revision;\n"
        "* ``catalog/{item}/{version}[/{type}]`` — a Catalog item's revision, by slug or id;\n"
        "* ``registry/{namespace}/{name}`` — a type-registry type, addressed by the same path "
        "a relative ``$ref`` inside the registry would use.\n\n"
        "``{version}`` is a source-declared version label (``1.0.0``), a revision id, or "
        "``latest``. ``{type}`` names one canonical type by its stable key (``acme.Pet``) or "
        "its source name (``Pet``); omit it to address the whole revision, which XML "
        "validation needs and which JSON validation accepts when the revision defines exactly "
        "one type.\n\n"
        "**Which schema.** A type of an OpenAPI 3.x or Swagger 2.0 revision (imported, or built "
        "in the Designer) is checked against the schema of that name in the revision's OpenAPI "
        "document — the document a contract check reads — with every ``$ref`` resolved inside "
        "that document, so ``additionalProperties``, ``nullable``, ``allOf`` / ``oneOf`` / "
        "``anyOf`` and every other keyword the spec writes is enforced; the response says "
        "``source.projected: false`` and ``source.coordinates.schema_pointer`` names the schema "
        "(SCT-9.1). A registry type is used as stored. A type of any other format is checked "
        "against a JSON Schema projected from the canonical model (``source.projected: true``), "
        "which enforces only what that model carries.\n\n"
        "**Findings** carry the JSON Pointer into the instance, the failing keyword, what the "
        "schema expected, what the instance actually held, a human-readable message, and the "
        "JSON Pointer into the schema. Order is deterministic — instance pointer (array "
        "indices numerically), then schema pointer, keyword, message — so two runs over the "
        "same input are byte-identical and reports diff cleanly across revisions.\n\n"
        "**``valid`` is never guessed.** It is ``true`` only when a validator ran and found "
        "nothing, ``false`` only when a validator ran and found something, and ``null`` "
        "whenever no validator ran — for instance on a deployment without the XML toolchain, "
        "which reports ``validated: false`` with an ``ADAPTER_UNAVAILABLE`` diagnostic rather "
        "than passing an unchecked payload.\n\n"
        "**A schema without a name.** ``pointer`` with a version reference (no ``{type}``) names any schema "
        "of the version's OpenAPI document by RFC 6901 pointer; ``GET …/targets`` lists the component schemas "
        "and the inline bodies. A pointer to anything but a schema is refused (SCT-9.3).\n\n"
        "**A Contracts report.** With ``profile``, ``mode`` or ``ignore`` the response adds ``report``: the "
        "verdict of a contract check (``passed``, ``failed`` or ``unchecked``) with ``payload.*`` findings, as "
        "one entry of ``apiome.contract.check-report/v1`` with ``kind: schema`` and ``target``. The workspace's "
        "ignore rules apply after the request's. ``valid`` and ``findings`` stay the plain JSON Schema "
        "validation, whatever the options; so do ``max_findings`` and ``assert_formats``, which never change "
        "the report. A payload that cannot be checked, and a schema that is not OpenAPI, is ``unchecked`` with "
        "the reason. With one of the three options, ``Accept: application/junit+xml``, ``text/markdown`` or "
        "``application/sarif+json`` answers with the report alone in that format. Without them the response "
        "has no ``report`` and is always JSON.\n\n"
        "**A file that is not imported.** With ``spec_document`` (``{name, content}``, or a base64 ``archive`` "
        "with a ``root``) the payload is checked against that OpenAPI 3.x, Swagger 2.0 or JSON Schema (draft 04 "
        "to 2020-12) document, and ``schema_ref`` is ``local`` or ``local/{schema name}``: a component schema, "
        "or one under ``$defs`` / ``definitions``; ``local`` alone is the JSON Schema file's own schema, or the "
        "document's only component. ``pointer`` may take the name's place. An OpenAPI file gives the verdicts of "
        "the same file imported as a version. The document is read in memory and never stored, may be as large "
        "as one sent to ``POST …/contracts/check``, and the request counts once against the workspace's check "
        "budget (SCT-9.4).\n\n"
        "**Find the schema.** With ``detect`` the reference names a whole version — or is ``local``, with a "
        "``spec_document`` — and the JSON payload is tried against every named schema. ``suggestions`` ranks them, "
        "deterministically: schemas that accept nearly anything come last and are marked; otherwise no errors "
        "first, then fewest findings, then most of the payload's properties declared. Nothing is picked: ``valid`` "
        "is ``null`` and ``report`` is ``unchecked`` until you name one. All schemas are tried within the time "
        "budget of a contract check, or the request is refused whole (``413 contracts-check-over-time-budget``). It "
        "counts once against the workspace's check budget (SCT-9.12).\n\n"
        "**Bounds.** ``$ref`` resolution is depth- and fan-out-bounded and cycle-safe, and "
        "resolves only against this tenant's registry — validation performs no network fetch, "
        "and a reference that cannot be resolved is reported as a diagnostic, never ignored. "
        "The instance is bounded by the import resource guards (size, alias expansion, nesting "
        "depth); XML documents additionally pass the hardened XML parser, so no DTD, entity, "
        "or external reference is ever expanded.\n\n"
        "A payload that cannot be checked is **not** an HTTP error: the response is a 200 with "
        "``ok: false`` and a stable intake-taxonomy ``error`` code plus remediation. Only "
        "addressing faults are HTTP errors — 400 for a malformed reference, 404 for one that "
        "names nothing visible, 422 for one that resolves to material no schema can be derived "
        "from — and an ignore rule that cannot be used."
    ),
    responses={
        200: {
            "description": "The verdict; with a report option, in the format `Accept` asks for.",
            "content": {
                "application/junit+xml": {"schema": {"type": "string"}},
                "text/markdown": {"schema": {"type": "string"}},
                "application/sarif+json": {"schema": {"type": "object"}},
            },
        },
        400: {
            "description": (
                "A malformed reference or `pointer`, a `pointer` with a type or registry reference, or `detect` with "
                "a schema named."
            )
        },
        404: {"description": "The reference names nothing visible, or the document holds nothing at `pointer`."},
        422: {
            "description": (
                "No schema can be derived from the reference; `pointer` names something other than a schema, or "
                "the version has no OpenAPI document; `detect` on a version with no named schema; "
                "`contracts-check-policy-invalid` (an ignore rule that cannot be used); `contracts-check-spec-document-invalid` (a `spec_document` that is not OpenAPI, "
                "Swagger or JSON Schema, or cannot be read); or a request field is wrong."
            )
        },
        413: {
            "description": (
                "`contracts-check-spec-too-large`: a `spec_document` over its limit. "
                "`contracts-check-over-time-budget`: `detect` did not try every schema in time."
            )
        },
        429: {"description": "A request with a `spec_document` or `detect` is over the workspace's check budget."},
    },
)
async def validate_instance_against_schema(
    tenant_slug: str,
    schema_ref: str,
    body: SchemaInstanceValidationRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
    accept: Optional[str] = Header(default=None),
) -> Response:
    """Validate ``body``'s payload against the schema named by ``schema_ref``.

    Args:
        tenant_slug: The tenant in the URL (the authenticated tenant is what actually scopes
            every lookup).
        schema_ref: The path-shaped schema reference.
        body: The payload and validation options.
        auth_data: The authenticated principal, injected by
            :func:`app.auth.validate_authentication`.
        accept: The ``Accept`` header: the format of a Contracts report, when one was asked for.

    Returns:
        The validation response, or the Contracts report in the format asked for.

    Raises:
        HTTPException: 400/404/422 for an addressing fault or an ignore rule that cannot be used, 403
            without ``types:view``; 413, 422 or 429 for a ``spec_document`` that is too large, cannot be
            read, or is over the check budget.
    """
    # ``types:view`` rather than a write action: this reads a schema and checks a payload
    # against it. A caller who may not see types has no business validating against them.
    await run_in_threadpool(enforce_permission, db, auth_data, Resource.TYPES, Action.VIEW)
    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=403, detail="No tenant context for this credential.")
    _ = tenant_slug

    try:
        response, report = await check_schema_instance(schema_ref, body, tenant_id=str(tenant_id), database=db)
    except CheckError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    except SchemaReferenceError as exc:
        detail: Dict[str, Any] = {"message": str(exc)}
        if exc.candidates:
            detail["candidates"] = exc.candidates
        raise HTTPException(status_code=exc.status_code, detail=detail) from exc
    fmt = negotiate_format(accept) if report is not None else GATE_FORMAT_JSON
    if report is not None and fmt != GATE_FORMAT_JSON:
        text, media_type = render_report(report, fmt)
        return Response(content=text, media_type=media_type)
    return JSONResponse(content=response.to_json())
