"""GraphQL mock transport on the hosted HTTP listener (#5729, XPC-1.1).

A published GraphQL version with its mock on answers at ``/{tenant}/{project}/{version}/graphql``,
beside its REST-style routes on the same listener:

* ``GET`` with no ``query`` parameter serves the GraphiQL landing page, which introspects the
  schema through the same URL;
* ``GET`` with ``?query=…`` (and optional ``variables`` / ``operationName``) runs a query;
* ``POST`` with a JSON body ``{"query", "variables", "operationName"}`` runs any operation.

One request goes through these steps in order. A step that fails answers with a GraphQL
``errors[]`` document (HTTP 200), never a bare 5xx:

1. parse and validate the document (``graphql-core`` handles fragments, variables, aliases,
   ``@include`` / ``@skip`` and introspection, and reports unknown fields);
2. refuse subscriptions with ``extensions.code = "UNSUPPORTED_ON_THIS_DEPLOYMENT"`` (they need the
   WebSocket transport, XPC-2.6) and mutations over ``GET`` (HTTP 405);
3. enforce ``mock_settings.graphql.maxDepth`` / ``maxComplexity`` and the schema's introspection
   budget (``MAX_DEPTH_EXCEEDED`` / ``MAX_COMPLEXITY_EXCEEDED``);
4. pick the scenario (``X-Mock-Scenario`` header, else the stored active scenario);
5. apply chaos per root field (``Query.user``): the delay is the largest any selected root field
   draws, and an injected error nulls that root field with a ``MOCK_CHAOS_INJECTED`` error entry.
   The ``X-Mock-Chaos`` and ``X-Mock-Chaos-Delay-Ms`` headers report it as on the REST path;
6. render scenario overrides for the root fields they cover: a 2xx/3xx canned body becomes the
   field's value and a 4xx/5xx becomes a ``MOCK_SCENARIO_ERROR`` entry;
7. execute, resolving every other field through :mod:`apiome_mock.graphql_resolver`.

:func:`serve_graphql` is the framework-free core shared by the hosted route and the internal
sandbox endpoint. :func:`handle_graphql_request` is the hosted wrapper: it resolves the version,
enforces rate and quota limits, and records usage exactly as a REST call does.

Every tenant's mocks share one event loop, and a GraphQL document is a small program, so none of
its work runs on the loop (RMK-32, #7756). Steps 1 and 3 (:func:`_prepare_document`) and step 7
(:func:`_execute`) run in a worker thread under :func:`apiome_mock.bounded_work.run_spec_work`'s
deadline. The text is bounded before it is parsed (:mod:`apiome_mock.graphql_documents`), a
validated document is cached, and execution stops at a field ceiling and a response-size ceiling,
so the thread itself always finishes.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from html import escape
from typing import Any, Callable, Mapping

import structlog
from app.canonical_model import ApiParadigm
from app.mock_match import MatchContext
from app.mock_template import TemplateLimitError
from app.pact_capture import CAPTURE_HEADER, CaptureHeaderProblem, ConsumerTag
from app.pact_field_usage import graphql_operation, graphql_operation_key
from fastapi.responses import HTMLResponse, JSONResponse, Response
from graphql import (
    ExecutionResult,
    FragmentDefinitionNode,
    GraphQLError,
    GraphQLResolveInfo,
    GraphQLSchema,
    GraphQLSyntaxError,
    MiddlewareManager,
    OperationType,
    execute,
    get_operation_ast,
    parse,
    validate,
)
from psycopg_pool import AsyncConnectionPool
from starlette.requests import Request

from apiome_mock.api_key import ValidatedApiKey
from apiome_mock.bounded_work import SPEC_WORK_TIMEOUT_SECONDS, SpecWorkTimeoutError, run_spec_work
from apiome_mock.canonical_compiler import CompiledCanonicalSpec, GraphQlRoute
from apiome_mock.canonical_loader import load_canonical_spec
from apiome_mock.canonical_resolve import resolve_compiled_canonical
from apiome_mock.canonical_spec_cache import CanonicalSpecCache
from apiome_mock.capture_access import CaptureCaller
from apiome_mock.chaos import (
    CHAOS_DELAY_HEADER,
    CHAOS_HEADER,
    ChaosDelayGuard,
    apply_chaos_delay,
    compute_delay_ms,
    effective_knobs,
    should_inject_error,
)
from apiome_mock.consumer_capture import CaptureLink, ConsumerCaptureRecorder
from apiome_mock.graphql_documents import (
    MAX_NESTING,
    MAX_REQUEST_BYTES,
    MAX_RESPONSE_BYTES,
    MAX_TOKENS,
    DocumentCache,
    PreparedDocument,
    nesting_depth,
    root_field_names,
)
from apiome_mock.graphql_resolver import GraphQlValueResolver, RootOverride
from apiome_mock.graphql_schema import introspection_budget, measure_operation
from apiome_mock.guard import record_mock_request
from apiome_mock.protocol_capture import consumer_for, mark_capture_outcome, submit_protocol_call
from apiome_mock.scenarios import (
    MOCK_SCENARIO_HEADER,
    Scenario,
    render_canned_response,
    select_scenario_responses,
)
from apiome_mock.schema_synthesizer import parse_mock_seed
from apiome_mock.settings import Settings, get_settings
from apiome_mock.spec_loader import _fetch_access_row, access_status_from_row
from apiome_mock.tenant_limits import TenantLimits

_log = structlog.get_logger(__name__)

__all__ = [
    "CODE_CHAOS_INJECTED",
    "CODE_MAX_COMPLEXITY",
    "CODE_MAX_DEPTH",
    "CODE_REQUEST_TOO_LARGE",
    "CODE_RESPONSE_TOO_LARGE",
    "CODE_SCENARIO_ERROR",
    "CODE_TIMEOUT",
    "CODE_UNKNOWN_SCENARIO",
    "CODE_UNSUPPORTED",
    "GRAPHQL_OPERATION_SUPPORT",
    "GRAPHQL_PATH_SEGMENT",
    "GraphQlHttpRequest",
    "GraphQlHttpResult",
    "graphiql_page",
    "graphql_http_request",
    "handle_graphql_request",
    "is_graphql_source_format",
    "serve_graphql",
]

GRAPHQL_PATH_SEGMENT = "graphql"
"""Path segment the GraphQL route is mounted at, under ``/{tenant}/{project}/{version}``."""

CODE_UNSUPPORTED = "UNSUPPORTED_ON_THIS_DEPLOYMENT"
"""``extensions.code`` for an operation type this deployment does not execute (subscriptions)."""

CODE_MAX_DEPTH = "MAX_DEPTH_EXCEEDED"
"""``extensions.code`` when an operation nests deeper than ``maxDepth``."""

CODE_MAX_COMPLEXITY = "MAX_COMPLEXITY_EXCEEDED"
"""``extensions.code`` when an operation scores above ``maxComplexity``."""

CODE_CHAOS_INJECTED = "MOCK_CHAOS_INJECTED"
"""``extensions.code`` on a root field chaos turned into an error."""

CODE_SCENARIO_ERROR = "MOCK_SCENARIO_ERROR"
"""``extensions.code`` on a root field a scenario answered with a 4xx/5xx status."""

CODE_UNKNOWN_SCENARIO = "UNKNOWN_SCENARIO"
"""``extensions.code`` when ``X-Mock-Scenario`` names a scenario the version does not define."""

CODE_BAD_REQUEST = "BAD_REQUEST"
"""``extensions.code`` for a request the transport cannot read (no query, bad JSON)."""

GRAPHQL_OPERATION_SUPPORT: Mapping[str, str] = {
    "query": "supported",
    "mutation": "supported",
    "subscription": "unsupported",
}
"""What this deployment executes, per GraphQL operation type, for the capabilities report (XPC-5.5)."""

CODE_REQUEST_TOO_LARGE = "REQUEST_TOO_LARGE"
"""``extensions.code`` for a body or ``query`` above :data:`MAX_REQUEST_BYTES` (HTTP 413)."""

CODE_RESPONSE_TOO_LARGE = "RESPONSE_TOO_LARGE"
"""``extensions.code`` when an operation resolves more fields, or builds a larger response, than
one request may."""

CODE_TIMEOUT = "MOCK_TIMEOUT"
"""``extensions.code`` when a request's work outlives its deadline (HTTP 503)."""

