"""The GraphQL mock bounds a document's work before doing it, off the event loop (RMK-32, #7756).

Three small anonymous documents used to hold the shared event loop: aliased ``__schema``
introspection (measured as free), a fragment spread twice per level (measured in 2^n steps) and a
document nested hundreds of levels deep (an unhandled ``RecursionError``). Each has a regression
test here with a time bound, next to the limits that now apply before parsing and during execution.
"""

from __future__ import annotations

import asyncio
import re
import threading
import time
from typing import Any
from uuid import uuid4

import pytest
from app.graphql_normalizer import GraphQlNormalizer
from app.pact_capture import ConsumerTag
from graphql import FragmentDefinitionNode, GraphQLSchema, build_schema, get_introspection_query, parse

from apiome_mock import graphql_transport
from apiome_mock.bounded_work import SpecWorkTimeoutError
from apiome_mock.canonical_compiler import GraphQlRoute, compile_graphql_route
from apiome_mock.graphql_documents import (
    MAX_NESTING,
    MAX_REQUEST_BYTES,
    MAX_TOKENS,
    DocumentCache,
    PreparedDocument,
    nesting_depth,
    root_field_names,
)
from apiome_mock.graphql_resolver import GraphQlValueResolver
from apiome_mock.graphql_schema import (
    INTROSPECTION_BUDGET_FACTOR,
    OperationMeasure,
    introspection_budget,
    measure_operation,
)
from apiome_mock.graphql_transport import (
    CODE_MAX_COMPLEXITY,
    CODE_MAX_DEPTH,
    CODE_REQUEST_TOO_LARGE,
    CODE_RESPONSE_TOO_LARGE,
    CODE_TIMEOUT,
    GraphQlHttpRequest,
    GraphQlHttpResult,
    capture_graphql_operation,
    graphiql_page,
    graphql_http_request,
    serve_graphql,
)

TENANT = "demo"

#: Generous wall-clock bound for work that used to take seconds to minutes.
TIME_BOUND_SECONDS = 2.0

SMALL_SDL = """
type User { id: ID! name: String user: User posts: [Post!]! }
type Post { id: ID! title: String author: User }
union Hit = User | Post
type Query { user: User users: [User!]! hits: [Hit!]! greeting: String }
"""

FULL_INTROSPECTION = get_introspection_query(
    descriptions=True,
    specified_by_url=True,
    directive_is_repeatable=True,
    schema_description=True,
    input_value_deprecation=True,
)

#: The selection the ticket measured: 5.2 s and 50.8 MB when aliased 50 times on the wide schema.
NESTED_INTROSPECTION = "__schema{types{name fields{name type{name fields{name type{name}}}}}}"


def _wide_sdl(types: int = 100, fields: int = 15) -> str:
    """SDL of a schema with ``types`` object types of ``fields`` fields each, all cross-linked."""
    parts = []
    for index in range(types):
        body = " ".join(f"f{field}: T{(index + field + 1) % types}" for field in range(fields))
        parts.append(f"type T{index} {{ {body} }}")
    parts.append("type Query { t0: T0 }")
    return "\n".join(parts)


def _route(sdl: str = SMALL_SDL, graphql: dict[str, Any] | None = None) -> GraphQlRoute:
    """Compile ``sdl`` into a GraphQL mock route with the given ``graphql`` settings."""
    api = GraphQlNormalizer().normalize(build_schema(sdl))
    return compile_graphql_route(api, {"graphql": graphql} if graphql else {})


def _post(query: str) -> GraphQlHttpRequest:
    """Describe one POST GraphQL request."""
    return GraphQlHttpRequest(method="POST", body={"query": query}, body_present=True)


def _serve(route: GraphQlRoute, query: str) -> GraphQlHttpResult:
    """Run :func:`serve_graphql` for one query."""
    return asyncio.run(serve_graphql(route, _post(query), tenant=TENANT))


def _codes(result: GraphQlHttpResult) -> list[str]:
    """The ``extensions.code`` of every error in a result."""
    return [error.get("extensions", {}).get("code") for error in result.body.get("errors", [])]


