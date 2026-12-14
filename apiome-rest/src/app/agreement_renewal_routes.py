"""``/v1/tenants/{tenant}/agreements/{id}/renew…`` — expiration and renewal, CAG-2.3 (#6983).

How an agreement renews and what happened to its renewals (:mod:`app.agreement_renewal_model`,
:mod:`app.agreement_renewal_store`):

* ``GET  …/agreements/{id}/renewal-config`` — the renewal state: mode, notice lead times, decision
  deadline, the next period, the renewal in progress and what can be done now.
* ``PUT  …/agreements/{id}/renewal-config`` — set the mode (``manual`` / ``auto``), the notice lead
  times and the decision deadline.
* ``POST …/agreements/{id}/renew`` — renew manually: a successor draft for the next period.
* ``POST …/agreements/{id}/opt-out-renewal`` — a provider or consumer opts out of the auto-renewal.
* ``GET  …/agreements/{id}/renewals`` — the renewal history, newest first.

* **Permissions** (``docs/agreements-permission-matrix.json``): ``agreements:view`` reads,
  ``agreements:edit`` configures, renews and opts out. API keys: ``agreements:read`` /
  ``agreements:write``.
* **Audit**: configuring, renewing and opting out each append one ``access_audit`` row
  (:mod:`app.agreements_audit`). The lifecycle engine's scheduling and applying have no caller to
  audit: they are ``agreement_renewal`` rows and ``renew`` events.
* **Email**: an opt-out is emailed to the agreement's participants (in the background).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field

from .notification_jobs import submit_follow_up
from .agreement_renewal_model import RenewalConfigBody, RenewalMode, RenewalOptOutBody, RenewalRequestBody
from .agreement_renewal_store import (
    AgreementRenewalError,
    list_renewals,
    opt_out_renewal,
    read_renewal,
    request_renewal,
    set_renewal_config,
)
from .agreement_routes import _CURSOR, _ERRORS, _ID, _LIMIT, AgreementOut, Status, _http_error, _page, _tenant_id
from .agreements_audit import record_agreement_audit
from .auth import validate_authentication
from .consumer_contract_store import actor_from_auth
from .database import db
from .keyset_pagination import encode_time_id_cursor, parse_time_id_cursor
from .permissions import Action, Resource, enforce_permission

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["agreements"])


# ---------------------------------------------------------------------------------------- models


class RenewalOut(BaseModel):
    """One renewal of an agreement."""

    id: str
    agreement_id: str = Field(description="The agreement renewed.")
    agreement_title: str
    new_agreement_id: Optional[str] = Field(
        default=None, description="A manual renewal's successor agreement; `null` for an auto-renewal."
    )
    new_agreement_title: Optional[str] = None
    new_agreement_status: Optional[Status] = None
    renewal_type: Literal["auto", "manual"] = Field(
        description="`auto`: the engine renews the same agreement; `manual`: a successor draft is negotiated."
    )
    status: Literal["scheduled", "pending", "renewed", "opted_out", "cancelled"] = Field(
        description=(
            "`scheduled`: an auto-renewal in its opt-out window; `pending`: a manual renewal's successor is not "
            "active yet; `renewed`; `opted_out`: a party opted out; `cancelled`: the agreement stopped being in "
            "effect, or was set back to manual."
        )
    )
    previous_end: Optional[date] = Field(default=None, description="The agreement's end date when the renewal began.")
    old_version: int = Field(description="The agreement's version when the renewal began.")
    new_effective_start: Optional[date] = Field(default=None, description="The next period's first day.")
    new_effective_end: Optional[date] = Field(default=None, description="The next period's last day.")
    new_version: Optional[int] = Field(
        default=None,
        description="Once renewed: the version that carries the next period (the successor's activated version).",
    )
    opt_out_until: Optional[date] = Field(
        default=None, description="An auto-renewal's last day to opt out; it is applied the day after."
    )
    requested_by: Optional[str] = None
    created_at: datetime
    renewed_at: Optional[datetime] = None
    ended_at: Optional[datetime] = Field(default=None, description="When it was opted out of or cancelled.")
    decided_by: Optional[str] = None
    opted_out_party: Optional[str] = Field(default=None, description="The party an opt-out was recorded for.")
    reason: Optional[str] = None


class RenewalPeriodOut(BaseModel):
    """A period of an agreement."""

    start: date
    end: date


class RenewalStateOut(BaseModel):
    """How an agreement renews and where its renewal stands."""

    agreement_id: str
    title: str
    status: Status
    version: int
    mode: RenewalMode = Field(description="`manual` (the default) or `auto`.")
    notice_days: List[int] = Field(
        description="Days before the end date the renewal notices are emailed, longest first."
    )
    decision_days: int = Field(description="Days before the end date the renewal decision is due.")
    custom: bool = Field(description="`false` while the agreement uses the default settings.")
    updated_by: Optional[str] = None
    updated_at: Optional[datetime] = None
    effective_start: Optional[date] = None
    effective_end: Optional[date] = None
    days_left: Optional[int] = Field(default=None, description="Days until the end date (negative once past).")
    decision_deadline: Optional[date] = Field(
        default=None, description="The day the renewal decision is due; for `auto`, the day it is scheduled."
    )
    next_period: Optional[RenewalPeriodOut] = Field(
        default=None, description="The period a renewal covers; `null` without both dates."
    )
    opt_out_window_days: int = Field(description="How long the parties have to opt out of a scheduled auto-renewal.")
    current: Optional[RenewalOut] = Field(default=None, description="The renewal in progress, if any.")
    decided: Optional[RenewalOut] = Field(
        default=None, description="The renewal done, or the opt-out, of the current end date."
    )
    renewed_from: Optional[RenewalOut] = Field(
        default=None, description="The manual renewal this agreement is the successor of."
    )
    opt_out_parties: List[str] = Field(description="The providers and consumers, who can opt out.")
    can_configure: bool = Field(description="Whether the settings can change (the agreement has not ended).")
    can_renew: bool = Field(description="Whether `POST …/renew` is open: in effect or expired, nothing in progress.")
    can_opt_out: bool = Field(description="Whether `POST …/opt-out-renewal` is open.")


class RenewalStartedOut(BaseModel):
    """A manual renewal and its successor draft."""

    renewal: RenewalOut
    agreement: AgreementOut = Field(description="The successor draft, for the next period.")


class RenewalPage(BaseModel):
    """One page of an agreement's renewal history, newest first."""

    items: List[RenewalOut]
    next_cursor: Optional[str] = Field(default=None, description="Send as `cursor` for the next page.")


