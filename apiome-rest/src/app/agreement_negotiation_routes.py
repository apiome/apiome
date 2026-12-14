"""``/v1/tenants/{tenant}/agreements/{id}/…`` — negotiating an agreement in review, CAG-1.4 (#6978).

* ``GET  …/comments`` — the discussion, oldest first; ``?term_id=`` for one clause.
* ``POST …/comments`` — comment on a clause (``term_id``) or the agreement, or reply (``parent_id``).
* ``POST …/propose`` — propose changes: the fields to change, written as the next version. Every
  approval is asked again.
* ``POST …/approve`` — record that a party approves the current version.
* ``GET  …/approvals`` — who has approved the current version, and every approval so far.

Only an agreement ``in_review`` takes the three writes (``409 agreement_not_in_review``); the reads
work in every status. ``POST …/activate`` (:mod:`app.agreement_routes`) is refused until every
required party has approved the current version. :mod:`app.agreement_negotiation_store` holds the
rules, :mod:`app.agreement_negotiation_email` the emails.

* **Permissions** (``docs/agreements-permission-matrix.json``): ``agreements:view`` reads,
  ``agreements:edit`` comments, proposes and approves. API keys: ``agreements:read`` /
  ``agreements:write``.
* **Audit**: every write appends one ``access_audit`` row (:mod:`app.agreements_audit`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field

from .agreement_model import AgreementPatchBody
from .notification_jobs import submit_follow_up
from .agreement_negotiation_model import AgreementApproveBody, AgreementCommentBody, AgreementProposeBody
from .agreement_negotiation_store import (
    AgreementNegotiationError,
    add_comment,
    approve_agreement,
    list_comments,
    propose_revision,
    read_approvals,
)
from .agreement_routes import (
    _CURSOR,
    _ERRORS,
    _ID,
    _LIMIT,
    AgreementOut,
    Status,
    _http_error,
    _merged_content,
    _page,
    _parse_if_match,
    _set_etag,
    _tenant_id,
)
from .agreement_store import read_agreement
from .agreements_audit import record_agreement_audit
from .auth import validate_authentication
from .consumer_contract_store import actor_from_auth
from .database import db
from .keyset_pagination import encode_time_id_cursor, parse_time_id_cursor
from .permissions import Action, Resource, enforce_permission

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["agreements"])


# ---------------------------------------------------------------------------------------- models


class AgreementCommentOut(BaseModel):
    """One negotiation comment."""

    id: str
    term_id: Optional[str] = Field(
        default=None, description="The `id` of the clause it is on; `null` for the agreement as a whole."
    )
    parent_id: Optional[str] = Field(
        default=None, description="The comment it answers; `null` for a comment that opens a thread."
    )
    version: int = Field(description="The version the agreement was at when the comment was written.")
    body: str
    author: Optional[str] = None
    created_at: datetime


class AgreementCommentPage(BaseModel):
    """One page of an agreement's comments, oldest first."""

    items: List[AgreementCommentOut]
    next_cursor: Optional[str] = Field(default=None, description="Send as `cursor` for the next page.")


class AgreementPartyApprovalOut(BaseModel):
    """One party's place in the approval checklist."""

    party: str
    role: Literal["provider", "consumer", "observer"]
    required: bool = Field(description="Whether activation needs this party's approval (providers and consumers).")
    approved: bool = Field(description="Whether the party has approved the current version.")
    approved_by: Optional[str] = Field(default=None, description="Who recorded the approval of the current version.")
    approved_at: Optional[datetime] = None
    note: Optional[str] = None
    last_approved_version: Optional[int] = Field(
        default=None,
        description=(
            "The newest version the party ever approved; below the current version after a proposal, `null` "
            "when it never approved."
        ),
    )


class AgreementApprovalOut(BaseModel):
    """One recorded approval."""

    id: str
    party: str
    version: int = Field(description="The version approved.")
    note: Optional[str] = None
    actor: Optional[str] = Field(default=None, description="Who recorded it on the party's behalf.")
    at: datetime


