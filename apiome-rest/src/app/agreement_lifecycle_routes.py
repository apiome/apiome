"""``/v1/tenants/{tenant}/agreements/…`` — the dashboard and reported breaches, CAG-1.6 (#6980).

* ``GET  …/agreements/dashboard`` — the counts of the agreements dashboard: active, ending this
  month, expiring soon, in violation. (The list is ``GET …/agreements?view=…``,
  :mod:`app.agreement_routes`.)
* ``POST …/agreements/{id}/breaches`` — report a breach of one clause of an agreement in effect.
* ``GET  …/agreements/{id}/breaches`` — the agreement's breaches, open and resolved.
* ``POST …/agreements/{id}/breaches/{breach_id}/resolve`` — resolve an open breach.

Nothing in apiome measures an SLA yet, so a breach is reported — by a person or by a monitoring
tool with an API key. An agreement with an open breach is ``violated``; when its last open breach
is resolved it is ``active`` again. Both moves happen in the reporting or resolving call, and the
hourly lifecycle engine (:mod:`app.agreement_lifecycle`) makes them for anything that was missed.
:mod:`app.agreement_lifecycle_store` holds the rules.

* **Permissions** (``docs/agreements-permission-matrix.json``): ``agreements:view`` reads,
  ``agreements:edit`` reports and resolves. API keys: ``agreements:read`` for the reads,
  ``agreements:write`` to report and resolve.
* **Audit**: reporting and resolving each append one ``access_audit`` row
  (:mod:`app.agreements_audit`).

This router is mounted before :mod:`app.agreement_routes`, so ``dashboard`` is not read as an
agreement id.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Body, Depends, Path, Query
from pydantic import BaseModel, Field

from .agreement_lifecycle_model import AgreementBreachBody, AgreementBreachResolveBody
from .agreement_lifecycle_store import dashboard_summary, list_breaches, report_breach, resolve_breach
from .agreement_negotiation_routes import _NEGOTIATION_ERRORS, _negotiation_error
from .agreement_routes import _CURSOR, _ID, _LIMIT, Status, _page, _tenant_id
from .agreements_audit import record_agreement_audit
from .auth import validate_authentication
from .consumer_contract_store import actor_from_auth
from .database import db
from .keyset_pagination import encode_time_id_cursor, parse_time_id_cursor
from .permissions import Action, Resource, enforce_permission

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["agreements"])


# ---------------------------------------------------------------------------------------- models


class AgreementDashboardOut(BaseModel):
    """The counts of the agreements dashboard."""

    total: int = Field(description="Every agreement of the workspace, whatever its status.")
    active: int = Field(description="Agreements whose status is `active`.")
    expiring_this_month: int = Field(
        description="Agreements in effect whose end date is between today and the end of this calendar month."
    )
    expiring_soon: int = Field(
        description="Agreements in effect whose end date is today or within the next 90 days (`view=expiring`)."
    )
    violations: int = Field(description="Agreements that are violated or have an open breach (`view=violations`).")
    as_of: date = Field(description="The day (UTC) the counts are taken on.")


class AgreementBreachOut(BaseModel):
    """A reported breach of one clause."""

    id: str
    term_id: str = Field(description="The `id` of the breached clause in the agreement's `terms`.")
    observed: Optional[float] = Field(
        default=None, description="What was measured, in the unit of the clause's target."
    )
    note: Optional[str] = None
    occurred_at: datetime = Field(description="When the breach happened.")
    reported_by: Optional[str] = None
    reported_at: datetime
    open: bool = Field(description="Whether the breach is still open. An open breach keeps the agreement violated.")
    resolved_at: Optional[datetime] = None
    resolved_by: Optional[str] = None
    resolution: Optional[str] = Field(default=None, description="What resolved the breach, in words.")


class AgreementBreachChangeOut(AgreementBreachOut):
    """A breach after it was reported or resolved, with what that did to the agreement."""

    agreement_status: Status = Field(description="The agreement's status after the call.")
    moved: Optional[Literal["violate", "restore"]] = Field(
        default=None,
        description=(
            "The status move the call made: `violate` (`active` or `partially_active` → `violated`), `restore` "
            "(`violated` → `active`, or `partially_active` while a shared class is still suspended, CAG-2.5) or "
            "`null` when the status did not change."
        ),
    )


class AgreementBreachPage(BaseModel):
    """One page of an agreement's breaches, newest report first."""

    items: List[AgreementBreachOut]
    next_cursor: Optional[str] = Field(default=None, description="Send as `cursor` for the next page.")


# --------------------------------------------------------------------------------------- helpers


def _changed(auth_data: Dict[str, Any], action: str, agreement_id: str, result: Dict[str, Any]) -> Dict[str, Any]:
    """Audit a breach write and shape its answer.

    Args:
        auth_data: Who acted.
        action: ``agreements.breach.report`` or ``agreements.breach.resolve``.
        agreement_id: The agreement's id.
        result: ``{breach, agreement, moved}`` from the store.

    Returns:
        The breach with ``agreement_status`` and ``moved``.
    """
    moved = bool(result["moved"])
    from_status = result.get("from_status") if moved else None
    to_status = result["agreement"]["status"] if moved else None
    record_agreement_audit(
        db,
        auth_data,
        action,
        agreement_id=agreement_id,
        version=result["agreement"]["version"],
        from_status=from_status,
        to_status=to_status,
        breach_id=result["breach"]["id"],
    )
    return {**result["breach"], "agreement_status": result["agreement"]["status"], "moved": result["moved"]}


