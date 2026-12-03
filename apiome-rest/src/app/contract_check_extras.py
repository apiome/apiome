"""Properties a payload has and its schema says nothing about — SCT-9.2 (#7477). Pure.

JSON Schema allows an extra property unless ``additionalProperties`` / ``unevaluatedProperties``
says otherwise. Two readings of a contract check refuse the ones the schema is silent about: the
``strict`` profile (``payload.undeclared``) and the consumer reading (``payload.schema``).

This module finds them **per whole value**: every schema that applies to a value — through ``$ref``,
``allOf``, the ``anyOf`` / ``oneOf`` branches it fits, ``if`` / ``then`` / ``else`` and
``dependentSchemas`` — is read together, so a property one branch declares is never reported because
another does not. That also holds for a nested object two ``allOf`` members describe together.

A property is **ruled on** when an applicable schema declares it (``properties``,
``patternProperties``) or says what happens to extra ones (``additionalProperties`` /
``unevaluatedProperties``, whatever their value): the ordinary validation judges those. An object
listed whole in an ``enum`` / ``const`` is ruled on too. Below a property the spec leaves explicitly
free — a ``true`` schema, or ``additionalProperties`` of ``true`` or ``{}`` — nothing is reported.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Mapping, Optional, Set, Tuple
from urllib.parse import unquote

from .bounded_validation import pattern_found
from .change_taxonomy_enum import json_pointer_escape
from .pact_oas_schema import RESPONSE, ProviderSchemas

__all__ = ["MAX_BRANCH_CHECKS", "ExtraProperties", "ObjectExtras"]

#: The most ``anyOf`` / ``oneOf`` / ``if`` branches validated for one payload. Past it every branch
#: counts as applying, which can only hide an undeclared property; :attr:`ExtraProperties.notes` says so.
MAX_BRANCH_CHECKS = 5000


@dataclass(frozen=True)
class ObjectExtras:
    """The undeclared properties of one object of a payload.

    Attributes:
        pointer: JSON Pointer of the object in the payload.
        names: The properties no applicable schema rules on, in payload order.
        declared: The property names the applicable schemas declare, sorted.
        spec_pointer: The schema that describes the object.
    """

    pointer: str
    names: List[str]
    declared: List[str]
    spec_pointer: str


@dataclass
class _Reading:
    """The schemas that apply to one value, read together.

    Attributes:
        nodes: ``(pointer, schema)`` of each applicable schema, references followed.
        opaque: Whether one of them could not be followed, so nothing can be said to be undeclared.
    """

    nodes: List[Tuple[str, Mapping[str, Any]]] = field(default_factory=list)
    opaque: bool = False


class ExtraProperties:
    """Finds undeclared properties in payloads, against the schemas of one document and view."""

    def __init__(self, schemas: ProviderSchemas, side: str) -> None:
        """Bind the search to a document.

        Args:
            schemas: The document's schemas.
            side: The view ``anyOf`` / ``oneOf`` branches are tried in.
        """
        self._schemas = schemas
        self._side = side
        self._checks = 0
        #: ``(pointer in the payload, reason, schema pointer)`` of what could not be searched.
        self.notes: List[Tuple[str, str, str]] = []
        self._opaque: Set[str] = set()

    def searched(self, pointer: str) -> bool:
        """Whether a value was really searched: no schema of it, or above it, was left unfollowed.

        Args:
            pointer: The value's pointer.

        Returns:
            False when it, or a value that holds it, has a schema whose ``$ref`` is not followed.
        """
        return not any(pointer == held or pointer.startswith(f"{held}/") for held in self._opaque)

    def find(self, site: str, value: Any, prefix: str = "") -> List[ObjectExtras]:
        """Every object of a value that has undeclared properties.

        Args:
            site: JSON Pointer of the value's schema.
            value: The value.
            prefix: The value's own pointer in the payload; every pointer reported starts with it.

        Returns:
            One entry per object, in payload order.
        """
        found: List[ObjectExtras] = []
        for pointer, _, sites, reading, extras in self._objects(site, value, prefix):
            if extras and not reading.opaque:
                declared = {str(name) for _, node in reading.nodes for name in _mapping(node.get("properties"))}
                at = reading.nodes[0][0] if reading.nodes else sites[0]
                found.append(ObjectExtras(pointer, extras, sorted(declared), at))
        return found

    def declared_count(self, site: str, value: Any) -> Tuple[int, int]:
        """How many of a value's properties its schema names — SCT-9.12 (#7487).

        Args:
            site: JSON Pointer of the value's schema.
            value: The value.

        Returns:
            The properties an applicable schema declares by name or pattern, and all the properties of
            the objects the schema reaches. A property only ``additionalProperties`` covers is not
            declared, and nothing below a property the schema leaves free is counted.
        """
        declared = total = 0
        for _, current, _, reading, _ in self._objects(site, value, ""):
            total += len(current)
            declared += sum(
                any(self.declares(pointer, node, name) for pointer, node in reading.nodes) for name in current
            )
        return declared, total

    def _objects(
        self, site: str, value: Any, prefix: str
    ) -> Iterator[Tuple[str, Dict[str, Any], List[str], _Reading, List[str]]]:
        """Walk the objects of a value together with the schemas that apply to each.

        Args:
            site: JSON Pointer of the value's schema.
            value: The value.
            prefix: The value's own pointer in the payload.

        Yields:
            Per object, in payload order: its pointer, the object, the schemas it was reached by, what
            applies to it, and the properties nothing rules on.
        """
        stack: List[Tuple[str, Any, List[str]]] = [(prefix, value, [site])]
        while stack:
            pointer, current, reached = stack.pop()
            # A boolean schema describes nothing: `true` leaves the value free, `false` is validation's.
            sites = [item for item in reached if isinstance(self._schemas.index.node_at(item), dict)]
            if not sites or not isinstance(current, (dict, list)):
                continue
            reading = self._read(pointer, current, sites)
            if isinstance(current, list):
                children = self._items(reading, current)
            else:
                children, extras = self._properties(reading, current)
                yield pointer, current, sites, reading, extras
            for token, child, child_sites in reversed(children):
                stack.append((f"{pointer}/{json_pointer_escape(token)}", child, child_sites))

    def refused(self, owner: str, pointer: str, value: Mapping[str, Any]) -> List[str]:
        """The properties a written ``unevaluatedProperties`` refuses, which the validator names only in text.

        Args:
            owner: JSON Pointer of the schema holding the keyword.
            pointer: The object's pointer in the payload.
            value: The object.

        Returns:
            The properties nothing else that applies rules on and whose value does not fit the keyword's
            schema; empty when they cannot be told.
        """
        reading = self._read(pointer, value, [owner])
        if reading.opaque:
            return []
        others = [(site, node) for site, node in reading.nodes if site != owner]
        own = dict(_mapping(self._schemas.index.node_at(owner)))
        keyword = own.pop("unevaluatedProperties", None)
        _, names = self._properties(_Reading([(owner, own), *others]), value)
        if keyword is False:
            return names
        site = f"{owner}/unevaluatedProperties"
        return [name for name in names if not self._fits(f"{pointer}/{json_pointer_escape(name)}", site, value[name])]

    # -----------------------------------------------------------------------------------------
    # Which schemas apply
    # -----------------------------------------------------------------------------------------

    def _read(self, pointer: str, value: Any, sites: List[str]) -> _Reading:
        """Collect every schema that applies to a value.

        Args:
            pointer: The value's pointer, for notes.
            value: The value (an object or an array).
            sites: The schemas it was reached by.

        Returns:
            The reading.
        """
        reading = _Reading()
        seen: Set[str] = set()
        pending = list(reversed(sites))
        while pending:
            site = pending.pop()
            if site in seen:
                continue
            seen.add(site)
            node = self._schemas.index.node_at(site)
            if not isinstance(node, dict):
                continue
            ref = node.get("$ref", node.get("$dynamicRef"))
            if ref is not None:
                target = unquote(ref[1:]) if isinstance(ref, str) and ref.startswith("#/") else None
                if target is None or self._schemas.index.node_at(target) is None:
                    reading.opaque = True
                    self._opaque.add(pointer)
                    self._note(pointer, f"undeclared properties were not looked for: '{ref}' is not followed", site)
                else:
                    pending.append(target)
            if ref is None or len(node) > 1:
                reading.nodes.append((site, node))
            pending.extend(reversed(self._branches(pointer, value, site, node)))
        return reading

    def _branches(self, pointer: str, value: Any, site: str, node: Mapping[str, Any]) -> List[str]:
        """The subschemas of a schema that apply to the same value.

        Args:
            pointer: The value's pointer, for notes.
            value: The value.
            site: The schema's pointer.
            node: The schema.

        Returns:
            Their pointers: all of ``allOf``, the ``anyOf`` / ``oneOf`` branches the value fits (all of
            them when it fits none, which validation reports), the side ``if`` chooses and the
            ``dependentSchemas`` whose property is present.
        """
        out = [f"{site}/allOf/{position}" for position in range(len(_list(node.get("allOf"))))]
        for key in ("anyOf", "oneOf"):
            # The consumer view renames a written oneOf to anyOf unless the schema has both.
            renamed = key == "oneOf" and self._side == RESPONSE and "anyOf" not in node
            view_key = "anyOf" if renamed else key
            positions = range(len(_list(node.get(key))))
            fitting = [i for i in positions if self._fits(pointer, f"{site}/{view_key}/{i}", value)]
            out.extend(f"{site}/{key}/{position}" for position in (fitting or positions))
        if "if" in node:
            holds = self._fits(pointer, f"{site}/if", value)
            out.extend(f"{site}/{key}" for key in (("if", "then") if holds else ("else",)) if key in node)
        for name in _mapping(node.get("dependentSchemas")):
            if isinstance(value, dict) and name in value:
                out.append(f"{site}/dependentSchemas/{json_pointer_escape(name)}")
        return out

    def _fits(self, pointer: str, site: str, value: Any) -> bool:
        """Whether a value fits one branch (true past :data:`MAX_BRANCH_CHECKS`)."""
        if self._checks >= MAX_BRANCH_CHECKS:
            if self._checks == MAX_BRANCH_CHECKS:
                self._checks += 1
                self._note(
                    pointer,
                    f"after {MAX_BRANCH_CHECKS:,} branch checks, every branch of a combination was taken to apply, so "
                    "an undeclared property may be missing from here on",
                    site,
                )
            return True
        self._checks += 1
        outcome = self._schemas.validate(self._side, site, value)
        return outcome is not None and not outcome[0]

    def _note(self, pointer: str, reason: str, site: str) -> None:
        """Record something that could not be searched."""
        self.notes.append((pointer, reason, site))

    # -----------------------------------------------------------------------------------------
    # What they say about the children
    # -----------------------------------------------------------------------------------------

    def _properties(
        self, reading: _Reading, value: Mapping[str, Any]
    ) -> Tuple[List[Tuple[str, Any, List[str]]], List[str]]:
        """Read an object's properties.

        Args:
            reading: The schemas that apply to the object.
            value: The object.

        Returns:
            ``(name, value, schema pointers)`` per property, and the names nothing rules on. An object
            of a schema that does not admit one, or that lists it whole, has no undeclared names.
        """
        whole = any(not _admits_object(node) or "enum" in node or "const" in node for _, node in reading.nodes)
        children: List[Tuple[str, Any, List[str]]] = []
        extras: List[str] = []
        for name, child in value.items():
            sites: List[str] = []
            fallback: List[str] = []
            ruled = whole
            for site, node in reading.nodes:
                own = self._declaring(site, node, name)
                sites.extend(own)
                if own:
                    ruled = True
                    continue
                if "additionalProperties" in node:
                    ruled = True
                    sites.extend(_unless_free(f"{site}/additionalProperties", node["additionalProperties"]))
                elif "unevaluatedProperties" in node:
                    fallback.extend(_unless_free(f"{site}/unevaluatedProperties", node["unevaluatedProperties"]))
                    ruled = True
            children.append((name, child, sites or fallback))
            if not ruled:
                extras.append(name)
        return children, extras

    @staticmethod
    def _declaring(site: str, node: Mapping[str, Any], name: str) -> List[str]:
        """The schemas one schema's ``properties`` / ``patternProperties`` give a property name."""
        sites: List[str] = []
        if name in _mapping(node.get("properties")):
            sites.append(f"{site}/properties/{json_pointer_escape(name)}")
        for pattern in _mapping(node.get("patternProperties")):
            if pattern_found(str(pattern), name):
                sites.append(f"{site}/patternProperties/{json_pointer_escape(pattern)}")
        return sites

    @classmethod
    def declares(cls, site: str, node: Any, name: str) -> bool:
        """Whether one schema's own ``properties`` / ``patternProperties`` declare a property.

        Args:
            site: The schema's pointer.
            node: The schema.
            name: The property.

        Returns:
            True when they do.
        """
        return bool(cls._declaring(site, _mapping(node), name))

    @staticmethod
    def _items(reading: _Reading, value: List[Any]) -> List[Tuple[str, Any, List[str]]]:
        """Read an array's items: ``(index, item, schema pointers)`` each."""
        children: List[Tuple[str, Any, List[str]]] = []
        for position, item in enumerate(value):
            sites: List[str] = []
            fallback: List[str] = []
            for site, node in reading.nodes:
                prefix = _list(node.get("prefixItems"))
                if position < len(prefix):
                    sites.append(f"{site}/prefixItems/{position}")
                elif "items" in node:
                    sites.append(f"{site}/items")
                elif "unevaluatedItems" in node:
                    fallback.append(f"{site}/unevaluatedItems")
            children.append((str(position), item, sites or fallback))
        return children


def _mapping(value: Any) -> Dict[str, Any]:
    """The value when it is an object, else an empty one."""
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> List[Any]:
    """The value when it is a list, else an empty one."""
    return value if isinstance(value, list) else []


def _unless_free(pointer: str, schema: Any) -> List[str]:
    """The schema's pointer, or nothing when it is ``true`` / ``false`` / ``{}`` and describes nothing."""
    return [pointer] if isinstance(schema, dict) and schema else []


def _admits_object(node: Mapping[str, Any]) -> bool:
    """Whether a schema's ``type``, when it has one, admits an object."""
    declared: Optional[Any] = node.get("type")
    return declared is None or declared == "object" or (isinstance(declared, list) and "object" in declared)
