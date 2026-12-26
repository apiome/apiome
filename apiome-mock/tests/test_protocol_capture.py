"""Field usage and other protocols in consumer capture — PFX-9.8 (#7326).

* Field-usage reports: the mock route resolves each item to an operation, queues it with no I/O,
  and the flush merges it into one row per session and operation, in the calls' transaction. A
  report never opens a session; one without a session, or with too many paths, is counted.
* GraphQL operations, gRPC calls and event messages are queued with their ``protocol``.
* Round trip per protocol: what the mock records here becomes a pact the PFX-3.7 / PFX-3.6 readers
  accept (the REST engine is imported, as the mock already imports ``app``).
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from datetime import timedelta
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from app.pact_capture import CaptureHeaderProblem, ConsumerTag
from app.pact_field_usage import MAX_PATHS_PER_OPERATION, read_steps
from app.pact_generate import GenerateOptions, generate_pact
from app.pact_generate_spec import SpecView
from fastapi.testclient import TestClient

from apiome_mock.api_key import ValidatedApiKey
from apiome_mock.capture_access import CaptureCaller
from apiome_mock.consumer_capture import (
    CaptureLink,
    ConsumerCaptureRecorder,
    PendingUsage,
    SessionState,
    allocate_usage,
)
from apiome_mock.graphql_transport import (
    GraphQlHttpRequest,
    GraphQlHttpResult,
    capture_graphql_operation,
    graphql_capture_origin,
)
from apiome_mock.protocol_capture import (
    MAX_MESSAGES_PER_SUBSCRIPTION,
    MessageCapture,
    consumer_for,
    submit_protocol_call,
)
from test_consumer_capture import KEY as API_KEY
from test_consumer_capture import NOW, TAGGED, VERSION_ID, CaptureWorld, _pending, _recorder, app_env  # noqa: F401
from test_request_path_no_db import TENANT_ID, CountingPool

TAG = ConsumerTag("orders-ui", "3.4.0")
KEY = (VERSION_ID, "orders-ui", "3.4.0")


class UsageWorld(CaptureWorld):
    """:class:`CaptureWorld` plus the field-usage table and the access row's version id."""

    def __init__(self) -> None:
        super().__init__()
        self.usage: dict[tuple[Any, str], dict[str, Any]] = {}

    def respond(self, sql: str, params: Any) -> list[dict[str, Any]]:
        if "AS mock_mode" in sql:
            return [{**row, "version_id": VERSION_ID} for row in super().respond(sql, params)]
        if "FROM apiome.mock_consumer_capture_field_usage" in sql and "FOR UPDATE" in sql:
            wanted = set(zip(params["u_session"], params["u_operation"], strict=True))
            return [
                {"session_id": key[0], "operation": key[1], "paths": row["paths"]}
                for key, row in self.usage.items()
                if key in wanted
            ]
        if "INSERT INTO apiome.mock_consumer_capture_field_usage" in sql:
            for i, sid in enumerate(params["session_id"]):
                key = (sid, params["operation"][i])
                row = self.usage.setdefault(key, {"reports": 0})
                row["paths"] = json.loads(params["paths"][i])
                row["reports"] += params["reports"][i]
                row["source"] = params["source"][i]
            return []
        return super().respond(sql, params)


def _usage(operation: str = "GET /pets", paths: tuple[str, ...] = ("$.id",), *, tag: ConsumerTag = TAG) -> PendingUsage:
    return PendingUsage(VERSION_ID, tag, operation, paths, "sdk", NOW)


def _session(call_count: int = 1) -> SessionState:
    return SessionState(id=uuid4(), tenant_id=TENANT_ID, call_count=call_count, refused={})


# =================================================================================================
# allocate_usage (pure)
# =================================================================================================


