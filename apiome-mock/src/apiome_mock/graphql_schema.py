"""Executable GraphQL schema, settings and operation limits for the hosted mock (#5729, XPC-1.1).

A published GraphQL version is served at ``/{tenant}/{project}/{version}/graphql``. This module
holds the parts of that route that need no request:

* :func:`build_executable_schema` turns the version's canonical model into a ``graphql-core``
  :class:`~graphql.GraphQLSchema`. The normalizer keeps the source SDL on ``CanonicalApi.raw``
  (``raw["sdl"]``), which is the most faithful input, so that is tried first. A model without it
  (or whose SDL no longer builds on its own) is emitted from the canonical ``Type``/``Field`` graph
  by :class:`app.graphql_emitter.GraphQlEmitter`, the same writer the GraphQL export uses.
* :class:`GraphQlMockSettings` is the ``graphql`` key of ``versions.mock_settings``: the depth and
  complexity caps and the length of synthesized lists. Like every other runtime settings parser it
  is lenient. A malformed value falls back to its default and never breaks serving. Author-time
  validation happens in apiome-rest when the settings are saved.
* :func:`measure_operation` computes the depth and complexity of one operation, which the
  transport compares against the caps *before* anything executes.

Introspection (``__schema``, ``__type``) is measured apart from the version's own fields (RMK-32,
#7756). GraphiQL's introspection query is about a dozen levels deep and returns one entry per type
and field, so holding it to ``maxDepth`` / ``maxComplexity`` would lock the landing page out of the
schema it is there to show. Leaving it unmeasured let a few aliased ``__schema`` selections return
tens of megabytes. So an introspection selection gets its own cost, computed from the schema's real
sizes, and its own budget: :data:`INTROSPECTION_BUDGET_FACTOR` times what the standard
introspection query costs on the same schema (:func:`introspection_budget`). Only ``__typename`` is
free.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock
from typing import Any, Mapping
from weakref import WeakKeyDictionary

from app.canonical_model import CanonicalApi
from app.graphql_emitter import GraphQlEmitter
from graphql import (
    FieldNode,
    FragmentDefinitionNode,
    FragmentSpreadNode,
    GraphQLEnumType,
    GraphQLError,
    GraphQLInputObjectType,
    GraphQLInterfaceType,
    GraphQLNamedType,
    GraphQLSchema,
    GraphQLUnionType,
    InlineFragmentNode,
    OperationDefinitionNode,
    SchemaMetaFieldDef,
    SelectionSetNode,
    TypeMetaFieldDef,
    build_schema,
    get_introspection_query,
    get_named_type,
    get_nullable_type,
    is_list_type,
    parse,
)

__all__ = [
    "DEFAULT_LIST_LENGTH",
    "DEFAULT_MAX_COMPLEXITY",
    "DEFAULT_MAX_DEPTH",
    "GRAPHQL_SETTINGS_KEY",
    "GraphQlMockSettings",
    "INTROSPECTION_BUDGET_FACTOR",
    "MAX_LIST_LENGTH",
    "OperationMeasure",
    "build_executable_schema",
    "introspection_budget",
    "measure_operation",
    "parse_graphql_settings",
]

INTROSPECTION_BUDGET_FACTOR = 2
"""How many times the standard introspection query's cost one operation's introspection may cost."""

GRAPHQL_SETTINGS_KEY = "graphql"
"""Key of ``versions.mock_settings`` that holds the GraphQL mock settings."""

DEFAULT_MAX_DEPTH = 10
"""Deepest field nesting an operation may select when the version sets no ``maxDepth``."""

DEFAULT_MAX_COMPLEXITY = 1000
"""Largest complexity score an operation may have when the version sets no ``maxComplexity``."""

DEFAULT_LIST_LENGTH = 3
"""Items in every synthesized list when the version sets no ``listLength``."""

MAX_DEPTH_CEILING = 50
"""Hard ceiling on ``maxDepth``: a stored value above it is clamped."""

MAX_COMPLEXITY_CEILING = 100_000
"""Hard ceiling on ``maxComplexity``: a stored value above it is clamped."""

MAX_LIST_LENGTH = 50
"""Hard ceiling on ``listLength``: a stored value above it is clamped."""


@dataclass(frozen=True)
class GraphQlMockSettings:
    """The GraphQL mock settings of one version (``mock_settings.graphql``).

    Attributes:
        max_depth: Deepest field nesting an operation may select (``maxDepth``).
        max_complexity: Largest complexity score an operation may have (``maxComplexity``). Each
            selected field costs 1, multiplied by ``list_length`` for every list it sits inside.
        list_length: Number of items in every synthesized list (``listLength``).
    """

    max_depth: int = DEFAULT_MAX_DEPTH
    max_complexity: int = DEFAULT_MAX_COMPLEXITY
    list_length: int = DEFAULT_LIST_LENGTH


def _bounded_int(raw: Any, *, default: int, minimum: int, maximum: int) -> int:
    """Read one integer setting, falling back to ``default`` and clamping to ``[minimum, maximum]``.

    Args:
        raw: The stored value (anything; booleans and non-integers are rejected).
        default: The value used when ``raw`` is not an integer.
        minimum: The smallest accepted value.
        maximum: The largest accepted value.

    Returns:
        The integer setting to apply.
    """
    if isinstance(raw, bool) or not isinstance(raw, int):
        return default
    return max(minimum, min(raw, maximum))


def parse_graphql_settings(mock_settings: Any) -> GraphQlMockSettings:
    """Parse the ``graphql`` block of ``versions.mock_settings``.

    Args:
        mock_settings: The raw JSONB value: a dict, JSON text, or ``None``.

    Returns:
        The settings to serve with. Missing or malformed entries take their defaults, and this
        function never raises.
    """
    settings: Any = mock_settings
    if isinstance(settings, str):
        try:
            settings = json.loads(settings)
        except json.JSONDecodeError:
            return GraphQlMockSettings()
    if not isinstance(settings, dict):
        return GraphQlMockSettings()
    block = settings.get(GRAPHQL_SETTINGS_KEY)
    if not isinstance(block, dict):
        return GraphQlMockSettings()
    return GraphQlMockSettings(
        max_depth=_bounded_int(block.get("maxDepth"), default=DEFAULT_MAX_DEPTH, minimum=1, maximum=MAX_DEPTH_CEILING),
        max_complexity=_bounded_int(
            block.get("maxComplexity"),
            default=DEFAULT_MAX_COMPLEXITY,
            minimum=1,
            maximum=MAX_COMPLEXITY_CEILING,
        ),
        list_length=_bounded_int(
            block.get("listLength"), default=DEFAULT_LIST_LENGTH, minimum=0, maximum=MAX_LIST_LENGTH
        ),
    )


def build_executable_schema(api: CanonicalApi) -> GraphQLSchema:
    """Build the ``graphql-core`` schema a GraphQL mock executes against.

    Args:
        api: The version's canonical model (paradigm ``GRAPH``).

    Returns:
        A valid :class:`~graphql.GraphQLSchema` whose type and field names are the canonical keys,
        so a resolver can find the canonical entity behind any field it is asked for.

    Raises:
        ValueError: When neither the stored SDL nor the emitted SDL builds a valid schema.
    """
    raw_sdl = (api.raw or {}).get("sdl")
    if isinstance(raw_sdl, str) and raw_sdl.strip():
        try:
            return build_schema(raw_sdl)
        except (GraphQLError, TypeError):
            # Federated SDL can name directives it does not define; the emitter below writes them.
            pass
    emitted = GraphQlEmitter().emit(api)
    sdl = emitted.files[0].content if emitted.files else ""
    try:
        return build_schema(str(sdl))
    except (GraphQLError, TypeError) as exc:
        raise ValueError(f"The GraphQL schema for this version could not be built: {exc}") from exc


@dataclass(frozen=True)
class OperationMeasure:
    """The size of one operation.

    Attributes:
        depth: Deepest nesting of the version's own fields (``{ user { name } }`` is 2).
        complexity: The version's own fields selected, each multiplied by the list length of every
            list above it.
        introspection: Cost of the ``__schema`` / ``__type`` selections: each introspection field
            costs 1, multiplied by the real size of every introspection list above it (the number
            of types, the largest field count, …). Compare it with :func:`introspection_budget`.
    """

    depth: int
    complexity: int
    introspection: int = 0


@dataclass(frozen=True)
class _SchemaShape:
    """What introspection costs on one schema.

    Attributes:
        fan_out: Largest length of each introspection list, by field name (``types``, ``fields``…).
        default_fan_out: Length assumed for an introspection list ``fan_out`` does not name.
        budget: The largest introspection cost one operation may have.
    """

    fan_out: Mapping[str, int]
    default_fan_out: int
    budget: int


_SHAPES: WeakKeyDictionary[GraphQLSchema, _SchemaShape] = WeakKeyDictionary()
"""Each live schema's :class:`_SchemaShape`, computed on first use."""

