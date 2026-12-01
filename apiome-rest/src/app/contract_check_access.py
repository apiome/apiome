"""``readOnly`` / ``writeOnly`` in contract checks — shared by SCT-2.2 and SCT-2.3. Pure.

OpenAPI marks a property ``readOnly`` (sent only in responses) or ``writeOnly`` (sent only in
requests). A request check (:mod:`app.contract_check_request`) refuses ``readOnly`` properties in
a request body; a response check (:mod:`app.contract_check_response`) refuses ``writeOnly``
properties in a response body. In both, a property ``required`` by the schema is not required on
the side it may not be sent on.

:class:`AccessMarks` answers both questions for either keyword, through ``$ref`` and
``allOf`` / ``anyOf`` / ``oneOf``, against the document as the user wrote it.
"""

from __future__ import annotations

from typing import Any, List, Tuple

from .change_taxonomy_enum import json_pointer_escape
from .pact_oas_schema import ProviderSchemas

__all__ = ["READ_ONLY", "WRITE_ONLY", "AccessMarks"]

#: The keyword refused in a request body.
READ_ONLY = "readOnly"

#: The keyword refused in a response body.
WRITE_ONLY = "writeOnly"

#: How many nodes one walk of a body visits before it stops.
MAX_WALK_NODES = 20_000

#: How deep the search goes through nested ``allOf`` / ``anyOf`` / ``oneOf``.
_MAX_DEPTH = 8


class AccessMarks:
    """Finds ``readOnly`` / ``writeOnly`` properties of one document's schemas."""

    def __init__(self, schemas: ProviderSchemas) -> None:
        """Bind to a document.

        Args:
            schemas: The document's schemas.
        """
        self.schemas = schemas

    def marked(self, pointer: str, keyword: str) -> bool:
        """Whether a property schema sets a keyword (on the node itself or where its ``$ref`` goes).

        Args:
            pointer: The property schema's pointer.
            keyword: :data:`READ_ONLY` or :data:`WRITE_ONLY`.

        Returns:
            True when ``keyword: true`` is written there.
        """
        for candidate in (pointer, self.schemas.follow(pointer)):
            node = self.schemas.node(candidate)
            if isinstance(node, dict) and node.get(keyword) is True:
                return True
        return False

    def property_sites(self, pointer: str, name: str, depth: int = 0) -> List[str]:
        """Every schema an object schema gives one property, through ``$ref`` and combinations.

        Args:
            pointer: The object schema's pointer.
            name: The property.
            depth: How deep in ``allOf`` / ``anyOf`` / ``oneOf`` the search is.

        Returns:
            The property schemas' pointers, in document order.
        """
        current = self.schemas.follow(pointer)
        node = self.schemas.node(current)
        if not isinstance(node, dict) or depth > _MAX_DEPTH:
            return []
        found: List[str] = []
        properties = node.get("properties")
        if isinstance(properties, dict) and name in properties:
            found.append(f"{current}/properties/{json_pointer_escape(name)}")
        for key in ("allOf", "anyOf", "oneOf"):
            branches = node.get(key)
            if isinstance(branches, list):
                for position in range(len(branches)):
                    found.extend(self.property_sites(f"{current}/{key}/{position}", name, depth + 1))
        return found

    def declares(self, owner: str, name: str, keyword: str) -> bool:
        """Whether an object schema marks a property with a keyword.

        Args:
            owner: The object schema's pointer.
            name: The property.
            keyword: :data:`READ_ONLY` or :data:`WRITE_ONLY`.

        Returns:
            True when any schema it gives the property is marked.
        """
        return any(self.marked(site, keyword) for site in self.property_sites(owner, name))

    def sent(self, site: str, value: Any, keyword: str) -> List[Tuple[str, str]]:
        """The marked properties a body sends.

        Args:
            site: The body schema's pointer.
            value: The body.
            keyword: :data:`READ_ONLY` or :data:`WRITE_ONLY`.

        Returns:
            ``(instance pointer, property schema pointer)`` pairs, in document order. A marked
            property is reported once; nothing under it is walked.
        """
        hits: List[Tuple[str, str]] = []
        budget = [MAX_WALK_NODES]

        def walk(schema: str, instance: Any, at: str) -> None:
            """Visit one value and its schema."""
            budget[0] -= 1
            if budget[0] < 0:
                return
            if isinstance(instance, dict):
                for key in sorted(instance):
                    sites = self.property_sites(schema, str(key))
                    pointer = f"{at}/{json_pointer_escape(str(key))}"
                    marked = [candidate for candidate in sites if self.marked(candidate, keyword)]
                    if marked:
                        hits.append((pointer, marked[0]))
                        continue
                    for candidate in sites[:1]:
                        walk(candidate, instance[key], pointer)
            elif isinstance(instance, list):
                node = self.schemas.node(self.schemas.follow(schema))
                if isinstance(node, dict) and isinstance(node.get("items"), dict):
                    items = f"{self.schemas.follow(schema)}/items"
                    for position, item in enumerate(instance):
                        walk(items, item, f"{at}/{position}")

        walk(site, value, "")
        return hits
