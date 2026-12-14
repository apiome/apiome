"""``/v1/tenants/{tenant}/agreements`` — SLA agreements over REST, CAG-1.1 (#6975).

Create, list, read, edit and delete agreements, move them along their lifecycle, and read their
version snapshots and events. :mod:`app.agreement_model` checks the content; :mod:`app.agreement_store`
keeps the rows.

* **Lifecycle**: ``draft`` → ``POST …/submit`` → ``in_review`` → ``POST …/activate`` → ``active`` →
  ``POST …/terminate`` → ``terminated``. Any other move is ``409 invalid_transition``. While it is in
  review an agreement is negotiated (:mod:`app.agreement_negotiation_routes`, CAG-1.4): ``activate`` is
  ``409 approvals_incomplete`` until every required party has approved the current version, and
  ``submit`` emails the agreement's participants an approval request. It is then signed
  (:mod:`app.agreement_signing_routes`, CAG-1.5): the last required signature activates it, and
  ``activate`` is ``409 signatures_incomplete`` until then. Only a draft is
  edited (``PUT``, or ``PATCH`` for some fields — the terms editor, CAG-1.2)
  or deleted (``DELETE``); otherwise ``409 agreement_not_a_draft``.
* **After activation** (CAG-1.6, :mod:`app.agreement_lifecycle_routes`): the lifecycle engine moves an
  agreement to ``expired`` once its end date has passed and to ``violated`` while a breach is open.
  A consent revocation that suspends a shared class makes it ``partially_active`` (CAG-2.5,
  :mod:`app.agreement_recall_routes`).
  Every agreement is answered with its ``open_breaches``, ``compliance_score`` and ``health``, and the
  list takes the dashboard's ``view`` (``all``, ``expiring``, ``violations``).
* **Versions**: creating writes version 1; every edit writes the next number. ``ETag`` is
  ``"v<number>"``; an edit that sends it back as ``If-Match`` is ``412`` when the agreement moved on.
* **Permissions** (``docs/agreements-permission-matrix.json``): ``agreements:view`` reads,
  ``agreements:create`` creates, ``agreements:edit`` edits and moves, ``agreements:delete`` deletes.
  API keys: ``agreements:read`` for reads, ``agreements:write`` for create, edit and moves; delete
  takes a full-access key.
* **Audit**: every write appends one ``access_audit`` row (:mod:`app.agreements_audit`).
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Path, Query, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, ValidationError

from .agreement_model import (
    TRANSITIONS,
    AgreementCreateBody,
    AgreementPatchBody,
    AgreementTransitionBody,
    AgreementUpdateBody,
    Party,
    Term,
)
from .notification_jobs import submit_follow_up
from .agreement_store import (
    AgreementConflictError,
    AgreementNotFoundError,
    AgreementPreconditionError,
    create_agreement,
    delete_agreement,
    list_agreements,
    list_events,
    list_versions,
    read_agreement,
    read_version,
    transition_agreement,
    update_agreement,
)
from .agreements_audit import record_agreement_audit
from .auth import validate_authentication
from .consumer_contract_store import actor_from_auth
from .database import db
from .keyset_pagination import (
    DEFAULT_PAGE_LIMIT,
    MAX_PAGE_LIMIT,
    encode_key_cursor,
    encode_time_id_cursor,
    parse_key_cursor,
    parse_time_id_cursor,
)
from .permissions import Action, Resource, enforce_permission

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["agreements"])

Status = Literal["draft", "in_review", "active", "expired", "terminated", "violated", "partially_active"]
View = Literal["all", "expiring", "violations"]


# ---------------------------------------------------------------------------------------- models


class AgreementOut(BaseModel):
    """An agreement with its current content."""

    id: str
    title: str
    description: Optional[str] = None
    status: Status
    parties: List[Party]
    terms: List[Term]
    effective_start: Optional[date] = None
    effective_end: Optional[date] = None
    renewal_date: Optional[date] = None
    legal_text: Optional[str] = Field(default=None, description="The legal text in words (CAG-1.3).")
    version: int = Field(description="The number of the current version.")
    created_by: Optional[str] = None
    updated_by: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    open_breaches: int = Field(default=0, description="How many reported breaches of its clauses are open (CAG-1.6).")
    compliance_score: Optional[int] = Field(
        default=None,
        ge=0,
        le=100,
        description=(
            "The share of the agreement's clauses without an open breach, as a whole percentage. `null` when the "
            "agreement is not in effect (`active`, `partially_active` or `violated`) or has no clause."
        ),
    )
    health: Optional[Literal["compliant", "warning", "violated"]] = Field(
        default=None,
        description=(
            "For an agreement in effect: `violated` (it has an open breach), `warning` (it ends within 90 days) "
            "or `compliant`. `null` for every other status."
        ),
    )


class AgreementPage(BaseModel):
    """One page of agreements."""

    items: List[AgreementOut]
    next_cursor: Optional[str] = Field(default=None, description="Send as `cursor` for the next page.")


class AgreementVersionOut(BaseModel):
    """A write-once snapshot of an agreement's content."""

    number: int
    title: str
    description: Optional[str] = None
    parties: List[Party]
    terms: List[Dict[str, Any]] = Field(
        description=(
            "The terms as they were at this version, in the shape of their time: snapshots are write-once, so a "
            "version written before CAG-1.2 keeps the per-type fields of CAG-1.1 (`target_percent`, "
            "`threshold_ms`…). The live agreement's `terms` are always in the current `Term` shape."
        )
    )
    effective_start: Optional[date] = None
    effective_end: Optional[date] = None
    renewal_date: Optional[date] = None
    legal_text: Optional[str] = Field(default=None, description="The legal text at this version (CAG-1.3).")
    data_sharing: Optional[List[Dict[str, Any]]] = Field(
        default=None,
        description=(
            "The schema classes this version shares (CAG-2.1): per class `class_schema_id`, `project_slug`, "
            "`version_label`, `class_name`, `included_properties`, `access_level` and `handling_requirements`. "
            "`null` when the version shares no schema; when set, it is part of the content hash."
        ),
    )
    content_hash: str = Field(description="SHA-256 (hex) of the canonical JSON of the content.")
    author: Optional[str] = None
    created_at: datetime


