"""The budget of an open mock stream, over SSE, WebSocket and gRPC (RMK-34, #7758).

Caps on open streams, lifetime, message count, the quota re-check, the limits on what a client may
send, and the server options that back them. That a stream is billed once is in
``test_stream_metering.py``.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from unittest.mock import AsyncMock, patch

import grpc
import pytest
from starlette.websockets import WebSocketDisconnect

from apiome_mock import message_resolver, stream_budget
from apiome_mock.canonical_compiler import compile_canonical_spec
from apiome_mock.canonical_spec_cache import CanonicalSpecCache
from apiome_mock.grpc_transport import GrpcMockRuntime
from apiome_mock.message_resolver import FrameCache
from apiome_mock.stream_budget import (
    ENDED_INBOUND_RATE,
    ENDED_LIFETIME,
    ENDED_MESSAGES,
    ENDED_QUOTA,
    TOO_MANY_STREAMS,
    MockStream,
    StreamSlots,
    open_stream,
    open_stream_count,
)
from apiome_mock.usage import usage_recorder_for
from test_grpc_cold_cache import _METADATA, _SERVICE, _loaded, _unary
from test_request_path_no_db import CountingPool, _settings, app_env  # noqa: F401
from test_stream_metering import CHANNEL, QuotaWorld, event_app, fast_spec, subscribe

WS_URL = f"/demo/events/1.0.0/events/ws/{CHANNEL}"
SSE_URL = f"/demo/events/1.0.0/events/sse/{CHANNEL}"


def _pool(world: QuotaWorld | None = None) -> CountingPool:
    return CountingPool(responder=(world or QuotaWorld()).respond)


def _publish_spec() -> Any:
    """The event spec with its operation turned round: the client publishes, the mock only answers."""
    compiled = fast_spec()
    for route in compiled.event_channels:
        object.__setattr__(route, "publish_operations", route.subscribe_operations)
        object.__setattr__(route, "subscribe_operations", ())
    return compiled


# -- the budget itself ------------------------------------------------------------------------------


def test_slots_are_capped_per_tenant_and_per_address_and_come_back() -> None:
    slots = StreamSlots()
    caps = {"per_tenant": 2, "per_address": 1}
    assert slots.acquire("a", "ip1", **caps)
    assert not slots.acquire("b", "ip1", **caps), "one address is counted over every tenant"
    assert slots.acquire("a", "ip2", **caps)
    assert not slots.acquire("a", "ip3", **caps), "the tenant is full"
    assert slots.open_streams() == 2
    slots.release("a", "ip1")
    assert slots.acquire("a", "ip3", **caps)
    slots.release("a", "ip2")
    slots.release("a", "ip3")
    assert slots.open_streams() == 0
    assert not slots._tenants and not slots._addresses, "a closed stream leaves no counter behind"


def test_releasing_a_stream_twice_gives_back_one_slot() -> None:
    settings = _settings()
    first = open_stream(tenant="t", address="ip", pool=_pool(), settings=settings)  # type: ignore[arg-type]
    second = open_stream(tenant="t", address="ip", pool=_pool(), settings=settings)  # type: ignore[arg-type]
    assert first is not None and second is not None
    first.release()
    first.release()
    assert open_stream_count() == 1


def test_an_ipv6_callers_streams_are_counted_by_its_64() -> None:
    settings = _settings(stream_max_per_address=1)
    opened = [
        open_stream(tenant="t", address=address, pool=_pool(), settings=settings)  # type: ignore[arg-type]
        for address in ("2001:db8::1", "2001:db8::2", "2001:db8:0:1::1")
    ]
    assert [stream is not None for stream in opened] == [True, False, True]


def _stream(settings: Any, pool: Any = None, clock: Callable[[], float] | None = None) -> MockStream:
    return MockStream(
        slots=StreamSlots(),
        tenant="demo",
        address="ip",
        pool=pool or _pool(),
        settings=settings,
        clock=clock or (lambda: 0.0),
    )


def test_a_stream_ends_at_its_lifetime_and_at_its_message_count() -> None:
    now = {"t": 0.0}
    aged = _stream(_settings(stream_max_lifetime_seconds=10), clock=lambda: now["t"])
    assert asyncio.run(aged.admit())
    now["t"] = 10.0
    assert not asyncio.run(aged.admit())
    assert aged.ended == ENDED_LIFETIME

    busy = _stream(_settings(stream_max_messages=3))
    assert [asyncio.run(busy.admit()) for _ in range(4)] == [True, True, True, False]
    assert busy.ended == ENDED_MESSAGES


def test_the_quota_is_read_again_every_n_messages() -> None:
    world = QuotaWorld(quota=100, used=100)
    stream = _stream(_settings(stream_recheck_messages=3), _pool(world))
    assert [asyncio.run(stream.admit()) for _ in range(3)] == [True, True, False]
    assert stream.ended == ENDED_QUOTA


def test_a_failed_recheck_does_not_cut_the_stream() -> None:
    def down(sql: str, params: Any) -> list[dict[str, Any]]:
        raise RuntimeError("postgres is away")

    stream = _stream(_settings(stream_recheck_messages=1), CountingPool(responder=down))
    assert asyncio.run(stream.admit())


def test_no_quota_applies_with_rate_limiting_off() -> None:
    world = QuotaWorld(quota=1, used=5)
    stream = _stream(_settings(stream_recheck_messages=1, rate_limit_enabled=False), _pool(world))
    assert asyncio.run(stream.admit())


# -- frames -----------------------------------------------------------------------------------------


def test_connections_share_one_synthesis_per_message_and_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int | None] = []
    real = message_resolver.resolve_message_body

    def counting(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs.get("seed"))
        return real(*args, **kwargs)

    monkeypatch.setattr(message_resolver, "resolve_message_body", counting)
    compiled = fast_spec()
    message = compiled.event_channels[0].subscribe_operations[0].messages[0]
    first = compiled.frames.get(compiled.api, message)
    assert compiled.frames.get(compiled.api, message) is first
    assert compiled.frames.get(compiled.api, message, seed=0) is first, "no seed is seed 0"
    compiled.frames.get(compiled.api, message, seed=7)
    compiled.frames.get(compiled.api, message, seed=7)
    assert calls == [None, 7]
    assert json.loads(first.text) == first.payload.body


@pytest.mark.parametrize("bounds", [{"max_frames": 3}, {"max_chars": 60}])
def test_a_caller_cycling_seeds_cannot_grow_the_frame_cache(bounds: dict[str, int]) -> None:
    compiled = fast_spec()
    message = compiled.event_channels[0].subscribe_operations[0].messages[0]
    cache = FrameCache(**bounds)
    for seed in range(200):
        cache.get(compiled.api, message, seed=seed)
    assert 1 <= len(cache._frames) <= 10
    assert cache._chars == sum(len(frame.text) for frame in cache._frames.values())


# -- SSE --------------------------------------------------------------------------------------------


def _read_all(world: QuotaWorld, settings: Any) -> str:
    async def scenario() -> str:
        response = await subscribe(world, _pool(world), settings)
        return "".join([chunk async for chunk in response.body_iterator])

    return asyncio.run(asyncio.wait_for(scenario(), timeout=20))


def test_an_sse_stream_ends_and_says_why() -> None:
    body = _read_all(QuotaWorld(), _settings(audit_sample_rate=0.0, stream_max_messages=4))
    assert body.count("event: message") == 4
    assert body.endswith(f": stream ended: {ENDED_MESSAGES}\n\n")

    body = _read_all(QuotaWorld(), _settings(audit_sample_rate=0.0, stream_max_lifetime_seconds=0.05))
    assert body.endswith(f": stream ended: {ENDED_LIFETIME}\n\n")


def test_an_sse_stream_stops_once_the_quota_has_run_out() -> None:
    world = QuotaWorld(quota=10, used=9)  # this subscription is the tenth request
    body = _read_all(world, _settings(audit_sample_rate=0.0, stream_recheck_messages=5))
    assert body.count("event: message") == 4
    assert body.endswith(f": stream ended: {ENDED_QUOTA}\n\n")


def test_one_address_too_many_sse_streams_is_a_429() -> None:
    world, pool = QuotaWorld(), _pool()

    async def scenario() -> list[Any]:
        settings = _settings(audit_sample_rate=0.0, stream_max_per_address=2)
        return [
            await subscribe(world, pool, settings, address=address)
            for address in ("203.0.113.1", "203.0.113.1", "203.0.113.1", "203.0.113.2")
        ]

    responses = asyncio.run(scenario())
    assert [response.status_code for response in responses] == [200, 200, 429, 200]
    assert responses[2].headers["retry-after"] == "30"
    assert json.loads(responses[2].body)["limitType"] == "streams"


def test_a_client_that_leaves_or_stops_reading_gives_its_slot_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("apiome_mock.event_transport._WRITE_GRACE_SECONDS", 0.01)

    async def scenario() -> list[int]:
        world, pool = QuotaWorld(), _pool()
        counts = []
        scope = {"type": "http", "asgi": {"spec_version": "2.3"}}

        async def gone() -> dict[str, Any]:
            return {"type": "http.disconnect"}

        async def connected() -> dict[str, Any]:
            return await asyncio.Event().wait()  # type: ignore[return-value]

        async def send(_message: Any) -> None:
            return None

        async def stalled(_message: Any) -> None:
            await asyncio.Event().wait()

        response = await subscribe(world, pool, _settings(audit_sample_rate=0.0))
        counts.append(open_stream_count())
        await response(scope, gone, send)
        counts.append(open_stream_count())

        response = await subscribe(world, pool, _settings(audit_sample_rate=0.0, stream_max_lifetime_seconds=0.05))
        counts.append(open_stream_count())
        await response(scope, connected, stalled)
        counts.append(open_stream_count())
        return counts

    assert asyncio.run(asyncio.wait_for(scenario(), timeout=20)) == [1, 0, 1, 0]


# -- WebSocket --------------------------------------------------------------------------------------


def _closed_with(client: Any, frames: list[str | bytes], url: str = WS_URL) -> WebSocketDisconnect:
    """Send ``frames`` and read until the mock closes the socket."""
    with client.websocket_connect(url) as socket:
        for frame in frames:
            socket.send_bytes(frame) if isinstance(frame, bytes) else socket.send_text(frame)
        with pytest.raises(WebSocketDisconnect) as closed:
            for _ in range(10_000):
                socket.receive_text()
    return closed.value


@pytest.mark.usefixtures("app_env")
@pytest.mark.parametrize(
    ("env", "world", "reason"),
    [
        ({"STREAM_MAX_MESSAGES": "4"}, QuotaWorld(), ENDED_MESSAGES),
        ({"STREAM_MAX_LIFETIME_SECONDS": "0.05"}, QuotaWorld(), ENDED_LIFETIME),
        ({"STREAM_RECHECK_MESSAGES": "5"}, QuotaWorld(quota=10, used=9), ENDED_QUOTA),
    ],
)
def test_a_websocket_over_its_budget_is_closed_with_1013(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str], world: QuotaWorld, reason: str
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(f"APIOME_MOCK_{name}", value)
    with event_app(world) as client:
        closed = _closed_with(client, [])
        assert (closed.code, closed.reason) == (1013, reason)
        assert open_stream_count() == 0


@pytest.mark.usefixtures("app_env")
def test_an_idle_websocket_ends_at_its_lifetime(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_MOCK_STREAM_MAX_LIFETIME_SECONDS", "0.05")
    with event_app(QuotaWorld(), _publish_spec()) as client:
        closed = _closed_with(client, [])
    assert (closed.code, closed.reason) == (1013, ENDED_LIFETIME)


@pytest.mark.usefixtures("app_env")
def test_one_websocket_too_many_is_refused_and_a_closed_one_makes_room(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_MOCK_STREAM_MAX_PER_TENANT", "1")
    with event_app(QuotaWorld()) as client:
        with client.websocket_connect(WS_URL) as socket:
            socket.receive_text()
            with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect(WS_URL):
                pass
            assert (refused.value.code, refused.value.reason) == (1013, TOO_MANY_STREAMS)
            assert client.get(SSE_URL).status_code == 429, "SSE and WebSocket share the cap"
        with client.websocket_connect(WS_URL) as socket:
            socket.receive_text()


def test_a_websocket_cancelled_again_during_its_cleanup_gives_its_slot_back() -> None:
    from starlette.websockets import WebSocket

    from apiome_mock.event_transport import handle_event_websocket

    async def scenario() -> int:
        incoming = iter([{"type": "websocket.connect"}])

        async def receive() -> Any:
            for event in incoming:
                return event
            await asyncio.Event().wait()

        async def send(_message: Any) -> None:
            return None

        socket = WebSocket(
            {"type": "websocket", "path": WS_URL, "headers": [], "query_string": b"", "client": ("ip", 1)},
            receive,
            send,
        )
        spec = AsyncMock(return_value=fast_spec())
        with patch("apiome_mock.event_transport._resolve_canonical_spec", spec):
            task = asyncio.create_task(
                handle_event_websocket(
                    socket,
                    tenant="demo",
                    project="events",
                    version="1.0.0",
                    channel_key=CHANNEL,
                    pool=_pool(),  # type: ignore[arg-type]
                    cache=CanonicalSpecCache(max_entries=8, ttl_seconds=60.0),
                    api_key=None,
                    settings=_settings(audit_sample_rate=0.0),
                )
            )
            await asyncio.sleep(0.02)
            assert open_stream_count() == 1
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        return open_stream_count()

    assert asyncio.run(scenario()) == 0


@pytest.mark.usefixtures("app_env")
def test_client_frames_are_limited_in_rate_size_and_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_MOCK_STREAM_INBOUND_RPS", "2")
    monkeypatch.setenv("APIOME_MOCK_WS_MAX_MESSAGE_BYTES", "1024")
    with event_app(QuotaWorld(), _publish_spec()) as client:
        too_big = _closed_with(client, ["x" * 1025])
        multibyte = _closed_with(client, ["é" * 600])
        binary = _closed_with(client, [b"\x00\x01"])
        too_fast = _closed_with(client, ["{}"] * 6)
    assert too_big.code == 1009
    assert multibyte.code == 1009, "the limit is in bytes, not characters"
    assert binary.code == 1003
    assert (too_fast.code, too_fast.reason) == (1013, ENDED_INBOUND_RATE)


@pytest.mark.usefixtures("app_env")
def test_a_client_frame_is_parsed_once_and_answered(monkeypatch: pytest.MonkeyPatch) -> None:
    compiled = _publish_spec()
    route = compiled.event_channels[0]
    object.__setattr__(route, "publish_operations", route.publish_operations * 5)  # five publish messages
    parsed: list[str] = []
    real = json.loads
    with event_app(QuotaWorld(), compiled) as client, client.websocket_connect(WS_URL) as socket:

        def counting(raw: str) -> Any:
            parsed.append(raw)
            return real(raw)

        with patch("apiome_mock.event_transport.json.loads", counting):
            socket.send_text('{"userId": "u1"}')
            echoed = socket.receive_text()
            socket.send_text('{"nope": 1}')
            invalid = socket.receive_text()
            seen = [raw for raw in parsed if raw in ('{"userId": "u1"}', '{"nope": 1}')]
        socket.send_text("[" * 60_000)
        nested = socket.receive_text()
        socket.send_text("not json")
        text = socket.receive_text()
    assert echoed == '{"userId": "u1"}'
    assert seen.count('{"nope": 1}') == 1, "a frame that matches nothing is still parsed once"
    assert invalid == nested == text and "userId" in real(invalid)


# -- gRPC -------------------------------------------------------------------------------------------


def _grpc(
    body: Callable[[grpc.aio.Channel], Awaitable[Any]], world: QuotaWorld | None = None, **overrides: Any
) -> tuple[Any, QuotaWorld]:
    """Run ``body`` against the runtime's own server, over the echo model."""
    world = world or QuotaWorld()
    world.source_format = "protobuf"
    pool = _pool(world)
    cache = CanonicalSpecCache(max_entries=8, ttl_seconds=300.0)
    cache.put(compile_canonical_spec(_loaded()))
    settings = _settings(audit_sample_rate=0.0, **overrides)
    runtime = GrpcMockRuntime(pool=pool, cache=cache, settings=settings)  # type: ignore[arg-type]

    async def scenario() -> Any:
        server = runtime._create_server()
        server.add_generic_rpc_handlers((runtime._build_generic_handler(),))
        port = server.add_insecure_port("127.0.0.1:0")
        await server.start()
        try:
            async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
                return await body(channel)
        finally:
            await server.stop(grace=None)
            await usage_recorder_for(pool).close()  # type: ignore[arg-type]

    access = AsyncMock(return_value="ok")
    with patch("apiome_mock.grpc_transport.get_canonical_access_status", access):
        return asyncio.run(asyncio.wait_for(scenario(), timeout=30)), world