_SHAPES_LOCK = Lock()


def _largest(counts: list[int]) -> int:
    """Return the largest of ``counts``, and at least 1 (so a multiplier never erases a cost)."""
    return max(counts, default=1) or 1


def _introspection_fan_out(schema: GraphQLSchema) -> dict[str, int]:
    """Measure how long each introspection list can be on ``schema``.

    Args:
        schema: The executable schema.

    Returns:
        The upper bound of every introspection list's length, by introspection field name.
    """
    types = list(schema.type_map.values())
    output_fields = [
        field
        for named in types
        if not isinstance(named, GraphQLInputObjectType)
        for field in (getattr(named, "fields", None) or {}).values()
    ]
    return {
        "types": _largest([len(types)]),
        "directives": _largest([len(schema.directives)]),
        "fields": _largest(
            [
                len(getattr(named, "fields", None) or {})
                for named in types
                if not isinstance(named, GraphQLInputObjectType)
            ]
        ),
        "inputFields": _largest([len(named.fields) for named in types if isinstance(named, GraphQLInputObjectType)]),
        "args": _largest(
            [len(field.args) for field in output_fields] + [len(directive.args) for directive in schema.directives]
        ),
        "interfaces": _largest([len(getattr(named, "interfaces", None) or ()) for named in types]),
        "possibleTypes": _largest(
            [
                len(schema.get_possible_types(named))
                for named in types
                if isinstance(named, (GraphQLInterfaceType, GraphQLUnionType))
            ]
        ),
        "enumValues": _largest([len(named.values) for named in types if isinstance(named, GraphQLEnumType)]),
        "locations": _largest([len(directive.locations) for directive in schema.directives]),
    }


