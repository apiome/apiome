"""``/v1/tenants/{tenant}/agreements/{id}/…`` — signing and activating an agreement, CAG-1.5 (#6979).

* ``POST …/sign`` — sign the current version for a party: the signer's name and title, and the legal
  acknowledgment. The last required signature activates the agreement and stores its signed PDF.
* ``GET  …/signatures`` — who has signed the current version, every signature recorded, the
  acknowledgment text a signer agrees to, and the stored PDF's SHA-256.
* ``GET  …/signed-document`` — the signed PDF.

Signing is click-to-sign consent capture, not a cryptographic signature. An agreement is signed
while it is ``in_review`` and once every required party has approved its current version
(:mod:`app.agreement_negotiation_routes`); :mod:`app.agreement_signing_store` holds the rules.

* **Permissions** (``docs/agreements-permission-matrix.json``): ``agreements:view`` reads,
  ``agreements:edit`` signs. API keys: ``agreements:read`` for the reads; **no API key signs** — a
  signature is a person's, so ``POST …/sign`` answers ``403 signature_needs_user`` to every key.
* **The signer's address** is the last ``X-Forwarded-For`` entry apiome-ui sends
  (``APIOME_AGREEMENT_SIGNATURE_TRUSTED_PROXY_HOPS``, default 1), else the socket peer.
* **Audit**: a signature appends one ``access_audit`` row, and the activation it causes another
  (:mod:`app.agreements_audit`).
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .agreement_negotiation_routes import _NEGOTIATION_ERRORS, _negotiation_error
from .agreement_routes import _ID, Status, _tenant_id
from .agreement_signing_model import AgreementSignBody
from .agreement_signing_store import read_signatures, read_signed_document, sign_agreement
from .agreements_audit import record_agreement_audit
from .auth import validate_authentication
from .config import settings
from .consumer_contract_store import actor_from_auth
from .database import db
from .permissions import Action, Resource, enforce_permission
from .repository_webhook_ip_allowlist import client_ip_from_request

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["agreements"])

CODE_SIGNATURE_NEEDS_USER = "signature_needs_user"


# ---------------------------------------------------------------------------------------- models


class AgreementPartySignatureOut(BaseModel):
    """One party's place in the signing checklist."""

    party: str
    role: Literal["provider", "consumer", "observer"]
    required: bool = Field(description="Whether activation needs this party's signature (providers and consumers).")
    signed: bool = Field(description="Whether the party has signed the current version.")
    signer_name: Optional[str] = Field(default=None, description="Who signed the current version for the party.")
    signer_title: Optional[str] = None
    signed_at: Optional[datetime] = None


class AgreementSignatureOut(BaseModel):
    """One recorded signature. Signatures are immutable."""

    id: str
    party: str
    version: int = Field(description="The version signed.")
    signer_name: str = Field(description="The signer's name, as written in the signature block.")
    signer_title: Optional[str] = None
    signer: Optional[str] = Field(default=None, description="The signer's account (email).")
    signed_at: datetime
    ip_address: Optional[str] = Field(
        default=None, description="The address the signature came from; `null` when it could not be established."
    )
    acknowledgment_text: str = Field(description="The legal acknowledgment the signer ticked, word for word.")


class AgreementSignedDocumentOut(BaseModel):
    """The stored signed PDF, without its bytes (`GET …/signed-document` downloads it)."""

    version: int = Field(description="The version the PDF shows — the one that was signed and activated.")
    sha256: str = Field(description="SHA-256 (hex) of the PDF.")
    bytes: int = Field(description="The PDF's size in bytes.")
    created_at: datetime


class AgreementSignaturesOut(BaseModel):
    """An agreement's signing state."""

    status: Status
    version: int = Field(description="The agreement's current version — the one the checklist is about.")
    can_sign: bool = Field(
        description="Whether a party can sign now: the agreement is in review and its current version is approved."
    )
    approvals_missing: List[str] = Field(
        description="For an agreement in review, the required parties that have not approved the current version."
    )
    complete: bool = Field(description="Whether every required party has signed the current version.")
    missing: List[str] = Field(description="The required parties that have not signed the current version.")
    parties: List[AgreementPartySignatureOut] = Field(description="The checklist, in the agreement's party order.")
    signatures: List[AgreementSignatureOut] = Field(
        description="Every signature recorded, newest version first (the newest 1,000)."
    )
    acknowledgment_text: str = Field(description="The legal acknowledgment a signer accepts with `acknowledged: true`.")
    signed_document: Optional[AgreementSignedDocumentOut] = Field(
        default=None, description="The stored signed PDF; `null` until the agreement is activated by its signatures."
    )


# --------------------------------------------------------------------------------------- helpers


def _signer_ip(request: Request) -> Optional[str]:
    """The address a signature came from.

    The entry of ``X-Forwarded-For`` that ``APIOME_AGREEMENT_SIGNATURE_TRUSTED_PROXY_HOPS`` trusts
    (default 1: the one apiome-ui wrote), else the socket peer.

    Args:
        request: The signing request.

    Returns:
        The address as text, or ``None`` when neither is one.
    """
    peer = request.client.host if request.client else None
    hops = settings.agreement_signature_trusted_proxy_hops
    return client_ip_from_request(request.headers, peer, hops) or client_ip_from_request({}, peer, 0)


