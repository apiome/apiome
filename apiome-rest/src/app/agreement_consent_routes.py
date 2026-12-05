"""``/v1/tenants/{tenant}/agreements/{id}/consent…`` — consent tracking, CAG-2.2 (#6982).

Consent is recorded per class an agreement's data sharing names (CAG-2.1), in an append-only log
(:mod:`app.agreement_consent_model`, :mod:`app.agreement_consent_store`):

* ``POST …/agreements/{id}/consent`` — record a grant: who (a data subject or an organization),
  how it was collected, when, until when, and links to the evidence.
* ``GET  …/agreements/{id}/consent`` — the grants, newest first, each with its read status.
* ``GET  …/agreements/{id}/consent/status`` — the aggregate status (``all_consented``, ``partial``,
  ``missing``, ``no_data_sharing``) and how each shared class stands.
* ``GET  …/agreements/{id}/consent/export`` — the whole log as a CSV or JSON download, for compliance.
* ``GET  …/agreements/{id}/consent/{grant_id}`` — one grant with every entry of its log.
* ``POST …/agreements/{id}/consent/{grant_id}/revoke`` — revoke a grant (a new ``revoked`` entry) and
  run the revocation cascade of CAG-2.5 (#6985): a data recall notice to the consumer parties, the
  shared class suspended, the agreement moved to ``partially_active`` or ``terminated``
  (:mod:`app.agreement_recall_routes` follows the notice up).

* **Permissions** (``docs/agreements-permission-matrix.json``): ``agreements:view`` reads and exports,
  ``agreements:edit`` records and revokes. API keys: ``agreements:read`` / ``agreements:write``.
* **Audit**: recording and revoking each append one ``access_audit`` row (:mod:`app.agreements_audit`).

``status`` and ``export`` are declared before ``{grant_id}``, so neither is read as a grant id.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Path, Query, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from .agreement_consent_model import (
    EXPORT_COLUMNS,
    EXPORT_FORMAT,
    CollectionMethod,
    ConsentGrantBody,
    ConsentRevokeBody,
    ConsentStatus,
    GrantingPartyKind,
    export_csv,
)
from .agreement_consent_store import (
    AgreementConsentError,
    consent_status,
    list_consent_grants,
    list_consent_log,
    read_consent_grant,
    record_consent,
)
from .agreement_recall_email import email_recall_notice
from .agreement_recall_routes import RecallNoticeOut
from .agreement_recall_store import revoke_with_recall
from .agreement_routes import _CURSOR, _ERRORS, _ID, _LIMIT, Status, _http_error, _page, _tenant_id
from .agreements_audit import record_agreement_audit
from .auth import validate_authentication
from .consumer_contract_store import actor_from_auth
from .database import db
from .keyset_pagination import encode_time_id_cursor, parse_time_id_cursor
from .permissions import Action, Resource, enforce_permission

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["agreements"])

_GRANT_ID = Path(..., description="The consent grant's id.")


# ---------------------------------------------------------------------------------------- models


class ConsentGrantOut(BaseModel):
    """One consent grant and how it stands."""

    id: str = Field(description="The grant's id.")
    class_schema_id: str = Field(description="The shared class the consent covers.")
    project_slug: str
    version_label: str
    class_name: str
    granting_party: str
    granting_party_kind: GrantingPartyKind
    granting_party_reference: Optional[str] = None
    collection_method: CollectionMethod
    granted_at: datetime
    expires_at: Optional[datetime] = Field(default=None, description="`null`: the consent never expires.")
    evidence_urls: List[str]
    note: Optional[str] = None
    recorded_by: Optional[str] = None
    recorded_at: datetime
    status: ConsentStatus = Field(
        description="`active`, `revoked` or `expired` — an active grant past its expiry already reads `expired`."
    )
    expiring_soon: bool = Field(description="An active grant that expires within 30 days.")
    ended_at: Optional[datetime] = Field(default=None, description="When the grant was revoked or expired.")
    ended_by: Optional[str] = None
    ended_reason: Optional[str] = Field(default=None, description="The revocation reason, or the expiry note.")


class ConsentEntryOut(BaseModel):
    """One entry of the consent log: a grant, or the revocation or expiry that ended it."""

    entry_id: str
    grant_id: str
    status: ConsentStatus = Field(description="`active` for the grant entry; `revoked` / `expired` for its end.")
    recorded_at: datetime
    recorded_by: Optional[str] = None
    project_slug: str
    version_label: str
    class_name: str
    class_schema_id: str
    granting_party: str
    granting_party_kind: GrantingPartyKind
    granting_party_reference: Optional[str] = None
    collection_method: CollectionMethod
    granted_at: datetime
    expires_at: Optional[datetime] = None
    evidence_urls: List[str]
    note: Optional[str] = Field(default=None, description="The grant's note, the revocation reason or the expiry.")


class ConsentGrantDetailOut(ConsentGrantOut):
    """One grant with every entry of its log, oldest first."""

    entries: List[ConsentEntryOut]


class ConsentRevocationOut(ConsentGrantDetailOut):
    """A revoked grant with what the revocation set off (CAG-2.5)."""

    recall_notice: RecallNoticeOut = Field(description="The data recall notice sent to the consumer parties.")
    agreement_status: Status = Field(description="The agreement's status after the revocation.")
    moved: Optional[Literal["suspend", "terminate", "violate", "restore", "reinstate"]] = Field(
        default=None,
        description=(
            "The status move the revocation made: `suspend` (`active` → `partially_active`: a shared class lost "
            "its last consent), `terminate` (nothing valid is left: every shared class is suspended and the "
            "agreement has no clause) or `null` when the status did not change."
        ),
    )


class ConsentGrantPage(BaseModel):
    """One page of an agreement's consent grants, newest first."""

    items: List[ConsentGrantOut]
    next_cursor: Optional[str] = Field(default=None, description="Send as `cursor` for the next page.")


