"""``POST /v1/tenants/{tenant}/pact-broker/pacts/generate`` — a pact from a mock, PFX-9.2 (#7320), PFX-9.5 (#7323).

A consumer that ran against the hosted mock with ``X-Mock-Capture: <consumer>@<version>``
(PFX-9.1) has a capture session. This route turns it into a Pact v4 document
(:mod:`app.pact_generate`) and answers it with the report of how it was derived: the
interactions and the calls behind each, every call left out with its reason, the overrides, the
check against the mocked spec revision, and the changes since the consumer's previous pact.

Two more sources give the same report (PFX-9.5): ``traffic`` — the capture history of one mock
version for one consumer, narrowed to a window and a caller — and ``scenarios`` — operations ×
mock scenarios with no traffic at all, each pair one interaction in the scenario's state.

**Nothing is written.** The pact is published through the existing publish route, so webhooks,
pending pacts and verification work as for any other pact. The route sits under the broker base
URL so ``apiome pact record`` (PFX-9.4) reaches it with the same ``PACT_BROKER_BASE_URL``; it is
not a Pact Broker endpoint and the compatibility catalog lists it as an Apiome addition.

Requires ``pacts:view`` and ``versions:view`` (the mocked spec revision is read). Budgeted per
workspace by ``pact_check_rate_limit_per_minute``, separately from checks.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Annotated, Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from .config import settings
from .database import db
from .pact_broker_auth import validate_broker_authentication
from .pact_broker_routes import _tenant_id
from .pact_capture import name_problem
from .pact_capture_store import CaptureNotFoundError
from .pact_generate import MAX_OVERRIDES, OVERRIDE_MATCHERS, FieldOverride, GenerateOptions
from .pact_generate_scenarios import MAX_PAIRS
from .pact_generate_sources_store import CALLER_NONE
from .pact_generate_store import (
    CODE_FIELD_USAGE_UNAVAILABLE,
    PREVIOUS_LATEST,
    GenerateError,
    GenerateRequest,
    ScenarioSource,
    TrafficSource,
    run_generation,
)
from .permissions import Action, Resource, enforce_permission
from .rate_limit import FixedWindowRateLimiter
from .revision_deprecation import is_uuid_string

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["pact-broker"])

_limiter = FixedWindowRateLimiter()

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


_Name = Annotated[str, StringConstraints(min_length=1, max_length=200)]


class _MockAndConsumer(BaseModel):
    """The mocked version and the pact's consumer, for a source other than a session."""

    model_config = ConfigDict(extra="forbid")

    project: _Name = Field(description="The mocked project's slug.")
    version: _Name = Field(description="The mocked version's label.")
    consumer: _Name = Field(description="The pact's consumer (for `traffic`, also whose tagged calls are read).")
    consumer_version: _Name = Field(description="The version the pact is generated for.")

    @field_validator("consumer", "consumer_version")
    @classmethod
    def _name(cls, value: str, info: Any) -> str:
        problem = name_problem(value, info.field_name.replace("_", " "))
        if problem:
            raise ValueError(problem)
        return value