_GRAPHIQL_VERSION = "3.7.1"
_REACT_VERSION = "18.3.1"

# Subresource Integrity hashes of the pinned builds above, as unpkg serves them. A changed file no
# longer runs, so bumping a version means recomputing its hash:
#   curl -sL <url> | openssl dgst -sha384 -binary | openssl base64 -A
_GRAPHIQL_CSS_SRI = "sha384-Mq3vbRBY71jfjQAt/DcjxUIYY33ksal4cgdRt9U/hNPvHBCaT2JfJ/PTRiPKf0aM"
_GRAPHIQL_JS_SRI = "sha384-w0cGClNeNvIYIRVmYrv5kmQ6CEat8jJb0XBczOFPeWlVjzeMNJBaoeEcWFD8Gad4"
_REACT_SRI = "sha384-DGyLxAyjq0f9SPpVevD6IgztCFlnMF6oW/XQGmfe+IsZ8TqEiDrcHkMLKI6fiB/Z"
_REACT_DOM_SRI = "sha384-gTGxhz21lVGYNMcdJOyq01Edg0jhn/c22nsx0kyqP0TxaV5WVdsSH1fSDUf5YJj1"

_FIELD_CEILING_FACTOR = 2
_FIELD_CEILING_SLACK = 10_000

_DOCUMENTS = DocumentCache()
"""Documents that already passed validation, shared by every GraphQL mock in the process."""


@dataclass(frozen=True)
class GraphQlHttpRequest:
    """One GraphQL-over-HTTP request, independent of the web framework.

    Attributes:
        method: Upper-case HTTP method (``GET`` or ``POST``).
        headers: Request headers with lower-cased names.
        query: Query parameters, each with every supplied value in order.
        body: The parsed JSON body (``POST``), or ``None``.
        body_present: Whether the raw body was non-empty.
        body_invalid: Whether a non-empty body failed to parse as JSON.
        body_too_large: Whether the raw body was above :data:`MAX_REQUEST_BYTES` (it is not parsed).
    """

    method: str
    headers: Mapping[str, str] = field(default_factory=dict)
    query: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    body: Any = None
    body_present: bool = False
    body_invalid: bool = False
    body_too_large: bool = False

    def query_value(self, name: str) -> str | None:
        """Return the first value of one query parameter, or ``None``."""
        values = self.query.get(name)
        return values[0] if values else None


