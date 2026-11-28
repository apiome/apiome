"""``POST /v1/tenants/{tenant}/pact-broker/pacts/generate`` — a pact from a mock capture, PFX-9.2 (#7320).

A consumer that ran against the hosted mock with ``X-Mock-Capture: <consumer>@<version>``
(PFX-9.1) has a capture session. This route turns it into a Pact v4 document
(:mod:`app.pact_generate`) and answers it with the report of how it was derived: the
interactions and the calls behind each, every call left out with its reason, the overrides, the
check against the mocked spec revision, and the changes since the consumer's previous pact.

**Nothing is written.** The pact is published through the existing publish route, so webhooks,
pending pacts and verification work as for any other pact. The route sits under the broker base
URL so ``apiome pact record`` (PFX-9.4) reaches it with the same ``PACT_BROKER_BASE_URL``; it is
not a Pact Broker endpoint and the compatibility catalog lists it as an Apiome addition.

Requires ``pacts:view`` and ``versions:view`` (the mocked spec revision is read). Budgeted per
workspace by ``pact_check_rate_limit_per_minute``, separately from checks.
"""

from __future__ import annotations

import time
from typing import Annotated, Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .config import settings
from .database import db
from .pact_broker_auth import validate_broker_authentication
from .pact_broker_routes import _tenant_id
from .pact_capture_store import CaptureNotFoundError
from .pact_generate import MAX_OVERRIDES, OVERRIDE_MATCHERS, FieldOverride, GenerateOptions
from .pact_generate_store import PREVIOUS_LATEST, GenerateError, GenerateRequest, run_generation
from .permissions import Action, Resource, enforce_permission
from .rate_limit import FixedWindowRateLimiter

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["pact-broker"])

_limiter = FixedWindowRateLimiter()

#: ``fields: read`` needs field-usage reports from the client SDK or browser recorder (PFX-9.8).
CODE_FIELD_USAGE_UNAVAILABLE = "pact-generate-field-usage-unavailable"
CODE_RATE_LIMITED = "pact-generate-rate-limited"

#: Most interactions one request may leave out (a session groups into far fewer).
MAX_LEAVE_OUT = 500


class PactGenerateOverride(BaseModel):
    """One per-field override of the generated response matching."""

    model_config = ConfigDict(extra="forbid")

    interaction: str = Field(
        min_length=3, max_length=500, description="The operation: `<METHOD> <spec path>`, e.g. `POST /invoices`."
    )
    path: str = Field(min_length=1, max_length=500, description="The response body field: `$.id`, `$.items[*].sku`.")
    match: Literal[OVERRIDE_MATCHERS] = Field(  # type: ignore[valid-type]
        description="`exact`, `type`, `integer`, `number`, `decimal`, `boolean`, `uuid`, `datetime`, `date`, "
        "`regex` (with `regex`), or `omit` to leave the field out."
    )
    status: Optional[int] = Field(default=None, ge=100, le=599, description="Only the interaction with this status.")
    state: Optional[str] = Field(default=None, max_length=500, description="Only the interaction in this state.")
    regex: Optional[str] = Field(default=None, max_length=2000, description="The expression, for `match: regex`.")


class PactGenerateBody(BaseModel):
    """``POST …/pact-broker/pacts/generate``."""

    model_config = ConfigDict(extra="forbid")

    session: str = Field(min_length=1, max_length=64, description="The capture session id (PFX-9.1).")
    provider: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=200,
        description="The provider's name. Default: the pacticipant bound to the mocked project.",
    )
    matching: Literal["exact", "type", "spec"] = Field(
        default="type",
        description=(
            "`exact`: the first call's values. `type`: any value of the same type. `spec`: by type, plus the "
            "spec's formats and patterns."
        ),
    )
    fields: Literal["all", "read"] = Field(
        default="all",
        description="`all`: every field in every response. `read` needs field-usage reports and is refused for now.",
    )
    overrides: List[PactGenerateOverride] = Field(default_factory=list, max_length=MAX_OVERRIDES)
    leave_out: List[Annotated[str, StringConstraints(min_length=1, max_length=1200)]] = Field(
        default_factory=list,
        max_length=MAX_LEAVE_OUT,
        description=(
            "Interactions to keep out of the pact, each by its description (`GET /invoices/{id} returns 404 given "
            "not-found`, as `report.interactions[].description` names it). Each is listed in "
            "`report.left_out_interactions`; a name the session has no interaction for is listed there too."
        ),
    )
    previous: str = Field(
        default=PREVIOUS_LATEST,
        min_length=1,
        max_length=200,
        description="Diff against `latest` (the consumer's newest pact for the provider), `none`, or a consumer "
        "version number.",
    )


_EXAMPLE = {
    "session": "8c7b2f4e-1d2a-4c3b-9e8f-0a1b2c3d4e5f",
    "matching": "spec",
    "overrides": [{"interaction": "POST /invoices", "path": "$.id", "match": "uuid"}],
}


