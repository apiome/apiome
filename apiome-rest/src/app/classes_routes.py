"""
Classes API Routes

Provides CRUD endpoints for managing class definitions.
All endpoints are tenant-scoped and require authentication via JWT token or API key.
"""

import logging

from fastapi import APIRouter, HTTPException, Query, Depends, Response
from typing import Optional, List, Dict, Any, NoReturn

from .authoring_list_orders import CLASSES_WITH_PARTS_ORDER
from .database import ClassPropertyReferenceNotFoundError, db
from .keyset_pagination import (
    MAX_REVISION_PAGE_LIMIT,
    cursor_query,
    encode_key_cursor,
    limit_query,
    page_of,
    parse_key_cursor,
    set_page_headers,
)
from .models import (
    ClassSchema,
    ClassCreateRequest,
    ClassUpdateRequest,
    ClassPropertyCreateRequest,
    ClassPropertyUpdateRequest,
)
from .auth import validate_authentication, get_authenticated_user_id
from .permissions import enforce_permission, Resource, Action

router = APIRouter(prefix="/v1/classes", tags=["classes"])

logger = logging.getLogger(__name__)

#: ``detail`` of a write that broke the unique name-per-level constraint.
_DUPLICATE_PROPERTY_DETAIL = "A property with this name already exists at this level"


def _raise_class_property_write_error(error: Exception) -> NoReturn:
    """Turn an error of a class-property write into the HTTP answer (RCH-2, #7525).

    Args:
        error: What the database layer raised.

    Raises:
        HTTPException: ``404`` for an id the class may not use, ``409`` for a raw unique-constraint
            error, ``400`` for a validation message of the database layer (its own duplicate-name
            message included, as before), and ``500`` with a generic message otherwise (the error
            itself is logged, never sent to the client).
    """
    if isinstance(error, HTTPException):
        raise error
    if isinstance(error, ClassPropertyReferenceNotFoundError):
        raise HTTPException(status_code=404, detail=str(error))
    text = str(error)
    if "unique constraint" in text.lower() or "23505" in text:
        raise HTTPException(status_code=409, detail=_DUPLICATE_PROPERTY_DETAIL)
    if isinstance(error, ValueError):
        raise HTTPException(status_code=400, detail=text)
    logger.exception("Class property write failed")
    raise HTTPException(status_code=500, detail="Internal server error")


