"""gRPC reflection mock transport for canonical RPC models (SIM-4.4).

A call is routed by its ``x-apiome-tenant`` / ``x-apiome-project`` / ``x-apiome-version`` metadata.
The handler is chosen without consulting the spec cache and loads the spec itself, so the first
call for a version, and calls after an eviction, invalidation or the cache TTL, are served rather
than answered ``UNIMPLEMENTED`` (RMK-31, #7755).

A unary call carrying the ``x-mock-capture: <consumer>@<version>`` metadata entry is recorded for
that consumer (PFX-9.8, #7326): its request and reply as protobuf-JSON and its status code. The
reply's trailing metadata says ``x-mock-capture: queued`` (with ``x-mock-capture-session``) or
``not-recorded`` (with ``x-mock-capture-reason``), or ``refused; reason=not-allowed`` without an API
key of the workspace or an allow-listed socket peer (RMK-6, #7730). Streaming calls are not
recorded: a protobuf-plugin pact replays one unary call.

A call counts as one request when it opens, however many messages it streams, and runs on the same
:class:`apiome_mock.stream_budget.MockStream` as an event subscription (RMK-34, #7758). On the wire
even a unary call can be held open, so every call takes a slot. What the budget refuses is answered
``RESOURCE_EXHAUSTED``.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass
from urllib.parse import unquote

import grpc
import structlog
from app.canonical_model import MessageRole, StreamingMode
from app.pact_field_usage import grpc_operation_key
from fastapi.responses import Response
from google.protobuf import descriptor_pb2, descriptor_pool, json_format, message_factory
from google.protobuf.message import Message
from grpc_reflection.v1alpha import reflection
from psycopg_pool import AsyncConnectionPool

from apiome_mock.api_key import ValidatedApiKey
from apiome_mock.canonical_compiler import CompiledCanonicalSpec, GrpcMethodRoute
from apiome_mock.canonical_loader import get_canonical_access_status, load_canonical_spec
from apiome_mock.canonical_resolve import resolve_compiled_canonical
from apiome_mock.canonical_spec_cache import CanonicalSpecCache
from apiome_mock.capture_access import CaptureCaller
from apiome_mock.consumer_capture import ConsumerCaptureRecorder
from apiome_mock.guard import check_mock_api_key, enforce_mock_limits_for_context, record_mock_transport_event
from apiome_mock.message_resolver import resolve_message_body
from apiome_mock.proto_descriptor_builder import build_descriptor_set
from apiome_mock.protocol_capture import GRPC_CAPTURE_METADATA, consumer_for, submit_protocol_call
from apiome_mock.settings import Settings
from apiome_mock.stream_budget import ENDED_LIFETIME, TOO_MANY_STREAMS, MockStream, open_stream
from apiome_mock.tenant_limits import TenantLimits

_log = structlog.get_logger(__name__)

_METADATA_TENANT = "x-apiome-tenant"
_METADATA_PROJECT = "x-apiome-project"
_METADATA_VERSION = "x-apiome-version"
_METADATA_API_KEY = "x-api-key"
_STREAM_BOUND = 3

_Resolved = tuple[CompiledCanonicalSpec, GrpcMethodRoute, ValidatedApiKey | None, TenantLimits | None]
"""A call's compiled spec, its method route, the caller's validated key (if any) and the tenant's limits."""


@dataclass(frozen=True)
class _GrpcRouteKey:
    tenant: str
    project: str
    version: str