async def _held_open(sent: int = 0) -> AsyncIterator[bytes]:
    """A client that sends ``sent`` messages and then neither sends nor half-closes."""
    for _ in range(sent):
        yield b""
    await asyncio.Event().wait()


async def _error(call: Any) -> tuple[grpc.StatusCode, str]:
    with pytest.raises(grpc.aio.AioRpcError) as raised:
        async for _ in call:
            pass
    return raised.value.code(), raised.value.details() or ""


@pytest.mark.parametrize(("method", "replies"), [("Watch", 3), ("Chat", 3), ("Echo", 1)])
def test_a_grpc_call_counts_as_one_request(method: str, replies: int) -> None:
    async def body(channel: grpc.aio.Channel) -> int:
        async def outgoing() -> AsyncIterator[bytes]:
            for _ in range(3 if method == "Chat" else 1):
                yield b""

        call = channel.stream_stream(f"/{_SERVICE}/{method}")(outgoing(), metadata=_METADATA)
        return len([item async for item in call])

    received, world = _grpc(body)
    assert received == replies
    assert world.served() == 1


def test_a_grpc_call_held_open_ends_at_the_stream_lifetime() -> None:
    async def body(channel: grpc.aio.Channel) -> tuple[tuple[grpc.StatusCode, str], int]:
        call = channel.stream_stream(f"/{_SERVICE}/Echo")(_held_open(), metadata=_METADATA)
        return await _error(call), open_stream_count()

    (error, still_open), world = _grpc(body, stream_max_lifetime_seconds=0.2)
    assert error == (grpc.StatusCode.RESOURCE_EXHAUSTED, ENDED_LIFETIME)
    assert still_open == 0
    assert world.served() == 1, "a call is billed when it opens, even if it never gets a reply"