def _measure(schema: GraphQLSchema, query: str, *, list_length: int = 3) -> OperationMeasure:
    """Measure the first operation of ``query``."""
    document = parse(query)
    fragments = {node.name.value: node for node in document.definitions if isinstance(node, FragmentDefinitionNode)}
    return measure_operation(schema, document.definitions[0], fragments, list_length=list_length)  # type: ignore[arg-type]


def _fan_out(levels: int, leaf: str) -> str:
    """A document whose fragment ``F<i>`` spreads ``F<i+1>`` twice: 2^levels leaves when expanded."""
    fragments = " ".join(f"fragment F{i} on Query{{...F{i + 1} ...F{i + 1}}}" for i in range(levels))
    return f"query{{...F0}} {fragments} fragment F{levels} on Query{{{leaf}}}"


def _nested(levels: int) -> str:
    """``{ user { user { … } } }``, ``levels`` deep."""
    return "{ user " * levels + "{ id }" + " }" * levels


# ==================================================================================================
# Aliased introspection
# ==================================================================================================


def test_introspection_is_measured_apart_from_the_versions_own_fields() -> None:
    schema = build_schema(SMALL_SDL)
    measure = _measure(schema, "{ __schema { types { name } } greeting __typename }")
    assert (measure.depth, measure.complexity) == (1, 1)
    # __schema (1) + types (1) + name once per type.
    assert measure.introspection == 2 + len(schema.type_map)
    assert _measure(schema, "{ __typename user { __typename } }").introspection == 0


def test_introspection_budget_is_a_multiple_of_the_standard_query() -> None:
    schema = build_schema(_wide_sdl())
    standard = _measure(schema, FULL_INTROSPECTION).introspection
    assert standard > 0
    assert introspection_budget(schema) == INTROSPECTION_BUDGET_FACTOR * standard


@pytest.mark.parametrize("sdl", [SMALL_SDL, _wide_sdl()], ids=["small", "wide"])
def test_the_standard_introspection_query_is_served_under_default_limits(sdl: str) -> None:
    result = _serve(_route(sdl), FULL_INTROSPECTION)
    assert "errors" not in result.body
    names = {entry["name"] for entry in result.body["data"]["__schema"]["types"]}
    assert "Query" in names


@pytest.mark.parametrize("aliases", [4, 20, 60])
def test_aliased_introspection_is_refused_before_it_executes(aliases: int) -> None:
    route = _route(_wide_sdl())
    query = "query {" + " ".join(f"a{i}: {NESTED_INTROSPECTION}" for i in range(aliases)) + "}"
    started = time.perf_counter()
    result = _serve(route, query)
    elapsed = time.perf_counter() - started
    assert _codes(result) == [CODE_MAX_COMPLEXITY]
    extensions = result.body["errors"][0]["extensions"]
    assert extensions["introspectionCost"] > extensions["maxIntrospectionCost"] == introspection_budget(route.schema)
    assert "data" not in result.body
    assert elapsed < TIME_BOUND_SECONDS


def test_introspection_within_the_budget_is_served() -> None:
    # Twice the ticket's selection costs less than twice the standard query, so it still runs.
    route = _route(_wide_sdl())
    result = _serve(route, f"{{ a: {NESTED_INTROSPECTION} b: {NESTED_INTROSPECTION} }}")
    assert "errors" not in result.body
    assert len(result.body["data"]["a"]["types"]) == len(route.schema.type_map)


def test_one_introspection_selection_that_nests_lists_is_refused() -> None:
    # graphql-core's own introspection-depth rule refuses this one during validation.
    route = _route(_wide_sdl())
    result = _serve(route, "{ __schema { types { fields { type { fields { type { fields { name } } } } } } } }")
    assert result.body["errors"]
    assert "data" not in result.body


def test_aliased_type_lookups_share_the_introspection_budget() -> None:
    route = _route(_wide_sdl())
    one = '__type(name: "T0") { fields { type { fields { ' + "name " * 150 + "} } } }"
    result = _serve(route, "{" + " ".join(f"a{i}: {one}" for i in range(10)) + "}")
    assert _codes(result) == [CODE_MAX_COMPLEXITY]
    small = _serve(route, '{ __type(name: "T0") { name fields { name } } }')
    assert small.body["data"]["__type"]["name"] == "T0"