class AgreementVersionPage(BaseModel):
    """One page of an agreement's versions, newest first."""

    items: List[AgreementVersionOut]
    next_cursor: Optional[str] = None


class AgreementEventOut(BaseModel):
    """One lifecycle event."""

    id: str
    action: Literal[
        "create",
        "update",
        "submit",
        "activate",
        "terminate",
        "propose",
        "approve",
        "sign",
        "expire",
        "violate",
        "restore",
        "renew",
        "opt_out",
    ] = Field(
        description=(
            "`propose` and `approve` are the negotiation events of an agreement in review (CAG-1.4); `sign` "
            "records a party's signature (CAG-1.5). `expire` (its end date passed), `violate` (a breach is "
            "open) and `restore` (every breach is resolved; `violated` → `active`) are the moves of an "
            "agreement in effect (CAG-1.6); the lifecycle engine makes them as `Lifecycle engine`. `renew` records an "
            "auto-renewal the engine applied (the next version, the next period's dates) and `opt_out` a party "
            "opting out of the auto-renewal (CAG-2.3)."
        )
    )
    from_status: Optional[Status] = None
    to_status: Status
    version: int = Field(description="The version the agreement was at after the event.")
    reason: Optional[str] = Field(
        default=None, description="Why; for `propose` the proposal's summary, for `approve` the approval's note."
    )
    party: Optional[str] = Field(default=None, description="For `approve`, `sign` and `opt_out`, the party it is for.")
    actor: Optional[str] = None
    at: datetime


class AgreementEventPage(BaseModel):
    """One page of an agreement's events, newest first."""

    items: List[AgreementEventOut]
    next_cursor: Optional[str] = None


class AgreementDeletedOut(BaseModel):
    """What a delete removed."""

    id: str
    deleted: bool = True


# --------------------------------------------------------------------------------------- helpers


def _tenant_id(auth_data: Dict[str, Any]) -> str:
    """The authenticated tenant, or ``403``."""
    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=403, detail="No tenant context for this credential.")
    return str(tenant_id)


