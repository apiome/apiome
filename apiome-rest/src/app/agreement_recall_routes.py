"""``/v1/tenants/{tenant}/agreements/{id}/recall-notices…`` — data recall, CAG-2.5 (#6985).

Revoking consent (``POST …/consent/{grant_id}/revoke``, :mod:`app.agreement_consent_routes`) sends a
data recall notice to the agreement's consumer parties (:mod:`app.agreement_recall_model`). These
routes follow it up:

* ``GET  …/agreements/{id}/recall-notices`` — the notices, newest first; ``state=open`` (default:
  deletion not confirmed yet), ``overdue``, ``completed`` or ``all``.
* ``GET  …/agreements/{id}/recall-notices/{notice_id}`` — one notice.
* ``POST …/agreements/{id}/recall-notices/{notice_id}/acknowledge`` — a consumer party acknowledges it.
* ``POST …/agreements/{id}/consent/{grant_id}/confirm-deletion`` — a consumer party confirms the data
  the revoked grant covered is deleted or returned (also acknowledging the notice, if nobody had).

* **Permissions** (``docs/agreements-permission-matrix.json``): ``agreements:view`` reads,
  ``agreements:edit`` acknowledges and confirms. API keys: ``agreements:read`` / ``agreements:write``.
  The consumer parties are names on the agreement, not users: the caller names which one the step is
  recorded for (``422 unknown_consumer_party`` when it is not a consumer party).
* **Audit**: each step appends one ``access_audit`` row (:mod:`app.agreements_audit`); the engine's
  escalation appends one too, as the lifecycle engine.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field

from .agreement_recall_model import RecallAcknowledgeBody, RecallDeletionBody, RecallStatus
from .agreement_recall_store import (
    AgreementRecallError,
    acknowledge_recall,
    confirm_recall_deletion,
    list_recall_notices,
    read_recall_notice,
)
from .agreement_routes import _CURSOR, _ERRORS, _ID, _LIMIT, _http_error, _page, _tenant_id
from .agreements_audit import record_agreement_audit
from .auth import validate_authentication
from .consumer_contract_store import actor_from_auth
from .database import db
from .keyset_pagination import encode_time_id_cursor, parse_time_id_cursor
from .permissions import Action, Resource, enforce_permission

__all__ = ["RecallNoticeOut", "recall_error", "router"]

router = APIRouter(prefix="/v1/tenants", tags=["agreements"])

_NOTICE_ID = Path(..., description="The recall notice's id.")
_GRANT_ID = Path(..., description="The revoked consent grant's id.")


# ---------------------------------------------------------------------------------------- models


class RecallNoticeOut(BaseModel):
    """A data recall notice: what must be deleted or returned, by when, and how far the consumer got."""

    id: str = Field(description="The notice's id.")
    grant_id: str = Field(description="The revoked consent grant.")
    revocation_id: str = Field(description="The `revoked` entry of the consent log.")
    class_schema_id: str = Field(description="The shared class the grant covered.")
    project_slug: str
    version_label: str
    class_name: str
    granting_party: str = Field(description="Who had granted the consent that was revoked.")
    consumer_parties: List[str] = Field(description="The agreement's consumer parties when the notice was sent.")
    reason: str = Field(description="Why consent was revoked.")
    deadline_days: int = Field(description="Days the consumer had from the revocation.")
    deadline_at: datetime = Field(description="When the deletion must be confirmed by.")
    sent_by: Optional[str] = Field(default=None, description="Who revoked the consent.")
    sent_at: datetime = Field(description="When consent was revoked and the notice sent.")
    status: RecallStatus = Field(
        description=(
            "`pending` (sent), `acknowledged`, `completed` (deletion confirmed) or `overdue` (the deadline "
            "passed without a confirmation; the engine escalates it within the hour)."
        )
    )
    late: bool = Field(description="The deletion was confirmed after the deadline.")
    acknowledged_at: Optional[datetime] = None
    acknowledged_party: Optional[str] = Field(default=None, description="The consumer party that acknowledged.")
    acknowledged_by: Optional[str] = Field(default=None, description="Who recorded the acknowledgement.")
    acknowledged_note: Optional[str] = None
    deletion_confirmed_at: Optional[datetime] = None
    deletion_party: Optional[str] = Field(default=None, description="The consumer party that confirmed the deletion.")
    deletion_confirmed_by: Optional[str] = Field(default=None, description="Who recorded the confirmation.")
    deletion_note: Optional[str] = None
    deletion_evidence_url: Optional[str] = None
    escalated_at: Optional[datetime] = Field(
        default=None, description="When the overdue notice was escalated to the workspace administrators."
    )
    breach_id: Optional[str] = Field(
        default=None, description="The breach the escalation opened (`term_id` `consent-recall/<notice id>`)."
    )


class RecallNoticePage(BaseModel):
    """One page of an agreement's recall notices, newest first."""

    items: List[RecallNoticeOut]
    next_cursor: Optional[str] = Field(default=None, description="Send as `cursor` for the next page.")


# ----------------------------------------------------------------------------------------- routes

