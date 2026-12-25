"""WebSocket and SSE mock transports for AsyncAPI canonical models (SIM-4.4).

A subscription opened with ``X-Mock-Capture: <consumer>@<version>`` (or through a private capture
URL) records the first messages it delivers for that consumer (PFX-9.8, #7326,
:class:`apiome_mock.protocol_capture.MessageCapture`); the opening response says whether it does.

A subscription counts as one request, and runs on a :class:`apiome_mock.stream_budget.MockStream`
(RMK-34, #7758): capped per tenant and per address, bounded in time and messages, and ended when the
tenant's monthly quota runs out. A WebSocket is then closed with ``1013`` and the reason; an SSE
stream ends with a comment naming it.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from contextlib import suppress
from typing import Any

import structlog
from fastapi import WebSocket, WebSocketDisconnect
from fastapi.responses import Response, StreamingResponse
from psycopg_pool import AsyncConnectionPool
from starlette.requests import Request
from starlette.types import Receive, Scope, Send

from apiome_mock.api_key import ValidatedApiKey
from apiome_mock.canonical_compiler import CompiledCanonicalSpec, EventChannelRoute
from apiome_mock.canonical_loader import get_canonical_access_status, load_canonical_spec
from apiome_mock.canonical_resolve import resolve_compiled_canonical
from apiome_mock.canonical_spec_cache import CanonicalSpecCache
from apiome_mock.guard import (
    _client_ip,
    enforce_mock_limits,
    record_mock_transport_event,
    resolve_limits_for_tenant,
)
from apiome_mock.message_resolver import message_schema
from apiome_mock.problems import not_found, too_many_requests
from apiome_mock.protocol_capture import MessageCapture
from apiome_mock.schema_synthesizer import validate_value
from apiome_mock.settings import Settings, get_settings
from apiome_mock.stream_budget import ENDED_LIFETIME, TOO_MANY_STREAMS, MockStream, open_stream
from apiome_mock.tenant_limits import TenantLimits

_log = structlog.get_logger(__name__)

WS_UNSUPPORTED_DATA = 1003
WS_TOO_BIG = 1009
WS_TRY_AGAIN_LATER = 1013

STREAM_RETRY_AFTER_SECONDS = 30
"""``Retry-After`` for a subscription refused because too many are open."""

_WRITE_GRACE_SECONDS = 5.0
"""How much longer than the stream's lifetime a client may take to read what was already sent."""

_Close = tuple[int, str]
"""A WebSocket close code and reason."""


async def _resolve_canonical_spec(
    *,
    pool: AsyncConnectionPool,
    cache: CanonicalSpecCache,
    tenant: str,
    project: str,
    version: str,
    api_key: ValidatedApiKey | None,
) -> CompiledCanonicalSpec | Response:
    # Access first, even on a cache hit (#7207, DBP-1.24): the decision is cached for a few seconds
    # on its own, so this costs no statement, and a disabled mock or a private draft without its
    # key stops being served within that TTL rather than whenever the compiled spec expires.
    access = await get_canonical_access_status(
        pool,
        tenant=tenant,
        project=project,
        version=version,
        api_key=api_key,
    )
    if access == "missing":
        return not_found("Mock endpoint not found.", instance=f"/{tenant}/{project}/{version}")
    if access == "disabled":
        return not_found("Mock is disabled for this version.", instance=f"/{tenant}/{project}/{version}")

    # One load per version however many requests miss at once; the compile runs in a worker
    # thread after the connection is released (#7208, DBP-1.25).
    compiled = await resolve_compiled_canonical(
        pool,
        cache,
        tenant=tenant,
        project=project,
        version=version,
        api_key=api_key,
        load=load_canonical_spec,
    )
    if compiled is None:
        return not_found("Canonical mock spec not found.", instance=f"/{tenant}/{project}/{version}")
    return compiled


def _find_channel(compiled: CompiledCanonicalSpec, channel_key: str) -> EventChannelRoute | None:
    normalized = channel_key.strip("/")
    for route in compiled.event_channels:
        if route.key == normalized or route.address == normalized:
            return route
    return None