class PactGenerateTraffic(_MockAndConsumer):
    """Past traffic: the capture history of one mock version for one consumer (PFX-9.5)."""

    since: Optional[datetime] = Field(
        default=None, description="Only calls captured at or after this instant. Default: everything kept."
    )
    until: Optional[datetime] = Field(default=None, description="Only calls captured before this instant.")
    caller: Optional[str] = Field(
        default=None,
        max_length=64,
        description="Only calls made with this API key (its id), or `none` for calls made without one. Default: any.",
    )

    @field_validator("caller")
    @classmethod
    def _caller(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and value != CALLER_NONE and not is_uuid_string(value):
            raise ValueError("caller must be an API key id or 'none'")
        return value

    @model_validator(mode="after")
    def _window(self) -> "PactGenerateTraffic":
        if self.since is not None and self.until is not None and self.since >= self.until:
            raise ValueError("since must be before until")
        for name in ("since", "until"):
            value = getattr(self, name)
            if value is not None and value.tzinfo is None:
                raise ValueError(f"{name} must carry a time zone, e.g. 2026-11-28T09:00:00Z")
        return self


class PactGenerateScenarioPair(BaseModel):
    """One ticked operation × scenario pair."""

    model_config = ConfigDict(extra="forbid")

    operation: str = Field(
        min_length=3, max_length=500, description="`<METHOD> <spec path>`, e.g. `GET /invoices/{id}`."
    )
    scenario: _Name = Field(description="The scenario's name, e.g. `not-found`; it becomes the provider state.")


class PactGenerateScenarios(_MockAndConsumer):
    """Operations × mock scenarios, with no traffic at all (PFX-9.5)."""

    pairs: List[PactGenerateScenarioPair] = Field(min_length=1, max_length=MAX_PAIRS)


class PactGenerateBody(BaseModel):
    """``POST …/pact-broker/pacts/generate``: exactly one of ``session``, ``traffic`` and ``scenarios``."""

    model_config = ConfigDict(extra="forbid")

    session: Optional[str] = Field(
        default=None, min_length=1, max_length=64, description="The capture session id (PFX-9.1)."
    )
    traffic: Optional[PactGenerateTraffic] = Field(
        default=None, description="Past traffic instead of a session: the capture history of a mock version."
    )
    scenarios: Optional[PactGenerateScenarios] = Field(
        default=None, description="Operations × mock scenarios instead of captured calls."
    )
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
        description=(
            "`all`: every field in every response. `read`: only the fields the consumer's field-usage reports say it "
            "read (an operation no report covers keeps every field); refused when the source has no report."
        ),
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

    @model_validator(mode="after")
    def _one_source(self) -> "PactGenerateBody":
        given = [name for name in ("session", "traffic", "scenarios") if getattr(self, name) is not None]
        if len(given) != 1:
            raise ValueError("give exactly one of session, traffic or scenarios")
        return self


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
        "- **Sources.** Exactly one of `session`; `traffic` — the capture history of a mock version for one "
        "consumer (any of its versions), narrowed by `since`, `until` and `caller` (an API key id, or `none`), "
        "newest 5,000 calls at most (`report.source.truncated` says when the range holds more); or `scenarios` "
        "— operations × mock scenarios with no traffic, each servable pair one interaction whose provider state "
        "is the scenario. A pair the mock cannot serve as one fixed answer is in `report.excluded` with the "
        "reason. `report.source.kind` says which; the report is otherwise the same.\n"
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
        "- **Only what was read.** `fields: read` keeps only the response fields the consumer reported reading "
        "(the SDK's `fieldUsage` hook or the mock's browser recorder post them to the mock); each removed field "
        "is in `left_out` with the reason, and an interaction no report covers says so and keeps every field "
        "(`fields: all` on its row). `report.field_usage` says what reports the source has.\n"
        "- **Protocols.** GraphQL operations become GraphQL-over-HTTP interactions, gRPC calls protobuf-plugin "
        "`Synchronous/Messages` interactions (the version's descriptors in `metadata.plugins`), and event "
        "messages `Asynchronous/Messages` interactions; `interactions[].protocol` says which. A call that cannot "
        "be expressed (a streaming gRPC method) is in `report.excluded` with the reason.\n"
        "- **Overrides** set one field's matcher or leave it out; each says what it `applied_to` and, where it "
        "did not apply, why (`not_applied`).\n"
        "- **Leaving interactions out.** `leave_out` names interactions that stay out of the pact; each is "
        "listed in `report.left_out_interactions` with its calls.\n"
        "- **Checked and compared.** `report.spec_usage` says how many of the spec's operations, and of the "
        "response fields those operations declare, the pact uses. `report.spec_check` compares the pact with "
        "the mocked spec revision (AsyncAPI for message pacts; GraphQL and gRPC pacts are checked by replay "
        "instead, and `reason` says so); "
        "`report.previous` lists what changed since the consumer's previous pact, and `looser` is true when "
        "an interaction or field it expected is no longer expected.\n\n"
        "`pact` is `null` with `report.empty_reason` when no call could become an interaction. Publish the pact "
        "with the usual publish route.\n\n"
        "Requires `pacts:view` and `versions:view`. Not a Pact Broker endpoint."
    ),
    openapi_extra={"requestBody": {"content": {"application/json": {"example": _EXAMPLE}}}},
    responses={
        404: {
            "description": (
                "`capture-session-not-found`: unknown, expired or another workspace's session; "
                "`capture-version-not-found`: the `traffic` or `scenarios` mock version is not the workspace's."
            )
        },
        422: {
            "description": (
                "`pact-generate-provider-unknown` (no single pacticipant is bound to the mocked project; name "
                "`provider`), `pact-generate-field-usage-unavailable` (`fields: read` and no field-usage "
                "report for the source), "
                "`pact-generate-scenarios-spec-unavailable` (the spec cannot be read to answer scenarios), or an "
                "invalid body (none or several sources, a window that ends before it starts)."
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
        HTTPException: 403 without ``pacts:view`` or ``versions:view``; 404 for an unknown session or version;
            422 for ``fields: read`` without field usage, an unknown provider or an invalid body; 429 over
            the budget.
    """
    del tenant_slug  # the tenant comes from the credential
    enforce_permission(db, auth_data, Resource.PACTS, Action.VIEW)
    enforce_permission(db, auth_data, Resource.VERSIONS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    _enforce_budget(tenant_id)
    request = GenerateRequest(
        session_id=body.session,
        provider=body.provider,
        options=GenerateOptions(
            matching=body.matching,
            overrides=tuple(FieldOverride(**override.model_dump()) for override in body.overrides),
            leave_out=tuple(body.leave_out),
            fields=body.fields,
        ),
        previous=body.previous,
        traffic=(TrafficSource(**body.traffic.model_dump()) if body.traffic is not None else None),
        scenarios=(
            ScenarioSource(
                **body.scenarios.model_dump(exclude={"pairs"}),
                pairs=tuple((pair.operation, pair.scenario) for pair in body.scenarios.pairs),
            )
            if body.scenarios is not None
            else None
        ),
    )
    try:
        outcome = run_generation(db, tenant_id, request)
    except CaptureNotFoundError as exc:
        raise HTTPException(status_code=404, detail={"code": exc.code, "message": str(exc)}) from exc
    except GenerateError as exc:
        detail = {"code": exc.code, "message": str(exc)}
        if exc.code == CODE_FIELD_USAGE_UNAVAILABLE:
            detail["pointer"] = "/fields"
        raise HTTPException(status_code=exc.status, detail=detail) from exc
    report = outcome["report"]
    limit = max(1, settings.pact_max_bytes)
    report["publish_problem"] = (
        f"The pact is {report['bytes']} bytes, over the publish limit of {limit}; leave fields out with overrides."
        if report["bytes"] > limit
        else None
    )
    return outcome