class TestAllocateUsage:
    def test_items_merge_into_one_row_per_session_and_operation(self) -> None:
        session = _session()
        allocation = allocate_usage(
            [_usage(paths=("$.id",)), _usage(paths=("$.name", "$.id")), _usage("GET /pets/{id}", ("$",))],
            sessions={KEY: session},
            tenant_of={VERSION_ID: TENANT_ID},
            existing={(session.id, "GET /pets"): ["$.tag"]},
        )
        rows = {row["operation"]: row for row in allocation.rows}
        assert rows["GET /pets"]["paths"] == ["$.id", "$.name", "$.tag"]
        assert rows["GET /pets"]["reports"] == 2
        assert rows["GET /pets/{id}"]["paths"] == ["$"]
        assert allocation.session_refusals == {} and allocation.tenant_refusals == {}

    def test_a_report_without_a_session_is_counted_on_the_tenant(self) -> None:
        allocation = allocate_usage([_usage()], sessions={}, tenant_of={VERSION_ID: TENANT_ID}, existing={})
        assert allocation.rows == []
        assert allocation.tenant_refusals == {TENANT_ID: Counter({"usage-without-session": 1})}

    def test_paths_beyond_the_bound_are_counted_on_the_session(self) -> None:
        session = _session()
        full = [f"$.f{i}" for i in range(MAX_PATHS_PER_OPERATION)]
        allocation = allocate_usage(
            [_usage(paths=("$.extra",))],
            sessions={KEY: session},
            tenant_of={VERSION_ID: TENANT_ID},
            existing={(session.id, "GET /pets"): full},
        )
        assert len(allocation.rows[0]["paths"]) == MAX_PATHS_PER_OPERATION
        assert allocation.session_refusals == {session.id: Counter({"field-usage-full": 1})}

    def test_a_deleted_version_is_skipped(self) -> None:
        assert allocate_usage([_usage()], sessions={}, tenant_of={}, existing={}).tenant_refusals == {}


# =================================================================================================
# The recorder
# =================================================================================================


def test_usage_is_written_in_the_calls_transaction_and_never_opens_a_session() -> None:
    world = UsageWorld()
    recorder, pool = _recorder(world)

    async def scenario() -> None:
        assert recorder.submit(_pending())
        assert recorder.submit_usage(_usage(paths=("$[*].id",)))
        assert recorder.submit_usage(_usage(tag=ConsumerTag("nobody", "1.0.0")))
        await recorder.flush()

    asyncio.run(scenario())
    assert pool.transactions == 1
    assert list(world.sessions) == [KEY]  # the usage-only consumer got no session
    [(session_id, operation)] = list(world.usage)
    assert operation == "GET /pets" and world.usage[(session_id, operation)]["paths"] == ["$[*].id"]
    assert world.tenant_refusals and world.tenant_refusals[0][2] == "usage-without-session"
    assert recorder.pending_usage() == 0


def test_a_later_report_unions_with_what_is_stored() -> None:
    world = UsageWorld()
    recorder, _ = _recorder(world)

    async def scenario() -> None:
        recorder.submit(_pending())
        recorder.submit_usage(_usage(paths=("$.a",)))
        await recorder.flush()
        recorder.submit_usage(_usage(paths=("$.b",)))
        await recorder.flush()

    asyncio.run(scenario())
    row = next(iter(world.usage.values()))
    assert row["paths"] == ["$.a", "$.b"] and row["reports"] == 2


def test_usage_shares_the_queue_bound_with_calls() -> None:
    recorder, _ = _recorder(UsageWorld(), max_pending=1)
    assert recorder.submit(_pending())
    assert recorder.submit_usage(_usage()) is False


def test_a_protocol_call_is_inserted_with_its_protocol() -> None:
    world = UsageWorld()
    recorder, _ = _recorder(world)
    outcome = submit_protocol_call(
        recorder,
        TAG,
        version_id=VERSION_ID,
        project="petstore",
        version="1.0.0",
        protocol="grpc",
        method="GRPC",
        path="/pets.Pets/Get",
        template="/pets.Pets/Get",
        operation_key="grpc /pets.Pets/Get",
        status=0,
        origin="spec",
        request_body={"id": "1"},
        request_headers={"x-api-key": "secret", "x-trace": "t"},
        response_body={"id": "1", "name": "Rex"},
    )
    assert outcome == ("queued", "orders-ui@3.4.0")
    asyncio.run(recorder.flush())
    stored = world.calls[0]
    assert stored["protocol"] == "grpc" and stored["status"] == 0 and stored["method"] == "GRPC"
    assert "x-api-key" not in json.loads(stored["request"])["headers"]
    assert json.loads(stored["response"])["body"] == {"id": "1", "name": "Rex"}


