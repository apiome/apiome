"""The data-sharing store — CAG-2.1 (#6981).

Reads and writes ``apiome.agreement_data_sharing`` (V486): the schema classes an agreement shares,
with their included properties, access level and handling requirements
(:mod:`app.agreement_data_sharing_model`).

* **Only a draft's definition changes**, like its terms (``agreement_not_a_draft`` otherwise).
* **A change is a new version.** Saving a different definition replaces the rows and writes the
  agreement's next version (:func:`app.agreement_store._write_content`, whose snapshot carries the
  elements) and an ``update`` event, in one transaction. Saving the same definition again writes
  nothing.
* **Only captured schemas.** Every ``class_schema_id`` must be a frozen class schema
  (``apiome.class_schema``, written when a version is published or frozen) of a live project
  version of the caller's workspace — ``unknown_class_schema`` otherwise — and every included
  property one the schema declares (``unknown_properties``).
* **A deleted schema stays readable.** When the project version behind an element is deleted, the
  element keeps the address it was saved with and reads ``available: false``.
* **Usage limits** (CAG-2.4, #6984) are part of the definition: each element's daily
  ``usage_limits`` are saved, versioned and copied with it.

Reads take ``execute_query`` (``db.execute_query`` or a transaction twin); writes take ``db``.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .agreement_consent_store import CLASS_SUSPENDED
from .agreement_data_sharing_model import (
    DataSharingBody,
    build_spec,
    element_snapshot,
    schema_properties,
    sharing_state,
    usage_limits_of,
)
from .agreement_model import AgreementUpdateBody
from .agreement_store import (
    CODE_NOT_A_DRAFT,
    AgreementConflictError,
    AgreementPreconditionError,
    _cursor_query,
    _insert_event,
    _lock,
    _write_content,
    read_agreement,
)
from .consumer_contract_store import ConsumerActor
from .revision_deprecation import is_uuid_string

__all__ = [
    "CODE_DATA_SHARING_EXISTS",
    "CODE_NO_ELEMENTS",
    "CODE_UNKNOWN_CLASS_SCHEMA",
    "CODE_UNKNOWN_PROPERTIES",
    "AgreementDataSharingError",
    "list_shareable_schemas",
    "read_data_sharing",
    "read_data_sharing_spec",
    "save_data_sharing",
]

CODE_DATA_SHARING_EXISTS = "data_sharing_exists"
CODE_NO_ELEMENTS = "no_elements"
CODE_UNKNOWN_CLASS_SCHEMA = "unknown_class_schema"
CODE_UNKNOWN_PROPERTIES = "unknown_properties"

ExecuteQuery = Callable[[str, Tuple[Any, ...]], List[Dict[str, Any]]]


class AgreementDataSharingError(ValueError):
    """The definition names a schema or property that cannot be shared (answered as ``422``).

    Attributes:
        code: ``no_elements``, ``unknown_class_schema`` or ``unknown_properties``.
        details: More for the caller — ``{"ids": [...]}`` for an unknown class schema,
            ``{"class_schema_id", "names"}`` for unknown properties.
    """

    def __init__(self, message: str, *, code: str, details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = code
        self.details = dict(details or {})


# ----------------------------------------------------------------------------------------- reads

#: A frozen class schema of a live project version of the tenant (the ``%s`` is the tenant id).
_SHAREABLE_FROM = """
    FROM apiome.class_schema cs
    JOIN apiome.versions v ON v.id = cs.version_id AND v.deleted_at IS NULL
    JOIN apiome.projects p ON p.id = v.project_id AND p.deleted_at IS NULL AND p.tenant_id = %s::uuid
    JOIN apiome.classes c ON c.id = cs.class_id