def _http_error(exc: Exception) -> HTTPException:
    """A store error as the HTTP error it answers: ``404``, ``409`` (with ``status``) or ``412``.

    A conflict's ``details`` join its body — ``missing`` for ``approvals_incomplete`` (CAG-1.4).
    """
    if isinstance(exc, AgreementNotFoundError):
        return HTTPException(status_code=404, detail={"code": exc.code, "message": str(exc)})
    if isinstance(exc, AgreementConflictError):
        return HTTPException(
            status_code=409,
            detail={"code": exc.code, "message": str(exc), "status": exc.status, **exc.details},
        )
    if isinstance(exc, AgreementPreconditionError):
        return HTTPException(
            status_code=412,
            detail={"code": exc.code, "message": str(exc), "current_version": exc.current_version},
        )
    raise exc


_ERRORS = (AgreementNotFoundError, AgreementConflictError, AgreementPreconditionError)

_IF_MATCH = re.compile(r'^\s*(?:W/)?"?v(\d+)"?\s*$')


def _parse_if_match(value: Optional[str]) -> Optional[int]:
    """The version an ``If-Match`` header names (``"v3"``), ``None`` without one, ``422`` when malformed."""
    if value is None or not value.strip():
        return None
    match = _IF_MATCH.match(value)
    if not match:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_if_match", "message": 'If-Match must be an agreement ETag such as "v3".'},
        )
    return int(match.group(1))


def _set_etag(response: Response, agreement: Dict[str, Any]) -> None:
    """Answer the agreement's current version as its ``ETag``."""
    response.headers["ETag"] = f'"v{agreement["version"]}"'


def _page(rows: List[Dict[str, Any]], limit: int, cursor_of: Any) -> Dict[str, Any]:
    """``{items, next_cursor}`` from ``limit + 1`` rows."""
    page = rows[:limit]
    return {"items": page, "next_cursor": cursor_of(page[-1]) if len(rows) > limit and page else None}


_LIMIT = Query(DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT, description="Page size.")
_CURSOR = Query(None, description="The previous page's `next_cursor`.")
_ID = Path(..., description="The agreement's id.")


# ----------------------------------------------------------------------------------------- routes


