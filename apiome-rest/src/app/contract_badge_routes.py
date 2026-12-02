"""Contract badges over REST — SCT-7.3 (#7414).

* ``GET /v1/tenants/{t}/contracts/{slug}/badge`` — the badge's addresses and what it says now, for
  members (``contracts:view``). A private contract's addresses carry its badge token.
* ``GET /v1/browse/tenants/{t}/projects/{p}/contract-badges/{slug}/badge.svg`` and ``…/shields.json``
  — the badge itself, for a README: no credentials. A contract of a public project answers anyone; any
  other needs ``?token=``. Everything else is one uniform ``404``.

Badges are cached for five minutes and carry an ``ETag``. A badge opened by a token is cached by the
reader only (``private``). A ``404`` is never stored. :mod:`app.contract_badge` decides what a badge
says and who may read it.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, Literal, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, Field

from .auth import validate_authentication
from .contract_badge import (
    STATUS_UNKNOWN,
    badge_path,
    badge_shields,
    badge_svg,
    badge_token,
    is_public_project,
    read_badge_status,
)
from .contract_store import ContractNotFoundError, read_contract
from .database import db
from .permissions import Action, Resource, enforce_permission

__all__ = ["public_router", "router"]

router = APIRouter(prefix="/v1/tenants", tags=["contracts"])
public_router = APIRouter(prefix="/v1/browse", tags=["browse"])

#: A README image may lag a new run by this many seconds.
MAX_AGE_SECONDS = 300

_PUBLIC_PATH = "/tenants/{tenant_slug}/projects/{project_slug}/contract-badges/{contract_slug}"
_NOT_FOUND = {404: {"description": "No such contract, or it is private and the token is missing or wrong."}}
_TOKEN = Query(
    default=None,
    max_length=128,
    description="The contract's badge token; needed unless its project is public.",
)


class ContractBadgeOut(BaseModel):
    """Where a contract's badge is and what it says."""

    public: bool = Field(description="Whether anyone can read the badge; otherwise its URLs carry a token.")
    status: Literal["passed", "failed", "unchecked", "unknown"] = Field(
        description="The verdict against the latest published version; `unknown` without a whole run against it."
    )
    svg_url: str = Field(description="The SVG image.")
    shields_url: str = Field(description="The shields.io endpoint document.")
    markdown: str = Field(description="The image as a README embeds it.")


@router.get(
    "/{tenant_slug}/contracts/{contract_slug}/badge",
    summary="A contract's README badge",
    description=(
        "The badge's addresses and what it says now. A contract bound to a public project has a public badge. "
        "Otherwise the URLs carry a token that opens this badge and nothing else. Requires `contracts:view`; API "
        "keys need `contracts:read`."
    ),
    response_model=ContractBadgeOut,
    responses={404: {"description": "No such contract, or its project was deleted."}},
)
def read_contract_badge(
    request: Request,
    tenant_slug: str,
    contract_slug: str = Path(..., description="The contract's handle.", examples=["checkout-flow"]),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> ContractBadgeOut:
    """Describe a contract's badge.

    Args:
        request: The request, for the server's own address.
        tenant_slug: The tenant in the URL.
        contract_slug: The contract's handle.
        auth_data: The authenticated principal.

    Returns:
        The badge's addresses and status.

    Raises:
        HTTPException: 403 without ``contracts:view``; 404 when the contract or its project is gone.
    """
    enforce_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)
    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=403, detail="No tenant context for this credential.")
    try:
        contract = read_contract(db.execute_query, str(tenant_id), slug=contract_slug)
    except ContractNotFoundError as exc:
        raise HTTPException(status_code=404, detail="No such contract.") from exc
    project = contract["project"]
    if project.get("deleted"):
        raise HTTPException(status_code=404, detail="The contract's project was deleted, so it has no badge.")
    public = is_public_project(db, str(tenant_id), project["id"])
    token = None if public else badge_token(str(tenant_id), contract["id"])
    status = read_badge_status(db, tenant_slug, project["slug"], contract["slug"], token)
    root = str(request.base_url).rstrip("/")
    query = f"?token={quote(token, safe='')}" if token else ""
    svg_url = f"{root}{badge_path(tenant_slug, project['slug'], contract['slug'], 'badge.svg')}{query}"
    return ContractBadgeOut(
        public=public,
        status=status or STATUS_UNKNOWN,
        svg_url=svg_url,
        shields_url=f"{root}{badge_path(tenant_slug, project['slug'], contract['slug'], 'shields.json')}{query}",
        markdown=f"![contract]({svg_url})",
    )


def _status(tenant_slug: str, project_slug: str, contract_slug: str, token: Optional[str]) -> str:
    """What the badge says, or the one 404 every refusal shares."""
    status = read_badge_status(db, tenant_slug, project_slug, contract_slug, token)
    if status is None:
        raise HTTPException(status_code=404, detail="No contract badge found.", headers={"Cache-Control": "no-store"})
    return status


def _cached(body: str, media_type: str, token: Optional[str], if_none_match: Optional[str]) -> Response:
    """A badge response with its cache headers, or ``304`` when the reader already has it."""
    etag = f'"{hashlib.sha256(body.encode("utf-8")).hexdigest()[:32]}"'
    headers = {"Cache-Control": f"{'private' if token else 'public'}, max-age={MAX_AGE_SECONDS}", "ETag": etag}
    known = [tag.strip().removeprefix("W/") for tag in (if_none_match or "").split(",")]
    if etag in known:
        return Response(status_code=304, headers=headers)
    return Response(body, media_type=media_type, headers=headers)


@public_router.get(
    _PUBLIC_PATH + "/badge.svg",
    summary="SVG badge of a contract",
    response_class=Response,
    responses={**_NOT_FOUND, 200: {"content": {"image/svg+xml": {}}}, 304: {"description": "Unchanged."}},
)
def contract_badge_svg(
    tenant_slug: str,
    project_slug: str,
    contract_slug: str,
    token: Optional[str] = _TOKEN,
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
) -> Response:
    """``contract: <handle> | passed / failed / unchecked / unknown``, against the latest published version."""
    status = _status(tenant_slug, project_slug, contract_slug, token)
    return _cached(badge_svg(contract_slug, status), "image/svg+xml", token, if_none_match)


@public_router.get(
    _PUBLIC_PATH + "/shields.json",
    summary="shields.io endpoint of a contract",
    responses={**_NOT_FOUND, 304: {"description": "Unchanged."}},
)
def contract_badge_shields(
    tenant_slug: str,
    project_slug: str,
    contract_slug: str,
    token: Optional[str] = _TOKEN,
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
) -> Response:
    """The shields.io endpoint document of a contract's badge."""
    status = _status(tenant_slug, project_slug, contract_slug, token)
    return _cached(json.dumps(badge_shields(contract_slug, status)), "application/json", token, if_none_match)