def _document_filename(title: str, version: int) -> str:
    """The download name of a signed PDF: ``<title>-v<n>-signed.pdf`` with only filename-safe characters."""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", title).strip("-.")[:80]
    return f"{stem or 'agreement'}-v{version}-signed.pdf"


# ----------------------------------------------------------------------------------------- routes


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/sign",
    summary="Sign the current version for a party",
    description=(
        "Record a party's signature of the agreement's current version: click-to-sign consent, not a "
        "cryptographic signature. A signed-in workspace member who may edit agreements signs on the party's "
        "behalf, with their name and title; the signature keeps who signed, when, from which address, and the "
        "acknowledgment text. `acknowledged` must be `true` (`422`). Send the `version` you read: the call is "
        "`412` when a proposal has moved the agreement on.\n\n"
        "An agreement is signed while it is in review (`409 agreement_not_in_review`) and once every required "
        "party has approved the current version (`409 approvals_incomplete`, with the parties still "
        "`missing`). Only a provider or a consumer signs (`422 party_does_not_sign` for an observer, "
        "`422 unknown_party` for a name the agreement does not have), once per version (`409 already_signed`). "
        "Signatures are never changed or deleted.\n\n"
        "When the last required party signs, the agreement becomes `active` in the same call and its signed "
        "PDF is stored (`signed_document`). Requires `agreements:edit`. API keys cannot sign "
        "(`403 signature_needs_user`)."
    ),
    response_model=AgreementSignaturesOut,
)
def sign_workspace_agreement(
    tenant_slug: str,
    request: Request,
    agreement_id: str = _ID,
    body: AgreementSignBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Record a signature; activate the agreement when it is the last one required.

    Raises:
        HTTPException: 403 (an API key), 404, 409, 412 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    if auth_data.get("auth_method") == "api_key":
        raise HTTPException(
            status_code=403,
            detail={
                "code": CODE_SIGNATURE_NEEDS_USER,
                "message": "An agreement is signed by a signed-in person, not by an API key.",
            },
        )
    try:
        state = sign_agreement(
            db,
            _tenant_id(auth_data),
            agreement_id,
            body,
            actor=actor_from_auth(auth_data, user_id),
            ip_address=_signer_ip(request),
        )
    except _NEGOTIATION_ERRORS as exc:
        raise _negotiation_error(exc) from exc
    record_agreement_audit(
        db,
        auth_data,
        "agreements.agreement.sign",
        agreement_id=agreement_id,
        version=state["version"],
        party=body.party.strip(),
    )
    if state["status"] == "active":
        record_agreement_audit(
            db,
            auth_data,
            "agreements.agreement.activate",
            agreement_id=agreement_id,
            version=state["version"],
            from_status="in_review",
            to_status="active",
        )
    return state


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/signatures",
    summary="Read an agreement's signatures",
    description=(
        "The signing checklist: one row per party saying whether it has signed the current version and who "
        "signed — and `signatures`, every signature recorded, with the signer, the time, the address and the "
        "acknowledgment text. `can_sign` is true while the agreement is in review and its current version is "
        "approved; `complete` when every required party (each provider and consumer) has signed, which is "
        "what activates the agreement. `signed_document` describes the stored PDF once there is one. "
        "Requires `agreements:view`; API keys need `agreements:read`."
    ),
    response_model=AgreementSignaturesOut,
)
def read_agreement_signatures(
    tenant_slug: str,
    agreement_id: str = _ID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read the signing state.

    Raises:
        HTTPException: 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        return read_signatures(db.execute_query, _tenant_id(auth_data), agreement_id)
    except _NEGOTIATION_ERRORS as exc:
        raise _negotiation_error(exc) from exc


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/signed-document",
    summary="Download an agreement's signed PDF",
    description=(
        "The PDF stored when the last required party signed: the signed version's parties, dates, service "
        "levels and legal text, then one signature block per party (signer, time, address, acknowledgment). "
        "The bytes never change; `X-Content-SHA256` carries their SHA-256, the `sha256` of "
        "`GET …/signatures`. `404 signed_document_not_found` for an agreement that signatures have not "
        "activated. Requires `agreements:view`; API keys need `agreements:read`."
    ),
    response_class=Response,
    responses={
        200: {"content": {"application/pdf": {}}, "description": "The signed agreement as a PDF."},
        404: {"description": "No such agreement, or it has no signed document."},
    },
)
def download_agreement_signed_document(
    tenant_slug: str,
    agreement_id: str = _ID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Response:
    """Serve the stored signed PDF.

    Raises:
        HTTPException: 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        document = read_signed_document(db.execute_query, _tenant_id(auth_data), agreement_id)
    except _NEGOTIATION_ERRORS as exc:
        raise _negotiation_error(exc) from exc
    filename = _document_filename(document["title"], document["version"])
    return Response(
        content=document["content"],
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-SHA256": document["sha256"],
        },
    )
