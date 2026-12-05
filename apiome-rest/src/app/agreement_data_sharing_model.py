"""The data-sharing definition of an agreement — CAG-2.1 (#6981).

A data-sharing agreement names the Apiome schema classes it covers instead of describing the shared
data in prose. Each **element** is one frozen class schema (``apiome.class_schema`` — written when a
project version is published or frozen) with:

* ``included_properties`` — the properties of the class that are shared (at least one);
* ``access_level`` — what the receiving party may do: ``read``, ``write`` or ``aggregate_only``
  (only aggregates over the data, never single records);
* ``handling_requirements`` — how the data must be handled: ``encryption_at_rest``, ``no_export``
  and ``retention_days`` (how long the data may be kept; ``null`` = no limit is set);
* ``usage_limits`` — CAG-2.4 (#6984): the most reads, writes and exports of the class a day
  (``reads_per_day``, ``writes_per_day``, ``exports_per_day``; each ``null`` = no limit). Usage
  monitoring (:mod:`app.agreement_usage_model`) compares the reported access log against them.

This module holds the request bodies, the property list read from a frozen JSON Schema
(:func:`schema_properties`), the snapshot shape a version stores (:func:`element_snapshot`) and the
machine-readable sharing spec (:func:`build_spec`) a gateway or a review can enforce. The rows are
:mod:`app.agreement_data_sharing_store`.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

__all__ = [
    "ACCESS_LEVELS",
    "MAX_ELEMENTS",
    "MAX_PROPERTIES",
    "MAX_RETENTION_DAYS",
    "MAX_USAGE_LIMIT",
    "SPEC_FORMAT",
    "AccessLevel",
    "DataSharingBody",
    "DataSharingElementIn",
    "HandlingRequirements",
    "USAGE_LIMIT_KEYS",
    "DataSharingUsageLimits",
    "build_spec",
    "element_snapshot",
    "schema_properties",
    "sharing_state",
    "usage_limits_of",
]

#: What the receiving party may do with the shared data.
ACCESS_LEVELS = ("read", "write", "aggregate_only")
AccessLevel = Literal["read", "write", "aggregate_only"]

#: The most schema classes one agreement shares.
MAX_ELEMENTS = 50
#: The most properties one element includes.
MAX_PROPERTIES = 500
#: The longest retention limit, in days (100 years).
MAX_RETENTION_DAYS = 36500

#: The largest daily usage limit (CAG-2.4, #6984).
MAX_USAGE_LIMIT = 1_000_000_000
#: The keys of ``usage_limits``, in the order they are shown.
USAGE_LIMIT_KEYS = ("reads_per_day", "writes_per_day", "exports_per_day")

#: The ``format`` of the exported spec; a consumer checks it before reading the rest.
SPEC_FORMAT = "apiome.agreement-data-sharing/v1"


class _Strict(BaseModel):
    """Refuse fields the API does not know (a typo is an error, not a silent no-op)."""

    model_config = ConfigDict(extra="forbid")


class HandlingRequirements(_Strict):
    """How the receiving party must handle one element's data."""

    encryption_at_rest: bool = Field(default=False, description="The data must be encrypted where it is stored.")
    no_export: bool = Field(
        default=False, description="The data must not be copied out of the receiving party's systems."
    )
    retention_days: Optional[int] = Field(
        default=None,
        ge=1,
        le=MAX_RETENTION_DAYS,
        description="How many days the data may be kept; `null` sets no retention limit.",
    )


def _limit_field(what: str) -> Any:
    """A daily usage limit field: a whole number of 1 or more, or ``null`` for no limit."""
    return Field(
        default=None,
        ge=1,
        le=MAX_USAGE_LIMIT,
        description=f"The most {what} of the class a day (UTC); `null` sets no limit.",
    )


class DataSharingUsageLimits(_Strict):
    """How much of one shared class the receiving party may use a day — CAG-2.4 (#6984).

    A limit counts the ``quantity`` of the reported access events (records or calls) per UTC day.
    An access type the element does not permit at all (a ``write`` of a ``read`` class, an ``export``
    under ``no_export``) needs no limit: any use of it is a deviation.
    """

    reads_per_day: Optional[int] = _limit_field("reads")
    writes_per_day: Optional[int] = _limit_field("writes")
    exports_per_day: Optional[int] = _limit_field("exports")


