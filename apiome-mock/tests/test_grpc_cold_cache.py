"""The gRPC mock serves on a cold or expired spec cache (RMK-31, #7755).

Before the fix, ``service()`` chose the handler by *peeking* the compiled-spec cache: the first call
for a version (fresh process, LRU eviction, NOTIFY invalidation, listener reconnect) and every call
made after the cache TTL answered ``UNIMPLEMENTED``, because the only loader ran inside a handler
``service()`` had already declined to return.

These tests start a real in-process ``grpc.aio`` server with the runtime's generic handler, reach it
over a real channel, and patch only the database-backed steps (API key, limits, access, loader).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import AsyncMock, patch

import grpc
import pytest
from app.canonical_model import Message, MessageRole, Operation, OperationKind, StreamingMode, TypeRef

from apiome_mock.canonical_loader import LoadedCanonicalSpec
from apiome_mock.canonical_spec_cache import CanonicalSpecCache
from apiome_mock.grpc_transport import GrpcMockRuntime
from apiome_mock.settings import Settings
from test_grpc_transport import _rpc_loaded

_SERVICE = "echo.v1.EchoService"
_METADATA = (
    ("x-apiome-tenant", "demo"),
    ("x-apiome-project", "echo"),
    ("x-apiome-version", "1.0.0"),
)


def _streaming_operation(name: str, streaming: StreamingMode) -> Operation:
    """A ``User -> User`` operation of ``_SERVICE`` with the given streaming cardinality."""
    key = f"{_SERVICE}.{name}"
    return Operation(
        key=key,
        name=name,
        kind=OperationKind.REQUEST_RESPONSE,
        streaming=streaming,
        messages=[
            Message(key=f"{key}#request", role=MessageRole.REQUEST, payload=TypeRef(name="echo.v1.User")),
            Message(key=f"{key}#response", role=MessageRole.RESPONSE, payload=TypeRef(name="echo.v1.User")),
        ],
    )


def _loaded() -> LoadedCanonicalSpec:
    """The echo model with one method of each streaming shape (``Echo`` is unary)."""
    loaded = _rpc_loaded()
    loaded.api.services[0].operations.extend(
        [
            _streaming_operation("Watch", StreamingMode.SERVER),
            _streaming_operation("Upload", StreamingMode.CLIENT),
            _streaming_operation("Chat", StreamingMode.BIDIRECTIONAL),
        ]
    )
    return loaded


class _Clock:
    """A settable monotonic clock for the spec cache."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@contextmanager
def _patched(load: AsyncMock, access: str = "ok") -> Iterator[None]:
    """Replace the database-backed steps of the gRPC request path."""
    with (
        patch("apiome_mock.grpc_transport.validate_api_key_for_tenant", AsyncMock(return_value=None)),
        patch("apiome_mock.grpc_transport.enforce_mock_limits_for_context", AsyncMock(return_value=None)),
        patch("apiome_mock.grpc_transport.get_canonical_access_status", AsyncMock(return_value=access)),
        patch("apiome_mock.grpc_transport.resolve_limits_for_tenant", AsyncMock(return_value=None)),
        patch("apiome_mock.grpc_transport.load_canonical_spec", load),
    ):
        yield


async def _with_server(runtime: GrpcMockRuntime, body: Callable[[grpc.aio.Channel], Awaitable[Any]]) -> Any:
    """Run ``body`` against an in-process server that serves ``runtime``'s generic handler."""
    server = grpc.aio.server()
    server.add_generic_rpc_handlers((runtime._build_generic_handler(),))
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            return await body(channel)
    finally:
        await server.stop(grace=None)


def _runtime(cache: CanonicalSpecCache) -> GrpcMockRuntime:
    settings = Settings(database_url="postgresql://localhost/db")  # type: ignore[arg-type]
    return GrpcMockRuntime(pool=None, cache=cache, settings=settings)  # type: ignore[arg-type]


async def _unary(channel: grpc.aio.Channel, method: str = "Echo", metadata: Any = _METADATA) -> bytes:
    call = channel.unary_unary(f"/{_SERVICE}/{method}")
    reply: bytes = await call(b"", metadata=metadata, timeout=10)
    return reply