class TestSubmitOutcomes:
    def _submit(self, recorder: Any, consumer: Any) -> Any:
        return submit_protocol_call(
            recorder,
            consumer,
            version_id=VERSION_ID,
            project="p",
            version="v",
            protocol="message",
            method="MESSAGE",
            path="c",
            template="c",
            operation_key="message c",
            status=200,
            origin="spec",
        )

    def test_a_tag_problem_is_reported(self) -> None:
        assert self._submit(None, CaptureHeaderProblem("invalid-tag", "bad tag")) == ("not-recorded", "bad tag")

    def test_a_link_of_another_version_is_refused(self) -> None:
        link = CaptureLink(uuid4(), uuid4(), TAG, NOW + timedelta(days=1))
        assert self._submit(None, link)[0] == "not-recorded"

    def test_no_recorder_is_reported(self) -> None:
        assert "not available" in self._submit(None, TAG)[1]

    def test_a_full_queue_is_reported(self) -> None:
        recorder, _ = _recorder(UsageWorld(), max_pending=0)
        assert "Too many calls" in self._submit(recorder, TAG)[1]

    def test_consumer_for_prefers_the_link_and_ignores_proxy_values(self) -> None:
        link = CaptureLink(uuid4(), VERSION_ID, TAG, NOW)
        caller = CaptureCaller(api_key_id=uuid4())
        assert consumer_for("other@1", link, caller=None) is link
        assert consumer_for("record", caller=caller) is None and consumer_for(None, caller=caller) is None
        assert consumer_for("a@1", caller=caller) == ConsumerTag("a", "1")


def test_a_subscription_records_only_its_first_messages() -> None:
    world = UsageWorld()
    recorder, _ = _recorder(world)
    recording = MessageCapture(
        recorder,
        TAG,
        version_id=VERSION_ID,
        project="p",
        version="v",
        channel_key="created",
        address="pets.created",
        transport="ws",
    )
    assert recording.header_pairs() == [("X-Mock-Capture", "queued"), ("X-Mock-Capture-Session", "orders-ui@3.4.0")]
    for index in range(MAX_MESSAGES_PER_SUBSCRIPTION + 5):
        recording.record("PetCreated", {"id": index})
    assert recorder.pending() == MAX_MESSAGES_PER_SUBSCRIPTION
    asyncio.run(recorder.flush())
    first = world.calls[0]
    assert (first["protocol"], first["method"], first["path"], first["path_template"]) == (
        "message",
        "MESSAGE",
        "pets.created",
        "created",
    )
    assert first["operation_key"] == "message created"
    assert json.loads(first["request"])["body"] == {
        "channel": "pets.created",
        "message": "PetCreated",
        "transport": "ws",
    }


def test_a_subscription_with_a_bad_tag_says_why_and_records_nothing() -> None:
    recorder, _ = _recorder(UsageWorld())
    recording = MessageCapture(
        recorder,
        CaptureHeaderProblem("invalid-tag", "X-Mock-Capture must be <consumer>@<version>."),
        version_id=VERSION_ID,
        project="p",
        version="v",
        channel_key="c",
        address="c",
        transport="sse",
    )
    recording.record("M", {"id": 1})
    assert recording.header_pairs()[0] == ("X-Mock-Capture", "not-recorded")
    assert recorder.pending() == 0


# =================================================================================================
# GraphQL
# =================================================================================================


def _graphql_request(query: str, operation_name: str | None = None) -> GraphQlHttpRequest:
    body: dict[str, Any] = {"query": query}
    if operation_name:
        body["operationName"] = operation_name
    return GraphQlHttpRequest(
        method="POST", headers={"content-type": "application/json"}, query={}, body=body, body_present=True
    )