def usage_limits_of(value: Any) -> Dict[str, Optional[int]]:
    """A stored ``usage_limits`` value with its three keys (``None`` for a key not set).

    Args:
        value: The ``usage_limits`` column (a dict, JSON text or ``None``).

    Returns:
        ``{reads_per_day, writes_per_day, exports_per_day}``.
    """
    if isinstance(value, str):
        value = json.loads(value)
    value = value if isinstance(value, dict) else {}
    out: Dict[str, Optional[int]] = {}
    for key in USAGE_LIMIT_KEYS:
        limit = value.get(key)
        out[key] = int(limit) if isinstance(limit, (int, float)) and not isinstance(limit, bool) else None
    return out


class DataSharingElementIn(_Strict):
    """One shared schema class, as a client sends it."""

    class_schema_id: str = Field(
        min_length=1,
        max_length=64,
        description=(
            "The frozen class schema (`GET …/agreements/shareable-schemas` lists them): a class of a published "
            "or frozen project version of this workspace."
        ),
    )
    included_properties: List[str] = Field(
        min_length=1,
        max_length=MAX_PROPERTIES,
        description="The names of the shared properties; each must be a property of the class schema.",
    )
    access_level: AccessLevel = Field(
        description="`read`, `write` or `aggregate_only` (aggregates over the data, never single records)."
    )
    handling_requirements: HandlingRequirements = Field(
        default_factory=HandlingRequirements, description="How the data must be handled."
    )
    usage_limits: DataSharingUsageLimits = Field(
        default_factory=DataSharingUsageLimits,
        description="The most reads, writes and exports of the class a day (CAG-2.4); leave a limit out for none.",
    )

    @field_validator("included_properties")
    @classmethod
    def _unique_names(cls, names: List[str]) -> List[str]:
        """Trim the names and refuse blanks and duplicates."""
        cleaned = [name.strip() for name in names]
        if any(not name for name in cleaned):
            raise ValueError("included_properties must not contain a blank name")
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("included_properties must not repeat a name")
        return cleaned


class DataSharingBody(_Strict):
    """The body of ``POST`` / ``PUT …/agreements/{id}/data-sharing``: the whole definition."""

    elements: List[DataSharingElementIn] = Field(
        max_length=MAX_ELEMENTS,
        description=(
            "The shared schema classes, in the order they are shown. `PUT` with an empty list removes the "
            "definition; `POST` needs at least one."
        ),
    )

    @model_validator(mode="after")
    def _one_per_class(self) -> "DataSharingBody":
        """Refuse a class schema named twice."""
        ids = [element.class_schema_id.strip().lower() for element in self.elements]
        if len(set(ids)) != len(ids):
            raise ValueError("a class schema can be shared once per agreement")
        return self


def _property_type(schema: Any) -> str:
    """A short type name for one JSON Schema property (``string``, ``array``, ``object``…)."""
    if not isinstance(schema, dict):
        return "any"
    kind = schema.get("type")
    if isinstance(kind, list):
        kinds = [str(k) for k in kind if k != "null"]
        return kinds[0] if kinds else "null"
    if isinstance(kind, str):
        return kind
    if "$ref" in schema or "properties" in schema:
        return "object"
    for key in ("oneOf", "anyOf", "allOf"):
        if isinstance(schema.get(key), list):
            return "union" if key != "allOf" else "object"
    if "enum" in schema:
        return "enum"
    return "any"


def schema_properties(schema: Any) -> List[Dict[str, Any]]:
    """The properties a frozen class schema declares, in their order.

    Reads ``properties`` at the top of the document and in each ``allOf`` part (a class that extends
    another), the first declaration winning.

    Args:
        schema: The ``class_schema.schema`` JSON Schema document.

    Returns:
        ``{name, type, description, required}`` per property; empty for anything that is not a schema.
    """
    if not isinstance(schema, dict):
        return []
    parts = [schema] + [part for part in schema.get("allOf") or [] if isinstance(part, dict)]
    required = set()
    for part in parts:
        required.update(name for name in part.get("required") or [] if isinstance(name, str))
    seen: Dict[str, Dict[str, Any]] = {}
    for part in parts:
        properties = part.get("properties")
        if not isinstance(properties, dict):
            continue
        for name, prop in properties.items():
            if name in seen:
                continue
            description = prop.get("description") if isinstance(prop, dict) else None
            seen[name] = {
                "name": name,
                "type": _property_type(prop),
                "description": description if isinstance(description, str) else None,
                "required": name in required,
            }
    return list(seen.values())