class AgreementApprovalsOut(BaseModel):
    """An agreement's approval state."""

    status: Status
    version: int = Field(description="The agreement's current version — the one the checklist is about.")
    complete: bool = Field(description="Whether every required party has approved the current version.")
    missing: List[str] = Field(description="The required parties that have not approved the current version.")
    parties: List[AgreementPartyApprovalOut] = Field(description="The checklist, in the agreement's party order.")
    history: List[AgreementApprovalOut] = Field(
        description="Every approval recorded, newest version first (the newest 1,000)."
    )


# --------------------------------------------------------------------------------------- helpers


def _negotiation_error(exc: Exception) -> HTTPException:
    """A negotiation store error as the HTTP error it answers: ``422`` for a request the agreement
    cannot take (``unknown_term``, ``no_changes``…), else what :func:`app.agreement_routes._http_error` says.
    """
    if isinstance(exc, AgreementNegotiationError):
        return HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)})
    return _http_error(exc)


_NEGOTIATION_ERRORS = _ERRORS + (AgreementNegotiationError,)


# ----------------------------------------------------------------------------------------- routes


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/comments",
    summary="List an agreement's negotiation comments",
    description=(
        "The discussion of an agreement, oldest first. A comment is on one clause (`term_id`) or on the "
        "agreement as a whole; a reply names the comment that opened its thread in `parent_id`. `term_id` "
        "keeps one clause's comments. Comments are never edited or deleted, and stay readable after the "
        "agreement leaves review. Requires `agreements:view`; API keys need `agreements:read`."
    ),
    response_model=AgreementCommentPage,
)
def list_agreement_comments(
    tenant_slug: str,
    agreement_id: str = _ID,
    term_id: Optional[str] = Query(
        None, min_length=1, max_length=100, description="Only the comments on the clause with this id."
    ),
    limit: int = _LIMIT,
    cursor: Optional[str] = _CURSOR,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """List comments.

    Raises:
        HTTPException: 400 (bad cursor) or 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        rows = list_comments(
            db.execute_query,
            _tenant_id(auth_data),
            agreement_id,
            limit=limit + 1,
            after=parse_time_id_cursor(cursor),
            term_id=term_id,
        )
    except _NEGOTIATION_ERRORS as exc:
        raise _negotiation_error(exc) from exc
    return _page(rows, limit, lambda row: encode_time_id_cursor(row["created_at"], row["id"]))


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/comments",
    summary="Comment on an agreement in review",
    description=(
        "Add a comment on one clause (`term_id`, a term's `id` in the current version — `422 unknown_term` "
        "otherwise) or on the agreement as a whole, or answer a comment (`parent_id`: the comment that opened "
        "the thread; `422 reply_to_reply` for a reply). Only an agreement in review is commented on "
        "(`409 agreement_not_in_review`). The other participants are emailed when the installation sends "
        "email. Requires `agreements:edit`; API keys need `agreements:write`."
    ),
    response_model=AgreementCommentOut,
    status_code=201,
)
def create_agreement_comment(
    tenant_slug: str,
    agreement_id: str = _ID,
    body: AgreementCommentBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Add a comment or a reply.

    Raises:
        HTTPException: 404, 409 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    tenant_id = _tenant_id(auth_data)
    actor = actor_from_auth(auth_data, user_id)
    try:
        comment = add_comment(db, tenant_id, agreement_id, body, actor=actor)
    except _NEGOTIATION_ERRORS as exc:
        raise _negotiation_error(exc) from exc
    record_agreement_audit(
        db,
        auth_data,
        "agreements.comment.create",
        agreement_id=agreement_id,
        version=comment["version"],
        comment_id=comment["id"],
    )
    submit_follow_up(
        "agreement.negotiation_email",
        tenant_id=tenant_id,
        db=db,
        args={
            "kind": "comment",
            "tenant_id": tenant_id,
            "agreement_id": agreement_id,
            "actor_id": actor.user_id,
            "actor": actor.label,
            "text": comment["body"],
            "term_id": comment["term_id"],
        },
    )
    return comment


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/propose",
    summary="Propose changes to an agreement in review",
    description=(
        "Propose a revision: send the fields to change, as for `PATCH` (`terms` is the whole new list), and "
        "an optional `summary`. The merged content is checked as a whole and written as the next version "
        "with a `propose` event. Approvals name the version they are for, so the new version has none: every "
        "required party approves again. A proposal that changes nothing is `422 no_changes`; only an "
        'agreement in review takes one (`409 agreement_not_in_review`). With `If-Match: "v<n>"` the proposal '
        "is `412` when the agreement is no longer at version n. The other participants are emailed when the "
        "installation sends email. Requires `agreements:edit`; API keys need `agreements:write`."
    ),
    response_model=AgreementOut,
)
def propose_agreement_revision(
    tenant_slug: str,
    response: Response,
    agreement_id: str = _ID,
    body: AgreementProposeBody = Body(...),
    if_match: Optional[str] = Header(None, alias="If-Match"),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Propose a revision.

    Raises:
        HTTPException: 404, 409, 412 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    tenant_id = _tenant_id(auth_data)
    expected = _parse_if_match(if_match)
    actor = actor_from_auth(auth_data, user_id)
    changes = AgreementPatchBody.model_validate(body.model_dump(mode="json", exclude_unset=True, exclude={"summary"}))
    try:
        current = read_agreement(db.execute_query, tenant_id, agreement_id)
        if expected is None:
            expected = int(current["version"])
        agreement = propose_revision(
            db,
            tenant_id,
            agreement_id,
            _merged_content(current, changes),
            actor=actor,
            expected_version=expected,
            summary=body.summary,
        )
    except _NEGOTIATION_ERRORS as exc:
        raise _negotiation_error(exc) from exc
    record_agreement_audit(
        db, auth_data, "agreements.agreement.propose", agreement_id=agreement["id"], version=agreement["version"]
    )
    submit_follow_up(
        "agreement.negotiation_email",
        tenant_id=tenant_id,
        db=db,
        args={
            "kind": "proposal",
            "tenant_id": tenant_id,
            "agreement_id": agreement["id"],
            "actor_id": actor.user_id,
            "actor": actor.label,
            "text": body.summary,
        },
    )
    _set_etag(response, agreement)
    return agreement


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/approve",
    summary="Approve the current version for a party",
    description=(
        "Record that a party approves the agreement's current version. Any workspace member who may edit "
        "agreements records it on the party's behalf; the approval keeps who did. Only a provider or a "
        "consumer approves (`422 party_does_not_approve` for an observer, `422 unknown_party` for a name the "
        "agreement does not have), once per version (`409 already_approved`). Send the `version` you read: "
        "the call is `412` when a proposal has moved the agreement on. Only an agreement in review is "
        "approved (`409 agreement_not_in_review`). When every required party has approved the same version, "
        "`POST …/activate` is allowed. Requires `agreements:edit`; API keys need `agreements:write`."
    ),
    response_model=AgreementApprovalsOut,
)
def approve_agreement_version(
    tenant_slug: str,
    agreement_id: str = _ID,
    body: AgreementApproveBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Record a party's approval.

    Raises:
        HTTPException: 404, 409, 412 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    try:
        state = approve_agreement(
            db,
            _tenant_id(auth_data),
            agreement_id,
            body.party,
            actor=actor_from_auth(auth_data, user_id),
            expected_version=body.version,
            note=body.note,
        )
    except _NEGOTIATION_ERRORS as exc:
        raise _negotiation_error(exc) from exc
    record_agreement_audit(
        db,
        auth_data,
        "agreements.agreement.approve",
        agreement_id=agreement_id,
        version=state["version"],
        party=body.party.strip(),
    )
    return state


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/approvals",
    summary="Read an agreement's approval state",
    description=(
        "The approval checklist: one row per party saying whether it has approved the current version, who "
        "recorded it, and the newest version it ever approved — and `history`, every approval recorded. "
        "`complete` is true when every required party (each provider and consumer) has approved the current "
        "version, which is what `POST …/activate` needs. Requires `agreements:view`; API keys need "
        "`agreements:read`."
    ),
    response_model=AgreementApprovalsOut,
)
def read_agreement_approvals(
    tenant_slug: str,
    agreement_id: str = _ID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read the approval state.

    Raises:
        HTTPException: 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        return read_approvals(db.execute_query, _tenant_id(auth_data), agreement_id)
    except _NEGOTIATION_ERRORS as exc:
        raise _negotiation_error(exc) from exc