@dataclass
class GraphQlHttpResult:
    """What the GraphQL mock answered.

    Attributes:
        status: HTTP status (200 for every GraphQL-level outcome).
        body: The GraphQL response document (``data`` and/or ``errors``).
        headers: Response headers to set (scenario and chaos reporting).
        operation: The executed operation type (``query``/``mutation``/``subscription``), if any.
        scenario: The scenario in effect, if any.
    """

    status: int
    body: dict[str, Any]
    headers: dict[str, str] = field(default_factory=dict)
    operation: str | None = None
    scenario: str | None = None


def _error(message: str, code: str, **extensions: Any) -> dict[str, Any]:
    """Build one GraphQL error entry carrying ``extensions.code``."""
    return {"message": message, "extensions": {"code": code, **extensions}}


def _errors_result(status: int, *errors: dict[str, Any], operation: str | None = None) -> GraphQlHttpResult:
    """Build a result whose document holds only ``errors``."""
    return GraphQlHttpResult(status=status, body={"errors": list(errors)}, operation=operation)


def _request_too_large(what: str) -> GraphQlHttpResult:
    """Build the 413 answer for a body or document above :data:`MAX_REQUEST_BYTES`."""
    return _errors_result(
        413,
        _error(
            f"{what} is larger than the {MAX_REQUEST_BYTES} bytes a GraphQL mock request may be.",
            CODE_REQUEST_TOO_LARGE,
            maxBytes=MAX_REQUEST_BYTES,
        ),
    )


def _too_deeply_nested() -> GraphQlHttpResult:
    """Build the answer for a document nested too deeply to parse, validate or execute."""
    return _errors_result(
        200,
        _error(
            f"The document is nested too deeply; a GraphQL mock document may nest {MAX_NESTING} brackets.",
            CODE_MAX_DEPTH,
            maxNesting=MAX_NESTING,
        ),
    )


def is_graphql_source_format(source_format: Any) -> bool:
    """Whether a version's ``source_format`` is GraphQL SDL (federated variants included)."""
    return isinstance(source_format, str) and source_format.strip().lower().startswith("graphql")


def _request_parameters(request: GraphQlHttpRequest) -> tuple[str | None, Any, str | None] | GraphQlHttpResult:
    """Read ``query`` / ``variables`` / ``operationName`` from the body (POST) or query string (GET).

    Args:
        request: The request.

    Returns:
        ``(query, variables, operation_name)``, or a 400 / 413 result when the request is
        unreadable or above :data:`MAX_REQUEST_BYTES`.
    """
    if request.method == "POST":
        if request.body_too_large:
            return _request_too_large("The request body")
        if request.body_invalid:
            return _errors_result(400, _error("The request body is not valid JSON.", CODE_BAD_REQUEST))
        body = request.body if isinstance(request.body, Mapping) else {}
        query, variables, operation_name = body.get("query"), body.get("variables"), body.get("operationName")
    else:
        query = request.query_value("query")
        operation_name = request.query_value("operationName")
        raw_variables = request.query_value("variables")
        variables = None
        if raw_variables:
            try:
                variables = json.loads(raw_variables)
            except (json.JSONDecodeError, RecursionError):
                # Deeply nested JSON (thousands of ``[``) is a RecursionError, not a decode error.
                return _errors_result(400, _error("The 'variables' parameter is not valid JSON.", CODE_BAD_REQUEST))
    if not isinstance(query, str) or not query.strip():
        return _errors_result(400, _error("Provide a GraphQL document in 'query'.", CODE_BAD_REQUEST))
    if len(query) > MAX_REQUEST_BYTES:
        return _request_too_large("The 'query' document")
    if variables is not None and not isinstance(variables, Mapping):
        return _errors_result(400, _error("'variables' must be a JSON object.", CODE_BAD_REQUEST))
    if operation_name is not None and not isinstance(operation_name, str):
        return _errors_result(400, _error("'operationName' must be a string.", CODE_BAD_REQUEST))
    return query, variables, operation_name


def _select_scenario(route: GraphQlRoute, request: GraphQlHttpRequest) -> Scenario | None | GraphQlHttpResult:
    """Pick the scenario for a request: the header first, then the stored active scenario.

    Args:
        route: The compiled GraphQL route.
        request: The request.

    Returns:
        The scenario, ``None`` when none applies, or an ``UNKNOWN_SCENARIO`` result when the header
        names a scenario the version does not define.
    """
    named = (request.headers.get(MOCK_SCENARIO_HEADER.lower()) or "").strip()
    if named:
        scenario = route.scenarios.get(named)
        if scenario is None:
            return _errors_result(
                200,
                _error(
                    f"No scenario named '{named}' is defined for this version.",
                    CODE_UNKNOWN_SCENARIO,
                    available=sorted(route.scenarios),
                ),
            )
        return scenario
    if route.active_scenario:
        return route.scenarios.get(route.active_scenario)
    return None