# ----------------------------------------------------------------------------------------- routes


@router.get(
    "/{tenant_slug}/agreements/dashboard",
    summary="Read the agreements dashboard counts",
    description=(
        "The counts the agreements dashboard shows above its list: `active` agreements, agreements in effect "
        "that end this calendar month (`expiring_this_month`), those that end within 90 days (`expiring_soon`, "
        "the `view=expiring` list) and those that are violated or have an open breach (`violations`, the "
        "`view=violations` list). Days are counted in UTC from `as_of`. "
        "Requires `agreements:view`; API keys need `agreements:read`."
    ),
    response_model=AgreementDashboardOut,
)
def read_agreements_dashboard(
    tenant_slug: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Count the workspace's agreements for the dashboard.

    Args:
        tenant_slug: The tenant in the URL (the credential's tenant is used).
        auth_data: The authenticated principal.

    Returns:
        ``{total, active, expiring_this_month, expiring_soon, violations, as_of}``.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    return dashboard_summary(db.execute_query, _tenant_id(auth_data))


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/breaches",
    summary="List an agreement's breaches",
    description=(
        "The breaches reported against the agreement's clauses, newest report first. `state=open` keeps the "
        "ones that still make the agreement violated, `state=resolved` the closed ones. "
        "Requires `agreements:view`; API keys need `agreements:read`."
    ),
    response_model=AgreementBreachPage,
)
def list_agreement_breaches(
    tenant_slug: str,
    agreement_id: str = _ID,
    state: Optional[Literal["open", "resolved"]] = Query(None, description="Keep only open or only resolved breaches."),
    limit: int = _LIMIT,
    cursor: Optional[str] = _CURSOR,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """List breaches.

    Raises:
        HTTPException: 400 (bad cursor) or 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        rows = list_breaches(
            db.execute_query,
            _tenant_id(auth_data),
            agreement_id,
            state=state,
            limit=limit + 1,
            after=parse_time_id_cursor(cursor),
        )
    except _NEGOTIATION_ERRORS as exc:
        raise _negotiation_error(exc) from exc
    return _page(rows, limit, lambda row: encode_time_id_cursor(row["reported_at"], row["id"]))


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/breaches",
    summary="Report a breach of a clause",
    description=(
        "Record that one clause of the agreement was breached: `term_id` names the clause (a term's `id` — "
        "`422 unknown_term` otherwise), `observed` what was measured, `note` what happened and `occurred_at` "
        "when (now when left out; `422 occurred_in_future` for a later time). Apiome does not measure SLAs "
        "itself, so this is how a person or a monitoring tool flags a violation.\n\n"
        "Only an agreement in effect takes a breach (`active`, `partially_active` or `violated`; otherwise "
        "`409 agreement_not_in_effect`). The breach is open until it is resolved, and an `active` agreement "
        "becomes `violated` in the same call (`moved: violate`, logged as a `violate` event). "
        "Requires `agreements:edit`; API keys need `agreements:write`."
    ),
    response_model=AgreementBreachChangeOut,
    status_code=201,
)
def report_agreement_breach(
    tenant_slug: str,
    agreement_id: str = _ID,
    body: AgreementBreachBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Report a breach.

    Raises:
        HTTPException: 404, 409 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    try:
        result = report_breach(db, _tenant_id(auth_data), agreement_id, body, actor=actor_from_auth(auth_data, user_id))
    except _NEGOTIATION_ERRORS as exc:
        raise _negotiation_error(exc) from exc
    return _changed(auth_data, "agreements.breach.report", agreement_id, result)


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/breaches/{breach_id}/resolve",
    summary="Resolve a breach",
    description=(
        "Close an open breach, with an optional `note` saying what resolved it. A breach is resolved once "
        "(`409 breach_already_resolved`); `404 agreement_breach_not_found` when the agreement has no such "
        "breach. When it was the agreement's last open breach, a `violated` agreement becomes `active` again "
        "in the same call (`moved: restore`, logged as a `restore` event). A breach of an agreement that has "
        "since expired or been terminated can still be resolved; the status then stays as it is. "
        "Requires `agreements:edit`; API keys need `agreements:write`."
    ),
    response_model=AgreementBreachChangeOut,
)
def resolve_agreement_breach(
    tenant_slug: str,
    agreement_id: str = _ID,
    breach_id: str = Path(..., description="The breach's id."),
    body: Optional[AgreementBreachResolveBody] = Body(None),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Resolve a breach.

    Raises:
        HTTPException: 404 or 409.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    try:
        result = resolve_breach(
            db,
            _tenant_id(auth_data),
            agreement_id,
            breach_id,
            actor=actor_from_auth(auth_data, user_id),
            note=body.note if body else None,
        )
    except _NEGOTIATION_ERRORS as exc:
        raise _negotiation_error(exc) from exc
    return _changed(auth_data, "agreements.breach.resolve", agreement_id, result)