@lru_cache(maxsize=1)
def _standard_introspection() -> tuple[OperationDefinitionNode, dict[str, FragmentDefinitionNode]]:
    """Parse the fullest standard introspection query (what GraphiQL sends), once per process.

    Returns:
        Its operation and its fragments by name.
    """
    document = parse(
        get_introspection_query(
            descriptions=True,
            specified_by_url=True,
            directive_is_repeatable=True,
            schema_description=True,
            input_value_deprecation=True,
        ),
        no_location=True,
    )
    operation = next(node for node in document.definitions if isinstance(node, OperationDefinitionNode))
    fragments = {node.name.value: node for node in document.definitions if isinstance(node, FragmentDefinitionNode)}
    return operation, fragments


def _schema_shape(schema: GraphQLSchema) -> _SchemaShape:
    """Return (and remember) the introspection fan-outs and budget of ``schema``."""
    with _SHAPES_LOCK:
        known = _SHAPES.get(schema)
    if known is not None:
        return known
    fan_out = _introspection_fan_out(schema)
    unbudgeted = _SchemaShape(fan_out=fan_out, default_fan_out=fan_out["types"], budget=0)
    operation, fragments = _standard_introspection()
    standard = _Measurer(schema, fragments, list_length=1, shape=unbudgeted).selection_set(
        operation.selection_set, schema.query_type
    )
    shape = _SchemaShape(
        fan_out=fan_out,
        default_fan_out=unbudgeted.default_fan_out,
        budget=INTROSPECTION_BUDGET_FACTOR * standard.introspection,
    )
    with _SHAPES_LOCK:
        _SHAPES[schema] = shape
    return shape


def introspection_budget(schema: GraphQLSchema) -> int:
    """Return the largest introspection cost one operation may have on ``schema``.

    It is :data:`INTROSPECTION_BUDGET_FACTOR` times the cost of the standard introspection query,
    so GraphiQL and code generators always fit, on a schema of any size, while a selection that
    repeats or nests introspection lists beyond that does not.

    Args:
        schema: The executable schema.

    Returns:
        The budget to compare :attr:`OperationMeasure.introspection` with.
    """
    return _schema_shape(schema).budget


def measure_operation(
    schema: GraphQLSchema,
    operation: OperationDefinitionNode,
    fragments: Mapping[str, FragmentDefinitionNode],
    *,
    list_length: int,
) -> OperationMeasure:
    """Measure an operation's depth, complexity and introspection cost, fragments expanded.

    Call it on a document that has already passed validation, so every field exists. Each fragment
    is measured once however often it is spread, so the work is linear in the size of the document.

    Args:
        schema: The executable schema.
        operation: The operation about to run.
        fragments: The document's fragment definitions by name.
        list_length: The synthesized list length (the multiplier for list-typed fields).

    Returns:
        The operation's :class:`OperationMeasure`.
    """
    root = schema.get_root_type(operation.operation)
    if root is None:
        return OperationMeasure(depth=0, complexity=0)
    measurer = _Measurer(schema, fragments, list_length=max(list_length, 1), shape=_schema_shape(schema))
    return measurer.selection_set(operation.selection_set, root)