class ConsentClassOut(BaseModel):
    """How consent stands for one class the agreement shares."""

    class_schema_id: Optional[str] = None
    project_slug: str
    version_label: str
    class_name: str
    consented: bool = Field(description="Whether the class has at least one active grant.")
    active_grants: int
    expiring_soon: int = Field(description="Active grants that expire within 30 days.")
    next_expiry: Optional[datetime] = Field(
        default=None, description="The soonest an active grant ends; `null` when none is active or one never expires."
    )
    suspended: bool = Field(
        default=False,
        description=(
            "A revocation took the class's last active consent (CAG-2.5): its sharing is suspended until consent "
            "is recorded again."
        ),
    )


class ConsentStatusOut(BaseModel):
    """An agreement's consent status."""

    agreement_id: str
    agreement_status: Status
    accepts_consent: bool = Field(description="Whether new consent can be recorded (in review or in effect).")
    status: Literal["all_consented", "partial", "missing", "no_data_sharing"] = Field(
        description=(
            "`all_consented`: every shared class has an active grant; `partial`: some do; `missing`: none do; "
            "`no_data_sharing`: the agreement shares no class."
        )
    )
    classes_total: int
    classes_consented: int
    active_grants: int
    expiring_soon: int
    classes_suspended: int = Field(default=0, description="Shared classes suspended by a revocation (CAG-2.5).")
    classes: List[ConsentClassOut]


# ----------------------------------------------------------------------------------------- routes

_READ = "Requires `agreements:view`; API keys need `agreements:read`."
_WRITE = "Requires `agreements:edit`; API keys need `agreements:write`."


def _consent_error(exc: Exception) -> HTTPException:
    """A store error as its HTTP error: ``422`` for a grant that cannot be recorded, else the agreement's."""
    if isinstance(exc, AgreementConsentError):
        return HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc), **exc.details})
    return _http_error(exc)