def _scenario_error_message(body: Any, scenario: str, status: int) -> str:
    """Choose the message of a scenario error entry from a canned body (problem+json aware)."""
    if isinstance(body, Mapping):
        for key in ("detail", "message", "title"):
            value = body.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return f"Scenario '{scenario}' answered with status {status}."


def _scenario_override(
    scenario: Scenario,
    coordinate: str,
    *,
    ctx: MatchContext,
    seed: int,
    fixtures: Mapping[str, Any],
) -> RootOverride | None:
    """Render what one scenario declares for one root field.

    Only the first response of a selection is served. Sequences need a session to count calls in,
    and GraphQL requests carry several root fields at once, so a sequence position would be
    ambiguous.

    Args:
        scenario: The scenario in effect.
        coordinate: The root field's schema coordinate (``Query.user``).
        ctx: The request's match context (rules read it; ``body`` is the GraphQL request).
        seed: The request seed (templates read it).
        fixtures: Fixture data templates may read.

    Returns:
        The override, or ``None`` when the scenario does not cover this field (it then resolves
        through the default layers).
    """
    override = scenario.override_for(coordinate)
    if override is None:
        return None
    selection = select_scenario_responses(override, ctx)
    if selection is None:
        if override.status is not None and override.status >= 400:
            return RootOverride(
                error=GraphQLError(
                    f"Scenario '{scenario.name}' answered with status {override.status}.",
                    extensions={"code": CODE_SCENARIO_ERROR, "status": override.status, "scenario": scenario.name},
                )
            )
        return None
    rule_index, responses = selection
    try:
        canned = render_canned_response(
            responses[0],
            ctx=ctx,
            seed=seed,
            fixtures=fixtures,
            scenario_name=scenario.name,
            operation_key=coordinate,
            rule_index=rule_index,
        )
    except TemplateLimitError as exc:
        return RootOverride(
            error=GraphQLError(
                f"Scenario '{scenario.name}' template for {coordinate} exceeded its render budget: {exc}",
                extensions={"code": CODE_SCENARIO_ERROR, "scenario": scenario.name},
            )
        )
    if canned.status >= 400:
        return RootOverride(
            error=GraphQLError(
                _scenario_error_message(canned.body, scenario.name, canned.status),
                extensions={"code": CODE_SCENARIO_ERROR, "status": canned.status, "scenario": scenario.name},
            )
        )
    if not canned.has_body:
        return None
    return RootOverride(value=canned.body)


def _prepare_document(
    schema: GraphQLSchema, query: str, operation_name: str | None, list_length: int
) -> PreparedDocument | GraphQlHttpResult:
    """Parse, validate and measure a document and pick the operation to run.

    Synchronous and CPU-bound: call it through :func:`run_spec_work`, never on the event loop.

    Args:
        schema: The executable schema.
        query: The document text (at most :data:`MAX_REQUEST_BYTES` long).
        operation_name: The ``operationName`` sent with it.
        list_length: The route's list length, which the complexity measure multiplies by.

    Returns:
        The prepared document, or a result carrying the syntax / validation / nesting errors.
    """
    if nesting_depth(query) > MAX_NESTING:
        return _too_deeply_nested()
    try:
        try:
            document = parse(query, max_tokens=MAX_TOKENS)
        except GraphQLSyntaxError as exc:
            return GraphQlHttpResult(status=200, body={"errors": [exc.formatted]})
        errors = validate(schema, document)
        if errors:
            return GraphQlHttpResult(status=200, body={"errors": [error.formatted for error in errors]})
        operation = get_operation_ast(document, operation_name)
        if operation is None:
            message = (
                f"Unknown operation named '{operation_name}'."
                if operation_name
                else "Provide 'operationName' when the document holds more than one operation."
            )
            return _errors_result(200, _error(message, CODE_BAD_REQUEST))
        fragments = {
            definition.name.value: definition
            for definition in document.definitions
            if isinstance(definition, FragmentDefinitionNode)
        }
        return PreparedDocument(
            document=document,
            operation=operation,
            measure=measure_operation(schema, operation, fragments, list_length=list_length),
            root_fields=root_field_names(operation.selection_set, fragments),
        )
    except RecursionError:
        # A long chain of fragments nests without brackets, so the pre-scan cannot see it.
        return _too_deeply_nested()


class _FieldCeilingReached(BaseException):
    """Execution resolved more fields than one request may.

    A ``BaseException`` on purpose: ``graphql-core`` turns every ``Exception`` a resolver raises
    into one more ``errors[]`` entry and carries on, which is the opposite of stopping.
    :func:`_execute` catches it, so it never leaves this module.
    """


class _DeadlineReached(BaseException):
    """Execution ran past :data:`SPEC_WORK_TIMEOUT_SECONDS` inside its worker thread.

    A ``BaseException`` for the same reason as :class:`_FieldCeilingReached`; :func:`_execute`
    catches it.
    """