# ==================================================================================================
# Fragment fan-out
# ==================================================================================================


@pytest.mark.parametrize("levels", [10, 20, 40, 80])
def test_measuring_a_fragment_fan_out_is_linear(levels: int) -> None:
    schema = build_schema(SMALL_SDL)
    started = time.perf_counter()
    measure = _measure(schema, _fan_out(levels, "greeting"))
    elapsed = time.perf_counter() - started
    assert measure.complexity == 2**levels
    assert measure.depth == 1
    assert elapsed < TIME_BOUND_SECONDS


@pytest.mark.parametrize("levels", [20, 40, 80])
def test_root_field_names_expand_each_fragment_once(levels: int) -> None:
    document = parse(_fan_out(levels, "greeting user { id }"))
    fragments = {node.name.value: node for node in document.definitions if isinstance(node, FragmentDefinitionNode)}
    started = time.perf_counter()
    names = root_field_names(document.definitions[0].selection_set, fragments)  # type: ignore[union-attr]
    assert names == ("greeting", "user")
    assert time.perf_counter() - started < TIME_BOUND_SECONDS


def test_root_field_names_keep_order_and_skip_introspection() -> None:
    document = parse("{ b: users { id } ...A __typename greeting } fragment A on Query { user { id } users { id } }")
    fragments = {node.name.value: node for node in document.definitions if isinstance(node, FragmentDefinitionNode)}
    names = root_field_names(document.definitions[0].selection_set, fragments)  # type: ignore[union-attr]
    assert names == ("users", "user", "greeting")


@pytest.mark.parametrize("levels", [20, 40])
def test_a_fragment_fan_out_is_answered_in_bounded_time(levels: int) -> None:
    route = _route()
    started = time.perf_counter()
    costly = _serve(route, _fan_out(levels, "greeting"))
    free = _serve(route, _fan_out(levels, "__typename"))
    elapsed = time.perf_counter() - started
    assert _codes(costly) == [CODE_MAX_COMPLEXITY]
    assert costly.body["errors"][0]["extensions"]["complexity"] == 2**levels
    assert free.body == {"data": {"__typename": "Query"}}
    assert elapsed < TIME_BOUND_SECONDS


def test_a_fragment_cycle_is_measured_without_looping() -> None:
    schema = build_schema(SMALL_SDL)
    # Validation forbids the cycle; the measurer must still terminate if it is ever handed one.
    measure = _measure(schema, "{ ...A } fragment A on Query { greeting ...B } fragment B on Query { ...A }")
    assert measure.complexity == 1


# ==================================================================================================
# Deep nesting, tokens and request size
# ==================================================================================================


@pytest.mark.parametrize("levels", [MAX_NESTING + 1, 300, 3000])
def test_deep_nesting_is_an_errors_document_not_a_recursion_error(levels: int) -> None:
    started = time.perf_counter()
    result = _serve(_route(graphql={"maxDepth": 50}), _nested(levels))
    assert result.status == 200
    assert _codes(result) == [CODE_MAX_DEPTH]
    assert result.body["errors"][0]["extensions"]["maxNesting"] == MAX_NESTING
    assert time.perf_counter() - started < TIME_BOUND_SECONDS


def test_deeply_nested_list_literals_are_refused_too() -> None:
    query = "{ user(id: " + "[" * 500 + "]" * 500 + ") { id } }"
    assert _codes(_serve(_route(), query)) == [CODE_MAX_DEPTH]


def test_nesting_just_inside_the_limit_reaches_the_depth_cap() -> None:
    result = _serve(_route(graphql={"maxDepth": 50}), _nested(MAX_NESTING - 2))
    assert _codes(result) == [CODE_MAX_DEPTH]
    assert result.body["errors"][0]["extensions"]["maxDepth"] == 50


def test_a_recursion_error_while_preparing_is_reported_as_max_depth(monkeypatch: pytest.MonkeyPatch) -> None:
    def overflow(*_args: Any, **_kwargs: Any) -> Any:
        raise RecursionError

    monkeypatch.setattr(graphql_transport, "validate", overflow)
    assert _codes(_serve(_route(), "{ greeting }")) == [CODE_MAX_DEPTH]