_CONSENT_ERRORS = _ERRORS + (AgreementConsentError,)


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/consent",
    summary="List an agreement's consent grants",
    description=(
        "The consent grants recorded for the agreement's shared classes, newest first, each with its status: "
        "`active`, `revoked` or `expired` (an active grant past its `expires_at` already reads `expired`; the "
        "lifecycle engine appends its `expired` entry within the hour). `status` keeps one status, "
        "`class_schema_id` one shared class. " + _READ
    ),
    response_model=ConsentGrantPage,
)
def list_agreement_consent(
    tenant_slug: str,
    agreement_id: str = _ID,
    status: Optional[ConsentStatus] = Query(None, description="Keep only grants of this status."),
    class_schema_id: Optional[str] = Query(None, max_length=64, description="Keep only grants for this class."),
    limit: int = _LIMIT,
    cursor: Optional[str] = _CURSOR,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """List grants.

    Raises:
        HTTPException: 400 (bad cursor) or 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        rows = list_consent_grants(
            db.execute_query,
            _tenant_id(auth_data),
            agreement_id,
            status=status,
            class_schema_id=class_schema_id,
            limit=limit + 1,
            after=parse_time_id_cursor(cursor),
        )
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    return _page(rows, limit, lambda row: encode_time_id_cursor(row["recorded_at"], row["id"]))


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/consent",
    summary="Record consent",
    description=(
        "Record one consent grant for a class the agreement shares: `class_schema_id` names an element of its "
        "data sharing (`422 unknown_shared_class` otherwise), `granting_party` and `granting_party_kind` "
        "(`organization` or `data_subject`) who granted it, `collection_method` how (`explicit_opt_in`, "
        "`implied`, `contractual_obligation`), `granted_at` when (now when left out; `422 granted_in_future`), "
        "`expires_at` until when (`422 expiry_before_grant` when not after the grant) and `evidence_urls` up to "
        "10 links to a signed form or a confirming email. Only an agreement in review or in effect takes "
        "consent (`409 agreement_not_open_for_consent`). The log is append-only: the grant is never edited. " + _WRITE
    ),
    response_model=ConsentGrantDetailOut,
    status_code=201,
)
def record_agreement_consent(
    tenant_slug: str,
    agreement_id: str = _ID,
    body: ConsentGrantBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Record a grant.

    Raises:
        HTTPException: 404, 409 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    try:
        grant = record_consent(db, _tenant_id(auth_data), agreement_id, body, actor=actor_from_auth(auth_data, user_id))
    except _CONSENT_ERRORS as exc:
        raise _consent_error(exc) from exc
    moved = grant.pop("moved", None)
    from_status = grant.pop("from_status", None)
    to_status = grant.pop("to_status", None)
    record_agreement_audit(
        db,
        auth_data,
        "agreements.consent.record",
        agreement_id=agreement_id,
        consent_id=grant["id"],
        from_status=from_status if moved else None,
        to_status=to_status,
    )
    return grant


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/consent/status",
    summary="Read an agreement's consent status",
    description=(
        "How consent stands: per class the agreement's data sharing names, whether it has an active grant, how "
        "many, how many expire within 30 days and the soonest expiry; for the agreement, `all_consented`, "
        "`partial`, `missing` or `no_data_sharing`. `accepts_consent` says whether new consent can be "
        "recorded. " + _READ
    ),
    response_model=ConsentStatusOut,
)
def read_agreement_consent_status(
    tenant_slug: str,
    agreement_id: str = _ID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read the aggregate status.

    Raises:
        HTTPException: 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        return consent_status(db.execute_query, _tenant_id(auth_data), agreement_id)
    except _ERRORS as exc:
        raise _http_error(exc) from exc


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/consent/export",
    summary="Export an agreement's consent audit trail",
    description=(
        "Every entry of the agreement's consent log, oldest first, as a download for compliance reporting: "
        f"`format=csv` (default; columns {', '.join(f'`{column}`' for column in EXPORT_COLUMNS)}; evidence URLs "
        f"joined by `;`) or `format=json` (`format: {EXPORT_FORMAT}`, the agreement and `entries`). Each entry "
        "repeats what its grant covered, so a revocation or an expiry reads on its own. At most 50,000 entries: "
        "a longer log is cut (`X-Apiome-Truncated: true`, `truncated` in JSON). " + _READ
    ),
    response_class=Response,
    responses={
        200: {
            "content": {
                "text/csv": {"schema": {"type": "string"}},
                "application/json": {"schema": {"type": "object"}},
            }
        }
    },
)
def export_agreement_consent(
    tenant_slug: str,
    agreement_id: str = _ID,
    format: Literal["csv", "json"] = Query("csv", description="`csv` or `json`."),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Response:
    """Download the audit trail.

    Raises:
        HTTPException: 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        log = list_consent_log(db.execute_query, _tenant_id(auth_data), agreement_id)
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    agreement = log["agreement"]
    headers = {
        "Content-Disposition": f'attachment; filename="agreement-{agreement["id"]}-consent.{format}"',
        "X-Apiome-Truncated": "true" if log["truncated"] else "false",
    }
    if format == "json":
        document = {
            "format": EXPORT_FORMAT,
            "agreement": {"id": agreement["id"], "title": agreement["title"], "status": agreement["status"]},
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "truncated": log["truncated"],
            "entries": log["entries"],
        }
        body = json.dumps(jsonable_encoder(document), indent=2, ensure_ascii=False) + "\n"
        return Response(content=body, media_type="application/json", headers=headers)
    return Response(content=export_csv(log["entries"]), media_type="text/csv; charset=utf-8", headers=headers)


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/consent/{grant_id}",
    summary="Read a consent grant",
    description=(
        "One consent grant with every entry of its log, oldest first: the grant and, once it has ended, the "
        "`revoked` or `expired` entry with its reason. " + _READ
    ),
    response_model=ConsentGrantDetailOut,
)
def read_agreement_consent(
    tenant_slug: str,
    agreement_id: str = _ID,
    grant_id: str = _GRANT_ID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read one grant.

    Raises:
        HTTPException: 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        return read_consent_grant(db.execute_query, _tenant_id(auth_data), agreement_id, grant_id)
    except _ERRORS as exc:
        raise _http_error(exc) from exc


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/consent/{grant_id}/revoke",
    summary="Revoke consent",
    description=(
        "Revoke an active consent grant, with a mandatory `reason`: a `revoked` entry (who, when, why) is appended "
        "to the log and the grant reads `revoked` from then on. Consent can be revoked whatever the agreement's "
        "status. The revocation sets off the cascade (CAG-2.5): a data recall notice tells the consumer parties to "
        "delete or return the data by a compliance deadline (`recall_deadline_days`, default 30, 1–365; the "
        "participants are emailed); the shared class is suspended when no active grant is left for it; and an "
        "agreement in effect moves to `partially_active` — or to `terminated` when every shared class is "
        "suspended and it has no clause. A grant that has already been revoked or has expired answers "
        "`409 consent_not_active`. " + _WRITE
    ),
    response_model=ConsentRevocationOut,
)
def revoke_agreement_consent(
    tenant_slug: str,
    background_tasks: BackgroundTasks,
    agreement_id: str = _ID,
    grant_id: str = _GRANT_ID,
    body: ConsentRevokeBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Revoke a grant, then email the recall notice.

    Raises:
        HTTPException: 404 or 409.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    tenant_id = _tenant_id(auth_data)
    try:
        result = revoke_with_recall(
            db, tenant_id, agreement_id, grant_id, body, actor=actor_from_auth(auth_data, user_id)
        )
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    notice = result["recall_notice"]
    moved = result["moved"]
    record_agreement_audit(
        db,
        auth_data,
        "agreements.consent.revoke",
        agreement_id=agreement_id,
        consent_id=result["id"],
        recall_notice_id=notice["id"],
        version=result["agreement_version"],
        from_status=result["from_status"] if moved else None,
        to_status=result["agreement_status"] if moved else None,
    )
    background_tasks.add_task(
        email_recall_notice,
        db,
        {**notice, "tenant_id": tenant_id, "agreement_id": agreement_id, "title": result["agreement_title"]},
    )
    return result
