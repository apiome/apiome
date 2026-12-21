"""Limits and a cache for the GraphQL documents the mock is sent (RMK-32, #7756).

A GraphQL request is a small program: a kilobyte of text can ask for hours of work. Everything here
is about bounding that work *before* the expensive steps (parse, validate, execute) and about not
repeating it:

* :data:`MAX_REQUEST_BYTES`, :data:`MAX_TOKENS` and :data:`MAX_NESTING` bound the text itself.
  :func:`nesting_depth` is a single pass over the characters, so a document nested hundreds of
  levels deep is refused before the recursive-descent parser can run out of stack.
* :data:`MAX_RESPONSE_BYTES` bounds what one request may answer with.
* :func:`root_field_names` lists an operation's root fields, expanding each fragment once.
* :class:`DocumentCache` keeps the documents that already passed validation, so a client that
  repeats a query (GraphiQL's introspection query, a test suite) skips parse, validate and measure.
"""

from __future__ import annotations

import hashlib
import weakref
from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock
from typing import Mapping

from graphql import (
    DocumentNode,
    FieldNode,
    FragmentDefinitionNode,
    FragmentSpreadNode,
    GraphQLSchema,
    InlineFragmentNode,
    OperationDefinitionNode,
    SelectionSetNode,
)

from apiome_mock.graphql_schema import OperationMeasure

__all__ = [
    "MAX_NESTING",
    "MAX_REQUEST_BYTES",
    "MAX_RESPONSE_BYTES",
    "MAX_TOKENS",
    "DocumentCache",
    "PreparedDocument",
    "nesting_depth",
    "root_field_names",
]

MAX_REQUEST_BYTES = 262_144
"""Largest GraphQL request body, and largest ``query`` text, the mock reads (256 KiB)."""

MAX_TOKENS = 2_000
"""Most lexical tokens a document may hold; the parser stops at the next one.

The limit is set by validation, not by parsing. ``graphql-core`` compares every pair of fields that
share a response name, so its worst case grows with the square of the document: one field repeated
7,000 times takes about 30 seconds to validate, 2,000 times about 2.5, which still fits the
deadline the work runs under. The standard introspection query is about 400 tokens."""

MAX_NESTING = 120
"""Deepest ``{`` / ``[`` / ``(`` nesting a document may have. ``maxDepth`` tops out at 50, and the
standard introspection query nests about 15 levels, so no document the mock would run comes near."""

MAX_RESPONSE_BYTES = 8_388_608
"""Largest response document, as JSON, one GraphQL request may answer with (8 MiB)."""

_OPENERS = "{[("
_CLOSERS = "}])"


def nesting_depth(query: str) -> int:
    """Return the deepest bracket nesting of a GraphQL document, without parsing it.

    Braces, square brackets and parentheses all count, because the parser recurses on each.
    Brackets inside strings, block strings and comments do not count.

    Args:
        query: The document text.

    Returns:
        The largest number of brackets open at once. Unbalanced text is not an error here: the
        parser reports it.
    """
    depth = deepest = 0
    index, length = 0, len(query)
    while index < length:
        char = query[index]
        if char in _OPENERS:
            depth += 1
            deepest = max(deepest, depth)
        elif char in _CLOSERS:
            depth = max(depth - 1, 0)
        elif char == "#":
            newline = query.find("\n", index)
            index = length if newline < 0 else newline
        elif char == '"':
            if query.startswith('"""', index):
                index = _skip_block_string(query, index + 3)
            else:
                index = _skip_string(query, index + 1)
            continue
        index += 1
    return deepest


def _skip_string(query: str, index: int) -> int:
    """Return the index just past a ``"…"`` string whose content starts at ``index``."""
    length = len(query)
    while index < length:
        char = query[index]
        if char == "\\":
            index += 2
            continue
        if char == '"' or char == "\n":
            return index + 1
        index += 1
    return length


def _skip_block_string(query: str, index: int) -> int:
    """Return the index just past a block string whose content starts at ``index``."""
    while True:
        end = query.find('"""', index)
        if end < 0:
            return len(query)
        if end > 0 and query[end - 1] == "\\":
            # ``\\"""`` is an escaped triple quote inside the block string.
            index = end + 3
            continue
        return end + 3