def test_a_unary_call_on_a_cold_cache_loads_the_spec_and_is_served() -> None:
    load = AsyncMock(return_value=_loaded())
    cache = CanonicalSpecCache(max_entries=8, ttl_seconds=300.0)

    with _patched(load):
        reply = asyncio.run(_with_server(_runtime(cache), _unary))

    assert isinstance(reply, bytes)
    assert load.await_count == 1
    assert cache.get("demo", "echo", "1.0.0") is not None


def test_calls_after_the_ttl_and_after_an_invalidation_are_still_served() -> None:
    load = AsyncMock(return_value=_loaded())
    clock = _Clock()
    cache = CanonicalSpecCache(max_entries=8, ttl_seconds=300.0, clock=clock)

    async def body(channel: grpc.aio.Channel) -> None:
        await _unary(channel)
        clock.now += 301.0  # the entry is past its TTL: a cache peek misses
        assert cache.get("demo", "echo", "1.0.0") is None
        await _unary(channel)
        cache.invalidate("demo", "echo", "1.0.0")  # NOTIFY
        await _unary(channel)
        cache.clear()  # listener reconnect
        await _unary(channel)

    with _patched(load):
        asyncio.run(_with_server(_runtime(cache), body))

    assert load.await_count == 4


@pytest.mark.parametrize(
    ("method", "requests", "expected_replies"),
    [
        ("Watch", 1, 3),  # server streaming: a bounded stream of replies
        ("Upload", 4, 1),  # client streaming: one reply after the last request
        ("Chat", 2, 2),  # bidirectional: one reply per request
    ],
)
def test_streaming_methods_on_a_cold_cache_keep_their_shape(method: str, requests: int, expected_replies: int) -> None:
    load = AsyncMock(return_value=_loaded())
    cache = CanonicalSpecCache(max_entries=8, ttl_seconds=300.0)

    async def body(channel: grpc.aio.Channel) -> list[bytes]:
        async def outgoing() -> AsyncIterator[bytes]:
            for _ in range(requests):
                yield b""

        if method == "Watch":
            return [item async for item in channel.unary_stream(f"/{_SERVICE}/{method}")(b"", metadata=_METADATA)]
        if method == "Upload":
            return [await channel.stream_unary(f"/{_SERVICE}/{method}")(outgoing(), metadata=_METADATA)]
        return [item async for item in channel.stream_stream(f"/{_SERVICE}/{method}")(outgoing(), metadata=_METADATA)]

    with _patched(load):
        replies = asyncio.run(_with_server(_runtime(cache), body))

    assert len(replies) == expected_replies
    assert load.await_count == 1


def _status_of(
    load: AsyncMock, call: Callable[[grpc.aio.Channel], Awaitable[Any]], access: str = "ok"
) -> grpc.StatusCode:
    """The status code ``call`` fails with against a cold cache."""
    cache = CanonicalSpecCache(max_entries=8, ttl_seconds=300.0)

    async def body(channel: grpc.aio.Channel) -> grpc.StatusCode:
        with pytest.raises(grpc.aio.AioRpcError) as raised:
            await call(channel)
        return raised.value.code()

    with _patched(load, access=access):
        code: grpc.StatusCode = asyncio.run(_with_server(_runtime(cache), body))
    return code


def test_a_method_the_spec_does_not_define_is_unimplemented_after_the_load() -> None:
    load = AsyncMock(return_value=_loaded())
    assert _status_of(load, lambda channel: _unary(channel, method="Missing")) is grpc.StatusCode.UNIMPLEMENTED
    assert load.await_count == 1


def test_a_call_without_routing_metadata_is_unimplemented_and_loads_nothing() -> None:
    load = AsyncMock(return_value=_loaded())
    assert _status_of(load, lambda channel: _unary(channel, metadata=())) is grpc.StatusCode.UNIMPLEMENTED
    assert load.await_count == 0


def test_a_mock_the_caller_may_not_reach_is_not_found_and_loads_nothing() -> None:
    load = AsyncMock(return_value=_loaded())
    assert _status_of(load, _unary, access="disabled") is grpc.StatusCode.NOT_FOUND
    assert load.await_count == 0


def test_a_version_without_a_canonical_model_is_not_found() -> None:
    load = AsyncMock(return_value=None)
    assert _status_of(load, _unary) is grpc.StatusCode.NOT_FOUND