class TestGraphqlCapture:
    def test_origins(self) -> None:
        ok = GraphQlHttpResult(status=200, body={"data": {"a": 1}}, headers={})
        assert graphql_capture_origin(ok) == "spec"
        assert graphql_capture_origin(GraphQlHttpResult(200, {"data": {"a": 1}}, {}, scenario="s")) == "scenario"
        assert graphql_capture_origin(GraphQlHttpResult(200, {"errors": [{"message": "x"}]}, {})) == "rejected"
        assert graphql_capture_origin(GraphQlHttpResult(405, {"errors": []}, {})) == "rejected"
        assert (
            graphql_capture_origin(GraphQlHttpResult(200, {"data": {"a": None}}, {"X-Mock-Chaos": "error"})) == "chaos"
        )

    def test_a_named_operation_is_queued_with_its_key(self) -> None:
        world = UsageWorld()
        recorder, _ = _recorder(world)
        result = GraphQlHttpResult(status=200, body={"data": {"pet": {"id": "1"}}}, headers={})
        outcome = capture_graphql_operation(
            recorder,
            TAG,
            _graphql_request("query GetPet { pet { id } }"),
            result,
            version_id=VERSION_ID,
            project="p",
            version="v",
            api_key=None,
        )
        assert outcome[0] == "queued"
        asyncio.run(recorder.flush())
        stored = world.calls[0]
        assert (stored["protocol"], stored["operation_key"], stored["path"]) == (
            "graphql",
            "graphql query GetPet",
            "/graphql",
        )
        assert json.loads(stored["request"])["body"] == {"query": "query GetPet { pet { id } }"}

    def test_a_document_that_does_not_parse_is_rejected_with_the_reason(self) -> None:
        world = UsageWorld()
        recorder, _ = _recorder(world)
        result = GraphQlHttpResult(
            status=200, body={"errors": [{"message": "Syntax Error: Expected Name"}]}, headers={}
        )
        capture_graphql_operation(
            recorder,
            TAG,
            _graphql_request("query {"),
            result,
            version_id=VERSION_ID,
            project="p",
            version="v",
            api_key=None,
        )
        asyncio.run(recorder.flush())
        assert world.calls[0]["origin"] == "rejected"
        assert "Syntax Error" in world.calls[0]["origin_detail"]


# =================================================================================================
# The field-usage route
# =================================================================================================


def _run(world: UsageWorld, requests: Any) -> tuple[CountingPool, list[Any]]:
    from test_consumer_capture import COMPILED

    pool = CountingPool(responder=world.respond)
    from apiome_mock.server import create_app

    with (
        patch("apiome_mock.server.create_async_pool", return_value=pool),
        patch("apiome_mock.handler.load_compiled_spec", return_value=COMPILED),
    ):
        with TestClient(create_app()) as client:
            results = requests(client, pool)
    return pool, results


URL = "/demo/petstore/1.0.0/__capture__/field-usage"


def test_a_report_is_queued_resolved_to_its_template_and_written_with_the_calls(app_env: None) -> None:  # noqa: F811
    world = UsageWorld()

    def requests(client: TestClient, pool: CountingPool) -> list[Any]:
        call = client.get("/demo/petstore/1.0.0/pets", headers=TAGGED)
        report = client.post(
            URL,
            content=json.dumps(
                {
                    "source": "browser",
                    "capture": "orders-ui@3.4.0",
                    "reports": [
                        {"method": "GET", "path": "/pets", "read": ["$[0].id"]},
                        {"method": "GET", "path": "/nowhere", "read": []},
                        {"operation": "GET /pets", "read": "nope"},
                    ],
                }
            ),
            headers={"content-type": "text/plain", **API_KEY},
        )
        return [call, report]

    _, (call, report) = _run(world, requests)
    assert call.headers["x-mock-capture"] == "queued"
    assert report.status_code == 202
    answer = report.json()
    assert answer["accepted"] == 1 and answer["session"] == "orders-ui@3.4.0"
    assert [item["index"] for item in sorted(answer["refused"], key=lambda r: r["index"])] == [1, 2]
    assert "matches no operation" in next(r for r in answer["refused"] if r["index"] == 1)["reason"]
    assert report.headers["access-control-allow-origin"] == "*"
    [(_, operation)] = list(world.usage)
    assert operation == "GET /pets" and world.usage[next(iter(world.usage))]["paths"] == ["$[*].id"]
    assert world.usage[next(iter(world.usage))]["source"] == "browser"