def _parse_seed(query_params: Any) -> int | None:
    raw = query_params.get("__seed")
    if raw is None:
        return None
    try:
        return int(str(raw).strip())
    except ValueError:
        return None


def _record_subscription(
    *,
    pool: AsyncConnectionPool,
    tenant: str,
    project: str,
    version: str,
    transport: str,
    channel: str,
    limits: TenantLimits | None,
    api_key: ValidatedApiKey | None,
    settings: Settings,
) -> None:
    """Count one opened subscription as one request, whatever it goes on to stream (#7758)."""
    if limits is None:
        return
    record_mock_transport_event(
        pool=pool,
        tenant=tenant,
        project=project,
        version=version,
        transport=transport,
        channel=channel,
        direction="subscribe",
        tenant_id=limits.tenant_id,
        api_key_id=api_key.id if api_key is not None else None,
        settings=settings,
    )


async def _outbound_texts(
    compiled: CompiledCanonicalSpec,
    route: EventChannelRoute,
    stream: MockStream,
    *,
    seed: int | None,
    recording: MessageCapture | None,
) -> AsyncIterator[str]:
    """The channel's messages, round after round, until ``stream`` must end (``stream.ended`` says why).

    Args:
        compiled: The compiled spec; its frame cache renders each message once per seed.
        route: The subscribed channel.
        stream: The subscription's budget.
        seed: The subscription's seed, if it named one.
        recording: The consumer capture of the subscription, if it is tagged.

    Yields:
        The text of each message; it is recorded once the consumer asks for the next one.
    """
    while not stream.expired():
        for operation in route.subscribe_operations:
            for message in operation.messages:
                if not await stream.admit():
                    return
                frame = compiled.frames.get(compiled.api, message, seed=seed)
                yield frame.text
                if recording is not None:
                    recording.record(
                        message.name or message.key, frame.payload.body, media_type=frame.payload.media_type
                    )
        await asyncio.sleep(min(route.periodic_interval_seconds, stream.remaining()))


def _reply_text(
    raw: str,
    compiled: CompiledCanonicalSpec,
    route: EventChannelRoute,
    schemas: list[dict[str, Any]],
    *,
    seed: int | None,
) -> str | None:
    """What to answer a client frame with.

    Args:
        raw: The frame, which is parsed once.
        compiled: The compiled spec.
        route: The channel the frame arrived on.
        schemas: The payload schemas of the channel's publish messages.
        seed: The subscription's seed, if it named one.

    Returns:
        The frame itself when it matches one of ``schemas``, else a synthesized message; ``None``
        when the channel takes no messages.
    """
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):  # not JSON, or nested too deeply to parse
        pass
    else:
        if any(validate_value(body, schema) is None for schema in schemas):
            return raw
    if route.publish_operations and route.publish_operations[0].messages:
        return compiled.frames.get(compiled.api, route.publish_operations[0].messages[0], seed=seed).text
    return None


async def _stop_tasks(tasks: Sequence[asyncio.Task[Any]]) -> None:
    """Cancel ``tasks`` and wait for them; how each one ended no longer matters.

    ``asyncio.wait`` and not ``gather``: when the caller is cancelled meanwhile, ``gather`` raises a
    child's cancellation in place of the caller's own.
    """
    for task in tasks:
        task.add_done_callback(lambda ended: ended.cancelled() or ended.exception())  # mark as retrieved
        task.cancel()
    if tasks:
        await asyncio.wait(tasks)