def test_a_recursion_error_while_executing_is_reported_as_max_depth(monkeypatch: pytest.MonkeyPatch) -> None:
    def overflow(*_args: Any, **_kwargs: Any) -> Any:
        raise RecursionError

    monkeypatch.setattr(graphql_transport, "execute", overflow)
    assert _codes(_serve(_route(), "{ greeting }")) == [CODE_MAX_DEPTH]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("{ a { b } }", 2),
        ("{ a(x: [[1]], y: {k: 1}) }", 4),
        ('{ a(x: "{{{{[[((") }', 2),
        ('{ a(x: "\\"{{{{") }', 2),
        ('{ a(x: """ {{{ \\""" {{{ """) { b { c } } }', 3),
        ("{ a # {{{{{{\n }", 1),
        ("{ a # {{{{{{", 1),
        ('{ a(x: "unterminated {{{', 2),
        ("}}} { a }", 1),
        ("", 0),
    ],
)
def test_nesting_depth_counts_brackets_outside_strings_and_comments(query: str, expected: int) -> None:
    assert nesting_depth(query) == expected


def test_a_document_over_the_token_limit_is_a_syntax_error() -> None:
    query = "{ " + " ".join(f"a{i}: greeting" for i in range(MAX_TOKENS // 3 + 10)) + " }"
    assert len(query) < MAX_REQUEST_BYTES
    result = _serve(_route(), query)
    assert result.status == 200
    assert f"more than {MAX_TOKENS} tokens" in result.body["errors"][0]["message"]


def test_a_query_over_the_size_limit_is_refused_unparsed() -> None:
    for request in (
        _post("#" + "x" * MAX_REQUEST_BYTES + "\n{ greeting }"),
        GraphQlHttpRequest(method="GET", query={"query": ("#" + "x" * MAX_REQUEST_BYTES,)}),
        GraphQlHttpRequest(method="POST", body_present=True, body_too_large=True),
    ):
        result = asyncio.run(serve_graphql(_route(), request, tenant=TENANT))
        assert result.status == 413
        assert _codes(result) == [CODE_REQUEST_TOO_LARGE]
        assert result.body["errors"][0]["extensions"]["maxBytes"] == MAX_REQUEST_BYTES


def _starlette_request(body: bytes) -> Any:
    """A Starlette POST request that delivers ``body``."""
    from starlette.requests import Request

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": body, "more_body": False}

    scope = {"type": "http", "method": "POST", "path": "/graphql", "query_string": b"", "headers": []}
    return Request(scope, receive)


def test_an_oversized_body_is_flagged_and_not_parsed() -> None:
    oversized = b'{"query": "{ greeting }", "pad": "' + b"x" * MAX_REQUEST_BYTES + b'"}'
    flagged = asyncio.run(graphql_http_request(_starlette_request(oversized)))
    assert flagged.body_too_large and flagged.body is None and not flagged.body_invalid
    normal = asyncio.run(graphql_http_request(_starlette_request(b'{"query": "{ greeting }"}')))
    assert not normal.body_too_large and normal.body == {"query": "{ greeting }"}


def test_a_deeply_nested_json_body_is_a_400_not_a_recursion_error() -> None:
    # json.loads raises RecursionError, not JSONDecodeError, on input nested this deep.
    nested = b"[" * 100_000
    assert len(nested) < MAX_REQUEST_BYTES
    request = asyncio.run(graphql_http_request(_starlette_request(nested)))
    assert request.body_invalid and request.body is None
    result = asyncio.run(serve_graphql(_route(), request, tenant=TENANT))
    assert result.status == 400
    assert _codes(result) == [graphql_transport.CODE_BAD_REQUEST]


def test_deeply_nested_json_variables_on_a_get_are_a_400() -> None:
    request = GraphQlHttpRequest(method="GET", query={"query": ("{ greeting }",), "variables": ("[" * 100_000,)})
    result = asyncio.run(serve_graphql(_route(), request, tenant=TENANT))
    assert result.status == 400
    assert _codes(result) == [graphql_transport.CODE_BAD_REQUEST]


# ==================================================================================================
# Execution: off the loop, under ceilings
# ==================================================================================================


def test_prepare_and_execute_run_in_a_worker_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    threads: dict[str, threading.Thread] = {}
    prepare, execute = graphql_transport._prepare_document, graphql_transport._execute

    def spy_prepare(*args: Any) -> Any:
        threads["prepare"] = threading.current_thread()
        return prepare(*args)

    def spy_execute(*args: Any) -> Any:
        threads["execute"] = threading.current_thread()
        return execute(*args)

    monkeypatch.setattr(graphql_transport, "_prepare_document", spy_prepare)
    monkeypatch.setattr(graphql_transport, "_execute", spy_execute)
    result = _serve(_route(), "{ greeting }")
    assert "errors" not in result.body
    assert threads["prepare"] is not threading.main_thread()
    assert threads["execute"] is not threading.main_thread()


def test_the_event_loop_keeps_running_while_a_document_executes(monkeypatch: pytest.MonkeyPatch) -> None:
    execute = graphql_transport._execute
    ticks = 0

    def slow_execute(*args: Any) -> Any:
        time.sleep(0.2)
        return execute(*args)

    monkeypatch.setattr(graphql_transport, "_execute", slow_execute)

    async def scenario() -> GraphQlHttpResult:
        nonlocal ticks

        async def tick() -> None:
            nonlocal ticks
            while True:
                await asyncio.sleep(0.01)
                ticks += 1

        ticker = asyncio.create_task(tick())
        try:
            return await serve_graphql(_route(), _post("{ greeting }"), tenant=TENANT)
        finally:
            ticker.cancel()

    result = asyncio.run(scenario())
    assert "errors" not in result.body
    assert ticks >= 5


def test_work_that_outlives_its_deadline_is_a_503_errors_document(monkeypatch: pytest.MonkeyPatch) -> None:
    async def too_slow(*_args: Any, **_kwargs: Any) -> Any:
        raise SpecWorkTimeoutError("too slow")

    monkeypatch.setattr(graphql_transport, "run_spec_work", too_slow)
    result = _serve(_route(), "{ greeting }")
    assert result.status == 503
    assert _codes(result) == [CODE_TIMEOUT]


def test_execution_stops_itself_at_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    # run_spec_work cannot stop its thread, so the field middleware checks the clock itself.
    monkeypatch.setattr(graphql_transport, "SPEC_WORK_TIMEOUT_SECONDS", -1.0)
    resolved: list[str] = []
    route = _route()
    resolver = GraphQlValueResolver(schema=route.schema, examples=route.examples, fixtures={}, seed=1, list_length=3)
    resolve_field = resolver.resolve_field

    def spy(source: Any, info: Any, **arguments: Any) -> Any:
        resolved.append(info.field_name)
        return resolve_field(source, info, **arguments)

    monkeypatch.setattr(resolver, "resolve_field", spy)
    prepared = graphql_transport._prepare_document(route.schema, "{ users { id name } }", None, 3)
    assert isinstance(prepared, PreparedDocument)
    result = graphql_transport._execute(route.schema, prepared, None, None, resolver, 1000)
    assert isinstance(result, GraphQlHttpResult)
    assert result.status == 503
    assert _codes(result) == [CODE_TIMEOUT]
    assert resolved == []


def test_typename_repeated_inside_lists_stops_at_the_field_ceiling() -> None:
    # __typename is free in the complexity score, so only the execution ceiling bounds this.
    route = _route(graphql={"listLength": 50, "maxComplexity": 6000})
    aliases = " ".join(f"a{i}: __typename" for i in range(40))
    query = f"{{ users {{ posts {{ author {{ posts {{ {aliases} }} }} }} }} }}"
    started = time.perf_counter()
    result = _serve(route, query)
    assert _codes(result) == [CODE_RESPONSE_TOO_LARGE]
    assert result.body["errors"][0]["extensions"]["maxFields"] == graphql_transport._field_ceiling(route)
    assert "data" not in result.body
    assert result.operation == "query"
    assert time.perf_counter() - started < 10.0


def test_the_field_ceiling_counts_introspection_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(graphql_transport, "_field_ceiling", lambda _route: 5)
    route = _route()
    assert _codes(_serve(route, "{ __schema { types { name } } }")) == [CODE_RESPONSE_TOO_LARGE]
    assert _serve(route, "{ greeting }").body["data"]["greeting"] is not None


def test_a_response_over_the_size_ceiling_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(graphql_transport, "MAX_RESPONSE_BYTES", 64)
    route = _route()
    result = _serve(route, "{ users { id name } }")
    assert _codes(result) == [CODE_RESPONSE_TOO_LARGE]
    assert result.body["errors"][0]["extensions"]["maxBytes"] == 64
    assert "errors" not in _serve(route, "{ __typename }").body


def test_abstract_members_are_sorted_once_per_request(monkeypatch: pytest.MonkeyPatch) -> None:
    route = _route()
    calls = 0
    original = route.schema.get_possible_types

    def counting(abstract_type: Any) -> Any:
        nonlocal calls
        calls += 1
        return original(abstract_type)

    monkeypatch.setattr(route.schema, "get_possible_types", counting)
    resolver = GraphQlValueResolver(schema=route.schema, examples=route.examples, fixtures={}, seed=1, list_length=3)
    hit = route.schema.get_type("Hit")
    values = [resolver.synthesize(hit, field_name="hits", path_key=f"hits/{index}") for index in range(20)]
    assert {value["__typename"] for value in values} <= {"Post", "User"}
    assert resolver.resolve_type({"__typename": "User"}, None, hit) == "User"  # type: ignore[arg-type]
    assert resolver.resolve_type({}, None, hit) == "Post"  # type: ignore[arg-type]
    assert calls == 1


# ==================================================================================================
# The validated-document cache
# ==================================================================================================


def test_a_repeated_document_is_prepared_once(monkeypatch: pytest.MonkeyPatch) -> None:
    prepare = graphql_transport._prepare_document
    prepared: list[str] = []

    def spy(schema: Any, query: str, *rest: Any) -> Any:
        prepared.append(query)
        return prepare(schema, query, *rest)

    monkeypatch.setattr(graphql_transport, "_prepare_document", spy)
    route = _route()
    first = _serve(route, "{ users { id } }")
    second = _serve(route, "{ users { id } }")
    assert first.body == second.body
    assert prepared == ["{ users { id } }"]
    # Another schema, even with the same SDL, validates the document again.
    _serve(_route(), "{ users { id } }")
    assert len(prepared) == 2


def test_a_cached_document_is_still_held_to_the_routes_limits() -> None:
    route = _route(graphql={"maxDepth": 1})
    for _ in range(2):
        assert _codes(_serve(route, "{ user { id } }")) == [CODE_MAX_DEPTH]


def test_rejected_documents_are_not_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    cache = DocumentCache()
    monkeypatch.setattr(graphql_transport, "_DOCUMENTS", cache)
    route = _route()
    _serve(route, "{ nope }")
    _serve(route, "{ greeting ")
    assert len(cache) == 0
    _serve(route, "{ greeting }")
    assert len(cache) == 1


def _prepared(schema: GraphQLSchema, query: str = "{ greeting }") -> PreparedDocument:
    """Prepare ``query`` against ``schema`` (it must be valid)."""
    prepared = graphql_transport._prepare_document(schema, query, None, 3)
    assert isinstance(prepared, PreparedDocument)
    return prepared


def test_document_cache_is_keyed_by_schema_query_operation_and_list_length() -> None:
    cache = DocumentCache()
    schema, other = build_schema(SMALL_SDL), build_schema(SMALL_SDL)
    prepared = _prepared(schema)
    cache.put(schema, "{ greeting }", None, 3, prepared)
    assert cache.get(schema, "{ greeting }", None, 3) is prepared
    assert cache.get(other, "{ greeting }", None, 3) is None
    assert cache.get(schema, "{ greeting } ", None, 3) is None
    assert cache.get(schema, "{ greeting }", "Named", 3) is None
    assert cache.get(schema, "{ greeting }", None, 4) is None


def test_document_cache_drops_the_least_recently_used_and_skips_long_queries() -> None:
    cache = DocumentCache(max_entries=2, max_query_chars=20)
    schema = build_schema(SMALL_SDL)
    prepared = _prepared(schema)
    cache.put(schema, "{ a: greeting }", None, 3, prepared)
    cache.put(schema, "{ b: greeting }", None, 3, prepared)
    assert cache.get(schema, "{ a: greeting }", None, 3) is prepared
    cache.put(schema, "{ c: greeting }", None, 3, prepared)
    assert len(cache) == 2
    assert cache.get(schema, "{ b: greeting }", None, 3) is None
    assert cache.get(schema, "{ a: greeting }", None, 3) is prepared
    long_query = "{ greeting }" + " " * 20
    cache.put(schema, long_query, None, 3, prepared)
    assert cache.get(schema, long_query, None, 3) is None
    assert len(cache) == 2


def test_document_cache_ignores_an_entry_whose_schema_is_gone() -> None:
    cache = DocumentCache()
    schema = build_schema(SMALL_SDL)
    cache.put(schema, "{ greeting }", None, 3, _prepared(schema))
    replacement = build_schema(SMALL_SDL)
    # Simulate the old schema's id being handed to a new schema after it was collected.
    (key,) = cache._entries
    cache._entries[(id(replacement), *key[1:])] = cache._entries.pop(key)
    assert cache.get(replacement, "{ greeting }", None, 3) is None
    assert len(cache) == 0


# ==================================================================================================
# GraphiQL and capture
# ==================================================================================================


def test_graphiql_assets_carry_subresource_integrity() -> None:
    page = graphiql_page("https://mock.example/a/b/1/graphql", title="a/b/1")
    tags = [tag for tag in page.split("<") if "unpkg.com" in tag]
    assert len(tags) == 4
    for tag in tags:
        assert re.search(r'integrity="sha384-[A-Za-z0-9+/]{64}"', tag), tag
        assert 'crossorigin="anonymous"' in tag
    assert len({re.search(r'integrity="([^"]+)"', tag).group(1) for tag in tags}) == 4  # type: ignore[union-attr]


def test_capturing_a_document_too_deep_to_parse_records_a_rejection() -> None:
    request = _post(_nested(3000))
    result = asyncio.run(serve_graphql(_route(), request, tenant=TENANT))
    outcome = capture_graphql_operation(
        None,
        ConsumerTag(consumer="web", version="1.0.0"),
        request,
        result,
        version_id=uuid4(),
        project="people",
        version="1.0.0",
        api_key=None,
    )
    assert outcome[0] == "not-recorded"


def test_capture_does_not_parse_a_document_over_the_token_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    # Capture runs on the event loop, and graphql_operation parses with no token limit of its own.
    named: list[str] = []
    graphql_operation = graphql_transport.graphql_operation

    def spy(query: str, operation_name: str | None = None) -> Any:
        named.append(query)
        return graphql_operation(query, operation_name)

    monkeypatch.setattr(graphql_transport, "graphql_operation", spy)
    flat = "{ " + "a " * 40_000 + "}"
    assert len(flat) < 100_000  # under MAX_GRAPHQL_QUERY_CHARS, so graphql_operation would parse it
    for query in (flat, _nested(3000), "{ greeting "):
        request = _post(query)
        result = asyncio.run(serve_graphql(_route(), request, tenant=TENANT))
        started = time.perf_counter()
        outcome = capture_graphql_operation(
            None,
            ConsumerTag(consumer="web", version="1.0.0"),
            request,
            result,
            version_id=uuid4(),
            project="people",
            version="1.0.0",
            api_key=None,
        )
        assert outcome[0] == "not-recorded"
        assert time.perf_counter() - started < TIME_BOUND_SECONDS
    assert named == []
    request = _post("{ greeting }")
    result = asyncio.run(serve_graphql(_route(), request, tenant=TENANT))
    capture_graphql_operation(
        None,
        ConsumerTag(consumer="web", version="1.0.0"),
        request,
        result,
        version_id=uuid4(),
        project="people",
        version="1.0.0",
        api_key=None,
    )
    assert named == ["{ greeting }"]
