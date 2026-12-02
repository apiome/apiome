"""Check a GraphQL call against a GraphQL schema — SCT-8.2 (#7419). Pure.

In OpenAPI terms a GraphQL call is always the same operation: a ``POST`` of some JSON. Its contract
is the schema. An exchange with ``protocol: graphql`` (SCT-1.3) is an HTTP exchange whose request
carries a GraphQL document; this module lands it on the version's schema and checks it.

**Resolution** (:meth:`GraphqlChecker.resolve`) reads the document, the variables and the operation
name out of the request — a JSON body, an ``application/graphql`` body or the query parameters of a
``GET`` (:func:`app.pact_graphql.graphql_request_members`). Outcomes: ``matched``; ``no-document``
(the request carries no GraphQL document that can be read: a persisted query, a batch, a document
over :data:`MAX_TOKENS` tokens). ``no-schema`` is the caller's outcome for a version without a
GraphQL schema. Only ``matched`` is checked; the others are ``unchecked`` with their reason.

**The check** (:meth:`GraphqlChecker.check`) reports the ``graphql.*`` rule codes of
:mod:`app.contract_check_findings`:

* **the document** — it parses, ``operationName`` picks one operation, and it passes GraphQL's own
  validation rules (``graphql-core``), each mapped to a code; deprecated fields, arguments and enum
  values are warnings;
* **the variables** — each is coerced to the type the operation declares for it;
* **the response** — the envelope (``data``, ``errors``, ``extensions``), the shape of every error,
  and ``data`` against the **selection set**: exactly the selected response keys, each value fitting
  its field's type. A partial answer is fine: a ``null`` where the schema allows one, beside
  ``errors``. A ``null`` where it does not is a finding, errors or not.

Built-in scalars are judged by the JSON Schemas the contract suite's GraphQL adapter compiles
(:mod:`app.contract_suite_graphql`), so a recorded answer and a live one are held to the same types.
A custom scalar has no such schema: its values are an **unchecked** part, not a pass.

An answer whose selection reaches an interface or a union is read for the object types its
``__typename`` names — or, when that was not selected, for every type whose selected keys fit.

A call is reported with an operation-shaped reference (:class:`GraphqlRef`): ``method`` is ``QUERY``,
``MUTATION`` or ``SUBSCRIPTION``, ``path`` the first root field it calls and ``operationId`` that
field's schema coordinate (``Query.user``). SDL has no JSON Pointers, so a finding's spec pointer is
a path through the schema's parts: ``/types/Query/fields/user/args/id``.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple
from urllib.parse import parse_qs, urlsplit

from graphql import (
    BooleanValueNode,
    DocumentNode,
    FieldNode,
    FragmentDefinitionNode,
    FragmentSpreadNode,
    GraphQLError,
    GraphQLObjectType,
    GraphQLSchema,
    GraphQLSyntaxError,
    InlineFragmentNode,
    NoDeprecatedCustomRule,
    NonNullTypeNode,
    OperationDefinitionNode,
    SelectionSetNode,
    Undefined,
    VariableNode,
    get_named_type,
    is_abstract_type,
    is_enum_type,
    is_input_type,
    is_leaf_type,
    is_list_type,
    is_non_null_type,
    is_object_type,
    parse,
    specified_rules,
    type_from_ast,
    validate,
)
from graphql.execution.execute import get_field_def
from graphql.language import Visitor, visit
from graphql.utilities import coerce_input_value, value_from_ast_untyped
from graphql.validation import (
    FieldsOnCorrectTypeRule,
    KnownArgumentNamesRule,
    OverlappingFieldsCanBeMergedRule,
    ProvidedRequiredArgumentsRule,
    ValuesOfCorrectTypeRule,
    VariablesInAllowedPositionRule,
)

from .contract_check_findings import Finding, Unchecked, sort_findings
from .contract_check_message import CONSUMER, PROVIDER, _escape, _json_payload
from .contract_check_resolve import OUTCOME_MATCHED, OperationRef, Resolution
from .contract_exchange import PROTOCOL_GRAPHQL
from .contract_suite_graphql import _BUILTIN_SCALARS
from .graphql_parser import GraphQlParseError, build_graphql_schema
from .pact_graphql import graphql_request_members

__all__ = [
    "MAX_TOKENS",
    "NO_GRAPHQL_SCHEMA",
    "OUTCOME_NO_DOCUMENT",
    "OUTCOME_NO_SCHEMA",
    "GraphqlCheck",
    "GraphqlChecker",
    "GraphqlRef",
    "graphql_checker",
    "is_graphql_exchange",
]

#: The version has no GraphQL schema to check the call against.
OUTCOME_NO_SCHEMA = "no-schema"
#: Why, in one sentence.
NO_GRAPHQL_SCHEMA = (
    "This version has no GraphQL schema that can be read, so a GraphQL call cannot be checked against it."
)
#: The request carries no GraphQL document that can be read.
OUTCOME_NO_DOCUMENT = "no-document"

#: The most tokens a document may hold. GraphQL's validation is not linear in a document's size.
MAX_TOKENS = 15_000

#: The most pairs of same-named fields the field-merging rule may have to compare (its cost).
_MAX_MERGE_PAIRS = 1_000_000

#: The most findings of one kind a single response reports, so a long list stays readable.
_MAX_DATA_FINDINGS = 100

#: GraphQL validation rule → the code it is reported as; every other rule is ``document.invalid``.
_RULE_CODES = {
    FieldsOnCorrectTypeRule: "graphql.field.unknown",
    NoDeprecatedCustomRule: "graphql.field.deprecated",
    KnownArgumentNamesRule: "graphql.argument.unknown",
    ProvidedRequiredArgumentsRule: "graphql.argument.required",
    ValuesOfCorrectTypeRule: "graphql.argument.type",
    VariablesInAllowedPositionRule: "graphql.argument.type",
}

_ENVELOPE = ("data", "errors", "extensions")


def is_graphql_exchange(exchange: Mapping[str, Any]) -> bool:
    """Whether an exchange is a GraphQL call (``protocol: graphql``).

    Args:
        exchange: A normalized exchange.

    Returns:
        True for a GraphQL exchange.
    """
    return exchange.get("protocol") == PROTOCOL_GRAPHQL


@dataclass(frozen=True)
class GraphqlRef(OperationRef):
    """The root field a call lands on, shaped like an operation.

    ``method`` is the operation type (``query``), ``path`` the first root field the call selects
    (the root type's name when the schema has none of them), ``operation_id`` that field's schema
    coordinate and ``pointer`` its place in the schema.

    Attributes:
        fields: The coordinate of every root field of the schema the call selects.
        operation_name: The operation's name in the document, when it has one.
    """

    fields: Tuple[str, ...] = ()
    operation_name: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """The JSON form used in reports.

        Returns:
            The operation form (``operationId``, ``method``, ``path``, ``pointer``) plus
            ``protocol: "graphql"``, ``fields`` and ``operationName``.
        """
        return {
            **super().to_dict(),
            "protocol": PROTOCOL_GRAPHQL,
            "fields": list(self.fields),
            "operationName": self.operation_name,
        }


@dataclass
class GraphqlCheck:
    """The check of one GraphQL call.

    Attributes:
        mode: ``provider`` or ``consumer`` (how the response was read).
        findings: What does not fit, in deterministic order.
        unchecked: The parts that could not be checked.
        checked: The parts that were (``document``, ``variables``, ``response``, ``data``).
    """

    mode: str = PROVIDER
    findings: List[Finding] = field(default_factory=list)
    unchecked: List[Unchecked] = field(default_factory=list)
    checked: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Call:
    """What a request carries, and where each part of it is in the exchange.

    Attributes:
        query: The document's text.
        variables: The variables as sent (any JSON value, or ``None``).
        operation_name: The ``operationName`` as sent.
        query_at: JSON Pointer of the document.
        variables_at: JSON Pointer of the variables.
        variables_inside: Whether ``variables_at`` can be extended into the variables.
        name_at: JSON Pointer of the operation name.
    """

    query: str
    variables: Any
    operation_name: Any
    query_at: str
    variables_at: str
    variables_inside: bool
    name_at: str


def _read_call(request: Mapping[str, Any]) -> Tuple[Optional[_Call], str]:
    """Read the GraphQL call out of a request.

    Args:
        request: The exchange's request.

    Returns:
        ``(call, "")``, or ``(None, why it carries none)``.
    """
    body = request.get("body") if isinstance(request.get("body"), Mapping) else {}
    form = next((key for key in ("json", "text", "base64") if key in body), None)
    readable, value = _json_payload(body) if form is not None else (False, None)
    if not readable and form == "text":
        value = body["text"]  # an application/graphql body
    pairs = request.get("query")
    if pairs is None:
        split = parse_qs(urlsplit(str(request.get("url") or "")).query, keep_blank_values=True)
        pairs = [{"name": name, "value": item} for name, items in split.items() for item in items]
    query: Dict[str, List[str]] = {}
    for pair in pairs:
        query.setdefault(str(pair.get("name")), []).append(str(pair.get("value")))
    method = str(request.get("method") or "POST").upper()
    media = str(body.get("contentType") or "").split(";", 1)[0].strip()
    members = graphql_request_members(method, value, media, query)
    if members is None or not members[0].strip():
        if isinstance(value, list):
            return None, "The request is a batch of GraphQL calls; check each call as its own exchange."
        return None, "The request carries no GraphQL document (a persisted query names one by its hash only)."
    if isinstance(value, dict) and isinstance(value.get("query"), str):
        base = f"/request/body/{form}"
        inside = form == "json"
        at = [f"{base}/{key}" if inside and key in value else base for key in ("query", "variables", "operationName")]
        return _Call(*members, at[0], at[1], inside, at[2]), ""
    if isinstance(value, str) and members[0] == value:
        return _Call(*members, "/request/body/text", "/request/body/text", False, "/request/body/text"), ""

    def parameter(name: str) -> str:
        """Where a query parameter is in the exchange."""
        for position, pair in enumerate(request.get("query") or []):
            if pair.get("name") == name:
                return f"/request/query/{position}/value"
        return "/request/query" if "query" in request else "/request/url"

    text, variables, name = members
    if isinstance(variables, str):
        readable, parsed = _json_payload({"text": variables})
        variables = parsed if readable else variables
    return _Call(
        text, variables, name, parameter("query"), parameter("variables"), False, parameter("operationName")
    ), ""


def _field_pointer(type_name: str, field_name: Optional[str] = None, argument: Optional[str] = None) -> str:
    """The spec pointer of a type, a field or an argument (``/types/Query/fields/user/args/id``)."""
    pointer = f"/types/{_escape(type_name)}"
    if field_name is not None:
        pointer += f"/fields/{_escape(field_name)}"
    if argument is not None:
        pointer += f"/args/{_escape(argument)}"
    return pointer


def _site(context: Any) -> str:
    """The spec pointer of what a validation rule is looking at, as far as the schema has it."""
    parent = context.get_parent_type()
    if parent is None:
        return ""
    definition = context.get_field_def()
    name = next((key for key, item in getattr(parent, "fields", {}).items() if item is definition), None)
    if definition is None or name is None:
        return _field_pointer(parent.name)
    argument = context.get_argument()
    known = next((key for key, item in definition.args.items() if item is argument), None)
    return _field_pointer(parent.name, name, known if argument is not None else None)


def _at_line(error: GraphQLError) -> str:
    """Where in the document an error is: `` (line 3, column 5)``."""
    if not error.locations:
        return ""
    return f" (line {error.locations[0].line}, column {error.locations[0].column})"


class _RecordingContext:
    """The validation context as one rule sees it: every error is noted with that rule's code.

    Rules report through their context, some of them without going through ``self.report_error``,
    so the context is the one place that sees every error.
    """

    def __init__(self, context: Any, code: str, problems: List[Tuple[str, str, str]]) -> None:
        self._context = context
        self._code = code
        self._problems = problems

    def __getattr__(self, name: str) -> Any:
        """Everything else is the real context's."""
        return getattr(self._context, name)

    def report_error(self, error: GraphQLError) -> None:
        """Note an error with the rule's code and what the rule was looking at, then report it."""
        self._problems.append((self._code, f"{error.message}{_at_line(error)}", _site(self._context)))
        self._context.report_error(error)


class _FieldNames(Visitor):
    """Counts the response names of a document's fields, to bound the field-merging rule."""

    def __init__(self) -> None:
        super().__init__()
        self.names: Counter[str] = Counter()

    def enter_field(self, node: FieldNode, *_: Any) -> None:
        """Count one field."""
        self.names[(node.alias or node.name).value] += 1


@dataclass(frozen=True)
class _Document:
    """A parsed document and what validating it against the schema found.

    Attributes:
        ast: The document, or ``None`` when it does not parse.
        syntax: Why it does not parse.
        problems: ``(code, message, spec pointer)`` per validation error.
        merge_skipped: Whether the field-merging rule was left out for its cost.
        too_large: Whether the document has too many tokens, or is nested too deeply, to be read.
    """

    ast: Optional[DocumentNode] = None
    syntax: Optional[str] = None
    problems: Tuple[Tuple[str, str, str], ...] = ()
    merge_skipped: bool = False
    too_large: bool = False

    def operations(self) -> List[OperationDefinitionNode]:
        """The operations the document defines, in order."""
        definitions = self.ast.definitions if self.ast is not None else ()
        return [node for node in definitions if isinstance(node, OperationDefinitionNode)]

    def fragments(self) -> Dict[str, FragmentDefinitionNode]:
        """The fragments the document defines, by name."""
        definitions = self.ast.definitions if self.ast is not None else ()
        return {node.name.value: node for node in definitions if isinstance(node, FragmentDefinitionNode)}


class GraphqlChecker:
    """Resolves and checks GraphQL calls against one schema.

    Build it once per schema and check any number of calls: a document that repeats is parsed and
    validated once.
    """

    def __init__(self, schema: GraphQLSchema) -> None:
        """Prepare a schema.

        Args:
            schema: The built, valid schema.
        """
        self.schema = schema
        self._documents: Dict[str, _Document] = {}

    def root_fields(self) -> List[GraphqlRef]:
        """Every root field of the schema, for coverage: queries, mutations, then subscriptions.

        Returns:
            One reference per root field, in schema order.
        """
        refs: List[GraphqlRef] = []
        roots = (
            ("query", self.schema.query_type),
            ("mutation", self.schema.mutation_type),
            ("subscription", self.schema.subscription_type),
        )
        for kind, root in roots:
            for name in root.fields if root is not None else ():
                refs.append(self._ref(kind, root, [name], None))
        return refs

    def _ref(
        self, kind: str, root: Optional[GraphQLObjectType], names: Sequence[str], name: Optional[str]
    ) -> GraphqlRef:
        """The reference of a call to some root fields.

        Args:
            kind: ``query``, ``mutation`` or ``subscription``.
            root: The schema's root type for it, or ``None``.
            names: The root fields selected, in order.
            name: The operation's name.

        Returns:
            The reference; only fields the schema declares are listed.
        """
        known = [item for item in names if root is not None and item in root.fields]
        type_name = root.name if root is not None else kind.capitalize()
        coordinates = tuple(f"{type_name}.{item}" for item in known)
        return GraphqlRef(
            method=kind,
            path=known[0] if known else type_name,
            pointer=_field_pointer(type_name, known[0] if known else None),
            operation_id=coordinates[0] if coordinates else None,
            fields=coordinates,
            operation_name=name,
        )

    # -----------------------------------------------------------------------------------------
    # The document
    # -----------------------------------------------------------------------------------------

    def document(self, text: str) -> _Document:
        """Parse and validate a document, once per text.

        Args:
            text: The document.

        Returns:
            The parsed document with its problems.
        """
        if text not in self._documents:
            self._documents[text] = self._validated(text)
        return self._documents[text]

    def _validated(self, text: str) -> _Document:
        """Parse and validate a document (see :meth:`document`)."""
        try:
            ast = parse(text, max_tokens=MAX_TOKENS)
        except GraphQLSyntaxError as exc:
            if "Parsing aborted" in exc.message:
                return _Document(too_large=True)
            return _Document(syntax=f"{exc.message.removeprefix('Syntax Error: ')}{_at_line(exc)}")
        except RecursionError:
            return _Document(too_large=True)
        problems: List[Tuple[str, str, str]] = []

        def recorded(rule: Any) -> Any:
            """The rule, its errors noted with the rule's code."""
            code = _RULE_CODES.get(rule, "graphql.document.invalid")

            class Recorded(rule):  # type: ignore[misc,valid-type]
                """The rule, reporting through a :class:`_RecordingContext`."""

                def __init__(self, context: Any) -> None:
                    super().__init__(_RecordingContext(context, code, problems))

            return Recorded

        try:
            names = _FieldNames()
            visit(ast, names)
            merge_skipped = sum(count * count for count in names.names.values()) > _MAX_MERGE_PAIRS
            rules = [
                recorded(rule)
                for rule in (*specified_rules, NoDeprecatedCustomRule)
                if not (merge_skipped and rule is OverlappingFieldsCanBeMergedRule)
            ]
            validate(self.schema, ast, rules)
        except RecursionError:
            return _Document(too_large=True)
        return _Document(ast=ast, problems=tuple(problems), merge_skipped=merge_skipped)

    @staticmethod
    def _choose(document: _Document, wanted: Any) -> Tuple[Optional[OperationDefinitionNode], str]:
        """The operation a server would run.

        Args:
            document: The parsed document.
            wanted: The ``operationName`` as sent.

        Returns:
            ``(operation, "")``, or ``(None, why none is run)``.
        """
        operations = document.operations()
        if not operations:
            return None, "the document defines no operation"
        if wanted is None or wanted == "":
            if len(operations) == 1:
                return operations[0], ""
            return None, f"the document defines {len(operations)} operations and `operationName` picks none"
        chosen = next((node for node in operations if node.name is not None and node.name.value == wanted), None)
        return (chosen, "") if chosen else (None, f"`operationName` {wanted!r} names no operation of the document")

    # -----------------------------------------------------------------------------------------
    # Resolution and check
    # -----------------------------------------------------------------------------------------

    def resolve(self, exchange: Mapping[str, Any]) -> Resolution:
        """Land one GraphQL exchange on the root field it calls.

        Args:
            exchange: A normalized ``protocol: graphql`` exchange.

        Returns:
            ``matched`` with a :class:`GraphqlRef` — also for a document that does not parse or fit,
            which the check then says — or ``no-document`` with the reason.
        """
        call, why = _read_call(exchange.get("request") or {})
        if call is None:
            return Resolution(OUTCOME_NO_DOCUMENT, why)
        document = self.document(call.query)
        if document.too_large:
            return Resolution(
                OUTCOME_NO_DOCUMENT,
                f"The GraphQL document is too large or nested too deeply to check (at most {MAX_TOKENS:,} tokens).",
            )
        operation, _ = self._choose(document, call.operation_name)
        operation = operation or next(iter(document.operations()), None)
        if operation is None:
            ref = self._ref("query", self.schema.query_type, [], None)
            return Resolution(OUTCOME_MATCHED, "The GraphQL document names no operation.", operation=ref)
        root = self.schema.get_root_type(operation.operation)
        names: List[str] = []
        if root is not None:
            selected = _Selections(self.schema, document.fragments(), {}).collect(root, [operation.selection_set])
            names = list(dict.fromkeys(node.name.value for item in selected.values() for node in item.nodes))
        ref = self._ref(
            operation.operation.value, root, names, operation.name.value if operation.name is not None else None
        )
        what = ", ".join(ref.fields) or f"no field of {ref.path}"
        return Resolution(OUTCOME_MATCHED, f"The {ref.method} calls {what}.", operation=ref)

    def check(self, exchange: Mapping[str, Any], resolution: Resolution, *, mode: str = PROVIDER) -> GraphqlCheck:
        """Check one call against the schema.

        Args:
            exchange: A normalized ``protocol: graphql`` exchange.
            resolution: Its resolution, from :meth:`resolve`.
            mode: ``provider`` (every selected field must be in ``data``) or ``consumer`` (only what
                ``data`` carries is checked).

        Returns:
            The check. An unresolved call is unchecked.

        Raises:
            ValueError: When ``mode`` is neither ``provider`` nor ``consumer``.
        """
        if mode not in (PROVIDER, CONSUMER):
            raise ValueError(f"mode must be one of {PROVIDER}, {CONSUMER}, not {mode!r}")
        call, why = _read_call(exchange.get("request") or {})
        if not resolution.resolved or call is None:
            return GraphqlCheck(mode=mode, unchecked=[Unchecked("document", "/request", resolution.reason or why)])
        return _Run(self, exchange, call, mode).run()


def graphql_checker(sdl: Optional[str]) -> Optional[GraphqlChecker]:
    """A checker for a version's SDL.

    Args:
        sdl: The GraphQL schema, or ``None``.

    Returns:
        The checker, or ``None`` when there is no schema or it does not build.
    """
    if not sdl:
        return None
    try:
        return GraphqlChecker(build_graphql_schema(sdl))
    except GraphQlParseError:
        return None


@dataclass
class _Selected:
    """One response key of a selection.

    Attributes:
        nodes: The field nodes merged under the key.
        certain: Whether at least one of them is selected for sure (``False`` when every one hangs
            on an ``@skip`` / ``@include`` whose condition is not known).
    """

    nodes: List[FieldNode] = field(default_factory=list)
    certain: bool = False


class _Selections:
    """Collects the fields a selection yields on an object type (GraphQL's CollectFields)."""

    def __init__(
        self, schema: GraphQLSchema, fragments: Mapping[str, FragmentDefinitionNode], variables: Mapping[str, Any]
    ) -> None:
        """Bind the document's fragments and the variable values conditions read.

        Args:
            schema: The schema.
            fragments: The document's fragments by name.
            variables: The variable values, defaults filled in.
        """
        self.schema = schema
        self.fragments = fragments
        self.variables = variables
        self._collected: Dict[Tuple[str, Tuple[int, ...]], Dict[str, _Selected]] = {}

    def _included(self, node: Any) -> Optional[bool]:
        """Whether ``@skip`` / ``@include`` keep a selection; ``None`` when a condition is not known."""
        known: Optional[bool] = True
        for directive in node.directives or ():
            if directive.name.value not in ("skip", "include"):
                continue
            argument = next((item.value for item in directive.arguments if item.name.value == "if"), None)
            if isinstance(argument, BooleanValueNode):
                value: Any = argument.value
            else:
                value = self.variables.get(argument.name.value) if isinstance(argument, VariableNode) else None
            if not isinstance(value, bool):
                known = None
            elif value == (directive.name.value == "skip"):
                return False
        return known

    def _applies(self, condition: Any, type_: GraphQLObjectType) -> bool:
        """Whether a fragment with this type condition applies to an object type."""
        if condition is None:
            return True
        target = type_from_ast(self.schema, condition)
        return target is type_ or bool(is_abstract_type(target) and self.schema.is_sub_type(target, type_))

    def collect(self, type_: GraphQLObjectType, sets: Sequence[SelectionSetNode]) -> Dict[str, _Selected]:
        """The response keys a selection yields on an object type, worked out once per selection.

        Args:
            type_: The object type.
            sets: The selection sets merged at this position.

        Returns:
            Response key → what was selected under it, in document order.
        """
        cached = (type_.name, tuple(id(item) for item in sets))
        if cached in self._collected:
            return self._collected[cached]
        found: Dict[str, _Selected] = {}
        self._collected[cached] = found
        seen: Set[Tuple[str, bool]] = set()

        def walk(selection_set: SelectionSetNode, certain: bool) -> None:
            for node in selection_set.selections:
                included = self._included(node)
                if included is False:
                    continue
                sure = certain and included is True
                if isinstance(node, FieldNode):
                    selected = found.setdefault((node.alias or node.name).value, _Selected())
                    selected.nodes.append(node)
                    selected.certain = selected.certain or sure
                elif isinstance(node, InlineFragmentNode):
                    if self._applies(node.type_condition, type_):
                        walk(node.selection_set, sure)
                elif isinstance(node, FragmentSpreadNode):
                    name = node.name.value
                    fragment = self.fragments.get(name)
                    # A fragment read for sure once adds nothing the second time; one read behind
                    # an unknown condition may still be read for sure later.
                    if fragment is None or (name, True) in seen or (name, sure) in seen:
                        continue
                    seen.add((name, sure))
                    if self._applies(fragment.type_condition, type_):
                        walk(fragment.selection_set, sure)

        for selection_set in sets:
            walk(selection_set, True)
        return found


#: One reading of a value: the type it should have and the field nodes that selected it. Several
#: readings are kept where the runtime type of an interface or a union is not known.
_Reading = Tuple[Any, Tuple[FieldNode, ...], str]


class _Run:
    """The check of one call: document, operation, variables, response."""

    def __init__(self, checker: GraphqlChecker, exchange: Mapping[str, Any], call: _Call, mode: str) -> None:
        """Bind a call to the schema.

        Args:
            checker: The schema's checker.
            exchange: The exchange.
            call: What its request carries.
            mode: The reading of the response.
        """
        self.schema = checker.schema
        self.checker = checker
        self.exchange = exchange
        self.call = call
        self.mode = mode
        self.findings: List[Finding] = []
        self.data_findings = 0
        self.unchecked: List[Unchecked] = []
        self.checked: List[str] = []
        self.custom_scalars: Dict[str, str] = {}
        self.document = checker.document(call.query)

    def add(self, code: str, message: str, where: str, spec: str, *, expected: Any = None, actual: Any = None) -> None:
        """Record a finding (see :meth:`Finding.of`)."""
        self.findings.append(
            Finding.of(code, message, exchange_pointer=where, spec_pointer=spec, expected=expected, actual=actual)
        )

    def run(self) -> GraphqlCheck:
        """Run every check of the call.

        Returns:
            The check.
        """
        operation = self.check_document()
        variables = self.check_variables(operation) if operation is not None else {}
        self.check_response(operation, variables)
        for name, where in sorted(self.custom_scalars.items()):
            reason = f"values of the custom scalar '{name}' were not checked: the schema does not say what they hold"
            self.unchecked.append(Unchecked("data", where, reason, _field_pointer(name)))
        return GraphqlCheck(
            mode=self.mode,
            findings=sort_findings(self.findings),
            unchecked=sorted(self.unchecked, key=lambda item: (item.exchange_pointer, item.part, item.reason)),
            checked=self.checked,
        )

    # -----------------------------------------------------------------------------------------
    # The request
    # -----------------------------------------------------------------------------------------

    def check_document(self) -> Optional[OperationDefinitionNode]:
        """Report why the document does not parse, pick an operation or fit the schema.

        Returns:
            The operation a server would run, or ``None`` when it would run none.
        """
        self.checked.append("document")
        where = self.call.query_at
        if self.document.syntax is not None:
            self.add("graphql.document.syntax", f"the document is not GraphQL: {self.document.syntax}", where, "")
            return None
        for code, message, spec in self.document.problems:
            self.add(code, message, where, spec)
        if self.document.merge_skipped:
            reason = "the document repeats too many fields to check whether they can be merged"
            self.unchecked.append(Unchecked("document", where, reason))
        operation, why = self.checker._choose(self.document, self.call.operation_name)
        if operation is None:
            self.add("graphql.document.operation", why, self.call.name_at, "", actual=self.call.operation_name)
            return None
        if self.schema.get_root_type(operation.operation) is None:
            kind = operation.operation.value
            self.add("graphql.document.operation", f"the schema declares no {kind} operations", where, "")
            return None
        return operation

    def check_variables(self, operation: OperationDefinitionNode) -> Dict[str, Any]:
        """Check the variables against the types the operation declares for them.

        Args:
            operation: The operation.

        Returns:
            The values ``@skip`` / ``@include`` read: what was sent, else the declared default.
        """
        sent, where = self.call.variables, self.call.variables_at
        if sent is None:
            sent = {}
        if not isinstance(sent, dict):
            self.add("graphql.variable.type", "the variables are not a JSON object", where, "", expected="object")
            return {}
        if sent or operation.variable_definitions:
            self.checked.append("variables")
        values: Dict[str, Any] = {}
        for definition in operation.variable_definitions or ():
            name = definition.variable.name.value
            at = f"{where}/{_escape(name)}" if self.call.variables_inside and name in sent else where
            type_ = type_from_ast(self.schema, definition.type)
            if name not in sent:
                if definition.default_value is not None:
                    values[name] = value_from_ast_untyped(definition.default_value)
                elif isinstance(definition.type, NonNullTypeNode):
                    message = f"variable '${name}' of type '{type_ or 'unknown'}' is required and was not sent"
                    self.add("graphql.variable.type", message, where, self._input_pointer(type_))
                elif name not in values:
                    values[name] = None
                continue
            values[name] = sent[name]
            if type_ is None or not is_input_type(type_):
                continue  # an unknown or output type: the document's own finding
            self._check_variable(name, sent[name], type_, at)
        declared = {item.variable.name.value for item in operation.variable_definitions or ()}
        for name in sent:
            if name not in declared:
                at = f"{where}/{_escape(name)}" if self.call.variables_inside else where
                message = f"variable '{name}' was sent, and the operation declares no '${name}'"
                self.add("graphql.variable.undeclared", message, at, "")
        return values

    @staticmethod
    def _input_pointer(type_: Any) -> str:
        """The spec pointer of an input type (empty when it is unknown)."""
        return _field_pointer(get_named_type(type_).name) if type_ is not None else ""

    def _check_variable(self, name: str, value: Any, type_: Any, where: str) -> None:
        """Coerce one variable's value to its declared type, reporting each place that does not fit."""

        def report(path: List[Any], invalid: Any, error: GraphQLError) -> None:
            inner = "".join(f"/{_escape(token)}" for token in path)
            at = f" at {inner}" if inner else ""
            self.add(
                "graphql.variable.type",
                f"variable '${name}'{at} does not fit '{type_}': {error.message}",
                f"{where}{inner}" if self.call.variables_inside else where,
                self._input_pointer(type_),
                expected=str(type_),
                actual=None if invalid is Undefined else invalid,
            )

        coerce_input_value(value, type_, report)

    # -----------------------------------------------------------------------------------------
    # The response
    # -----------------------------------------------------------------------------------------

    def check_response(self, operation: Optional[OperationDefinitionNode], variables: Mapping[str, Any]) -> None:
        """Check the response's envelope, its errors and its data.

        Args:
            operation: The operation it answers, or ``None`` when no server would run one.
            variables: The variable values.
        """
        response = self.exchange.get("response")
        if not isinstance(response, Mapping):
            return
        body = response.get("body")
        if not isinstance(body, Mapping):
            self.unchecked.append(Unchecked("response", "/response", "the response has no body"))
            return
        form = next(key for key in ("json", "text", "base64") if key in body)
        where = f"/response/body/{form}"
        readable, answer = _json_payload(body)
        if not readable:
            self.unchecked.append(
                Unchecked("response", where, "the response's body is not JSON, so it was not checked")
            )
            return
        self.checked.append("response")
        if not isinstance(answer, dict):
            self.add("graphql.response.shape", "a GraphQL response is a JSON object", where, "", expected="object")
            return
        inside = form == "json"
        self._check_envelope(answer, where, inside)
        if "data" not in answer:
            return
        if operation is None:
            reason = "the data was not checked: the document picks no operation to read it against"
            self.unchecked.append(Unchecked("data", where, reason))
            return
        self.checked.append("data")
        at = f"{where}/data" if inside else where
        root = self.schema.get_root_type(operation.operation)
        assert root is not None  # check_document picks no operation without one
        if answer["data"] is None:
            if not answer.get("errors"):
                message = "`data` is null and no `errors` say why"
                self.add("graphql.data.null", message, at, _field_pointer(root.name))
            return
        selections = _Selections(self.schema, self.document.fragments(), variables)
        self._check_object(answer["data"], [(root, [operation.selection_set])], at, "", inside, selections)

    def _check_envelope(self, answer: Mapping[str, Any], where: str, inside: bool) -> None:
        """Check the response's own members and the shape of its errors."""

        def at(*tokens: Any) -> str:
            return where + "".join(f"/{_escape(token)}" for token in tokens) if inside else where

        for name in answer:
            if name not in _ENVELOPE:
                message = f"a GraphQL response has no '{name}'; it holds `data`, `errors` and `extensions`"
                self.add("graphql.response.shape", message, at(name), "", actual=name)
        if "data" not in answer and "errors" not in answer:
            self.add("graphql.response.shape", "the response has neither `data` nor `errors`", where, "")
        if "errors" not in answer:
            return
        errors = answer["errors"]
        if not isinstance(errors, list) or not errors:
            self.add("graphql.errors.shape", "`errors` must be a list with at least one error", at("errors"), "")
            return
        for position, error in enumerate(errors[:_MAX_DATA_FINDINGS]):
            for token, message in _error_problems(error):
                inner = ("errors", position) if token is None else ("errors", position, token)
                self.add("graphql.errors.shape", f"error {position + 1}: {message}", at(*inner), "")

    def _data(self, code: str, message: str, where: str, spec: str, **shown: Any) -> None:
        """Record a finding about ``data``, up to :data:`_MAX_DATA_FINDINGS`."""
        self.data_findings += 1
        if self.data_findings <= _MAX_DATA_FINDINGS:
            self.add(code, message, where, spec, **shown)

    def _check_object(
        self,
        value: Any,
        parents: Sequence[Tuple[Any, Sequence[SelectionSetNode]]],
        where: str,
        path: str,
        inside: bool,
        selections: _Selections,
    ) -> None:
        """Check an object of the answer against the selection that produced it.

        Args:
            value: The value.
            parents: The types it may have, each with the selection sets that apply to it. More than
                one when an outer interface's or union's runtime type is not known.
            where: JSON Pointer of the value in the exchange.
            path: JSON Pointer of the value inside ``data``, for messages.
            inside: Whether ``where`` can be extended.
            selections: Collects selections.
        """
        named = f"data{path}"
        if not isinstance(value, dict):
            spec = _field_pointer(parents[0][0].name)
            message = f"{named} must be an object of type '{parents[0][0].name}'"
            self._data("graphql.data.type", message, where, spec, expected="object", actual=value)
            return
        candidates = self._candidates(value, parents, where, path, inside, selections)
        chosen_type, chosen = candidates[0]
        for key, selected in chosen.items():
            if key not in value and selected.certain and self.mode == PROVIDER:
                field_name = selected.nodes[0].name.value
                message = f"{named} leaves out '{key}', which the document selects on '{chosen_type.name}'"
                self._data("graphql.data.missing", message, where, _field_pointer(chosen_type.name, field_name))
        for key, item in value.items():
            at = f"{where}/{_escape(key)}" if inside else where
            readings: Dict[Tuple[str, Tuple[int, ...]], _Reading] = {}
            declared = False
            for type_, fields in candidates:
                if key not in fields:
                    continue
                declared = True
                nodes = tuple(fields[key].nodes)
                definition = get_field_def(self.schema, type_, nodes[0])
                if definition is None:
                    continue  # an unknown field: the document's own finding
                spec = _field_pointer(type_.name, nodes[0].name.value)
                reading = (definition.type, nodes, spec)
                readings.setdefault((str(definition.type), tuple(id(node) for node in nodes)), reading)
            if not declared:
                message = f"{named} carries '{key}', which the document does not select"
                self._data("graphql.data.undeclared", message, at, _field_pointer(chosen_type.name), actual=key)
            elif readings:
                self._check_value(item, list(readings.values()), at, f"{path}/{_escape(key)}", inside, selections)

    def _candidates(
        self,
        value: Mapping[str, Any],
        parents: Sequence[Tuple[Any, Sequence[SelectionSetNode]]],
        where: str,
        path: str,
        inside: bool,
        selections: _Selections,
    ) -> List[Tuple[GraphQLObjectType, Dict[str, _Selected]]]:
        """The object types a value may be, each with its selected keys; the best fits only.

        Args:
            value: The value.
            parents: The declared types with their selection sets (see :meth:`_check_object`).
            where: JSON Pointer of the value in the exchange.
            path: JSON Pointer of the value inside ``data``.
            inside: Whether ``where`` can be extended.
            selections: Collects selections.

        Returns:
            At least one candidate: those the value's ``__typename`` names, then those whose
            selected keys differ least from the value's.
        """
        possible: List[Tuple[GraphQLObjectType, Dict[str, _Selected]]] = []
        for declared, sets in parents:
            types = (
                [declared]
                if is_object_type(declared)
                else sorted(self.schema.get_possible_types(declared), key=lambda item: item.name)
            )
            possible.extend((type_, selections.collect(type_, sets)) for type_ in types)
        # `__typename` may be selected under an alias; any key every reading maps to it will do.
        for key, item in value.items():
            if not all(key in keys and keys[key].nodes[0].name.value == "__typename" for _, keys in possible):
                continue
            exact = [entry for entry in possible if entry[0].name == item]
            if exact:
                return exact
            names = sorted({type_.name for type_, _ in possible})
            message = f"data{path}/{_escape(key)} is {item!r}, which is no type this value can have"
            at = f"{where}/{_escape(key)}" if inside else where
            self._data(
                "graphql.data.type", message, at, _field_pointer(parents[0][0].name), expected=names, actual=item
            )
            break

        def misfit(entry: Tuple[GraphQLObjectType, Dict[str, _Selected]]) -> int:
            keys = entry[1]
            extra = sum(1 for key in value if key not in keys)
            if self.mode == CONSUMER:
                return extra
            return extra + sum(1 for key, selected in keys.items() if selected.certain and key not in value)

        scores = [misfit(entry) for entry in possible]
        return [entry for entry, score in zip(possible, scores) if score == min(scores)]

    def _check_value(
        self, value: Any, readings: Sequence[_Reading], where: str, path: str, inside: bool, selections: _Selections
    ) -> None:
        """Check one value against its field's type.

        GraphQL only lets fields share a response key when their types have one shape, so every
        reading has the same list, null and leaf structure; they differ in the objects below.

        Args:
            value: The value.
            readings: The field's possible readings.
            where: JSON Pointer of the value in the exchange.
            path: JSON Pointer of the value inside ``data``.
            inside: Whether ``where`` can be extended.
            selections: Collects selections.
        """
        type_, nodes, spec = readings[0]
        if value is None:
            if all(is_non_null_type(reading[0]) for reading in readings):
                message = f"data{path} is null, and its type '{type_}' does not allow null"
                self._data("graphql.data.null", message, where, spec, expected=str(type_))
            return
        bare = [(getattr(item, "of_type", item) if is_non_null_type(item) else item, n, s) for item, n, s in readings]
        type_ = bare[0][0]
        if is_list_type(type_):
            if not isinstance(value, list):
                message = f"data{path} must be a list ('{type_}')"
                self._data("graphql.data.type", message, where, spec, expected=str(type_), actual=value)
                return
            items = [(item.of_type, n, s) for item, n, s in bare if is_list_type(item)]
            for position, item in enumerate(value):
                at = f"{where}/{position}" if inside else where
                self._check_value(item, items, at, f"{path}/{position}", inside, selections)
            return
        if is_leaf_type(type_):
            self._check_leaf(value, type_, where, path, spec)
            return
        parents = [
            (item, [node.selection_set for node in n if node.selection_set is not None])
            for item, n, _ in bare
            if not is_leaf_type(item) and not is_list_type(item)
        ]
        if any(sets for _, sets in parents):  # else the document selects nothing here: its own finding
            self._check_object(value, parents, where, path, inside, selections)

    def _check_leaf(self, value: Any, type_: Any, where: str, path: str, spec: str) -> None:
        """Check a scalar or enum value."""
        if is_enum_type(type_):
            if not isinstance(value, str) or value not in type_.values:
                message = f"data{path} is no value of the enum '{type_.name}'"
                self._data("graphql.data.type", message, where, spec, expected=sorted(type_.values), actual=value)
            return
        schema = _BUILTIN_SCALARS.get(type_.name)
        if schema is None:
            self.custom_scalars.setdefault(type_.name, where)
        elif not _fits_scalar(value, schema):
            message = f"data{path} does not fit the scalar '{type_.name}'"
            self._data("graphql.data.type", message, where, spec, expected=type_.name, actual=value)


def _fits_scalar(value: Any, schema: Mapping[str, Any]) -> bool:
    """Whether a JSON value fits a built-in scalar's schema (``type``, ``minimum``, ``maximum``).

    Args:
        value: The value.
        schema: The scalar's JSON Schema, from the contract suite's GraphQL adapter.

    Returns:
        True when it fits. ``3.0`` is an integer, as in JSON Schema; ``true`` is no number.
    """
    kind = schema["type"]
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if kind == "integer" and isinstance(value, float) and not value.is_integer():
        return False
    return schema.get("minimum", value) <= value <= schema.get("maximum", value)


def _error_problems(error: Any) -> List[Tuple[Optional[str], str]]:
    """What is wrong with one entry of ``errors``, by the GraphQL specification.

    Args:
        error: The entry.

    Returns:
        ``(member, problem)`` pairs; the member is ``None`` for the entry itself.
    """
    if not isinstance(error, dict):
        return [(None, "an error is an object")]
    problems: List[Tuple[Optional[str], str]] = []
    if not isinstance(error.get("message"), str):
        problems.append(("message" if "message" in error else None, "an error needs a `message` text"))
    locations = error.get("locations")
    if "locations" in error and not (isinstance(locations, list) and locations and all(map(_is_location, locations))):
        problems.append(("locations", "`locations` is a list of {line, column}, both from 1"))
    path = error.get("path")
    if "path" in error and not (
        isinstance(path, list) and all(isinstance(item, (str, int)) and not isinstance(item, bool) for item in path)
    ):
        problems.append(("path", "`path` is a list of response keys and list positions"))
    if "extensions" in error and not isinstance(error["extensions"], dict):
        problems.append(("extensions", "`extensions` is an object"))
    return problems


def _is_location(value: Any) -> bool:
    """Whether a value is an error location: ``{line, column}``, both positive integers."""
    return isinstance(value, dict) and all(
        isinstance(value.get(key), int) and not isinstance(value.get(key), bool) and value[key] > 0
        for key in ("line", "column")
    )
