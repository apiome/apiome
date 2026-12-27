"""Names a soft-deleted entry still holds (RDB-15, #7784).

A name or slug is unique within its workspace (or its parent inside the workspace), and a soft-deleted
entry keeps it until it is permanently deleted or renamed. The unique indexes count deleted rows (V513),
so a create or rename can be refused because of an entry the caller cannot see. These helpers find that
entry, so the 409 can say so.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence

__all__ = [
    "API_KEY_NAME",
    "API_PLAN_SLUG",
    "API_PRODUCT_SLUG",
    "CATALOG_AGENT_SLUG",
    "CATALOG_COMPONENT_SLUG",
    "CATALOG_MODEL_SLUG",
    "CONNECTOR_NAME",
    "CONTRACT_SLUG",
    "CUSTOM_ACTION_NAME",
    "OPERATIONAL_COMPONENT_NAME",
    "PROJECT_SLUG",
    "PROPERTY_NAME",
    "ReservedName",
    "TEAM_SLUG",
    "TENANT_SLUG",
    "VERIFICATION_SCHEDULE_SLUG",
    "VERIFICATION_TARGET_SLUG",
    "VERSION_LABEL",
    "held_by_deleted",
    "reserved_message",
    "taken_message",
]

#: Runs a statement and returns its rows: ``db.execute_query``, or a twin on a transaction's cursor.
Query = Callable[[str, Sequence[Any]], List[Dict[str, Any]]]


@dataclass(frozen=True)
class ReservedName:
    """A name column whose unique index counts soft-deleted rows.

    Attributes:
        table: The table, unqualified.
        column: The name column.
        parent: The column the name is unique within; ``None`` when it is unique everywhere.
        noun: What an entry is called in a message.
        label: What the name is called in a message.
        ignore_case: Whether the index is on ``lower(column)``.
    """

    table: str
    column: str
    parent: Optional[str]
    noun: str
    label: str = "slug"
    ignore_case: bool = False


TENANT_SLUG = ReservedName("tenants", "slug", None, "workspace")
PROJECT_SLUG = ReservedName("projects", "slug", "tenant_id", "project")
VERSION_LABEL = ReservedName("versions", "version_id", "project_id", "version", "label")
PROPERTY_NAME = ReservedName("properties", "name", "project_id", "property", "name")
API_KEY_NAME = ReservedName("api_keys", "name", "tenant_id", "API key", "name")
TEAM_SLUG = ReservedName("teams", "slug", "tenant_id", "team")
API_PRODUCT_SLUG = ReservedName("api_products", "slug", "tenant_id", "product")
API_PLAN_SLUG = ReservedName("api_plans", "slug", "product_id", "plan")
CATALOG_AGENT_SLUG = ReservedName("catalog_agents", "slug", "tenant_id", "agent")
CATALOG_MODEL_SLUG = ReservedName("catalog_models", "slug", "tenant_id", "model")
CATALOG_COMPONENT_SLUG = ReservedName("catalog_components", "slug", "tenant_id", "component")
CONNECTOR_NAME = ReservedName("catalog_connectors", "name", "tenant_id", "API source", "name", ignore_case=True)
CONTRACT_SLUG = ReservedName("contract", "slug", "tenant_id", "contract", "handle")
CUSTOM_ACTION_NAME = ReservedName(
    "workspace_custom_actions", "name", "tenant_id", "custom action", "name", ignore_case=True
)
#: Unique within the workspace and the component's kind: its check is in ``create_operational_component``,
#: so this is for :func:`reserved_message` only.
OPERATIONAL_COMPONENT_NAME = ReservedName("operational_components", "name", "tenant_id", "component", "name")
VERIFICATION_TARGET_SLUG = ReservedName("verification_target", "slug", "tenant_id", "verification target")
VERIFICATION_SCHEDULE_SLUG = ReservedName(
    "verification_schedule", "slug", "tenant_id", "verification schedule", ignore_case=True
)


def held_by_deleted(query: Query, key: ReservedName, parent_id: Optional[str], name: str) -> bool:
    """Whether a soft-deleted entry holds a name.

    Args:
        query: Runs the lookup (see :data:`Query`).
        key: The name column.
        parent_id: The id the name is unique within; ignored when ``key.parent`` is ``None``.
        name: The name asked for.

    Returns:
        ``True`` when a soft-deleted entry holds it; ``False`` when a live one does, or none.
    """
    # Only constants from this module are interpolated.
    matches = f"lower({key.column}) = lower(%s)" if key.ignore_case else f"{key.column} = %s"
    params: List[Any] = [name]
    if key.parent is not None:
        matches += f" AND {key.parent} = %s::uuid"
        params.append(str(parent_id))
    rows = query(
        f"SELECT true AS held_by_deleted FROM apiome.{key.table} WHERE {matches} AND deleted_at IS NOT NULL LIMIT 1",
        tuple(params),
    )
    return bool(rows) and dict(rows[0]).get("held_by_deleted") is True


def reserved_message(key: ReservedName, name: str) -> str:
    """The message for a name a deleted entry holds.

    Args:
        key: The name column.
        name: The name asked for.

    Returns:
        One or two sentences for the caller.
    """
    return (
        f"A deleted {key.noun} still holds the {key.label} '{name}'. It stays reserved until that {key.noun} "
        f"is permanently deleted or renamed; choose another {key.label}."
    )


def taken_message(
    query: Query, key: ReservedName, parent_id: Optional[str], name: Optional[str], live_message: str
) -> str:
    """The message for a name the unique index refused.

    Args:
        query: Runs the lookup, outside the failed transaction (or after its savepoint).
        key: The name column.
        parent_id: The id the name is unique within.
        name: The name asked for; ``None`` when the write named none.
        live_message: The message when a live entry holds the name.

    Returns:
        :func:`reserved_message` when a soft-deleted entry holds the name, else ``live_message``.
    """
    if name and held_by_deleted(query, key, parent_id, name):
        return reserved_message(key, name)
    return live_message
