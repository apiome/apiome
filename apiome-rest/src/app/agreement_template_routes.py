"""``/v1/tenants/{tenant}/agreement-templates`` — the Contract Template Library, CAG-1.3 (#6977).

List and read the agreement templates a workspace sees, save a custom one (from scratch or from an
existing agreement: **Save as template**), and create a draft agreement from one (*instantiate*).
:mod:`app.agreement_template_model` checks the content and fills the placeholders;
:mod:`app.agreement_template_store` keeps the rows; the draft is written by
:func:`app.agreement_store.create_agreement`, like any other.

* **Visibility**: the built-in templates and the workspace's own custom templates; another
  workspace's are ``404``.
* **Permissions** (``docs/agreements-permission-matrix.json``): templates are part of the
  ``agreements`` resource — ``agreements:view`` reads them, ``agreements:create`` saves one and
  creates a draft from one. API keys: ``agreements:read`` for reads, ``agreements:write`` for writes.
* **Audit**: saving a template writes ``agreements.template.create``; a draft created from a template
  writes ``agreements.agreement.create`` naming the template (:mod:`app.agreements_audit`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Path, Query, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, ValidationError

from .agreement_model import Party, Term
from .agreement_routes import AgreementOut
from .agreement_store import AgreementNotFoundError, create_agreement, read_agreement
from .agreement_template_model import (
    AgreementInstantiateBody,
    AgreementTemplateCreateBody,
    AgreementTemplatePlaceholder,
    Category,
    TemplateVariableError,
    instantiate,
    template_from_agreement,
)
from .agreement_template_store import (
    TemplateConflictError,
    TemplateNotFoundError,
    create_template,
    list_templates,
    read_template,
    template_content,
)
from .agreements_audit import record_agreement_audit
from .auth import validate_authentication
from .consumer_contract_store import actor_from_auth
from .database import db
from .permissions import Action, Resource, enforce_permission

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["agreements"])


# ---------------------------------------------------------------------------------------- models


class AgreementTemplateOut(BaseModel):
    """A template a draft agreement can be created from."""

    id: str
    builtin: bool = Field(description="A template every workspace has; it cannot be changed.")
    name: str
    category: Literal["api", "data_sharing", "data_processing", "internal", "partner", "other"]
    summary: Optional[str] = Field(default=None, description="What the template is for.")
    title: str = Field(description="The title a draft starts with; may hold placeholders.")
    description: Optional[str] = None
    parties: List[Party]
    terms: List[Term] = Field(description="The pre-populated SLA clauses.")
    legal_text: Optional[str] = Field(default=None, description="The legal boilerplate; may hold placeholders.")
    placeholders: List[AgreementTemplatePlaceholder] = Field(
        description="The variables filled when a draft is created."
    )
    source_agreement_id: Optional[str] = Field(default=None, description="The agreement it was saved from.")
    created_by: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class AgreementTemplateList(BaseModel):
    """The templates a workspace sees: built-ins first, then its own, each by name (at most 500)."""

    items: List[AgreementTemplateOut]


# --------------------------------------------------------------------------------------- helpers


def _tenant_id(auth_data: Dict[str, Any]) -> str:
    """The authenticated tenant, or ``403``."""
    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=403, detail="No tenant context for this credential.")
    return str(tenant_id)


def _not_found(exc: LookupError) -> HTTPException:
    """A missing template or agreement as ``404`` with its code."""
    return HTTPException(status_code=404, detail={"code": getattr(exc, "code", "not_found"), "message": str(exc)})


def _invalid(exc: ValidationError) -> HTTPException:
    """A model error as the ``422`` FastAPI answers for a bad body."""
    return HTTPException(status_code=422, detail=jsonable_encoder(exc.errors(include_url=False)))


_TEMPLATE_ID = Path(..., description="The template's id.")


# ----------------------------------------------------------------------------------------- routes


@router.get(
    "/{tenant_slug}/agreement-templates",
    summary="List agreement templates",
    description=(
        "The templates this workspace can create an agreement from: the built-in ones (Standard API, Data "
        "Sharing, Data Processing, Internal SLA, Partner Integration) first, then the workspace's custom "
        "templates, each by name. At most 500. `category` keeps one kind. Requires `agreements:view`; API keys "
        "need `agreements:read`."
    ),
    response_model=AgreementTemplateList,
)
def list_agreement_templates(
    tenant_slug: str,
    category: Optional[Category] = Query(None, description="Keep only this kind of template."),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """List the templates.

    Args:
        tenant_slug: The tenant in the URL (the credential's tenant is used).
        category: Category filter.
        auth_data: The authenticated principal.

    Returns:
        ``{items}``.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    return {"items": list_templates(db.execute_query, _tenant_id(auth_data), category=category)}


@router.post(
    "/{tenant_slug}/agreement-templates",
    status_code=201,
    summary="Save a custom agreement template",
    description=(
        "Save a template only this workspace sees. Send either `source_agreement_id` — **Save as template**: the "
        "agreement's title, parties, terms and legal text are copied, and with `replace_party_names` each "
        "party's name becomes a placeholder (`{{provider_name}}`, `{{consumer_name}}`…) — or `content`. Every "
        "`{{name}}` the text uses becomes a placeholder. Names are unique in the workspace "
        "(`409 template_name_taken`); a workspace keeps at most 200 (`409 template_limit_reached`). Requires "
        "`agreements:create`; API keys need `agreements:write`."
    ),
    response_model=AgreementTemplateOut,
)
def create_agreement_template(
    tenant_slug: str,
    body: AgreementTemplateCreateBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Save a custom template.

    Args:
        tenant_slug: The tenant in the URL.
        body: The name, category, summary and the source agreement or the content.
        auth_data: The authenticated principal.

    Returns:
        The new template.

    Raises:
        HTTPException: 404 (no such source agreement), 409 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.CREATE)
    tenant_id = _tenant_id(auth_data)
    content = body.content
    if body.source_agreement_id is not None:
        try:
            agreement = read_agreement(db.execute_query, tenant_id, body.source_agreement_id)
        except AgreementNotFoundError as exc:
            raise _not_found(exc) from exc
        try:
            content = template_from_agreement(agreement, replace_party_names=body.replace_party_names)
        except ValidationError as exc:
            raise _invalid(exc) from exc
    try:
        template = create_template(
            db,
            tenant_id,
            name=body.name,
            category=body.category,
            summary=body.summary,
            content=content,
            actor=actor_from_auth(auth_data, user_id),
            source_agreement_id=body.source_agreement_id,
        )
    except TemplateConflictError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    record_agreement_audit(
        db,
        auth_data,
        "agreements.template.create",
        template_id=template["id"],
        agreement_id=body.source_agreement_id,
    )
    return template


@router.get(
    "/{tenant_slug}/agreement-templates/{template_id}",
    summary="Read an agreement template",
    description=(
        "A template with its parties, terms, legal text and placeholders. Another workspace's custom template is "
        "`404`. Requires `agreements:view`; API keys need `agreements:read`."
    ),
    response_model=AgreementTemplateOut,
)
def read_agreement_template(
    tenant_slug: str,
    template_id: str = _TEMPLATE_ID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read one template.

    Raises:
        HTTPException: 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        return read_template(db.execute_query, _tenant_id(auth_data), template_id)
    except TemplateNotFoundError as exc:
        raise _not_found(exc) from exc


@router.post(
    "/{tenant_slug}/agreement-templates/{template_id}/instantiate",
    status_code=201,
    summary="Create a draft agreement from a template",
    description=(
        "Create a draft agreement pre-filled with the template's title, parties, terms and legal text, every "
        "`{{placeholder}}` replaced by its value in `variables` (or its default). The draft is an ordinary "
        "draft: every field stays editable. `title` and the effective dates may be sent too. A placeholder with "
        "neither a value nor a default is `422 missing_variables`, a variable the template does not have "
        "`422 unknown_variables`; both name them in `names`. Writes version 1 and a `create` event naming the "
        "template. `ETag` is the version. Requires `agreements:create`; API keys need `agreements:write`."
    ),
    response_model=AgreementOut,
)
def instantiate_agreement_template(
    tenant_slug: str,
    response: Response,
    template_id: str = _TEMPLATE_ID,
    body: Optional[AgreementInstantiateBody] = Body(None),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Create a draft from a template.

    Raises:
        HTTPException: 404 or 422.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.CREATE)
    tenant_id = _tenant_id(auth_data)
    body = body or AgreementInstantiateBody()
    try:
        template = read_template(db.execute_query, tenant_id, template_id)
    except TemplateNotFoundError as exc:
        raise _not_found(exc) from exc
    try:
        content = instantiate(template_content(template), body)
    except TemplateVariableError as exc:
        raise HTTPException(
            status_code=422, detail={"code": exc.code, "message": str(exc), "names": exc.names}
        ) from exc
    except ValidationError as exc:
        raise _invalid(exc) from exc
    agreement = create_agreement(
        db,
        tenant_id,
        content,
        actor=actor_from_auth(auth_data, user_id),
        reason=f"Created from the template {template['name']!r}"[:1000],
    )
    record_agreement_audit(
        db,
        auth_data,
        "agreements.agreement.create",
        agreement_id=agreement["id"],
        template_id=template["id"],
        version=1,
    )
    response.headers["ETag"] = f'"v{agreement["version"]}"'
    return agreement