_READ = "Requires `agreements:view`; API keys need `agreements:read`."
_WRITE = "Requires `agreements:edit`; API keys need `agreements:write`."


def recall_error(exc: Exception) -> HTTPException:
    """A store error as its HTTP error: ``422`` for an unknown consumer party, else the agreement's."""
    if isinstance(exc, AgreementRecallError):
        return HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc), **exc.details})
    return _http_error(exc)


_RECALL_ERRORS = _ERRORS + (AgreementRecallError,)


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/recall-notices",
    summary="List an agreement's data recall notices",
    description=(
        "The data recall notices consent revocations sent, newest first, each with its `status`: `pending`, "
        "`acknowledged`, `completed` (the deletion is confirmed; `late` when after the deadline) or `overdue`. "
        "`state` keeps `open` notices (the default: deletion not confirmed yet), `overdue` ones, `completed` "
        "ones or `all`. " + _READ
    ),
    response_model=RecallNoticePage,
)
def list_agreement_recall_notices(
    tenant_slug: str,
    agreement_id: str = _ID,
    state: Literal["open", "overdue", "completed", "all"] = Query("open", description="Which notices to keep."),
    limit: int = _LIMIT,
    cursor: Optional[str] = _CURSOR,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """List notices.

    Raises:
        HTTPException: 400 (bad cursor) or 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        rows = list_recall_notices(
            db.execute_query,
            _tenant_id(auth_data),
            agreement_id,
            state=state,
            limit=limit + 1,
            after=parse_time_id_cursor(cursor),
        )
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    return _page(rows, limit, lambda row: encode_time_id_cursor(row["sent_at"], row["id"]))


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/recall-notices/{notice_id}",
    summary="Read a data recall notice",
    description="One data recall notice with its acknowledgement, deletion confirmation and escalation. " + _READ,
    response_model=RecallNoticeOut,
)
def read_agreement_recall_notice(
    tenant_slug: str,
    agreement_id: str = _ID,
    notice_id: str = _NOTICE_ID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read one notice.

    Raises:
        HTTPException: 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        return read_recall_notice(db.execute_query, _tenant_id(auth_data), agreement_id, notice_id)
    except _ERRORS as exc:
        raise _http_error(exc) from exc


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/recall-notices/{notice_id}/acknowledge",
    summary="Acknowledge a data recall notice",
    description=(
        "Record that a consumer party received the recall: `party` names one of the agreement's `consumer` "
        "parties (`422 unknown_consumer_party` otherwise), with an optional `note`. A notice is acknowledged once "
        "(`409 recall_already_acknowledged`). Acknowledging does not stop the escalation: only confirming the "
        "deletion before the deadline does (`POST …/consent/{grant_id}/confirm-deletion`). " + _WRITE
    ),
    response_model=RecallNoticeOut,
)
def acknowledge_agreement_recall(
    tenant_slug: str,
    agreement_id: str = _ID,
    notice_id: str = _NOTICE_ID,
    body: RecallAcknowledgeBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Acknowledge a notice.

    Raises:
        HTTPException: 404, 409 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    try:
        notice = acknowledge_recall(
            db, _tenant_id(auth_data), agreement_id, notice_id, body, actor=actor_from_auth(auth_data, user_id)
        )
    except _RECALL_ERRORS as exc:
        raise recall_error(exc) from exc
    record_agreement_audit(
        db,
        auth_data,
        "agreements.recall.acknowledge",
        agreement_id=agreement_id,
        consent_id=notice["grant_id"],
        recall_notice_id=notice["id"],
        party=notice["acknowledged_party"],
    )
    return notice


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/consent/{grant_id}/confirm-deletion",
    summary="Confirm the deletion of recalled data",
    description=(
        "Record that a consumer party deleted or returned the data a revoked consent grant covered: `party` names "
        "one of the agreement's `consumer` parties (`422 unknown_consumer_party` otherwise), with an optional "
        "`note` and `evidence_url` (`http`/`https`). It completes the grant's recall notice — and acknowledges it "
        "too when nobody had. A grant with no recall notice answers `404 agreement_recall_notice_not_found`; a "
        "deletion is confirmed once (`409 recall_already_completed`). A confirmation after the deadline is kept "
        "as `late`; a breach the escalation opened stays open until it is resolved. " + _WRITE
    ),
    response_model=RecallNoticeOut,
)
def confirm_agreement_recall_deletion(
    tenant_slug: str,
    agreement_id: str = _ID,
    grant_id: str = _GRANT_ID,
    body: RecallDeletionBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Confirm the deletion.

    Raises:
        HTTPException: 404, 409 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    try:
        notice = confirm_recall_deletion(
            db, _tenant_id(auth_data), agreement_id, grant_id, body, actor=actor_from_auth(auth_data, user_id)
        )
    except _RECALL_ERRORS as exc:
        raise recall_error(exc) from exc
    record_agreement_audit(
        db,
        auth_data,
        "agreements.recall.confirm_deletion",
        agreement_id=agreement_id,
        consent_id=notice["grant_id"],
        recall_notice_id=notice["id"],
        party=notice["deletion_party"],
    )
    return notice
