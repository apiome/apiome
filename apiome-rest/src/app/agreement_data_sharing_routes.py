"""``/v1/tenants/{tenant}/agreements/…`` — schema-based data sharing, CAG-2.1 (#6981).

A data-sharing agreement names the Apiome schema classes it shares, the properties included, the
access the receiving party gets and how the data must be handled
(:mod:`app.agreement_data_sharing_model`):

* ``GET  …/agreements/shareable-schemas`` — the frozen class schemas of the workspace's published or
  frozen project versions, with their properties: what the schema picker browses.
* ``POST …/agreements/{id}/data-sharing`` — define what a draft shares (``409 data_sharing_exists``
  when it already shares something).
* ``GET  …/agreements/{id}/data-sharing`` — the definition, each element with its schema's properties.
* ``PUT  …/agreements/{id}/data-sharing`` — replace the definition (an empty list removes it).
* ``GET  …/agreements/{id}/data-sharing/spec`` — the machine-readable sharing spec as a JSON download.

Only a draft's definition changes (``409 agreement_not_a_draft``), and each change writes the
agreement's next version with an ``update`` event; ``ETag`` / ``If-Match`` work as on the agreement.
:mod:`app.agreement_data_sharing_store` holds the rules.

* **Permissions** (``docs/agreements-permission-matrix.json``): ``agreements:view`` reads,
  ``agreements:edit`` defines and replaces. API keys: ``agreements:read`` / ``agreements:write``.
* **Audit**: defining and replacing each append one ``access_audit`` row (:mod:`app.agreements_audit`).

This router is mounted before :mod:`app.agreement_routes`, so ``shareable-schemas`` is not read as
an agreement id.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Response
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field

from .agreement_data_sharing_model import (
    SPEC_FORMAT,
    AccessLevel,
    DataSharingBody,
    DataSharingUsageLimits,
    HandlingRequirements,
)
from .agreement_data_sharing_store import (
    AgreementDataSharingError,
    list_shareable_schemas,
    read_data_sharing,
    read_data_sharing_spec,
    save_data_sharing,
)
from .agreement_routes import _CURSOR, _ERRORS, _ID, _LIMIT, Status, _http_error, _page, _parse_if_match, _tenant_id
from .agreements_audit import record_agreement_audit
from .auth import validate_authentication
from .consumer_contract_store import actor_from_auth
from .database import db
from .keyset_pagination import encode_key_cursor, parse_key_cursor
from .permissions import Action, Resource, enforce_permission

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["agreements"])


# ---------------------------------------------------------------------------------------- models


class SchemaPropertyOut(BaseModel):
    """One property a class schema declares."""

    name: str
    type: str = Field(description="The JSON Schema type (`string`, `integer`, `object`, `array`…); `any` when unset.")
    description: Optional[str] = None
    required: bool = Field(description="Whether the class requires the property.")


class ShareableSchemaOut(BaseModel):
    """A frozen class schema an agreement can share."""

    class_schema_id: str = Field(description="Send this as an element's `class_schema_id`.")
    project_slug: str
    project_name: str
    version_label: str = Field(description="The project version, e.g. `1.2.0`.")
    published: bool = Field(description="Whether the version is published (`false`: frozen, not published).")
    published_at: Optional[datetime] = None
    class_name: str
    class_description: Optional[str] = None
    properties: List[SchemaPropertyOut]


class ShareableSchemaPage(BaseModel):
    """One page of shareable class schemas, by project, version and class."""

    items: List[ShareableSchemaOut]
    next_cursor: Optional[str] = Field(default=None, description="Send as `cursor` for the next page.")


class DataSharingElementOut(BaseModel):
    """One shared schema class of an agreement."""

    class_schema_id: Optional[str] = Field(
        default=None, description="The frozen class schema; `null` once its project version was deleted."
    )
    project_slug: str = Field(description="The class's project, as it read when it was chosen.")
    version_label: str = Field(description="The class's project version, as it read when it was chosen.")
    class_name: str
    included_properties: List[str] = Field(description="The shared properties, in order.")
    access_level: AccessLevel
    handling_requirements: HandlingRequirements
    usage_limits: DataSharingUsageLimits = Field(
        default_factory=DataSharingUsageLimits,
        description="The most reads, writes and exports of the class a day (CAG-2.4); `null` = no limit.",
    )
    available: bool = Field(
        description="Whether the class schema is still there. `false` when its project version was deleted."
    )
    suspended: bool = Field(
        default=False,
        description=(
            "A consent revocation took the class's last active consent (CAG-2.5): its sharing is suspended until "
            "consent is recorded again."
        ),
    )
    schema_id: Optional[str] = Field(default=None, description="The class schema's JSON Schema `$id`.")
    properties: List[SchemaPropertyOut] = Field(
        description="Every property the class schema declares (empty when it is no longer available)."
    )
    unknown_properties: List[str] = Field(
        description="Included properties the class schema no longer declares (after the version was re-published)."
    )


class DataSharingOut(BaseModel):
    """An agreement's data-sharing definition."""

    agreement_id: str
    version: int = Field(description="The agreement's current version.")
    status: Status
    editable: bool = Field(description="Whether the definition can be changed (the agreement is a draft).")
    enabled: bool = Field(
        default=False,
        description=(
            "Whether the sharing is in force: only while the agreement is in effect (`active`, `partially_active` "
            "or `violated`). An "
            "expired or terminated agreement's data sharing is disabled; the definition is kept for the record "
            "(CAG-2.3)."
        ),
    )
    disabled_reason: Optional[Literal["not_in_effect", "expired", "terminated"]] = Field(
        default=None,
        description="Why the sharing is not in force: `not_in_effect` (draft or in review), `expired`, `terminated`.",
    )
    elements: List[DataSharingElementOut]