def _field_ceiling(route: GraphQlRoute) -> int:
    """Return how many fields one request to ``route`` may resolve.

    The caps of step 3 already bound an operation's size. This ceiling is what holds when the
    estimate is too low: a canned scenario list longer than ``listLength``, or ``__typename``
    (which costs nothing) repeated inside lists.

    Args:
        route: The compiled GraphQL route.

    Returns:
        Twice the complexity cap plus the introspection budget, plus a fixed allowance.
    """
    planned = route.settings.max_complexity + introspection_budget(route.schema)
    return _FIELD_CEILING_FACTOR * planned + _FIELD_CEILING_SLACK


def _response_too_large(detail: str, **extensions: Any) -> GraphQlHttpResult:
    """Build the ``RESPONSE_TOO_LARGE`` answer."""
    return _errors_result(200, _error(detail, CODE_RESPONSE_TOO_LARGE, **extensions))


def _execute(
    schema: GraphQLSchema,
    prepared: PreparedDocument,
    variables: Mapping[str, Any] | None,
    operation_name: str | None,
    resolver: GraphQlValueResolver,
    max_fields: int,
) -> dict[str, Any] | GraphQlHttpResult:
    """Execute a prepared document and return its response document.

    Synchronous and CPU-bound: call it through :func:`run_spec_work`, never on the event loop.

    Args:
        schema: The executable schema.
        prepared: The validated document.
        variables: The request's variables.
        operation_name: The ``operationName`` sent with it.
        resolver: The request's value resolver.
        max_fields: Fields the execution may resolve (:func:`_field_ceiling`).

    Returns:
        The GraphQL response document, or an ``errors``-only result when execution ran into the
        field ceiling, its deadline, the response-size ceiling or the interpreter's recursion limit.
    """
    resolved = 0
    # run_spec_work stops waiting at its deadline but cannot stop this thread, so it stops itself.
    deadline = time.monotonic() + SPEC_WORK_TIMEOUT_SECONDS

    def count_field(next_: Callable[..., Any], root: Any, info: GraphQLResolveInfo, **arguments: Any) -> Any:
        """Count one resolved field (introspection fields included); stop at the ceiling or deadline."""
        nonlocal resolved
        resolved += 1
        if resolved > max_fields:
            raise _FieldCeilingReached
        if time.monotonic() > deadline:
            raise _DeadlineReached
        return next_(root, info, **arguments)

    try:
        outcome = execute(
            schema,
            prepared.document,
            variable_values=dict(variables) if variables else None,
            operation_name=operation_name,
            field_resolver=resolver.resolve_field,
            type_resolver=resolver.resolve_type,
            middleware=MiddlewareManager(count_field),
        )
    except _FieldCeilingReached:
        return _response_too_large(
            f"The operation resolves more than the {max_fields} fields one request to this mock may.",
            maxFields=max_fields,
        )
    except _DeadlineReached:
        # The caller stopped waiting and answered 503 already; this only frees the thread.
        return _timeout_result()
    except RecursionError:
        return _too_deeply_nested()
    if not isinstance(outcome, ExecutionResult):
        # Every resolver is synchronous, so execution never returns an awaitable.
        raise TypeError("GraphQL mock execution unexpectedly returned an awaitable")
    body: dict[str, Any] = dict(outcome.formatted)
    if len(json.dumps(body)) > MAX_RESPONSE_BYTES:
        return _response_too_large(
            f"The response is larger than the {MAX_RESPONSE_BYTES} bytes one request to this mock may answer with.",
            maxBytes=MAX_RESPONSE_BYTES,
        )
    return body


def _timeout_result(operation: str | None = None) -> GraphQlHttpResult:
    """Build the 503 answer for work that outlived :func:`run_spec_work`'s deadline."""
    return _errors_result(
        503,
        _error("The GraphQL mock did not finish this request in time. Send a smaller operation.", CODE_TIMEOUT),
        operation=operation,
    )