@router.get(
    "/{tenant_slug}/agreements",
    summary="List agreements",
    description=(
        "One page of the workspace's agreements, newest first.\n\n"
        "Filters: `status` (repeat for several), `party` (a party with exactly this name), and "
        "`effective_from` / `effective_to` (agreements in effect at some point in the range; an agreement "
        "with no start or end date is open-ended on that side). `view` is one of the dashboard's views: "
        "`expiring` keeps agreements in effect whose end date is today or within the next 90 days, "
        "`violations` those that are violated or have an open breach; it combines with the other filters. "
        "Each agreement carries its `open_breaches`, `compliance_score` and `health`. "
        "Requires `agreements:view`; API keys need `agreements:read`."
    ),
    response_model=AgreementPage,
)
def list_workspace_agreements(
    tenant_slug: str,
    status: Optional[List[Status]] = Query(None, description="Keep only these statuses."),
    party: Optional[str] = Query(None, max_length=200, description="Keep only agreements with this party."),
    effective_from: Optional[date] = Query(None, description="In effect on or after this day."),
    effective_to: Optional[date] = Query(None, description="In effect on or before this day."),
    view: View = Query("all", description="A dashboard view: every agreement, those expiring soon, or violations."),
    limit: int = _LIMIT,
    cursor: Optional[str] = _CURSOR,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """List agreements.

    Args:
        tenant_slug: The tenant in the URL (the credential's tenant is used).
        status: Status filter.
        party: Party name filter.
        effective_from: Start of the date range.
        effective_to: End of the date range.
        view: The dashboard view (CAG-1.6).
        limit: Page size.
        cursor: The previous page's ``next_cursor``.
        auth_data: The authenticated principal.

    Returns:
        ``{items, next_cursor}``.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    tenant_id = _tenant_id(auth_data)
    if effective_from and effective_to and effective_to < effective_from:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_range", "message": "effective_to must be on or after effective_from."},
        )
    rows = list_agreements(
        db.execute_query,
        tenant_id,
        statuses=status or (),
        party=(party or "").strip() or None,
        effective_from=effective_from,
        effective_to=effective_to,
        view=view,
        limit=limit + 1,
        after=parse_time_id_cursor(cursor),
    )
    return _page(rows, limit, lambda row: encode_time_id_cursor(row["created_at"], row["id"]))


@router.post(
    "/{tenant_slug}/agreements",
    status_code=201,
    summary="Create an agreement",
    description=(
        "Create a draft agreement with its parties (at least one provider and one consumer), its terms and "
        "its effective dates. Writes version 1 and a `create` event. `ETag` is the version. "
        "Requires `agreements:create`; API keys need `agreements:write`."
    ),
    response_model=AgreementOut,
)
def create_workspace_agreement(
    tenant_slug: str,
    response: Response,
    body: AgreementCreateBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Create a draft.

    Args:
        tenant_slug: The tenant in the URL.
        response: The response (its ``ETag`` is set).
        body: The agreement's content.
        auth_data: The authenticated principal.

    Returns:
        The new agreement.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.CREATE)
    tenant_id = _tenant_id(auth_data)
    agreement = create_agreement(db, tenant_id, body, actor=actor_from_auth(auth_data, user_id))
    record_agreement_audit(db, auth_data, "agreements.agreement.create", agreement_id=agreement["id"], version=1)
    _set_etag(response, agreement)
    return agreement


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}",
    summary="Read an agreement",
    description=(
        "An agreement with its current terms. `ETag` is the current version: send it as `If-Match` on an "
        "edit. Requires `agreements:view`; API keys need `agreements:read`."
    ),
    response_model=AgreementOut,
)
def read_workspace_agreement(
    tenant_slug: str,
    response: Response,
    agreement_id: str = _ID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read one agreement.

    Raises:
        HTTPException: 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        agreement = read_agreement(db.execute_query, _tenant_id(auth_data), agreement_id)
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    _set_etag(response, agreement)
    return agreement


@router.put(
    "/{tenant_slug}/agreements/{agreement_id}",
    summary="Edit a draft agreement",
    description=(
        "Replace a draft's whole content. Writes the next version and an `update` event. Only a draft can be "
        'edited (`409 agreement_not_a_draft`). With `If-Match: "v<n>"` the edit is `412` when the agreement '
        "is no longer at version n. Requires `agreements:edit`; API keys need `agreements:write`."
    ),
    response_model=AgreementOut,
)
def update_workspace_agreement(
    tenant_slug: str,
    response: Response,
    agreement_id: str = _ID,
    body: AgreementUpdateBody = Body(...),
    if_match: Optional[str] = Header(None, alias="If-Match"),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Edit a draft.

    Raises:
        HTTPException: 404, 409, 412 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    tenant_id = _tenant_id(auth_data)
    expected = _parse_if_match(if_match)
    try:
        agreement = update_agreement(
            db,
            tenant_id,
            agreement_id,
            body,
            actor=actor_from_auth(auth_data, user_id),
            expected_version=expected,
        )
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    record_agreement_audit(
        db, auth_data, "agreements.agreement.update", agreement_id=agreement["id"], version=agreement["version"]
    )
    _set_etag(response, agreement)
    return agreement


def _merged_content(current: Dict[str, Any], patch: AgreementPatchBody) -> AgreementUpdateBody:
    """A draft's whole new content: its current content with the patched fields replaced.

    Args:
        current: The agreement as :func:`read_agreement` answers it.
        patch: The fields to change (only those sent).

    Returns:
        The merged content, checked as a ``PUT`` body is.

    Raises:
        HTTPException: ``422`` when the merged content is not a valid agreement (e.g. a date order).
    """
    merged = {
        "title": current["title"],
        "description": current.get("description"),
        "parties": current["parties"],
        "terms": current["terms"],
        "effective_start": current.get("effective_start"),
        "effective_end": current.get("effective_end"),
        "renewal_date": current.get("renewal_date"),
        "legal_text": current.get("legal_text"),
    }
    merged.update(patch.model_dump(mode="json", exclude_unset=True, exclude_none=False))
    # Nested models dump their unset optional fields as null; the content model takes them back.
    try:
        return AgreementUpdateBody.model_validate(merged)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=jsonable_encoder(exc.errors(include_url=False))) from exc


@router.patch(
    "/{tenant_slug}/agreements/{agreement_id}",
    summary="Change some fields of a draft agreement",
    description=(
        "Change only the fields sent — the terms editor sends `terms` alone, the whole list in the order the "
        "clauses are shown. The merged content is checked as `PUT` checks it, then written as the next version "
        "with an `update` event. Only a draft can be edited (`409 agreement_not_a_draft`). With "
        '`If-Match: "v<n>"` the edit is `412` when the agreement is no longer at version n; without it, the '
        "edit is `412` when someone else wrote between this call's read and its write. Requires "
        "`agreements:edit`; API keys need `agreements:write`."
    ),
    response_model=AgreementOut,
)
def patch_workspace_agreement(
    tenant_slug: str,
    response: Response,
    agreement_id: str = _ID,
    body: AgreementPatchBody = Body(...),
    if_match: Optional[str] = Header(None, alias="If-Match"),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Change some fields of a draft.

    Raises:
        HTTPException: 404, 409, 412 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    tenant_id = _tenant_id(auth_data)
    expected = _parse_if_match(if_match)
    try:
        current = read_agreement(db.execute_query, tenant_id, agreement_id)
        if expected is None:
            expected = int(current["version"])
        agreement = update_agreement(
            db,
            tenant_id,
            agreement_id,
            _merged_content(current, body),
            actor=actor_from_auth(auth_data, user_id),
            expected_version=expected,
        )
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    record_agreement_audit(
        db, auth_data, "agreements.agreement.update", agreement_id=agreement["id"], version=agreement["version"]
    )
    _set_etag(response, agreement)
    return agreement


@router.delete(
    "/{tenant_slug}/agreements/{agreement_id}",
    summary="Delete a draft agreement",
    description=(
        "Delete a draft with its versions and events. Any other status is `409 agreement_not_a_draft`: an "
        "agreement that was ever submitted keeps its history. Requires `agreements:delete`; API keys need full "
        "access."
    ),
    response_model=AgreementDeletedOut,
)
def delete_workspace_agreement(
    tenant_slug: str,
    agreement_id: str = _ID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Delete a draft.

    Raises:
        HTTPException: 404 or 409.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.DELETE)
    try:
        deleted = delete_agreement(db, _tenant_id(auth_data), agreement_id)
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    record_agreement_audit(
        db, auth_data, "agreements.agreement.delete", agreement_id=deleted["id"], version=deleted["version"]
    )
    return {"id": deleted["id"], "deleted": True}


def _transition(action: str, agreement_id: str, body: Optional[AgreementTransitionBody], auth_data: Dict[str, Any]):
    """Run one lifecycle move for a route: permission, store, audit.

    Args:
        action: ``submit``, ``activate`` or ``terminate``.
        agreement_id: The agreement's id.
        body: The optional ``{reason}``.
        auth_data: The authenticated principal.

    Returns:
        The agreement after the move.

    Raises:
        HTTPException: 404 or 409.
    """
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    try:
        agreement = transition_agreement(
            db,
            _tenant_id(auth_data),
            agreement_id,
            action,
            actor=actor_from_auth(auth_data, user_id),
            reason=body.reason if body else None,
        )
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    to_status = TRANSITIONS[action][1]
    from_status = agreement.pop("from_status", None) or TRANSITIONS[action][0]
    record_agreement_audit(
        db,
        auth_data,
        f"agreements.agreement.{action}",
        agreement_id=agreement["id"],
        version=agreement["version"],
        from_status=from_status,
        to_status=to_status,
    )
    return agreement


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/submit",
    summary="Submit an agreement for review",
    description=(
        "Move a draft to `in_review`, where its parties negotiate it: comment on clauses, propose changes and "
        "approve (`…/comments`, `…/propose`, `…/approve`). Any other status is `409 invalid_transition`. An "
        "optional `reason` is kept on the event. The agreement's participants are emailed an approval request "
        "when the installation sends email. Requires `agreements:edit`; API keys need `agreements:write`."
    ),
    response_model=AgreementOut,
)
def submit_workspace_agreement(
    tenant_slug: str,
    agreement_id: str = _ID,
    body: Optional[AgreementTransitionBody] = Body(None),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """draft → in_review, then the approval request email."""
    del tenant_slug
    agreement = _transition("submit", agreement_id, body, auth_data)
    actor = actor_from_auth(auth_data)
    tenant_id = _tenant_id(auth_data)
    submit_follow_up(
        "agreement.negotiation_email",
        tenant_id=tenant_id,
        db=db,
        args={
            "kind": "approval",
            "tenant_id": tenant_id,
            "agreement_id": agreement["id"],
            "actor_id": actor.user_id,
            "actor": actor.label,
            "text": body.reason if body else None,
        },
    )
    return agreement


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/activate",
    summary="Activate an agreement",
    description=(
        "Move an agreement in review to `active`. A draft must be submitted first: any status but `in_review` "
        "is `409 invalid_transition`. Every required party — each provider and each consumer — must have "
        "approved the current version (`POST …/approve`); otherwise `409 approvals_incomplete`, with the "
        "parties still `missing`. Every required party must then have signed it (`POST …/sign`); otherwise "
        "`409 signatures_incomplete`, with the parties still `missing`. The last signature activates the "
        "agreement itself, so this call is not needed: it answers what an agreement in review is still "
        "waiting for. Requires `agreements:edit`; API keys need `agreements:write`."
    ),
    response_model=AgreementOut,
)
def activate_workspace_agreement(
    tenant_slug: str,
    agreement_id: str = _ID,
    body: Optional[AgreementTransitionBody] = Body(None),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """in_review → active."""
    del tenant_slug
    return _transition("activate", agreement_id, body, auth_data)


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/terminate",
    summary="Terminate an agreement",
    description=(
        "Move an active or partially active agreement to `terminated`. Any other status is "
        "`409 invalid_transition`. "
        "Requires `agreements:edit`; API keys need `agreements:write`."
    ),
    response_model=AgreementOut,
)
def terminate_workspace_agreement(
    tenant_slug: str,
    agreement_id: str = _ID,
    body: Optional[AgreementTransitionBody] = Body(None),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """active (or partially_active) → terminated."""
    del tenant_slug
    return _transition("terminate", agreement_id, body, auth_data)


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/versions",
    summary="List an agreement's versions",
    description=(
        "The agreement's write-once version snapshots, newest first: how its terms evolved. "
        "Requires `agreements:view`; API keys need `agreements:read`."
    ),
    response_model=AgreementVersionPage,
)
def list_agreement_versions(
    tenant_slug: str,
    agreement_id: str = _ID,
    limit: int = _LIMIT,
    cursor: Optional[str] = _CURSOR,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """List versions.

    Raises:
        HTTPException: 400 (bad cursor) or 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    after = parse_key_cursor(cursor, 1)
    if after is not None and not isinstance(after[0], int):
        raise HTTPException(status_code=400, detail="Invalid cursor: cursor does not match this list")
    try:
        rows = list_versions(
            db.execute_query,
            _tenant_id(auth_data),
            agreement_id,
            limit=limit + 1,
            before=after[0] if after else None,
        )
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    return _page(rows, limit, lambda row: encode_key_cursor([row["number"]]))


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/versions/{number}",
    summary="Read an agreement version",
    description="One version snapshot. Requires `agreements:view`; API keys need `agreements:read`.",
    response_model=AgreementVersionOut,
)
def read_agreement_version(
    tenant_slug: str,
    agreement_id: str = _ID,
    number: int = Path(..., ge=1, description="The version number."),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read one version.

    Raises:
        HTTPException: 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        return read_version(db.execute_query, _tenant_id(auth_data), agreement_id, number)
    except _ERRORS as exc:
        raise _http_error(exc) from exc


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/events",
    summary="List an agreement's events",
    description=(
        "What happened to the agreement, newest first: created, edited, and each status move with who made it "
        "and why. Requires `agreements:view`; API keys need `agreements:read`."
    ),
    response_model=AgreementEventPage,
)
def list_agreement_events(
    tenant_slug: str,
    agreement_id: str = _ID,
    limit: int = _LIMIT,
    cursor: Optional[str] = _CURSOR,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """List events.

    Raises:
        HTTPException: 400 (bad cursor) or 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        rows = list_events(
            db.execute_query,
            _tenant_id(auth_data),
            agreement_id,
            limit=limit + 1,
            after=parse_time_id_cursor(cursor),
        )
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    return _page(rows, limit, lambda row: encode_time_id_cursor(row["at"], row["id"]))