def test_an_untagged_or_unreadable_report_is_refused(app_env: None) -> None:  # noqa: F811
    def requests(client: TestClient, pool: CountingPool) -> list[Any]:
        return [
            client.post(URL, json={"reports": [{"operation": "GET /pets", "read": []}]}),
            client.post(URL, content=b"{", headers={"X-Mock-Capture": "a@1", **API_KEY}),
            client.post(
                URL,
                json={"reports": [{"operation": "GET /pets", "read": []}]},
                headers={"X-Mock-Capture": "bad", **API_KEY},
            ),
            client.post(URL, json={"reports": []}, headers={"X-Mock-Capture": "a@1", **API_KEY}),
        ]

    _, (untagged, not_json, bad_tag, empty) = _run(UsageWorld(), requests)
    assert untagged.status_code == 400 and "X-Mock-Capture" in untagged.json()["detail"]
    assert not_json.status_code == 400
    assert bad_tag.status_code == 400
    assert empty.status_code == 422 and empty.json()["refused"][0]["index"] is None


def test_a_report_for_a_disabled_mock_is_refused(app_env: None) -> None:  # noqa: F811
    world = UsageWorld()
    world.mock_enabled = False

    def requests(client: TestClient, pool: CountingPool) -> list[Any]:
        return [
            client.post(
                URL,
                json={"reports": [{"operation": "GET /pets", "read": []}]},
                headers={"X-Mock-Capture": "a@1", **API_KEY},
            )
        ]

    _, (response,) = _run(world, requests)
    assert response.status_code in (404, 503) and response.status_code != 202


def test_the_recorder_script_and_preflight(app_env: None) -> None:  # noqa: F811
    def requests(client: TestClient, pool: CountingPool) -> list[Any]:
        return [
            client.get("/demo/petstore/1.0.0/__capture__/recorder.js"),
            client.options(URL),
        ]

    _, (script, preflight) = _run(UsageWorld(), requests)
    assert script.status_code == 200 and "recordFieldUsage" in script.text
    assert script.headers["content-type"].startswith("application/javascript")
    assert preflight.status_code == 204 and "x-mock-capture" in preflight.headers["access-control-allow-headers"]


# =================================================================================================
# Round trip: what the mock records becomes a pact the verifiers read
# =================================================================================================


def test_round_trip_recorded_messages_become_a_message_pact_with_only_what_was_read() -> None:
    world = UsageWorld()
    recorder, _ = _recorder(world)
    recording = MessageCapture(
        recorder,
        TAG,
        version_id=VERSION_ID,
        project="p",
        version="v",
        channel_key="created",
        address="pets.created",
        transport="sse",
    )
    recording.record("PetCreated", {"id": 1, "name": "Rex"})
    recording.record("PetCreated", {"id": 2, "name": "Tom"})
    asyncio.run(recorder.flush())
    calls = [
        {
            **row,
            "id": index,
            "request": json.loads(row["request"]),
            "response": json.loads(row["response"]),
            "redactions": json.loads(row["redactions"]),
        }
        for index, row in enumerate(world.calls, start=1)
    ]
    generation = generate_pact(
        calls,
        spec=SpecView(None),
        consumer="orders-ui",
        provider="pets",
        options=GenerateOptions(fields="read", field_usage={"message created": read_steps(["$.id"])}),
    )
    interaction = generation.pact["interactions"][0]
    assert interaction["type"] == "Asynchronous/Messages"
    assert interaction["contents"]["content"] == {"id": 1}
    assert interaction["metadata"]["channel"] == "pets.created"


def test_a_recorder_with_no_pending_work_flushes_nothing() -> None:
    pool = CountingPool(responder=UsageWorld().respond)
    recorder = ConsumerCaptureRecorder(pool, flush_interval_seconds=60)  # type: ignore[arg-type]
    asyncio.run(recorder.flush())
    assert pool.transactions == 0


# =================================================================================================
# gRPC round trip: the runtime records a tagged call; the pact replays against the same descriptors
# =================================================================================================


class _GrpcContext:
    """The parts of a ``grpc.aio.ServicerContext`` the capture reads and writes."""

    def __init__(self, metadata: dict[str, str], peer: str = "ipv4:203.0.113.7:5000") -> None:
        self._peer = peer
        self._metadata = tuple(metadata.items())
        self.trailing: tuple[tuple[str, str], ...] = ()

    def peer(self) -> str:
        return self._peer

    def invocation_metadata(self) -> tuple[tuple[str, str], ...]:
        return self._metadata

    def set_trailing_metadata(self, metadata: tuple[tuple[str, str], ...]) -> None:
        self.trailing = metadata