# ----------------------------------------------------------------------------------------- routes

_READ = "Requires `agreements:view`; API keys need `agreements:read`."
_WRITE = "Requires `agreements:edit`; API keys need `agreements:write`."

_RENEWAL_ERRORS = _ERRORS + (AgreementRenewalError,)


def _renewal_error(exc: Exception) -> HTTPException:
    """A store error as its HTTP error: ``422`` for a party that cannot opt out, else the agreement's."""
    if isinstance(exc, AgreementRenewalError):
        return HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc), **exc.details})
    return _http_error(exc)


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/renewal-config",
    summary="Read an agreement's renewal settings",
    description=(
        "How the agreement renews (`mode`, `notice_days`, `decision_days`; the defaults — `manual`, 90/60/30/7, 30 — "
        "until somebody saves them), its dates, the `decision_deadline`, the `next_period` a renewal covers, the "
        "renewal in progress (`current`), the renewal done or opt-out of the current end date (`decided`), the "
        "renewal it is the successor of (`renewed_from`) and which actions are open now. " + _READ
    ),
    response_model=RenewalStateOut,
)
def read_agreement_renewal(
    tenant_slug: str,
    agreement_id: str = _ID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read the renewal state.

    Raises:
        HTTPException: 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        return read_renewal(db.execute_query, _tenant_id(auth_data), agreement_id)
    except _ERRORS as exc:
        raise _http_error(exc) from exc


@router.put(
    "/{tenant_slug}/agreements/{agreement_id}/renewal-config",
    summary="Set an agreement's renewal settings",
    description=(
        "Set how the agreement renews. `mode`: `manual` (renewed with `POST …/renew`) or `auto` (the lifecycle "
        "engine schedules the renewal at the decision deadline, the parties have 14 days to opt out, then the "
        "agreement's next version carries identical terms for the next period). `notice_days`: 1 to 6 lead times "
        "(1–365 days) of the renewal emails; `decision_days`: when the decision is due (at least 14 for `auto`). "
        "`auto` needs both dates (`409 renewal_needs_dates`) and, unless a renewal is already scheduled, at least "
        "14 days before the end (`409 opt_out_window_too_short`). Switching to `manual` cancels a scheduled "
        "auto-renewal. An expired or terminated agreement answers `409 agreement_ended`. " + _WRITE
    ),
    response_model=RenewalStateOut,
)
def set_agreement_renewal_config(
    tenant_slug: str,
    agreement_id: str = _ID,
    body: RenewalConfigBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Save the settings.

    Raises:
        HTTPException: 404 or 409.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    try:
        state = set_renewal_config(
            db, _tenant_id(auth_data), agreement_id, body, actor=actor_from_auth(auth_data, user_id)
        )
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    record_agreement_audit(
        db, auth_data, "agreements.renewal.configure", agreement_id=agreement_id, version=state["version"]
    )
    return state


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/renew",
    summary="Renew an agreement manually",
    description=(
        "Copy the agreement into a successor draft for the next period — title, description, parties, terms "
        "(with their ids), legal text and data sharing, the dates moved on by one period of the same length — and "
        "record a `pending` renewal. The draft is negotiated and signed like any agreement; when it is activated "
        "the renewal is `renewed`, and the original stays in effect until its own end date. Only an agreement in "
        "effect or expired can be renewed (`409 agreement_not_renewable`); one renewal at a time "
        "(`409 renewal_in_progress`, with `renewal_id`). Deleting the draft deletes the pending renewal. " + _WRITE
    ),
    response_model=RenewalStartedOut,
    status_code=201,
)
def renew_agreement(
    tenant_slug: str,
    agreement_id: str = _ID,
    body: Optional[RenewalRequestBody] = Body(None),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Start a manual renewal.

    Raises:
        HTTPException: 404 or 409.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    try:
        started = request_renewal(
            db,
            _tenant_id(auth_data),
            agreement_id,
            body or RenewalRequestBody(),
            actor=actor_from_auth(auth_data, user_id),
        )
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    record_agreement_audit(
        db,
        auth_data,
        "agreements.renewal.renew",
        agreement_id=agreement_id,
        version=started["renewal"]["old_version"],
        renewal_id=started["renewal"]["id"],
        successor_id=started["agreement"]["id"],
    )
    return started


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/opt-out-renewal",
    summary="Opt out of an agreement's auto-renewal",
    description=(
        "Record that a provider or consumer (`party`, a name from the agreement's parties) does not want the "
        "agreement renewed; it then ends on its end date. Open while a scheduled auto-renewal's window lasts "
        "(through `opt_out_until`; `409 opt_out_window_closed` after), and before one is scheduled for an "
        "agreement in effect set to `auto` (the opt-out holds for the current end date). Otherwise "
        "`409 not_auto_renewing`; a second opt-out for the same end date `409 already_opted_out`; an observer or "
        "an unknown name `422 party_cannot_opt_out`. The agreement's participants are emailed. " + _WRITE
    ),
    response_model=RenewalStateOut,
)
def opt_out_agreement_renewal(
    tenant_slug: str,
    agreement_id: str = _ID,
    body: RenewalOptOutBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Opt out.

    Raises:
        HTTPException: 404, 409 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    tenant_id = _tenant_id(auth_data)
    try:
        result = opt_out_renewal(db, tenant_id, agreement_id, body, actor=actor_from_auth(auth_data, user_id))
    except _RENEWAL_ERRORS as exc:
        raise _renewal_error(exc) from exc
    state, renewal = result["state"], result["renewal"]
    record_agreement_audit(
        db,
        auth_data,
        "agreements.renewal.opt_out",
        agreement_id=agreement_id,
        version=state["version"],
        party=renewal["opted_out_party"],
        renewal_id=renewal["id"],
    )
    submit_follow_up(
        "agreement.renewal_email",
        tenant_id=tenant_id,
        db=db,
        args={
            "event": "opted_out",
            "info": {
                "id": agreement_id,
                "tenant_id": tenant_id,
                "title": state["title"],
                "effective_end": state["effective_end"],
                "party": renewal["opted_out_party"],
                "reason": body.reason,
            },
        },
    )
    return state


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/renewals",
    summary="List an agreement's renewals",
    description=(
        "The agreement's renewal history, newest first: its auto-renewals (scheduled, renewed, opted out or "
        "cancelled) and manual renewals with their successor agreements, plus the renewal it is itself the "
        "successor of — so a chain of renewals can be followed both ways. " + _READ
    ),
    response_model=RenewalPage,
)
def list_agreement_renewals(
    tenant_slug: str,
    agreement_id: str = _ID,
    limit: int = _LIMIT,
    cursor: Optional[str] = _CURSOR,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """List renewals.

    Raises:
        HTTPException: 400 (bad cursor) or 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        rows = list_renewals(
            db.execute_query,
            _tenant_id(auth_data),
            agreement_id,
            limit=limit + 1,
            after=parse_time_id_cursor(cursor),
        )
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    return _page(rows, limit, lambda row: encode_time_id_cursor(row["created_at"], row["id"]))