_NOTHING = OperationMeasure(depth=0, complexity=0)
"""The measure of an empty (or skipped) selection."""


class _Measurer:
    """Measures the selection sets of one document, remembering each fragment's measure.

    Every measure is *relative*: the depth below the selection set, and the costs for a list
    multiplier of 1. A parent scales a child's costs by its own list length, so a fragment's
    measure does not depend on where it is spread and can be computed once.

    Args:
        schema: The executable schema (resolves fragment type conditions).
        fragments: The document's fragment definitions by name.
        list_length: The synthesized list length (at least 1).
        shape: The schema's introspection fan-outs.
    """

    def __init__(
        self,
        schema: GraphQLSchema,
        fragments: Mapping[str, FragmentDefinitionNode],
        *,
        list_length: int,
        shape: _SchemaShape,
    ) -> None:
        self._schema = schema
        self._fragments = fragments
        self._list_length = list_length
        self._shape = shape
        self._measured: dict[str, OperationMeasure] = {}
        self._visiting: set[str] = set()

    def selection_set(self, selection_set: SelectionSetNode, parent: GraphQLNamedType | None) -> OperationMeasure:
        """Measure one selection set.

        Args:
            selection_set: The selections to measure.
            parent: The type the selections are made on.

        Returns:
            The depth reached below this selection set, and its costs for a list multiplier of 1.
        """
        depth = complexity = introspection = 0
        inside_introspection = parent is not None and parent.name.startswith("__")
        # Object and interface types carry fields; a union selects only through fragments.
        fields = getattr(parent, "fields", None) or {}
        for selection in selection_set.selections:
            if isinstance(selection, FieldNode):
                name = selection.name.value
                if name == "__typename":
                    continue
                field_def = fields.get(name)
                entering = False
                if field_def is None and parent is self._schema.query_type:
                    field_def = _META_FIELDS.get(name)
                    entering = field_def is not None
                child = _NOTHING
                is_list = False
                if field_def is not None:
                    is_list = is_list_type(get_nullable_type(field_def.type))
                    if selection.selection_set is not None:
                        child = self.selection_set(selection.selection_set, get_named_type(field_def.type))
                if inside_introspection or entering:
                    fan_out = self._shape.fan_out.get(name, self._shape.default_fan_out) if is_list else 1
                    introspection += 1 + fan_out * child.introspection
                    continue
                fan_out = self._list_length if is_list else 1
                complexity += 1 + fan_out * child.complexity
                depth = max(depth, 1 + child.depth)
                continue
            if isinstance(selection, InlineFragmentNode):
                condition = selection.type_condition
                target = self._schema.get_type(condition.name.value) if condition is not None else parent
                child = self.selection_set(selection.selection_set, target or parent)
            elif isinstance(selection, FragmentSpreadNode):
                child = self._fragment(selection.name.value, parent)
            else:
                continue
            depth = max(depth, child.depth)
            complexity += child.complexity
            introspection += child.introspection
        return OperationMeasure(depth=depth, complexity=complexity, introspection=introspection)

    def _fragment(self, name: str, parent: GraphQLNamedType | None) -> OperationMeasure:
        """Measure one named fragment, once.

        Args:
            name: The fragment's name.
            parent: The type the spread sits on (used when the type condition is unknown).

        Returns:
            The fragment's measure; nothing for an unknown fragment or one already being expanded
            (a cycle, which validation forbids).
        """
        known = self._measured.get(name)
        if known is not None:
            return known
        fragment = self._fragments.get(name)
        if fragment is None or name in self._visiting:
            return _NOTHING
        self._visiting.add(name)
        try:
            target = self._schema.get_type(fragment.type_condition.name.value)
            measured = self.selection_set(fragment.selection_set, target or parent)
        finally:
            self._visiting.discard(name)
        self._measured[name] = measured
        return measured


_META_FIELDS = {"__schema": SchemaMetaFieldDef, "__type": TypeMetaFieldDef}
"""The introspection entry points, which exist only on the query root type."""