async def handle_event_websocket(
    websocket: WebSocket,
    *,
    tenant: str,
    project: str,
    version: str,
    channel_key: str,
    pool: AsyncConnectionPool,
    cache: CanonicalSpecCache,
    api_key: ValidatedApiKey | None,
    settings: Settings | None = None,
    capture: Any = None,
    capture_recorder: Any = None,
) -> None:
    """Accept a WebSocket connection and echo/publish schema-valid event messages.

    ``capture`` is the consumer the subscription is recorded for (from
    :func:`apiome_mock.protocol_capture.consumer_for`), or ``None``.
    """
    cfg = settings or get_settings()
    blocked = await enforce_mock_limits(
        websocket,
        tenant=tenant,
        project=project,
        version=version,
        pool=pool,
        settings=cfg,
        transport="websocket",
    )
    if blocked is not None:
        await websocket.close(code=1013, reason="rate limit exceeded")
        return

    resolved = await _resolve_canonical_spec(
        pool=pool,
        cache=cache,
        tenant=tenant,
        project=project,
        version=version,
        api_key=api_key,
    )
    if isinstance(resolved, Response):
        await websocket.close(code=1008, reason="mock unavailable")
        return

    route = _find_channel(resolved, channel_key)
    if route is None or not route.supports_websocket:
        await websocket.close(code=1008, reason="unknown channel")
        return

    limits = await resolve_limits_for_tenant(pool, tenant, settings=cfg)
    seed = _parse_seed(websocket.query_params)
    recording = _message_capture(capture, capture_recorder, resolved, route, "ws", project, version, api_key)
    stream = open_stream(tenant=tenant, address=_client_ip(websocket), pool=pool, settings=cfg)
    if stream is None:
        await websocket.close(code=WS_TRY_AGAIN_LATER, reason=TOO_MANY_STREAMS)
        return

    async def _publish() -> _Close:
        async for text in _outbound_texts(resolved, route, stream, seed=seed, recording=recording):
            await websocket.send_text(text)
        return WS_TRY_AGAIN_LATER, stream.ended or ENDED_LIFETIME

    async def _receive() -> _Close | None:
        """Answer client frames; returns how to close, or ``None`` once the client has gone."""
        schemas = [
            message_schema(resolved.api, message)
            for operation in route.publish_operations
            for message in operation.messages
        ]
        while True:
            event = await websocket.receive()
            if event["type"] == "websocket.disconnect":
                return None
            raw = event.get("text")
            if raw is None:
                return WS_UNSUPPORTED_DATA, "text frames only"
            # uvicorn refuses an oversized frame itself (ws_max_size); this holds on any server.
            if len(raw) > cfg.ws_max_message_bytes or len(raw.encode()) > cfg.ws_max_message_bytes:
                return WS_TOO_BIG, "message too big"
            if not stream.admit_inbound() or not await stream.admit():
                return WS_TRY_AGAIN_LATER, stream.ended or ENDED_LIFETIME
            reply = _reply_text(raw, resolved, route, schemas, seed=seed)
            if reply is not None:
                await websocket.send_text(reply)

    tasks: list[asyncio.Task[_Close] | asyncio.Task[_Close | None]] = []
    close: _Close | None = None
    try:
        await websocket.accept(
            headers=[(name.encode(), value.encode()) for name, value in recording.header_pairs()] if recording else None
        )
        _record_subscription(
            pool=pool,
            tenant=tenant,
            project=project,
            version=version,
            transport="websocket",
            channel=route.key,
            limits=limits,
            api_key=api_key,
            settings=cfg,
        )
        tasks.append(asyncio.create_task(_receive()))
        if route.subscribe_operations:
            tasks.append(asyncio.create_task(_publish()))
        # The timeout also ends a stream whose client stopped reading, which blocks its sends.
        done, _ = await asyncio.wait(tasks, timeout=stream.remaining(), return_when=asyncio.FIRST_COMPLETED)
        close = (WS_TRY_AGAIN_LATER, ENDED_LIFETIME)
        for task in tasks:
            if task in done:
                close = task.result()
                break
    except WebSocketDisconnect:
        close = None
    finally:
        stream.release()  # before any await: a cancellation here must not keep the slot
        await _stop_tasks(tasks)
    if close is not None:
        with suppress(RuntimeError, WebSocketDisconnect):  # the client may have gone meanwhile
            await websocket.close(code=close[0], reason=close[1])