"""


def _shareable_out(row: Dict[str, Any]) -> Dict[str, Any]:
    """A class schema row as the picker lists it."""
    return {
        "class_schema_id": row["class_schema_id"],
        "project_slug": row["project_slug"],
        "project_name": row["project_name"],
        "version_label": row["version_label"],
        "published": bool(row.get("published")),
        "published_at": row.get("published_at"),
        "class_name": row["class_name"],
        "class_description": row.get("class_description"),
        "properties": schema_properties(row.get("schema")),
    }


def list_shareable_schemas(
    execute_query: ExecuteQuery,
    tenant_id: str,
    *,
    q: Optional[str] = None,
    project: Optional[str] = None,
    limit: int,
    after: Optional[Sequence[Any]] = None,
) -> List[Dict[str, Any]]:
    """One page of the class schemas an agreement of the workspace can share.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        q: Keep classes whose name, project slug or project name contains this text (any case).
        project: Keep only this project (its slug).
        limit: How many rows to read (the route asks for one more than the page).
        after: ``(project_slug, version_label, class_name, class_schema_id)`` of the previous page's last row.

    Returns:
        ``{class_schema_id, project_slug, project_name, version_label, published, published_at,
        class_name, class_description, properties}`` rows, ordered by project, version and class.
    """
    clauses: List[str] = []
    params: List[Any] = [tenant_id]
    if q and q.strip():
        pattern = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        clauses.append("(c.name ILIKE %s OR p.slug ILIKE %s OR p.name ILIKE %s)")
        params.extend([pattern, pattern, pattern])
    if project:
        clauses.append("p.slug = %s")
        params.append(project)
    if after is not None:
        clauses.append("(p.slug, v.version_id, c.name, cs.id) > (%s, %s, %s, %s::uuid)")
        params.extend(after)
    params.append(limit)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = execute_query(
        "SELECT cs.id::text AS class_schema_id, p.slug AS project_slug, p.name AS project_name, "
        "v.version_id AS version_label, v.published, v.published_at, c.name AS class_name, "
        "c.description AS class_description, cs.schema "
        f"{_SHAREABLE_FROM} {where} ORDER BY p.slug, v.version_id, c.name, cs.id LIMIT %s",
        tuple(params),
    )
    return [_shareable_out(dict(row)) for row in rows]


def _element_out(row: Dict[str, Any]) -> Dict[str, Any]:
    """An element row (with its schema, if it is still there) as the API answers it."""
    element = element_snapshot(row)
    available = bool(row.get("available"))
    properties = schema_properties(row.get("schema")) if available else []
    known = {prop["name"] for prop in properties}
    schema = row.get("schema") if isinstance(row.get("schema"), dict) else {}
    return {
        **element,
        "usage_limits": usage_limits_of(row.get("usage_limits")),
        "available": available,
        "suspended": bool(row.get("suspended")),
        "schema_id": schema.get("$id") if available else None,
        "properties": properties,
        "unknown_properties": (
            [name for name in element["included_properties"] if name not in known] if available else []
        ),
    }


def _elements(execute_query: ExecuteQuery, tenant_id: str, agreement_id: str) -> List[Dict[str, Any]]:
    """The agreement's elements in order, each with its schema when it is still available and whether a
    consent revocation suspended it (CAG-2.5, #6985)."""
    rows = execute_query(
        f"""
        SELECT ds.class_schema_id::text AS class_schema_id, ds.project_slug, ds.version_label, ds.class_name,
               ds.included_properties, ds.access_level, ds.handling_requirements, ds.usage_limits, cs.schema,
               (cs.id IS NOT NULL AND v.deleted_at IS NULL AND p.deleted_at IS NULL) AS available,
               {CLASS_SUSPENDED} AS suspended
          FROM apiome.agreement_data_sharing ds
          LEFT JOIN apiome.class_schema cs ON cs.id = ds.class_schema_id
          LEFT JOIN apiome.versions v ON v.id = cs.version_id
          LEFT JOIN apiome.projects p ON p.id = v.project_id AND p.tenant_id = ds.tenant_id
         WHERE ds.tenant_id = %s::uuid AND ds.agreement_id = %s::uuid
         ORDER BY ds.position
        """,
        (tenant_id, agreement_id),
    )
    return [_element_out(dict(row)) for row in rows]


def read_data_sharing(execute_query: ExecuteQuery, tenant_id: str, agreement_id: str) -> Dict[str, Any]:
    """An agreement's data-sharing definition.

    Args:
        execute_query: ``db.execute_query`` or a transaction twin.
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.

    Returns:
        ``{agreement_id, version, status, editable, enabled, disabled_reason, elements}``: ``enabled``
        says whether the sharing is in force (the agreement is in effect, CAG-2.3); each element is its snapshot
        (:func:`~app.agreement_data_sharing_model.element_snapshot`) plus ``available``, ``schema_id``,
        the schema's ``properties`` and the included ``unknown_properties`` it no longer declares.

    Raises:
        AgreementNotFoundError: No such agreement in this workspace.
    """
    agreement = read_agreement(execute_query, tenant_id, agreement_id)
    enabled, disabled_reason = sharing_state(agreement["status"])
    return {
        "agreement_id": agreement["id"],
        "version": agreement["version"],
        "status": agreement["status"],
        "editable": agreement["status"] == "draft",
        "enabled": enabled,
        "disabled_reason": disabled_reason,
        "elements": _elements(execute_query, tenant_id, agreement_id),
    }


def read_data_sharing_spec(execute_query: ExecuteQuery, tenant_id: str, agreement_id: str) -> Dict[str, Any]:
    """The machine-readable data-sharing spec of an agreement (:func:`~app.agreement_data_sharing_model.build_spec`).

    Raises:
        AgreementNotFoundError: No such agreement in this workspace.
    """
    agreement = read_agreement(execute_query, tenant_id, agreement_id)
    rows = execute_query(
        "SELECT content_hash FROM apiome.agreement_version "
        "WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid AND number = %s",
        (tenant_id, agreement_id, agreement["version"]),
    )
    content_hash = rows[0]["content_hash"] if rows else None
    return build_spec(agreement, _elements(execute_query, tenant_id, agreement_id), content_hash=content_hash)


# ---------------------------------------------------------------------------------------- writes


def _resolve(cursor: Any, tenant_id: str, body: DataSharingBody) -> List[Dict[str, Any]]:
    """Check every element against the workspace's class schemas and give each its address.

    Args:
        cursor: The transaction's cursor.
        tenant_id: The caller's tenant.
        body: The definition.

    Returns:
        The rows to insert, in the body's order.

    Raises:
        AgreementDataSharingError: ``unknown_class_schema`` (with ``ids``) or ``unknown_properties``
            (with ``class_schema_id`` and ``names``).
    """
    wanted = [element.class_schema_id.strip().lower() for element in body.elements]
    valid = [value for value in wanted if is_uuid_string(value)]
    found: Dict[str, Dict[str, Any]] = {}
    if valid:
        cursor.execute(
            "SELECT cs.id::text AS class_schema_id, p.slug AS project_slug, v.version_id AS version_label, "
            f"c.name AS class_name, cs.schema {_SHAREABLE_FROM} WHERE cs.id = ANY(%s::uuid[])",
            (tenant_id, valid),
        )
        found = {str(row["class_schema_id"]).lower(): dict(row) for row in cursor.fetchall()}
    missing = [value for value in wanted if value not in found]
    if missing:
        raise AgreementDataSharingError(
            "These class schemas are not captured schemas of this workspace: "
            f"{', '.join(missing)}. Publish or freeze the project version first.",
            code=CODE_UNKNOWN_CLASS_SCHEMA,
            details={"ids": missing},
        )
    rows: List[Dict[str, Any]] = []
    for key, element in zip(wanted, body.elements):
        schema_row = found[key]
        declared = {prop["name"] for prop in schema_properties(schema_row["schema"])}
        unknown = [name for name in element.included_properties if name not in declared]
        if unknown:
            raise AgreementDataSharingError(
                f"{schema_row['class_name']} has no properties named {', '.join(unknown)}.",
                code=CODE_UNKNOWN_PROPERTIES,
                details={"class_schema_id": schema_row["class_schema_id"], "names": unknown},
            )
        rows.append(
            {
                "class_schema_id": schema_row["class_schema_id"],
                "project_slug": schema_row["project_slug"],
                "version_label": schema_row["version_label"],
                "class_name": schema_row["class_name"],
                "included_properties": element.included_properties,
                "access_level": element.access_level,
                "handling_requirements": element.handling_requirements.model_dump(),
                "usage_limits": element.usage_limits.model_dump(),
            }
        )
    return rows


def _live_content(execute_query: ExecuteQuery, tenant_id: str, agreement_id: str) -> AgreementUpdateBody:
    """The agreement's live content, to be written again as its next version."""
    agreement = read_agreement(execute_query, tenant_id, agreement_id)
    return AgreementUpdateBody.model_validate(
        {
            key: agreement[key]
            for key in (
                "title",
                "description",
                "parties",
                "terms",
                "effective_start",
                "effective_end",
                "renewal_date",
                "legal_text",
            )
        }
    )


def save_data_sharing(
    db: Any,
    tenant_id: str,
    agreement_id: str,
    body: DataSharingBody,
    *,
    actor: ConsumerActor,
    define: bool,
    expected_version: Optional[int] = None,
) -> Dict[str, Any]:
    """Define or replace a draft's data-sharing definition, writing its next version.

    Args:
        db: The database (``_guarded_tx``).
        tenant_id: The caller's tenant.
        agreement_id: The agreement's id.
        body: The whole new definition.
        actor: Who saves it.
        define: ``True`` for ``POST`` — the agreement must not share a schema yet, and the body needs
            at least one element; ``False`` for ``PUT`` — replace whatever is there (an empty list
            removes the definition).
        expected_version: The version the change was based on (``If-Match``); ``None`` skips the check.

    Returns:
        ``{**read_data_sharing(...), "changed": bool}`` — ``changed`` is ``False`` when the definition
        was already this one and nothing was written.

    Raises:
        AgreementNotFoundError: No such agreement.
        AgreementConflictError: It is not a draft (``agreement_not_a_draft``), or — for ``define`` —
            it already shares a schema (``data_sharing_exists``).
        AgreementPreconditionError: ``expected_version`` is not the current version.
        AgreementDataSharingError: An empty ``define``, an unknown class schema or property.
    """
    if define and not body.elements:
        raise AgreementDataSharingError(
            "Send at least one schema class to share; PUT replaces or removes a definition.", code=CODE_NO_ELEMENTS
        )

    def work(cursor: Any) -> Dict[str, Any]:
        locked = _lock(cursor, tenant_id, agreement_id)
        if locked["status"] != "draft":
            raise AgreementConflictError(
                f"Only a draft agreement's data sharing can be changed; this one is {locked['status']}.",
                code=CODE_NOT_A_DRAFT,
                status=locked["status"],
            )
        current = int(locked["current_version"])
        if expected_version is not None and expected_version != current:
            raise AgreementPreconditionError(current)
        query = _cursor_query(cursor)
        before = [element_snapshot(row) for row in _elements(query, tenant_id, agreement_id)]
        if define and before:
            raise AgreementConflictError(
                "This agreement already shares schemas; change them with PUT.",
                code=CODE_DATA_SHARING_EXISTS,
                status=locked["status"],
            )
        rows = _resolve(cursor, tenant_id, body)
        if [element_snapshot(row) for row in rows] == before:
            return {**read_data_sharing(query, tenant_id, agreement_id), "changed": False}
        cursor.execute(
            "DELETE FROM apiome.agreement_data_sharing WHERE tenant_id = %s::uuid AND agreement_id = %s::uuid",
            (tenant_id, agreement_id),
        )
        for position, row in enumerate(rows):
            cursor.execute(
                """
                INSERT INTO apiome.agreement_data_sharing
                  (tenant_id, agreement_id, position, class_schema_id, project_slug, version_label, class_name,
                   included_properties, access_level, handling_requirements, usage_limits)
                VALUES (%s::uuid, %s::uuid, %s, %s::uuid, %s, %s, %s, %s::jsonb, %s, %s::jsonb, %s::jsonb)
                """,
                (
                    tenant_id,
                    agreement_id,
                    position,
                    row["class_schema_id"],
                    row["project_slug"],
                    row["version_label"],
                    row["class_name"],
                    json.dumps(row["included_properties"]),
                    row["access_level"],
                    json.dumps(row["handling_requirements"]),
                    json.dumps({key: value for key, value in row["usage_limits"].items() if value is not None}),
                ),
            )
        number = current + 1
        _write_content(cursor, tenant_id, agreement_id, number, _live_content(query, tenant_id, agreement_id), actor)
        reason = (
            "Data sharing defined."
            if not before
            else ("Data sharing removed." if not rows else "Data sharing changed.")
        )
        _insert_event(cursor, tenant_id, agreement_id, "update", "draft", "draft", number, actor, reason)
        return {**read_data_sharing(query, tenant_id, agreement_id), "changed": True}

    return db._guarded_tx(work)