def test_grpc_calls_share_the_stream_caps_and_message_limit() -> None:
    async def capped(channel: grpc.aio.Channel) -> tuple[grpc.StatusCode, str]:
        held = channel.stream_stream(f"/{_SERVICE}/Chat")(_held_open(1), metadata=_METADATA)
        await held.read()  # the first reply: the call has its slot
        return await _error(channel.unary_stream(f"/{_SERVICE}/Watch")(b"", metadata=_METADATA))

    error, _ = _grpc(capped, stream_max_per_address=1)
    assert error == (grpc.StatusCode.RESOURCE_EXHAUSTED, TOO_MANY_STREAMS)

    async def chatty(channel: grpc.aio.Channel) -> tuple[grpc.StatusCode, str]:
        return await _error(channel.stream_stream(f"/{_SERVICE}/Upload")(_held_open(5), metadata=_METADATA))

    error, world = _grpc(chatty, stream_max_messages=4)
    assert error == (grpc.StatusCode.RESOURCE_EXHAUSTED, ENDED_MESSAGES)
    assert world.served() == 1, "a call cut off at the message limit is billed too"


def test_the_grpc_server_refuses_large_messages_and_too_many_calls() -> None:
    async def large(channel: grpc.aio.Channel) -> tuple[grpc.StatusCode, str]:
        call = channel.unary_stream(f"/{_SERVICE}/Echo")(b"x" * 2048, metadata=_METADATA)
        return await _error(call)

    (code, _), _ = _grpc(large, grpc_max_message_bytes=1024)
    assert code is grpc.StatusCode.RESOURCE_EXHAUSTED

    async def crowded(channel: grpc.aio.Channel) -> grpc.StatusCode:
        held = channel.stream_stream(f"/{_SERVICE}/Chat")(_held_open(1), metadata=_METADATA)
        await held.read()
        with pytest.raises(grpc.aio.AioRpcError) as raised:
            await _unary(channel)
        return raised.value.code()

    code, _ = _grpc(crowded, grpc_max_concurrent_rpcs=1)
    assert code is grpc.StatusCode.RESOURCE_EXHAUSTED