async def serve_graphql(
    route: GraphQlRoute,
    request: GraphQlHttpRequest,
    *,
    tenant: str,
    delay_guard: ChaosDelayGuard | None = None,
) -> GraphQlHttpResult:
    """Answer one GraphQL request against a compiled route (the steps in the module docstring).

    Args:
        route: The version's compiled GraphQL route.
        request: The request.
        tenant: Tenant slug, for chaos-delay accounting.
        delay_guard: Per-tenant chaos delay guard (the module default when omitted).

    Returns:
        The response document, status and headers.
    """
    parameters = _request_parameters(request)
    if isinstance(parameters, GraphQlHttpResult):
        return parameters
    query, variables, operation_name = parameters
    assert query is not None

    list_length = route.settings.list_length
    prepared = _DOCUMENTS.get(route.schema, query, operation_name, list_length)
    if prepared is None:
        try:
            outcome = await run_spec_work(_prepare_document, route.schema, query, operation_name, list_length)
        except SpecWorkTimeoutError:
            return _timeout_result()
        if isinstance(outcome, GraphQlHttpResult):
            return outcome
        prepared = outcome
        _DOCUMENTS.put(route.schema, query, operation_name, list_length, prepared)
    operation, measure = prepared.operation, prepared.measure
    kind = operation.operation.value

    if operation.operation is OperationType.SUBSCRIPTION:
        return _errors_result(
            200,
            _error(
                "Subscriptions are not executed on this deployment's HTTP mock yet. Use a query or a mutation.",
                CODE_UNSUPPORTED,
            ),
            operation=kind,
        )
    if operation.operation is OperationType.MUTATION and request.method == "GET":
        return _errors_result(405, _error("Mutations must be sent with POST.", CODE_BAD_REQUEST), operation=kind)

    if measure.depth > route.settings.max_depth:
        return _errors_result(
            200,
            _error(
                f"The operation is {measure.depth} levels deep; this mock allows {route.settings.max_depth}.",
                CODE_MAX_DEPTH,
                depth=measure.depth,
                maxDepth=route.settings.max_depth,
            ),
            operation=kind,
        )
    if measure.complexity > route.settings.max_complexity:
        return _errors_result(
            200,
            _error(
                f"The operation's complexity is {measure.complexity}; "
                f"this mock allows {route.settings.max_complexity}.",
                CODE_MAX_COMPLEXITY,
                complexity=measure.complexity,
                maxComplexity=route.settings.max_complexity,
            ),
            operation=kind,
        )
    introspection_allowed = introspection_budget(route.schema)
    if measure.introspection > introspection_allowed:
        return _errors_result(
            200,
            _error(
                f"The operation's introspection selection costs {measure.introspection}; "
                f"this schema allows {introspection_allowed}. Select __schema once, as GraphiQL does.",
                CODE_MAX_COMPLEXITY,
                introspectionCost=measure.introspection,
                maxIntrospectionCost=introspection_allowed,
            ),
            operation=kind,
        )

    selected = _select_scenario(route, request)
    if isinstance(selected, GraphQlHttpResult):
        selected.operation = kind
        return selected
    scenario = selected

    root = route.schema.get_root_type(operation.operation)
    assert root is not None
    coordinates = [f"{root.name}.{name}" for name in prepared.root_fields]

    chaos_config = scenario.chaos if scenario is not None and scenario.chaos is not None else route.chaos
    knobs = {coordinate: effective_knobs(chaos_config, coordinate) for coordinate in coordinates}
    delay_ms = max((compute_delay_ms(entry) for entry in knobs.values()), default=0)
    applied_delay_ms = await apply_chaos_delay(delay_ms, tenant=tenant, guard=delay_guard)

    seed = parse_mock_seed(request.query_value("__seed"))
    overrides: dict[str, RootOverride] = {}
    injected = False
    ctx = MatchContext(
        method=request.method,
        path_params={},
        query=dict(request.query),
        headers=dict(request.headers),
        body=request.body,
        body_present=request.body_present,
    )
    for coordinate in coordinates:
        if should_inject_error(knobs[coordinate]):
            injected = True
            overrides[coordinate] = RootOverride(
                error=GraphQLError(
                    f"Chaos injected an error into {coordinate}.",
                    extensions={"code": CODE_CHAOS_INJECTED},
                )
            )
            continue
        if scenario is not None:
            scenario_override = _scenario_override(scenario, coordinate, ctx=ctx, seed=seed, fixtures=route.fixtures)
            if scenario_override is not None:
                overrides[coordinate] = scenario_override

    resolver = GraphQlValueResolver(
        schema=route.schema,
        examples=route.examples,
        fixtures=route.fixtures,
        seed=seed,
        list_length=route.settings.list_length,
        root_overrides=overrides,
    )
    try:
        executed = await run_spec_work(
            _execute, route.schema, prepared, variables, operation_name, resolver, _field_ceiling(route)
        )
    except SpecWorkTimeoutError:
        return _timeout_result(kind)
    if isinstance(executed, GraphQlHttpResult):
        executed.operation = kind
        return executed
    body = executed

    headers: dict[str, str] = {}
    if injected:
        headers[CHAOS_HEADER] = "error"
    if applied_delay_ms > 0:
        headers[CHAOS_DELAY_HEADER] = str(applied_delay_ms)
    if scenario is not None:
        headers[MOCK_SCENARIO_HEADER] = scenario.name
    return GraphQlHttpResult(
        status=200,
        body=body,
        headers=headers,
        operation=kind,
        scenario=scenario.name if scenario is not None else None,
    )


def graphiql_page(endpoint: str, *, title: str) -> str:
    """Render the GraphiQL landing page for one GraphQL mock.

    Args:
        endpoint: The URL GraphiQL sends operations (and its introspection query) to.
        title: The page title (the API's coordinates).

    Returns:
        A self-contained HTML document loading pinned GraphiQL and React builds from unpkg, each
        with a Subresource Integrity hash, so the browser refuses a build that was changed.
    """
    safe_title = escape(title)
    # ``<`` is escaped so no value can close the inline <script> it is written into.
    endpoint_json = json.dumps(endpoint).replace("<", "\\u003c")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{safe_title} · GraphQL mock</title>
<link rel="stylesheet" crossorigin="anonymous" integrity="{_GRAPHIQL_CSS_SRI}"
  href="https://unpkg.com/graphiql@{_GRAPHIQL_VERSION}/graphiql.min.css">