class DataSharingChangeOut(DataSharingOut):
    """The definition after a save."""

    changed: bool = Field(
        description="`false` when the definition sent was already the agreement's: nothing was written."
    )


# --------------------------------------------------------------------------------------- helpers


def _data_sharing_error(exc: Exception) -> HTTPException:
    """A store error as its HTTP error: ``422`` for a definition that cannot be shared, else the agreement's."""
    if isinstance(exc, AgreementDataSharingError):
        return HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc), **exc.details})
    return _http_error(exc)


_SAVE_ERRORS = _ERRORS + (AgreementDataSharingError,)


def _save(
    agreement_id: str,
    body: DataSharingBody,
    if_match: Optional[str],
    auth_data: Dict[str, Any],
    response: Response,
    *,
    define: bool,
) -> Dict[str, Any]:
    """Define or replace a definition, audit it when it changed and answer the new ``ETag``.

    Raises:
        HTTPException: 404, 409, 412 or 422.
    """
    user_id = enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.EDIT)
    expected = _parse_if_match(if_match)
    try:
        result = save_data_sharing(
            db,
            _tenant_id(auth_data),
            agreement_id,
            body,
            actor=actor_from_auth(auth_data, user_id),
            define=define,
            expected_version=expected,
        )
    except _SAVE_ERRORS as exc:
        raise _data_sharing_error(exc) from exc
    if result["changed"]:
        record_agreement_audit(
            db,
            auth_data,
            "agreements.data_sharing.define" if define else "agreements.data_sharing.update",
            agreement_id=agreement_id,
            version=result["version"],
        )
    response.headers["ETag"] = f'"v{result["version"]}"'
    return result


# ----------------------------------------------------------------------------------------- routes