def test_the_grpc_server_pings_and_retires_connections() -> None:
    runtime = GrpcMockRuntime(pool=None, cache=None, settings=_settings())  # type: ignore[arg-type]
    with patch("apiome_mock.grpc_transport.grpc.aio.server") as server:
        runtime._create_server()
    options = dict(server.call_args.kwargs["options"])
    assert options["grpc.keepalive_time_ms"] == 60_000
    assert options["grpc.keepalive_timeout_ms"] == 20_000
    assert options["grpc.max_connection_age_ms"] == options["grpc.max_connection_age_grace_ms"] == 3_600_000


# -- the HTTP server --------------------------------------------------------------------------------


@pytest.mark.usefixtures("app_env")
@pytest.mark.parametrize(("connections", "expected"), [("50", 50), ("0", None)])
def test_serve_passes_the_connection_limits_to_uvicorn(
    monkeypatch: pytest.MonkeyPatch, connections: str, expected: int | None
) -> None:
    from apiome_mock.cli import main

    monkeypatch.setenv("APIOME_MOCK_WS_MAX_MESSAGE_BYTES", "2048")
    monkeypatch.setenv("APIOME_MOCK_HTTP_KEEP_ALIVE_SECONDS", "9")
    monkeypatch.setenv("APIOME_MOCK_HTTP_MAX_CONNECTIONS", connections)
    with patch("uvicorn.run") as run:
        assert main(["serve"]) == 0
    options = run.call_args.kwargs
    assert (options["ws_max_size"], options["timeout_keep_alive"], options["limit_concurrency"]) == (2048, 9, expected)


def test_the_inbound_bucket_is_shared_by_an_addresss_streams() -> None:
    settings = _settings(stream_inbound_rps=2.0)
    streams = [_stream(settings), _stream(settings)]
    assert [streams[index % 2].admit_inbound() for index in range(3)] == [True, True, False]
    assert stream_budget.open_stream_count() == 0