class GrpcMockRuntime:
    """Multi-tenant gRPC mock runtime with reflection and metadata routing."""

    def __init__(
        self,
        *,
        pool: AsyncConnectionPool,
        cache: CanonicalSpecCache,
        settings: Settings,
        capture_recorder: ConsumerCaptureRecorder | None = None,
    ) -> None:
        self._pool = pool
        self._cache = cache
        self._settings = settings
        #: Writer of consumer-tagged captures (PFX-9.8); ``None`` answers ``not-recorded``.
        self.capture_recorder = capture_recorder
        self._server: grpc.aio.Server | None = None
        self._registered_services: set[str] = set()

    async def start(self) -> None:
        if not self._settings.grpc_enabled:
            return
        self._server = self._create_server()
        self._server.add_generic_rpc_handlers((self._build_generic_handler(),))
        reflection.enable_server_reflection((reflection.SERVICE_NAME,), self._server)
        listen = f"{self._settings.grpc_host}:{self._settings.grpc_port}"
        self._server.add_insecure_port(listen)
        await self._server.start()
        _log.info("grpc_mock_server_started", listen=listen)

    def _create_server(self) -> grpc.aio.Server:
        """The ``grpc.aio`` server with its call, message-size and connection limits (#7758).

        A connection is retired after the stream lifetime, and its last calls get as long again to
        finish; that also bounds the reflection streams, which the mock's handler does not serve.
        """
        settings = self._settings
        lifetime_ms = int(settings.stream_max_lifetime_seconds * 1000)
        return grpc.aio.server(
            maximum_concurrent_rpcs=settings.grpc_max_concurrent_rpcs,
            options=(
                ("grpc.max_receive_message_length", settings.grpc_max_message_bytes),
                ("grpc.keepalive_time_ms", int(settings.grpc_keepalive_seconds * 1000)),
                ("grpc.keepalive_timeout_ms", int(settings.grpc_keepalive_timeout_seconds * 1000)),
                ("grpc.max_connection_age_ms", lifetime_ms),
                ("grpc.max_connection_age_grace_ms", lifetime_ms),
            ),
        )

    async def stop(self) -> None:
        if self._server is None:
            return
        await self._server.stop(grace=1.0)
        self._server = None

    def _build_generic_handler(self) -> grpc.GenericRpcHandler:
        """The generic handler that answers every mock method (RMK-31, #7755).

        ``service()`` does not consult the compiled-spec cache: a peek misses on a cold or expired
        cache, and the spec is only loaded inside a handler. It returns one adapting bidirectional
        handler for any ``/<service>/<method>`` path that carries the ``x-apiome-*`` routing
        metadata; that handler checks access, loads the spec, picks the route (``UNIMPLEMENTED``
        when the spec has no such method) and serves it in the route's streaming shape. A
        bidirectional handler can answer every shape: on the wire, a unary call is a stream of one
        message each way.

        Returns:
            The handler to register on the ``grpc.aio`` server.
        """
        runtime = self

        class _Handler(grpc.GenericRpcHandler):
            def service(
                self, handler_call_details: grpc.HandlerCallDetails
            ) -> grpc.RpcMethodHandler[bytes, bytes] | None:
                method_path = handler_call_details.method or ""
                if method_path.startswith("/grpc.reflection."):
                    return None
                parts = method_path.strip("/").split("/")
                if len(parts) != 2 or not all(parts):
                    return None
                if not runtime._has_routing_metadata(handler_call_details):
                    return None
                service_name, method_name = parts
                return grpc.stream_stream_rpc_method_handler(
                    runtime._adaptive_handler(service_name, method_name),
                )

        return _Handler()

    @staticmethod
    def _decode_metadata_value(value: str | bytes) -> str:
        return value.decode("utf-8", "replace") if isinstance(value, bytes) else value

    def _metadata(self, handler_call_details: grpc.HandlerCallDetails) -> dict[str, str]:
        return {
            key.lower(): self._decode_metadata_value(value)
            for key, value in handler_call_details.invocation_metadata or ()
        }

    def _has_routing_metadata(self, handler_call_details: grpc.HandlerCallDetails) -> bool:
        """Whether a call names its tenant, project and version (it can be routed to a mock).

        Args:
            handler_call_details: The call's method and invocation metadata.

        Returns:
            ``True`` when all three ``x-apiome-*`` routing entries are present and non-empty.
        """
        metadata = self._metadata(handler_call_details)
        return all(metadata.get(key) for key in (_METADATA_TENANT, _METADATA_PROJECT, _METADATA_VERSION))

    def _adaptive_handler(
        self, service_name: str, method_name: str
    ) -> Callable[[AsyncIterator[bytes], grpc.aio.ServicerContext[bytes, bytes]], Awaitable[None]]:
        """The bidirectional handler body for one method path (see :meth:`_serve_adaptive`).

        It writes the replies itself, so the lifetime also covers a client that stopped reading.
        """

        async def _handler(
            request_iterator: AsyncIterator[bytes], context: grpc.aio.ServicerContext[bytes, bytes]
        ) -> None:
            replies = self._serve_adaptive(
                request_iterator, context, service_name=service_name, method_name=method_name
            )
            try:
                async with asyncio.timeout(self._settings.stream_max_lifetime_seconds) as lifetime:
                    async with aclosing(replies):
                        async for item in replies:
                            await context.write(item)
            except TimeoutError:
                if not lifetime.expired():
                    raise
                await context.abort(grpc.StatusCode.RESOURCE_EXHAUSTED, ENDED_LIFETIME)

        return _handler

    async def _serve_adaptive(
        self,
        request_iterator: AsyncIterator[bytes],
        context: grpc.aio.ServicerContext[bytes, bytes],
        *,
        service_name: str,
        method_name: str,
    ) -> AsyncGenerator[bytes, None]:
        """Load the route, take a stream slot, then answer in the route's streaming shape.

        The spec is resolved first (access, then a single-flight load through the cache, then the
        route), so a cold, evicted, invalidated or expired cache entry is loaded rather than
        answered ``UNIMPLEMENTED``. Then:

        * unary and client streaming: read every request, reply once (to the last request);
        * server streaming: read the request, reply with a bounded stream (``_STREAM_BOUND``);
        * bidirectional: reply once per request, up to ``_STREAM_BOUND`` replies.

        Args:
            request_iterator: The client's request messages (one for unary and server streaming).
            context: The call context (metadata, abort).
            service_name: The service segment of the method path.
            method_name: The method segment of the method path.

        Yields:
            Serialized reply messages.
        """
        resolved = await self._resolve_compiled(context, method_name=method_name)
        if resolved is None:
            return
        stream = open_stream(
            tenant=resolved[0].loaded.tenant_slug,
            address=self._peer_host(context),
            pool=self._pool,
            settings=self._settings,
        )
        if stream is None:
            await context.abort(grpc.StatusCode.RESOURCE_EXHAUSTED, TOO_MANY_STREAMS)
            return
        try:
            # Billed on opening, like a subscription: the call may end before any reply (#7758).
            self._record_call(resolved, service_name=service_name, method_name=method_name)
            async with aclosing(
                self._serve_resolved(
                    self._admitted(request_iterator, context, stream),
                    context,
                    service_name=service_name,
                    method_name=method_name,
                    resolved=resolved,
                )
            ) as replies:
                async for item in replies:
                    yield item
        finally:
            stream.release()

    @staticmethod
    async def _admitted(
        request_iterator: AsyncIterator[bytes],
        context: grpc.aio.ServicerContext[bytes, bytes],
        stream: MockStream,
    ) -> AsyncIterator[bytes]:
        """The client's messages, each counted against ``stream``; aborts the call once it must end."""
        async for item in request_iterator:
            if not await stream.admit():
                await context.abort(grpc.StatusCode.RESOURCE_EXHAUSTED, stream.ended or ENDED_LIFETIME)
                return
            yield item

    async def _serve_resolved(
        self,
        request_iterator: AsyncIterator[bytes],
        context: grpc.aio.ServicerContext[bytes, bytes],
        *,
        service_name: str,
        method_name: str,
        resolved: _Resolved,
    ) -> AsyncGenerator[bytes, None]:
        """Answer a resolved call in its route's streaming shape (see :meth:`_serve_adaptive`)."""
        streaming = resolved[1].operation.streaming
        if streaming is StreamingMode.BIDIRECTIONAL:
            count = 0
            async for _ in request_iterator:
                if count >= _STREAM_BOUND:
                    break
                yield await self._serve_unary(
                    b"",
                    context,
                    service_name=service_name,
                    method_name=method_name,
                    resolved=resolved,
                    metered=False,
                )
                count += 1
            return
        request = b""
        async for item in request_iterator:
            request = item
        if streaming is StreamingMode.SERVER:
            async for payload in self._serve_server_stream(
                request,
                context,
                service_name=service_name,
                method_name=method_name,
                resolved=resolved,
            ):
                yield payload
            return
        yield await self._serve_unary(
            request,
            context,
            service_name=service_name,
            method_name=method_name,
            resolved=resolved,
            metered=False,
        )

    async def _resolve_compiled(
        self,
        context: grpc.aio.ServicerContext[bytes, bytes],
        *,
        method_name: str,
    ) -> _Resolved | None:
        metadata = {
            key.lower(): self._decode_metadata_value(value) for key, value in context.invocation_metadata() or ()
        }
        tenant = metadata.get(_METADATA_TENANT)
        project = metadata.get(_METADATA_PROJECT)
        version = metadata.get(_METADATA_VERSION)
        if not tenant or not project or not version:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, "missing x-apiome-tenant/project/version metadata")
            return None

        # Limits before the key: a refused call costs no lookup and no bcrypt (#7736, RMK-12).
        client_host = self._peer_host(context)
        limits = await enforce_mock_limits_for_context(
            client_host=client_host,
            tenant=tenant,
            project=project,
            version=version,
            pool=self._pool,
            settings=self._settings,
            transport="grpc",
        )
        if isinstance(limits, Response):
            await context.abort(grpc.StatusCode.RESOURCE_EXHAUSTED, "rate limit exceeded")
            return None

        api_key = await check_mock_api_key(
            raw_key=metadata.get(_METADATA_API_KEY),
            client_host=client_host,
            tenant=tenant,
            project=project,
            version=version,
            pool=self._pool,
            settings=self._settings,
        )
        if isinstance(api_key, Response):
            await context.abort(grpc.StatusCode.RESOURCE_EXHAUSTED, "rate limit exceeded")
            return None

        access = await get_canonical_access_status(
            self._pool,
            tenant=tenant,
            project=project,
            version=version,
            api_key=api_key,
        )
        if access != "ok":
            await context.abort(grpc.StatusCode.NOT_FOUND, "mock unavailable")
            return None

        # Single-flight load, compiled off the event loop (#7208, DBP-1.25).
        compiled = await resolve_compiled_canonical(
            self._pool,
            self._cache,
            tenant=tenant,
            project=project,
            version=version,
            api_key=api_key,
            load=load_canonical_spec,
            on_loaded=self._register_reflection,
        )
        if compiled is None:
            await context.abort(grpc.StatusCode.NOT_FOUND, "canonical spec not found")
            return None

        route = next((item for item in compiled.grpc_methods if item.method_name == method_name), None)
        if route is None:
            await context.abort(grpc.StatusCode.UNIMPLEMENTED, "method not found")
            return None
        return compiled, route, api_key, limits

    def _register_reflection(self, compiled: CompiledCanonicalSpec) -> None:
        if self._server is None:
            return
        from apiome_mock.proto_descriptor_builder import service_full_names

        for service_name in service_full_names(compiled.api):
            if service_name in self._registered_services:
                continue
            self._registered_services.add(service_name)
            reflection.enable_server_reflection(
                (reflection.SERVICE_NAME, service_name),
                self._server,
            )

    def _peer_host(self, context: grpc.aio.ServicerContext[bytes, bytes]) -> str:
        """The call's socket peer. gRPC percent-encodes an IPv6 peer's brackets (``ipv6:%5B::1%5D:5000``)."""
        peer = unquote(context.peer())
        if peer.startswith("ipv4:"):
            return peer.split(":", 2)[1]
        if peer.startswith("ipv6:"):
            return peer.split("[", 1)[1].split("]", 1)[0]
        return "unknown"

    def _descriptor_pool(self, compiled: CompiledCanonicalSpec) -> descriptor_pool.DescriptorPool:
        fds = descriptor_pb2.FileDescriptorSet()
        fds.ParseFromString(build_descriptor_set(compiled.api))
        pool = descriptor_pool.DescriptorPool()
        for file_proto in fds.file:
            pool.Add(file_proto)
        return pool

    @staticmethod
    def _message_type(pool: descriptor_pool.DescriptorPool, type_name: str) -> type[Message]:
        """The message class for a type key: by its full name (``echo.v1.User``), else its short name.

        The descriptor builder files messages under the API's package, so the full name is the one
        that resolves; the short name is kept for package-less models.
        """
        try:
            descriptor = pool.FindMessageTypeByName(type_name)
        except KeyError:
            descriptor = pool.FindMessageTypeByName(type_name.rsplit(".", 1)[-1])
        return message_factory.GetMessageClass(descriptor)

    def _response_message_type(self, pool: descriptor_pool.DescriptorPool, route: GrpcMethodRoute) -> type[Message]:
        return self._message_type(pool, route.response_message_key or "google.protobuf.Empty")

    def _record_call(self, resolved: _Resolved, *, service_name: str, method_name: str) -> None:
        """Count one call as one request, whatever it goes on to stream (#7758).

        Args:
            resolved: The call's spec, route, key and tenant limits.
            service_name: The service segment of the method path.
            method_name: The method segment of the method path.
        """
        compiled, _, api_key, limits = resolved
        if limits is None:
            return
        record_mock_transport_event(
            pool=self._pool,
            tenant=compiled.loaded.tenant_slug,
            project=compiled.loaded.project_slug,
            version=compiled.loaded.version_label,
            transport="grpc",
            channel=f"{service_name}/{method_name}",
            direction="outbound",
            tenant_id=limits.tenant_id,
            api_key_id=api_key.id if api_key is not None else None,
            settings=self._settings,
        )

    async def _serve_unary(
        self,
        request: bytes,
        context: grpc.aio.ServicerContext[bytes, bytes],
        *,
        service_name: str,
        method_name: str,
        resolved: _Resolved | None = None,
        metered: bool = True,
    ) -> bytes:
        """Synthesize one reply for a call.

        Args:
            request: The serialized request message (recorded when the call is capture-tagged).
            context: The call context.
            service_name: The service segment of the method path.
            method_name: The method segment of the method path.
            resolved: The spec, route and key already resolved for this call; ``None`` resolves
                them here (access, limits and load).
            metered: Whether this reply counts the call. ``False`` for a call taken from the
                wire, which is counted when it opens (#7758).

        Returns:
            The serialized reply (empty when it cannot be built).
        """
        if resolved is None:
            resolved = await self._resolve_compiled(context, method_name=method_name)
        if resolved is None:
            return b""
        compiled, route, api_key, limits = resolved
        response_message = next(
            (message for message in route.operation.messages if message.role is MessageRole.RESPONSE),
            None,
        )
        if response_message is None:
            await context.abort(grpc.StatusCode.INTERNAL, "response message missing")
            return b""

        synthesized = resolve_message_body(compiled.api, response_message)
        if metered:
            self._record_call(resolved, service_name=service_name, method_name=method_name)

        pool = self._descriptor_pool(compiled)
        try:
            message_cls = self._response_message_type(pool, route)
            message = message_cls()
            json_format.ParseDict(synthesized.body, message, ignore_unknown_fields=True)
            reply = message.SerializeToString()
        except Exception:
            return b""
        if route.operation.streaming is StreamingMode.NONE:
            self._capture(context, compiled, route, pool, request, message, service_name, method_name, api_key, limits)
        return reply

    def _capture(
        self,
        context: grpc.aio.ServicerContext[bytes, bytes],
        compiled: CompiledCanonicalSpec,
        route: GrpcMethodRoute,
        pool: descriptor_pool.DescriptorPool,
        request: bytes,
        reply: Message,
        service_name: str,
        method_name: str,
        api_key: ValidatedApiKey | None,
        limits: TenantLimits | None = None,
    ) -> None:
        """Record a tagged unary call for its consumer and say so in trailing metadata (PFX-9.8)."""
        metadata = {
            key.lower(): self._decode_metadata_value(value) for key, value in context.invocation_metadata() or ()
        }
        tag = metadata.get(GRPC_CAPTURE_METADATA)
        if tag is None:
            return
        caller = CaptureCaller(
            api_key_id=api_key.id if api_key is not None else None,
            address=self._peer_host(context),
            key_sent=bool(metadata.get(_METADATA_API_KEY)),
            allowed=limits.capture_allowed if limits is not None else (),
        )
        consumer = consumer_for(tag, caller=caller)
        if consumer is None:
            return
        request_json: dict[str, object] | None = None
        try:
            decoded = self._message_type(pool, route.request_message_key or "google.protobuf.Empty")()
            decoded.ParseFromString(request)
            request_json = json_format.MessageToDict(decoded)
        except Exception:  # noqa: BLE001 - an undecodable request is recorded as rejected
            request_json = None
        procedure = f"/{service_name}/{method_name}"
        outcome = submit_protocol_call(
            self.capture_recorder,
            consumer,
            version_id=compiled.loaded.revision_id,
            project=compiled.loaded.project_slug,
            version=compiled.loaded.version_label,
            protocol="grpc",
            method="GRPC",
            path=procedure,
            template=procedure,
            operation_key=grpc_operation_key(procedure),
            status=0,
            origin="spec" if request_json is not None else "rejected",
            origin_detail=None if request_json is not None else "The request does not decode as the input type.",
            request_body=request_json,
            response_body=json_format.MessageToDict(reply),
            api_key_id=caller.api_key_id,
            client_address=caller.bucket_address,
        )
        status, detail = outcome
        name = "x-mock-capture-session" if status == "queued" else "x-mock-capture-reason"
        try:
            context.set_trailing_metadata(((GRPC_CAPTURE_METADATA, status), (name, detail)))
        except Exception:  # noqa: BLE001 - reporting must never fail the call
            _log.debug("grpc_capture_metadata_failed")

    async def _serve_server_stream(
        self,
        request: bytes,
        context: grpc.aio.ServicerContext[bytes, bytes],
        *,
        service_name: str,
        method_name: str,
        resolved: _Resolved,
    ) -> AsyncIterator[bytes]:
        """Yield a bounded stream of replies; the call was counted when it opened."""
        for _ in range(_STREAM_BOUND):
            payload = await self._serve_unary(
                request,
                context,
                service_name=service_name,
                method_name=method_name,
                resolved=resolved,
                metered=False,
            )
            yield payload
            await asyncio.sleep(0)