@router.get(
    "/{tenant_slug}/agreements/shareable-schemas",
    summary="List the schemas an agreement can share",
    description=(
        "The frozen class schemas of the workspace's project versions — written when a version is published or "
        "frozen — with the properties each declares, ordered by project, version and class. This is what the "
        "data-sharing schema picker browses; a draft version's classes are not listed until it is captured. "
        "`q` keeps classes whose name, project slug or project name contains the text; `project` keeps one "
        "project (its slug). Requires `agreements:view`; API keys need `agreements:read`."
    ),
    response_model=ShareableSchemaPage,
)
def list_agreement_shareable_schemas(
    tenant_slug: str,
    q: Optional[str] = Query(None, max_length=200, description="Text in the class name, project slug or project name."),
    project: Optional[str] = Query(None, max_length=255, description="Keep only this project (its slug)."),
    limit: int = _LIMIT,
    cursor: Optional[str] = _CURSOR,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """List shareable class schemas.

    Raises:
        HTTPException: 400 (bad cursor).
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    rows = list_shareable_schemas(
        db.execute_query,
        _tenant_id(auth_data),
        q=q,
        project=project,
        limit=limit + 1,
        after=parse_key_cursor(cursor, 4),
    )
    return _page(
        rows,
        limit,
        lambda row: encode_key_cursor(
            [row["project_slug"], row["version_label"], row["class_name"], row["class_schema_id"]]
        ),
    )


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/data-sharing",
    summary="Read an agreement's data sharing",
    description=(
        "The schema classes the agreement shares, in order: per class the included properties, the access "
        "level (`read`, `write`, `aggregate_only`) and the handling requirements (`encryption_at_rest`, "
        "`no_export`, `retention_days`), with every property the class schema declares. An element whose "
        "project version was deleted keeps its address and reads `available: false`; `unknown_properties` "
        "lists included properties a re-published schema no longer declares. An agreement that shares "
        "nothing answers an empty `elements`. `ETag` is the agreement's current version. "
        "Requires `agreements:view`; API keys need `agreements:read`."
    ),
    response_model=DataSharingOut,
)
def read_agreement_data_sharing(
    tenant_slug: str,
    response: Response,
    agreement_id: str = _ID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Read the definition.

    Raises:
        HTTPException: 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        result = read_data_sharing(db.execute_query, _tenant_id(auth_data), agreement_id)
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    response.headers["ETag"] = f'"v{result["version"]}"'
    return result


_SAVE_RULES = (
    "Each element names a `class_schema_id` from `GET …/agreements/shareable-schemas` (`422 unknown_class_schema` "
    "with `ids` for one that is not a captured schema of this workspace), at least one of its properties "
    "(`422 unknown_properties` with `class_schema_id` and `names`), an `access_level`, optional "
    "`handling_requirements` and optional daily `usage_limits` (CAG-2.4); a class is shared once. Only a draft's "
    "data sharing changes "
    "(`409 agreement_not_a_draft`). A change writes the agreement's next version — whose snapshot and content "
    "hash carry the definition — and an `update` event; sending the definition it already has writes nothing "
    '(`changed: false`). With `If-Match: "v<n>"` the change is `412` when the agreement is no longer at '
    "version n. Requires `agreements:edit`; API keys need `agreements:write`."
)


@router.post(
    "/{tenant_slug}/agreements/{agreement_id}/data-sharing",
    summary="Define an agreement's data sharing",
    description=(
        "Name the schema classes a draft agreement shares, with at least one element (`422 no_elements`). "
        "`409 data_sharing_exists` when it already shares a schema: change it with `PUT`. " + _SAVE_RULES
    ),
    response_model=DataSharingChangeOut,
    status_code=201,
)
def define_agreement_data_sharing(
    tenant_slug: str,
    response: Response,
    agreement_id: str = _ID,
    body: DataSharingBody = Body(...),
    if_match: Optional[str] = Header(None, alias="If-Match"),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Define the data sharing of a draft.

    Raises:
        HTTPException: 404, 409, 412 or 422.
    """
    del tenant_slug
    return _save(agreement_id, body, if_match, auth_data, response, define=True)


@router.put(
    "/{tenant_slug}/agreements/{agreement_id}/data-sharing",
    summary="Replace an agreement's data sharing",
    description=("Replace the whole definition of a draft agreement; an empty `elements` removes it. " + _SAVE_RULES),
    response_model=DataSharingChangeOut,
)
def replace_agreement_data_sharing(
    tenant_slug: str,
    response: Response,
    agreement_id: str = _ID,
    body: DataSharingBody = Body(...),
    if_match: Optional[str] = Header(None, alias="If-Match"),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Dict[str, Any]:
    """Replace the data sharing of a draft.

    Raises:
        HTTPException: 404, 409, 412 or 422.
    """
    del tenant_slug
    return _save(agreement_id, body, if_match, auth_data, response, define=False)


@router.get(
    "/{tenant_slug}/agreements/{agreement_id}/data-sharing/spec",
    summary="Export an agreement's data-sharing spec",
    description=(
        f"The machine-readable data-sharing spec (`format: {SPEC_FORMAT}`) as a JSON download, for a gateway, a "
        "data catalog or a review to enforce: `enabled` (the sharing is in force only while the agreement is in "
        "effect; `disabled_reason` says why not: `not_in_effect`, `expired` or `terminated`), the agreement (id, "
        "title, status, version, the version's "
        "`content_hash`, parties, dates) and per shared class its address, JSON Schema `$id`, included "
        "properties with their types, access level, handling requirements, daily `usage_limits` and "
        "`suspended` (a consent revocation took the class's last consent, CAG-2.5: stop sharing it). "
        "Requires `agreements:view`; API keys need `agreements:read`."
    ),
    response_class=Response,
    responses={200: {"content": {"application/json": {"schema": {"type": "object"}}}}},
)
def export_agreement_data_sharing_spec(
    tenant_slug: str,
    agreement_id: str = _ID,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> Response:
    """Download the spec.

    Raises:
        HTTPException: 404.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.AGREEMENTS, Action.VIEW)
    try:
        spec = read_data_sharing_spec(db.execute_query, _tenant_id(auth_data), agreement_id)
    except _ERRORS as exc:
        raise _http_error(exc) from exc
    body = json.dumps(jsonable_encoder(spec), indent=2, ensure_ascii=False) + "\n"
    return Response(
        content=body,
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="agreement-{spec["agreement"]["id"]}-data-sharing.json"',
            "ETag": f'"v{spec["agreement"]["version"]}"',
        },
    )