<style>html, body, #graphiql {{ height: 100%; margin: 0; }}</style>
</head>
<body>
<div id="graphiql">Loading GraphiQL…</div>
<script crossorigin="anonymous" integrity="{_REACT_SRI}"
  src="https://unpkg.com/react@{_REACT_VERSION}/umd/react.production.min.js"></script>
<script crossorigin="anonymous" integrity="{_REACT_DOM_SRI}"
  src="https://unpkg.com/react-dom@{_REACT_VERSION}/umd/react-dom.production.min.js"></script>
<script crossorigin="anonymous" integrity="{_GRAPHIQL_JS_SRI}"
  src="https://unpkg.com/graphiql@{_GRAPHIQL_VERSION}/graphiql.min.js"></script>
<script>
  const fetcher = GraphiQL.createFetcher({{ url: {endpoint_json} }});
  ReactDOM.createRoot(document.getElementById("graphiql")).render(
    React.createElement(GraphiQL, {{ fetcher, defaultEditorToolsVisibility: true }})
  );
</script>
</body>
</html>
"""


def graphql_capture_origin(result: GraphQlHttpResult) -> str:
    """Where a GraphQL answer came from, in the capture store's words (PFX-9.8).

    ``chaos`` when chaos injected an error, ``rejected`` when the mock refused the document (an
    ``errors``-only answer, or a non-200 status), ``scenario`` for a scenario answer, else ``spec``.
    """
    if result.headers.get(CHAOS_HEADER) == "error":
        return "chaos"
    body = result.body if isinstance(result.body, Mapping) else {}
    if result.status != 200 or (body.get("errors") and body.get("data") is None):
        return "rejected"
    if result.scenario:
        return "scenario"
    return "spec"


def capture_graphql_operation(
    recorder: ConsumerCaptureRecorder | None,
    consumer: CaptureLink | ConsumerTag | CaptureHeaderProblem,
    request: GraphQlHttpRequest,
    result: GraphQlHttpResult,
    *,
    version_id: Any,
    project: str,
    version: str,
    api_key: ValidatedApiKey | None,
    client_address: str | None = None,
) -> tuple[str, str]:
    """Queue one served GraphQL operation for its consumer (PFX-9.8).

    Returns:
        ``("queued", "<consumer>@<version>")`` or ``("not-recorded", reason)``.
    """
    parameters = _request_parameters(request)
    query, variables, operation_name = (None, None, None)
    if not isinstance(parameters, GraphQlHttpResult):
        query, variables, operation_name = parameters
    named = None
    if query and nesting_depth(query) <= MAX_NESTING:
        try:
            # Bounded first: graphql_operation parses with no token limit, and this runs on the loop.
            parse(query, max_tokens=MAX_TOKENS)
            named = graphql_operation(query, operation_name)
        except (GraphQLSyntaxError, RecursionError):
            # A refused document is captured as a rejection.
            named = None
    origin = graphql_capture_origin(result)
    if named is None and origin != "chaos":
        origin = "rejected"
    sent: dict[str, Any] = {"query": query}
    if variables:
        sent["variables"] = variables
    if operation_name:
        sent["operationName"] = operation_name
    errors = result.body.get("errors") if isinstance(result.body, Mapping) else None
    detail = None
    if origin == "rejected" and isinstance(errors, list) and errors and isinstance(errors[0], Mapping):
        detail = str(errors[0].get("message") or "")[:300] or None
    return submit_protocol_call(
        recorder,
        consumer,
        version_id=version_id,
        project=project,
        version=version,
        protocol="graphql",
        method=request.method,
        path=f"/{GRAPHQL_PATH_SEGMENT}",
        template=f"/{GRAPHQL_PATH_SEGMENT}",
        operation_key=graphql_operation_key(*named) if named else "graphql operation",
        status=result.status,
        origin=origin,
        origin_detail=detail,
        scenario=result.scenario,
        request_body=sent if query is not None else None,
        request_headers={k: v for k, v in request.headers.items() if k == "content-type"},
        response_body=result.body,
        api_key_id=api_key.id if api_key is not None else None,
        client_address=client_address,
    )


async def graphql_http_request(request: Request) -> GraphQlHttpRequest:
    """Project a Starlette request onto :class:`GraphQlHttpRequest`."""
    query: dict[str, tuple[str, ...]] = {}
    for name, value in request.query_params.multi_items():
        query[name] = (*query.get(name, ()), value)
    headers = {name.lower(): value for name, value in request.headers.items()}
    body: Any = None
    body_present = False
    body_invalid = False
    body_too_large = False
    if request.method.upper() == "POST":
        # The listener's body limit already bounds what is read; a GraphQL body has a tighter one.
        raw = await request.body()
        body_present = bool(raw)
        body_too_large = len(raw) > MAX_REQUEST_BYTES
        if body_present and not body_too_large:
            try:
                body = json.loads(raw)
            except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
                # Deeply nested JSON (thousands of ``[``) is a RecursionError, not a decode error.
                body_invalid = True
    return GraphQlHttpRequest(
        method=request.method.upper(),
        headers=headers,
        query=query,
        body=body,
        body_present=body_present,
        body_invalid=body_invalid,
        body_too_large=body_too_large,
    )


async def _resolve_graphql_route(
    *,
    pool: AsyncConnectionPool,
    cache: CanonicalSpecCache,
    tenant: str,
    project: str,
    version: str,
    api_key: ValidatedApiKey | None,
) -> CompiledCanonicalSpec | Response | None:
    """Find the compiled GraphQL version (its ``graphql`` route).

    Returns:
        The compiled version; ``None`` when the version is not a GraphQL version (or is not mockable), so the
        caller serves the request through the REST path instead; or an error response when the
        version is GraphQL but its schema cannot be built.
    """
    # The access row is cached on its own (#7207, DBP-1.24), so checking it before the compiled
    # cache costs no statement; a version that is no longer mockable for this caller falls through
    # to the REST path, which answers with the right problem.
    access_row = await _fetch_access_row(pool, tenant=tenant, project=project, version=version)
    if access_row is None or not is_graphql_source_format(access_row.get("source_format")):
        return None
    if access_status_from_row(access_row, tenant=tenant, api_key=api_key) != "ok":
        return None
    try:
        # Single-flight load, compiled off the event loop (#7208, DBP-1.25).
        compiled = await resolve_compiled_canonical(
            pool,
            cache,
            tenant=tenant,
            project=project,
            version=version,
            api_key=api_key,
            access_row=access_row,
            load=load_canonical_spec,
        )
    except ValueError as exc:
        _log.warning(
            "graphql_mock_schema_build_failed", tenant=tenant, project=project, version=version, error=str(exc)
        )
        return JSONResponse(
            {"errors": [_error("This version's GraphQL schema could not be built for mocking.", CODE_UNSUPPORTED)]},
            status_code=200,
        )
    if compiled is None or compiled.paradigm is not ApiParadigm.GRAPH or compiled.graphql is None:
        return None
    return compiled


async def handle_graphql_request(
    request: Request,
    *,
    tenant: str,
    project: str,
    version: str,
    pool: AsyncConnectionPool,
    cache: CanonicalSpecCache,
    api_key: ValidatedApiKey | None,
    limits: TenantLimits | None = None,
    settings: Settings | None = None,
    capture_recorder: ConsumerCaptureRecorder | None = None,
    capture_link: CaptureLink | CaptureHeaderProblem | None = None,
) -> Response | None:
    """Serve ``/{tenant}/{project}/{version}/graphql`` for a GraphQL version.

    An operation tagged ``X-Mock-Capture`` (or sent through a capture URL) is recorded for its
    consumer (PFX-9.8, #7326): see :func:`capture_graphql_operation`.

    Args:
        request: The incoming request.
        tenant: Tenant slug.
        project: Project slug.
        version: Version label.
        pool: Database pool.
        cache: Compiled canonical spec cache.
        api_key: The validated API key, if one was presented.
        limits: The tenant's limits, from the caller that admitted the request; ``None`` records
            no usage. Their capture allow-list decides whether a tag without a key counts (RMK-6).
        settings: Runtime settings (resolved when omitted).
        capture_recorder: Writer of consumer-tagged captures; ``None`` answers ``not-recorded``.
        capture_link: For a call through a capture URL, its link (or the problem with the token).

    Returns:
        The response, or ``None`` when the version is not a GraphQL version. The caller then
        serves the request through the REST path, so a REST API that has its own ``/graphql``
        operation keeps working.
    """
    cfg = settings or get_settings()
    resolved = await _resolve_graphql_route(
        pool=pool, cache=cache, tenant=tenant, project=project, version=version, api_key=api_key
    )
    if resolved is None:
        return None
    if isinstance(resolved, Response):
        return resolved
    compiled, route = resolved, resolved.graphql
    assert route is not None

    graphql_request = await graphql_http_request(request)
    response: Response
    if graphql_request.method == "GET" and graphql_request.query_value("query") is None:
        response = HTMLResponse(
            graphiql_page(str(request.url.replace(query="")), title=f"{tenant}/{project}/{version}")
        )
    else:
        result = await serve_graphql(route, graphql_request, tenant=tenant)
        response = JSONResponse(result.body, status_code=result.status, headers=result.headers)
        caller = CaptureCaller.of(request, api_key=api_key, limits=limits)
        consumer = consumer_for(request.headers.get(CAPTURE_HEADER), capture_link, caller=caller)
        if consumer is not None:
            outcome = capture_graphql_operation(
                capture_recorder,
                consumer,
                graphql_request,
                result,
                version_id=compiled.loaded.revision_id,
                project=project,
                version=version,
                api_key=api_key,
                client_address=caller.bucket_address,
            )
            mark_capture_outcome(response, outcome)
        _log.info(
            "graphql_mock_served",
            tenant=tenant,
            project=project,
            version=version,
            operation=result.operation,
            status=result.status,
            scenario=result.scenario,
        )

    if limits is not None:
        record_mock_request(
            pool=pool,
            request=request,
            tenant=tenant,
            project=project,
            version=version,
            path=GRAPHQL_PATH_SEGMENT,
            status_code=response.status_code,
            tenant_id=limits.tenant_id,
            api_key_id=api_key.id if api_key is not None else None,
            settings=cfg,
        )
    return response