def test_round_trip_a_tagged_grpc_call_becomes_a_plugin_pact_the_reader_replays() -> None:
    from app.pact_generate_grpc import GrpcDescriptors
    from app.pact_plugin_grpc import DescriptorCatalog, read_grpc_interaction
    from google.protobuf import json_format, message_factory

    from apiome_mock.canonical_compiler import compile_canonical_spec
    from apiome_mock.grpc_transport import GrpcMockRuntime
    from apiome_mock.proto_descriptor_builder import build_descriptor_set
    from test_grpc_transport import _rpc_loaded

    loaded = _rpc_loaded()
    compiled = compile_canonical_spec(loaded)
    world = UsageWorld()
    world.versions[loaded.revision_id] = {"version_id": loaded.revision_id, "tenant_id": TENANT_ID, "retention_days": 7}
    recorder, _ = _recorder(world)
    runtime = GrpcMockRuntime(pool=None, cache=None, settings=None, capture_recorder=recorder)  # type: ignore[arg-type]
    route = compiled.grpc_methods[0]
    pool = runtime._descriptor_pool(compiled)
    user_cls = message_factory.GetMessageClass(pool.FindMessageTypeByName("echo.v1.User"))
    request = user_cls(name="Ada").SerializeToString()
    reply = user_cls(name="Echoed")
    context = _GrpcContext({"x-mock-capture": "orders-ui@3.4.0"})

    # The handler passes the service as the call's path names it: fully qualified.
    key = ValidatedApiKey(id=uuid4(), tenant_id=TENANT_ID, tenant_slug="demo")
    runtime._capture(context, compiled, route, pool, request, reply, "echo.v1.EchoService", route.method_name, key)  # type: ignore[arg-type]
    assert dict(context.trailing)["x-mock-capture"] == "queued"
    asyncio.run(recorder.flush())
    stored = world.calls[0]
    assert stored["protocol"] == "grpc" and stored["status"] == 0

    calls = [
        {
            **stored,
            "id": 1,
            "request": json.loads(stored["request"]),
            "response": json.loads(stored["response"]),
            "redactions": json.loads(stored["redactions"]),
        }
    ]
    generation = generate_pact(
        calls,
        spec=SpecView(None),
        consumer="orders-ui",
        provider="echo",
        options=GenerateOptions(),
        grpc=GrpcDescriptors(build_descriptor_set(loaded.api)),
    )
    assert generation.pact is not None, generation.excluded
    interaction = generation.pact["interactions"][0]
    read, problem = read_grpc_interaction(interaction, "/interactions/0", DescriptorCatalog(generation.pact))
    assert problem is None and read is not None
    assert read.message == {"name": "Ada"}
    assert read.body == json_format.MessageToDict(reply)


def test_an_untagged_grpc_call_is_not_recorded() -> None:
    from apiome_mock.canonical_compiler import compile_canonical_spec
    from apiome_mock.grpc_transport import GrpcMockRuntime
    from test_grpc_transport import _rpc_loaded

    compiled = compile_canonical_spec(_rpc_loaded())
    recorder, _ = _recorder(UsageWorld())
    runtime = GrpcMockRuntime(pool=None, cache=None, settings=None, capture_recorder=recorder)  # type: ignore[arg-type]
    route = compiled.grpc_methods[0]
    context = _GrpcContext({})
    runtime._capture(
        context,
        compiled,
        route,
        runtime._descriptor_pool(compiled),
        b"",
        None,
        route.service_name,
        route.method_name,
        None,
    )  # type: ignore[arg-type]
    assert recorder.pending() == 0 and context.trailing == ()


def test_the_reply_type_resolves_by_its_full_name() -> None:
    from apiome_mock.canonical_compiler import compile_canonical_spec
    from apiome_mock.grpc_transport import GrpcMockRuntime
    from test_grpc_transport import _rpc_loaded

    compiled = compile_canonical_spec(_rpc_loaded())
    runtime = GrpcMockRuntime(pool=None, cache=None, settings=None)  # type: ignore[arg-type]
    pool = runtime._descriptor_pool(compiled)
    message_cls = runtime._response_message_type(pool, compiled.grpc_methods[0])
    assert message_cls.DESCRIPTOR.full_name == "echo.v1.User"