def element_snapshot(row: Dict[str, Any]) -> Dict[str, Any]:
    """One element as a version snapshot stores it (and as its content hash reads it).

    Args:
        row: An ``agreement_data_sharing`` row (or the same keys).

    Returns:
        ``{class_schema_id, project_slug, version_label, class_name, included_properties, access_level,
        handling_requirements}``; ``handling_requirements`` always carries its three keys. ``usage_limits``
        (CAG-2.4) joins only when at least one limit is set, so versions saved before limits existed keep
        their snapshot and content hash.
    """
    handling = dict(row.get("handling_requirements") or {})
    snapshot: Dict[str, Any] = {
        "class_schema_id": str(row["class_schema_id"]) if row.get("class_schema_id") else None,
        "project_slug": row["project_slug"],
        "version_label": row["version_label"],
        "class_name": row["class_name"],
        "included_properties": list(row.get("included_properties") or []),
        "access_level": row["access_level"],
        "handling_requirements": {
            "encryption_at_rest": bool(handling.get("encryption_at_rest", False)),
            "no_export": bool(handling.get("no_export", False)),
            "retention_days": handling.get("retention_days"),
        },
    }
    limits = usage_limits_of(row.get("usage_limits"))
    if any(value is not None for value in limits.values()):
        snapshot["usage_limits"] = limits
    return snapshot


#: Why an agreement's data sharing is off, by the agreement's status (CAG-2.3, #6983). Data is shared
#: only while the agreement is in effect (``active`` or ``violated``).
_DISABLED_REASONS = {
    "draft": "not_in_effect",
    "in_review": "not_in_effect",
    "expired": "expired",
    "terminated": "terminated",
}


def sharing_state(status: str) -> Tuple[bool, Optional[str]]:
    """Whether an agreement's data sharing is in force, and why not — CAG-2.3 (#6983).

    Args:
        status: The agreement's status.

    Returns:
        ``(enabled, disabled_reason)``: ``(True, None)`` while the agreement is in effect; otherwise
        ``False`` with ``not_in_effect`` (draft or in review), ``expired`` or ``terminated``. The
        definition itself is kept for the record; an enforcement tool reading the spec stops sharing.
    """
    reason = _DISABLED_REASONS.get(status)
    return (reason is None, reason)


def build_spec(
    agreement: Dict[str, Any], elements: List[Dict[str, Any]], *, content_hash: Optional[str]
) -> Dict[str, Any]:
    """The machine-readable data-sharing spec of an agreement, for automated enforcement.

    Args:
        agreement: The agreement (``id``, ``title``, ``status``, ``version``, ``parties``,
            ``effective_start``, ``effective_end``).
        elements: The definition as :func:`app.agreement_data_sharing_store.read_data_sharing` answers
            its ``elements`` (with ``available``, ``schema_id`` and ``properties``).
        content_hash: The content hash of the agreement's current version, which binds the spec to it.

    Returns:
        ``{format, enabled, disabled_reason, agreement, shares}``: ``enabled`` is whether the sharing
        is in force (:func:`sharing_state`, CAG-2.3); per share the class address, the JSON Schema
        ``$id``, the included properties with their types, the access level, the handling
        requirements, the daily usage limits (CAG-2.4) and whether a consent revocation suspended
        the share (CAG-2.5) — an enforcement tool stops sharing a suspended class.
    """

    def _iso(value: Any) -> Optional[str]:
        return value.isoformat() if hasattr(value, "isoformat") else value

    shares = []
    for element in elements:
        types = {prop["name"]: prop["type"] for prop in element.get("properties") or []}
        shares.append(
            {
                "class": {
                    "project": element["project_slug"],
                    "version": element["version_label"],
                    "name": element["class_name"],
                    "class_schema_id": element.get("class_schema_id"),
                    "schema_id": element.get("schema_id"),
                    "available": bool(element.get("available")),
                },
                "properties": [{"name": name, "type": types.get(name)} for name in element["included_properties"]],
                "access_level": element["access_level"],
                "handling_requirements": dict(element["handling_requirements"]),
                "usage_limits": usage_limits_of(element.get("usage_limits")),
                "suspended": bool(element.get("suspended")),
            }
        )
    enabled, disabled_reason = sharing_state(str(agreement["status"]))
    return {
        "format": SPEC_FORMAT,
        "enabled": enabled,
        "disabled_reason": disabled_reason,
        "agreement": {
            "id": agreement["id"],
            "title": agreement["title"],
            "status": agreement["status"],
            "version": agreement["version"],
            "content_hash": content_hash,
            "parties": [
                {"name": party.get("name"), "role": party.get("role")} for party in agreement.get("parties") or []
            ],
            "effective_start": _iso(agreement.get("effective_start")),
            "effective_end": _iso(agreement.get("effective_end")),
        },
        "shares": shares,
    }