@router.get("/{tenant_slug}")
def list_classes(
    tenant_slug: str,
    response: Response,
    version_id: Optional[str] = Query(None, description="Filter by version ID"),
    limit: int = limit_query(MAX_REVISION_PAGE_LIMIT, maximum=MAX_REVISION_PAGE_LIMIT),
    cursor: Optional[str] = cursor_query(),
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> List[ClassSchema]:
    """
    List a tenant's classes, optionally filtered by version, one page at a time. Filtered by
    version, each class also carries ``property_count`` (its top-level properties) and its
    ``tags`` (#3229).

    The body is a JSON array of at most ``limit`` classes (1,000 at most). The ``X-Has-More``
    response header says whether more exist and ``X-Next-Cursor`` carries the ``cursor`` of the
    next page (#7196). A cursor belongs to the list it came from: one issued with ``version_id``
    is not valid without it.

    Supports authentication via:
    - JWT token in Authorization header (Bearer token)
    - API key in X-API-Key header

    Args:
        tenant_slug: The tenant slug
        response: The outgoing response (paging headers are set on it).
        version_id: Optional version ID to filter by
        limit: Page size.
        cursor: Where the page starts (the previous page's ``X-Next-Cursor``).
        auth_data: Authentication data (injected by dependency)

    Returns:
        One page of classes for the tenant/version

    Raises:
        HTTPException: 400 for a malformed cursor; 404 for an unknown version.
    """
    if version_id:
        # Verify version belongs to tenant
        version = db.get_version_for_tenant(auth_data['tenant_id'], version_id)
        if not version:
            raise HTTPException(
                status_code=404,
                detail=f"Version not found: {version_id}"
            )
        classes = db.get_classes_for_tenant_version(
            auth_data['tenant_id'],
            version_id,
            with_summary=True,
            limit=limit + 1,
            cursor=parse_key_cursor(cursor, 2),
        )
        page = page_of(classes, limit, lambda row: encode_key_cursor([row["name"], row["id"]]))
    else:
        # Classes of every live version of the tenant, in one query (DBP-1.6, #7189)
        classes = db.get_classes_for_tenant(
            auth_data['tenant_id'], limit=limit + 1, cursor=parse_key_cursor(cursor, 5)
        )
        page = page_of(
            classes,
            limit,
            lambda row: encode_key_cursor(
                [
                    row["project_name"],
                    row["version_label"],
                    row["version_id"],
                    row["name"],
                    row["id"],
                ]
            ),
        )

    set_page_headers(response, page)
    return [ClassSchema(**c) for c in page.items]


@router.get("/{tenant_slug}/{class_id}")
def get_class(
    tenant_slug: str,
    class_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> ClassSchema:
    """
    Get a specific class by ID.

    Supports authentication via JWT token or API key.

    Args:
        tenant_slug: The tenant slug
        class_id: The class ID
        auth_data: Authentication data (injected by dependency)

    Returns:
        The class details
    """
    class_data = db.get_class_by_id(class_id, auth_data['tenant_id'])

    if not class_data:
        raise HTTPException(
            status_code=404,
            detail=f"Class not found: {class_id}"
        )

    return ClassSchema(**class_data)


@router.post("/{tenant_slug}")
def create_class(
    tenant_slug: str,
    request: ClassCreateRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> ClassSchema:
    """
    Create a new class.

    Supports authentication via JWT token or API key.
    The class will be created in the specified version.

    Args:
        tenant_slug: The tenant slug
        request: Class creation data
        auth_data: Authentication data (injected by dependency)

    Returns:
        The created class
    """
    enforce_permission(db, auth_data, Resource.CLASSES, Action.CREATE)
    # Verify version belongs to tenant
    version = db.get_version_for_tenant(auth_data['tenant_id'], request.version_id)
    if not version:
        raise HTTPException(
            status_code=404,
            detail=f"Version not found: {request.version_id}"
        )

    try:
        class_data = db.create_class(
            version_id=request.version_id,
            name=request.name,
            schema=request.schema,
            description=request.description,
            enabled=request.enabled
        )

        return ClassSchema(**class_data)
    except Exception as e:
        # Check for unique constraint violation
        if "unique constraint" in str(e).lower():
            raise HTTPException(
                status_code=409,
                detail=f"A class with name '{request.name}' already exists in this version"
            )
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/{tenant_slug}/{class_id}")
def update_class(
    tenant_slug: str,
    class_id: str,
    request: ClassUpdateRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> ClassSchema:
    """
    Update an existing class.

    Supports authentication via JWT token or API key.

    Args:
        tenant_slug: The tenant slug
        class_id: The class ID
        request: Class update data
        auth_data: Authentication data (injected by dependency)

    Returns:
        The updated class
    """
    enforce_permission(db, auth_data, Resource.CLASSES, Action.EDIT)
    # Build updates dict from request, excluding None values
    updates = {}
    if request.name is not None:
        updates['name'] = request.name
    if request.description is not None:
        updates['description'] = request.description
    if request.schema is not None:
        updates['schema'] = request.schema
    if request.enabled is not None:
        updates['enabled'] = request.enabled
    if request.canvas_metadata is not None:
        updates['canvas_metadata'] = request.canvas_metadata

    try:
        class_data = db.update_class(
            class_id=class_id,
            tenant_id=auth_data['tenant_id'],
            updates=updates
        )

        if not class_data:
            raise HTTPException(
                status_code=404,
                detail=f"Class not found: {class_id}"
            )

        return ClassSchema(**class_data)
    except HTTPException:
        raise
    except Exception as e:
        # Check for unique constraint violation
        if "unique constraint" in str(e).lower():
            raise HTTPException(
                status_code=409,
                detail=f"A class with name '{request.name}' already exists in this version"
            )
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/{tenant_slug}/{class_id}")
def delete_class(
    tenant_slug: str,
    class_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> Dict[str, Any]:
    """
    Delete a class (soft delete).

    Supports authentication via JWT token or API key.

    Args:
        tenant_slug: The tenant slug
        class_id: The class ID
        auth_data: Authentication data (injected by dependency)

    Returns:
        Success message
    """
    enforce_permission(db, auth_data, Resource.CLASSES, Action.DELETE)
    deleted = db.delete_class(class_id, auth_data['tenant_id'])

    if not deleted:
        raise HTTPException(
            status_code=404,
            detail=f"Class not found: {class_id}"
        )

    return {"message": "Class deleted successfully", "id": class_id}


@router.get("/{tenant_slug}/{class_id}/properties")
def get_class_properties(
    tenant_slug: str,
    class_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> List[Dict[str, Any]]:
    """
    Get all properties for a specific class.

    Supports authentication via JWT token or API key.

    Args:
        tenant_slug: The tenant slug
        class_id: The class ID
        auth_data: Authentication data (injected by dependency)

    Returns:
        List of properties for the class
    """
    # First verify the class exists and belongs to tenant
    class_data = db.get_class_by_id(class_id, auth_data['tenant_id'])

    if not class_data:
        raise HTTPException(
            status_code=404,
            detail=f"Class not found: {class_id}"
        )

    properties = db.get_properties_for_class(class_id)
    return properties


@router.post("/{tenant_slug}/{class_id}/properties")
def add_property_to_class(
    tenant_slug: str,
    class_id: str,
    request: ClassPropertyCreateRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> Dict[str, Any]:
    """
    Add a property to a class.

    Supports authentication via JWT token or API key.

    Every id in the body must be usable on this class (RCH-2, #7525): ``property_id`` a library
    property of the class's project, ``parent_id`` a property of the same class, ``primitive_id``
    a primitive of the tenant or the system. Otherwise the answer is ``404`` and nothing is
    written. An id that is not a UUID, or a ``name`` that is not a string, answers ``422``.

    Args:
        tenant_slug: The tenant slug
        class_id: The class ID
        request: The property (see :class:`ClassPropertyCreateRequest`).
        auth_data: Authentication data (injected by dependency)

    Returns:
        The created class property
    """
    enforce_permission(db, auth_data, Resource.PROPERTIES, Action.CREATE)
    # First verify the class exists and belongs to tenant
    class_data = db.get_class_by_id(class_id, auth_data['tenant_id'])

    if not class_data:
        raise HTTPException(
            status_code=404,
            detail=f"Class not found: {class_id}"
        )

    # Validate required fields
    if not request.name.strip():
        raise HTTPException(
            status_code=400,
            detail="Property name is required"
        )

    if not request.data:
        raise HTTPException(
            status_code=400,
            detail="Property data is required"
        )

    try:
        return db.add_property_to_class(
            class_id=class_id,
            property_id=request.property_id,
            name=request.name,
            description=request.description,
            data=request.data,
            parent_id=request.parent_id,
            primitive_id=request.primitive_id,
            primitive_ref=request.primitive_ref
        )
    except Exception as e:
        _raise_class_property_write_error(e)


@router.put("/{tenant_slug}/{class_id}/properties/{class_property_id}")
def update_class_property(
    tenant_slug: str,
    class_id: str,
    class_property_id: str,
    request: ClassPropertyUpdateRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> Dict[str, Any]:
    """
    Update a property in a class.

    Supports authentication via JWT token or API key.

    Only the fields sent change. A ``primitive_id`` must be a primitive of the tenant or the
    system (RCH-2, #7525), otherwise the answer is ``404`` and nothing is written.

    Args:
        tenant_slug: The tenant slug
        class_id: The class ID
        class_property_id: The class property ID
        request: The fields to change (see :class:`ClassPropertyUpdateRequest`).
        auth_data: Authentication data (injected by dependency)

    Returns:
        The updated class property
    """
    enforce_permission(db, auth_data, Resource.PROPERTIES, Action.EDIT)
    # First verify the class exists and belongs to tenant
    class_data = db.get_class_by_id(class_id, auth_data['tenant_id'])

    if not class_data:
        raise HTTPException(
            status_code=404,
            detail=f"Class not found: {class_id}"
        )

    # Only the fields the client sent; a binding sent as null clears it (#3448).
    updates = request.model_dump(exclude_unset=True)

    # Validate name if provided
    if updates.get('name') is not None and not updates['name'].strip():
        raise HTTPException(
            status_code=400,
            detail="Property name cannot be empty"
        )

    try:
        property_data = db.update_class_property(
            class_property_id=class_property_id,
            class_id=class_id,
            tenant_id=auth_data['tenant_id'],
            updates=updates
        )
    except Exception as e:
        _raise_class_property_write_error(e)

    if not property_data:
        raise HTTPException(
            status_code=404,
            detail=f"Class property not found: {class_property_id}"
        )
    return property_data


@router.delete("/{tenant_slug}/{class_id}/properties/{class_property_id}")
def delete_class_property(
    tenant_slug: str,
    class_id: str,
    class_property_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> Dict[str, str]:
    """
    Delete a property from a class.

    Supports authentication via JWT token or API key.

    Args:
        tenant_slug: The tenant slug
        class_id: The class ID
        class_property_id: The class property ID
        auth_data: Authentication data (injected by dependency)

    Returns:
        Success message
    """
    enforce_permission(db, auth_data, Resource.PROPERTIES, Action.DELETE)
    # First verify the class exists and belongs to tenant
    class_data = db.get_class_by_id(class_id, auth_data['tenant_id'])

    if not class_data:
        raise HTTPException(
            status_code=404,
            detail=f"Class not found: {class_id}"
        )

    # Delete the property
    success = db.delete_class_property(
        class_property_id,
        class_id,
        auth_data['tenant_id']
    )

    if not success:
        raise HTTPException(
            status_code=404,
            detail=f"Class property not found: {class_property_id}"
        )

    return {"message": "Class property deleted successfully"}


@router.get("/{tenant_slug}/version/{version_id}/with-properties-tags")
def get_classes_with_properties_and_tags(
    tenant_slug: str,
    version_id: str,
    response: Response,
    limit: int = limit_query(MAX_REVISION_PAGE_LIMIT, maximum=MAX_REVISION_PAGE_LIMIT),
    cursor: Optional[str] = cursor_query(),
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> List[Dict[str, Any]]:
    """
    Get the classes of a version with their properties and tags, one page at a time.

    Deprecated for canvas hydration (DUW-1.2, private-suite#2569): it returns whole classes with
    every property and every tag, which is why a large API Library makes the designer canvas choke.
    Surfaces that need a *selection* — the unified workspace and anything else hydrating what a
    user picked — must use ``GET /v1/workspace/{tenant_slug}/version/{version_id}/classes`` with
    ``class_ids`` or ``domain_id`` instead. It stays for the surfaces that genuinely do need the
    whole version (exports, scoring, readiness sweeps).

    The body is a JSON array of at most ``limit`` classes (1,000 at most). The ``X-Has-More``
    response header says whether more exist and ``X-Next-Cursor`` carries the ``cursor`` of the
    next page (#7196).

    Supports authentication via JWT token or API key.

    Args:
        tenant_slug: The tenant slug
        version_id: The version ID
        response: The outgoing response (paging headers are set on it)
        limit: Page size
        cursor: Where the page starts (the previous page's ``X-Next-Cursor``)
        auth_data: Authentication data (injected by dependency)

    Returns:
        One page of classes with properties and tags

    Raises:
        HTTPException: 400 for a malformed cursor; 404 when the version is unknown.
    """
    after = CLASSES_WITH_PARTS_ORDER.parse(cursor)
    # Verify version belongs to tenant
    version = db.get_version_for_tenant(auth_data['tenant_id'], version_id)
    if not version:
        raise HTTPException(
            status_code=404,
            detail=f"Version not found: {version_id}"
        )

    classes = db.get_classes_with_properties_and_tags_for_version(
        version_id, limit=limit + 1, cursor=after
    )
    page = CLASSES_WITH_PARTS_ORDER.page(classes, limit)
    set_page_headers(response, page)
    return page.items


@router.get("/{tenant_slug}/{class_id}/with-properties-tags")
def get_class_with_properties_and_tags(
    tenant_slug: str,
    class_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> Dict[str, Any]:
    """
    Get a single class with its properties and tags.

    Supports authentication via JWT token or API key.

    Args:
        tenant_slug: The tenant slug
        class_id: The class ID
        auth_data: Authentication data (injected by dependency)

    Returns:
        Class with properties and tags
    """
    # First verify the class exists and belongs to tenant
    class_data = db.get_class_by_id(class_id, auth_data['tenant_id'])

    if not class_data:
        raise HTTPException(
            status_code=404,
            detail=f"Class not found: {class_id}"
        )

    class_with_data = db.get_class_with_properties_and_tags(class_id)
    if not class_with_data:
        raise HTTPException(
            status_code=404,
            detail=f"Class not found: {class_id}"
        )

    return class_with_data