def root_field_names(
    selection_set: SelectionSetNode,
    fragments: Mapping[str, FragmentDefinitionNode],
) -> tuple[str, ...]:
    """List the root field names an operation selects, fragments expanded, in order, deduplicated.

    Each fragment is expanded once: a second spread of it could only repeat names already listed.

    Args:
        selection_set: The operation's selection set.
        fragments: The document's fragments by name.

    Returns:
        The selected root field names (introspection fields excluded).
    """
    names: dict[str, None] = {}
    expanded: set[str] = set()

    def collect(current: SelectionSetNode) -> None:
        for selection in current.selections:
            if isinstance(selection, FieldNode):
                name = selection.name.value
                if not name.startswith("__"):
                    names.setdefault(name)
            elif isinstance(selection, InlineFragmentNode):
                collect(selection.selection_set)
            elif isinstance(selection, FragmentSpreadNode):
                name = selection.name.value
                fragment = fragments.get(name)
                if fragment is not None and name not in expanded:
                    expanded.add(name)
                    collect(fragment.selection_set)

    collect(selection_set)
    return tuple(names)


@dataclass(frozen=True)
class PreparedDocument:
    """A document that parsed, passed validation and was measured.

    Nothing in it depends on the request, so it is shared between requests and threads. Nothing
    mutates it.

    Attributes:
        document: The parsed document.
        operation: The operation to run.
        measure: The operation's depth, complexity and introspection cost.
        root_fields: The operation's root field names, in order.
    """

    document: DocumentNode
    operation: OperationDefinitionNode
    measure: OperationMeasure
    root_fields: tuple[str, ...]


@dataclass(frozen=True)
class _Entry:
    """One cached document and the schema it was validated against (held weakly)."""

    schema: weakref.ReferenceType[GraphQLSchema]
    prepared: PreparedDocument


class DocumentCache:
    """A small LRU of validated documents, keyed by schema, query hash and operation name.

    Only short queries are kept: a parsed document is many times the size of its text, and the
    cache must stay small however many distinct documents an anonymous caller sends.

    Args:
        max_entries: Documents kept; the least recently used is dropped first.
        max_query_chars: Longest query text worth keeping.
    """

    def __init__(self, *, max_entries: int = 128, max_query_chars: int = 8_192) -> None:
        self._max_entries = max_entries
        self._max_query_chars = max_query_chars
        self._entries: OrderedDict[tuple[int, str, str | None, int], _Entry] = OrderedDict()
        self._lock = Lock()

    def __len__(self) -> int:
        """Return how many documents are cached."""
        return len(self._entries)

    def _key(
        self, schema: GraphQLSchema, query: str, operation_name: str | None, list_length: int
    ) -> tuple[int, str, str | None, int] | None:
        """Build the cache key, or ``None`` for a query too long to keep."""
        if len(query) > self._max_query_chars:
            return None
        digest = hashlib.sha256(query.encode("utf-8", "surrogatepass")).hexdigest()
        return id(schema), digest, operation_name, list_length

    def get(
        self, schema: GraphQLSchema, query: str, operation_name: str | None, list_length: int
    ) -> PreparedDocument | None:
        """Return the prepared document for a request, if it is cached.

        Args:
            schema: The schema the request runs against.
            query: The document text.
            operation_name: The ``operationName`` sent with it.
            list_length: The route's list length (the measure depends on it).

        Returns:
            The prepared document, or ``None`` when it has to be prepared.
        """
        key = self._key(schema, query, operation_name, list_length)
        if key is None:
            return None
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if entry.schema() is not schema:
                # The schema this entry was validated against is gone and its id was reused.
                del self._entries[key]
                return None
            self._entries.move_to_end(key)
            return entry.prepared

    def put(
        self,
        schema: GraphQLSchema,
        query: str,
        operation_name: str | None,
        list_length: int,
        prepared: PreparedDocument,
    ) -> None:
        """Remember a prepared document.

        Args:
            schema: The schema it was validated against.
            query: The document text.
            operation_name: The ``operationName`` sent with it.
            list_length: The route's list length it was measured with.
            prepared: The prepared document.
        """
        key = self._key(schema, query, operation_name, list_length)
        if key is None:
            return
        with self._lock:
            self._entries[key] = _Entry(schema=weakref.ref(schema), prepared=prepared)
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