def _enforce_budget(tenant_id: str) -> None:
    """Count one generation against the workspace's budget.

    Raises:
        HTTPException: 429 ``pact-generate-rate-limited`` with ``Retry-After``.
    """
    if not settings.rate_limit_enabled:
        return
    limit = max(1, settings.pact_check_rate_limit_per_minute)
    window = max(1, settings.rate_limit_window_seconds)
    allowed, _remaining, _reset, retry_after = _limiter.check(
        f"pactgenerate:{tenant_id}", limit, window, time.monotonic()
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail={
                "code": CODE_RATE_LIMITED,
                "message": f"this workspace may generate {limit} pacts per {window} seconds",
            },
            headers={"Retry-After": str(retry_after)},
        )


@router.post(
    "/{tenant_slug}/pact-broker/pacts/generate",
    summary="Generate a pact from a mock capture session",
    description=(
        "Turn a capture session — the calls a consumer made to the hosted mock with `X-Mock-Capture` — into a "
        "Pact v4 document, and store nothing.\n\n"
        "- **Grouping.** Calls are grouped by operation (method and spec path), status and provider state; each "
        "group is one interaction. Calls injected by chaos mode, calls nothing in the spec matched and calls the "
        "mock refused are left out, each listed in `report.excluded` with its reason.\n"
        "- **Provider states** come from the `X-Mock-Scenario` behind a scenario answer (named after the "
        "scenario) or the stateful `X-Mock-Session` behind a session answer; path parameter values are its "
        "`params`.\n"
        "- **Matching.** `exact`, `type` (default) or `spec` (type plus the spec's `uuid`, `date-time`, `date` "
        "formats, `pattern`s and integers). A field is expected when every response of the group has it; "
        "anything left out is in the interaction's `left_out` with the reason. A field redaction removed is "
        "restored from the spec's example with a type match, or left out.\n"
        "- **Overrides** set one field's matcher or leave it out; each says what it `applied_to` and, where it "
        "did not apply, why (`not_applied`).\n"
        "- **Leaving interactions out.** `leave_out` names interactions that stay out of the pact; each is "
        "listed in `report.left_out_interactions` with its calls.\n"
        "- **Checked and compared.** `report.spec_usage` says how many of the spec's operations, and of the "
        "response fields those operations declare, the pact uses. `report.spec_check` compares the pact with "
        "the mocked spec revision; "
        "`report.previous` lists what changed since the consumer's previous pact, and `looser` is true when "
        "an interaction or field it expected is no longer expected.\n\n"
        "`pact` is `null` with `report.empty_reason` when no call could become an interaction. Publish the pact "
        "with the usual publish route.\n\n"
        "Requires `pacts:view` and `versions:view`. Not a Pact Broker endpoint."
    ),
    openapi_extra={"requestBody": {"content": {"application/json": {"example": _EXAMPLE}}}},
    responses={
        404: {"description": "`capture-session-not-found`: unknown, expired or another workspace's session."},
        422: {
            "description": (
                "`pact-generate-provider-unknown` (no single pacticipant is bound to the mocked project; name "
                "`provider`), `pact-generate-field-usage-unavailable` (`fields: read`), or an invalid body."
            )
        },
        429: {"description": "`pact-generate-rate-limited`: over the workspace's budget; see `Retry-After`."},
    },
)
def generate_pact_from_capture(
    tenant_slug: str,
    body: PactGenerateBody,
    auth_data: Dict[str, Any] = Depends(validate_broker_authentication),
) -> Dict[str, Any]:
    """Generate a pact from a capture session.

    Args:
        tenant_slug: The tenant in the URL (the credential's tenant is used).
        body: The request.
        auth_data: The authenticated principal.

    Returns:
        ``{"pact": …, "report": …}``.

    Raises:
        HTTPException: 403 without ``pacts:view`` or ``versions:view``; 404 for an unknown session;
            422 for ``fields: read``, an unknown provider or an invalid body; 429 over the budget.
    """
    del tenant_slug  # the tenant comes from the credential
    enforce_permission(db, auth_data, Resource.PACTS, Action.VIEW)
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    if body.fields == "read":
        raise HTTPException(
            status_code=422,
            detail={
                "code": CODE_FIELD_USAGE_UNAVAILABLE,
                "message": (
                    "'Only what was read' needs field-usage reports from the client SDK or the browser recorder, "
                    "and this session has none; use fields 'all'."
                ),
                "pointer": "/fields",
            },
        )
    _enforce_budget(tenant_id)
    request = GenerateRequest(
        session_id=body.session,
        provider=body.provider,
        options=GenerateOptions(
            matching=body.matching,
            overrides=tuple(FieldOverride(**override.model_dump()) for override in body.overrides),
            leave_out=tuple(body.leave_out),
        ),
        previous=body.previous,
    )
    try:
        outcome = run_generation(db, tenant_id, request)
    except CaptureNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": exc.code, "message": str(exc)}) from exc
    except GenerateError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)}) from exc
    report = outcome["report"]
    limit = max(1, settings.pact_max_bytes)
    report["publish_problem"] = (
        f"The pact is {report['bytes']} bytes, over the publish limit of {limit}; leave fields out with overrides."
        if report["bytes"] > limit
        else None
    )
    return outcome