class _EventStreamResponse(StreamingResponse):
    """An SSE response that gives its stream's slot back however it ends.

    The slot is released here and not in the body: a client that leaves before the first chunk
    never starts the body, and one that stops reading leaves it suspended.
    """

    def __init__(self, content: AsyncIterator[str], *, stream: MockStream, headers: dict[str, str] | None) -> None:
        super().__init__(content, media_type="text/event-stream", headers=headers)
        self._stream = stream

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            async with asyncio.timeout(self._stream.remaining() + _WRITE_GRACE_SECONDS) as lifetime:
                await super().__call__(scope, receive, send)
        except TimeoutError:
            if not lifetime.expired():
                raise
            _log.info("mock_sse_client_stalled")
        finally:
            self._stream.release()


async def handle_event_sse(
    request: Request,
    *,
    tenant: str,
    project: str,
    version: str,
    channel_key: str,
    pool: AsyncConnectionPool,
    cache: CanonicalSpecCache,
    api_key: ValidatedApiKey | None,
    settings: Settings | None = None,
    capture: Any = None,
    capture_recorder: Any = None,
) -> Response:
    """Stream schema-valid event messages over Server-Sent Events.

    ``capture`` is the consumer the subscription is recorded for, or ``None`` (PFX-9.8).
    """
    cfg = settings or get_settings()
    blocked = await enforce_mock_limits(
        request,
        tenant=tenant,
        project=project,
        version=version,
        pool=pool,
        settings=cfg,
        transport="sse",
    )
    if blocked is not None:
        return blocked

    resolved = await _resolve_canonical_spec(
        pool=pool,
        cache=cache,
        tenant=tenant,
        project=project,
        version=version,
        api_key=api_key,
    )
    if isinstance(resolved, Response):
        return resolved

    route = _find_channel(resolved, channel_key)
    if route is None or not route.supports_sse:
        return not_found("Event channel not found.", instance=request.url.path)

    limits = await resolve_limits_for_tenant(pool, tenant, settings=cfg)
    seed = _parse_seed(request.query_params)
    recording = _message_capture(capture, capture_recorder, resolved, route, "sse", project, version, api_key)

    headers = dict(recording.header_pairs()) if recording is not None else None

    # Nothing is awaited between taking the slot and handing it to the response that releases it.
    stream = open_stream(tenant=tenant, address=_client_ip(request), pool=pool, settings=cfg)
    if stream is None:
        return too_many_requests(
            "Too many event streams are open for this tenant or client address.",
            instance=request.url.path,
            retry_after=STREAM_RETRY_AFTER_SECONDS,
            limit_type="streams",
        )
    _record_subscription(
        pool=pool,
        tenant=tenant,
        project=project,
        version=version,
        transport="sse",
        channel=route.key,
        limits=limits,
        api_key=api_key,
        settings=cfg,
    )

    async def _event_stream() -> AsyncIterator[str]:
        if not route.subscribe_operations:
            yield "event: ping\ndata: {}\n\n"
            return
        async for text in _outbound_texts(resolved, route, stream, seed=seed, recording=recording):
            yield f"event: message\ndata: {text}\n\n"
        yield f": stream ended: {stream.ended}\n\n"

    return _EventStreamResponse(_event_stream(), stream=stream, headers=headers)


def _message_capture(
    capture: Any,
    recorder: Any,
    compiled: CompiledCanonicalSpec,
    route: EventChannelRoute,
    transport: str,
    project: str,
    version: str,
    api_key: ValidatedApiKey | None,
) -> MessageCapture | None:
    """The recorder of one tagged subscription, or ``None`` when it is not tagged (PFX-9.8)."""
    if capture is None:
        return None
    return MessageCapture(
        recorder,
        capture,
        version_id=compiled.loaded.revision_id,
        project=project,
        version=version,
        channel_key=route.key,
        address=route.address,
        transport=transport,
        api_key_id=api_key.id if api_key is not None else None,
    )
