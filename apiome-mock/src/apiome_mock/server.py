"""FastAPI application for the Apiome mock runtime."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import AsyncIterator

import structlog
from apiome_mcp.database_role import warn_if_owner_role
from app.mock_response_security import MockResponseSecurityMiddleware
from app.pact_capture import CAPTURE_HEADER, CAPTURE_URL_SEGMENT, REFUSAL_REASONS, CaptureHeaderProblem
from app.pact_field_usage import FIELD_USAGE_SEGMENT, RECORDER_FILE, REPORT_FILE
from app.pact_stub import STUB_HEADER, STUB_URL_SEGMENT
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse, Response
from psycopg_pool import AsyncConnectionPool

from apiome_mock.api_key import SCOPE_PACT_READ, configure_api_key_cache
from apiome_mock.audit import close_audit_writer
from apiome_mock.body_limit import BodyLimitMiddleware, InternalRoute
from apiome_mock.broker_health import DevBrokerHealth
from apiome_mock.broker_producer import BrokerPublisher, PeriodicBrokerProducer
from apiome_mock.callback_dispatch import build_dispatcher
from apiome_mock.canonical_spec_cache import CanonicalSpecCache
from apiome_mock.capture import build_capture_proxy
from apiome_mock.capture_access import CaptureCaller
from apiome_mock.channel_routes import CHANNELS_SEGMENT, handle_list_channels
from apiome_mock.client_address import ClientAddressMiddleware
from apiome_mock.consumer_capture import (
    CaptureLink,
    close_capture_recorder,
    configure_capture_link_cache,
    configure_capture_recorder,
    resolve_capture_link,
    run_capture_expiry_sweeper,
)
from apiome_mock.database_pool import MOCK_ROLE, create_async_pool, ping_pool
from apiome_mock.event_transport import handle_event_sse, handle_event_websocket
from apiome_mock.field_usage_routes import handle_field_usage_report, preflight, recorder_script
from apiome_mock.graphql_transport import handle_graphql_request
from apiome_mock.grpc_transport import GrpcMockRuntime
from apiome_mock.guard import Admission, admit_mock_request, check_unresolved_probe, record_mock_request
from apiome_mock.handler import handle_mock_request, resolve_compiled_spec
from apiome_mock.logging_config import configure_logging
from apiome_mock.metrics import HttpMetricsMiddleware, mock_metrics, route_label
from apiome_mock.pact_stub_runtime import PactStubCache, run_stub_notify_listener, serve_pact_stub
from apiome_mock.postgres_session_store import PostgresSessionStore, run_session_expiry_sweeper
from apiome_mock.preview_routes import PREVIEW_PATH, create_preview_router
from apiome_mock.protocol_capture import consumer_for
from apiome_mock.routing import match_request
from apiome_mock.sandbox_routes import SANDBOX_PATH, create_sandbox_router
from apiome_mock.session_store_factory import create_session_store
from apiome_mock.settings import get_settings
from apiome_mock.spec_cache import SpecCache, run_notify_listener
from apiome_mock.spec_loader import clear_access_cache, configure_access_cache, invalidate_access
from apiome_mock.tenant_limits import clear_tenant_limits, invalidate_tenant_limits
from apiome_mock.usage import close_usage_recorder, configure_usage_recorder

_log = structlog.get_logger(__name__)

MOCK_DB_POOL_KEY = "db_pool"
MOCK_SPEC_CACHE_KEY = "spec_cache"
MOCK_CANONICAL_CACHE_KEY = "canonical_spec_cache"
MOCK_SESSION_STORE_KEY = "session_store"
MOCK_CALLBACK_DISPATCHER_KEY = "callback_dispatcher"
MOCK_CAPTURE_PROXY_KEY = "capture_proxy"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[dict[str, object]]:
    settings = get_settings()
    configure_logging(settings)
    pool = create_async_pool(settings, open=False)
    cache = SpecCache(
        max_entries=settings.spec_cache_max_entries,
        ttl_seconds=settings.spec_cache_ttl_seconds,
    )
    canonical_cache = CanonicalSpecCache(
        max_entries=settings.spec_cache_max_entries,
        ttl_seconds=settings.spec_cache_ttl_seconds,
    )
    stop_event = asyncio.Event()
    listener_task: asyncio.Task[None] | None = None
    grpc_runtime = GrpcMockRuntime(pool=pool, cache=canonical_cache, settings=settings)

    # Request-path caches and the batched usage writer (#7207, DBP-1.24).
    configure_access_cache(settings.access_cache_ttl_seconds)
    configure_api_key_cache(
        ttl_seconds=settings.api_key_cache_ttl_seconds,
        negative_ttl_seconds=settings.api_key_negative_cache_ttl_seconds,
    )
    configure_usage_recorder(pool, flush_interval_seconds=settings.usage_flush_interval_seconds)
    # Consumer-tagged capture (#7319, PFX-9.1): queued in memory, written in batches.
    capture_recorder = configure_capture_recorder(
        pool,
        flush_interval_seconds=settings.consumer_capture_flush_interval_seconds,
        max_pending=settings.consumer_capture_max_pending,
    )
    configure_capture_link_cache(settings.consumer_capture_link_cache_ttl_seconds)
    grpc_runtime.capture_recorder = capture_recorder

    _log.info("database_pool_opening")
    await pool.open()
    try:
        await ping_pool(pool)
        _log.info("database_pool_ready")
    except Exception as exc:
        _log.warning("database_pool_probe_failed_at_startup", error=str(exc))
    await warn_if_owner_role(pool, MOCK_ROLE)

    def _invalidate_both(tenant: str, project: str, version: str) -> None:
        if project == CAPTURE_URL_SEGMENT:
            # Not a version: V511's trigger says the tenant's capture allow-list changed (RMK-6, #7730).
            invalidate_tenant_limits(tenant)
            return
        cache.invalidate(tenant, project, version)
        canonical_cache.invalidate(tenant, project, version)
        invalidate_access(tenant, project, version)

    def _flush_all() -> None:
        # (Re)connected: anything published while the listener was down was never heard.
        cache.clear()
        canonical_cache.clear()
        clear_access_cache()
        clear_tenant_limits()

    listener_task = asyncio.create_task(
        run_notify_listener(
            str(settings.database_url),
            settings.spec_notify_channel,
            cache,
            stop_event=stop_event,
            on_invalidate=_invalidate_both,
            on_connected=_flush_all,
        )
    )
    await grpc_runtime.start()

    # Pact stubs (#7325, PFX-9.7): compiled once, rebuilt when V464's triggers say their pacts changed.
    pact_stub_cache = PactStubCache(
        ttl_seconds=settings.pact_stub_cache_ttl_seconds,
        max_entries=settings.pact_stub_cache_max_entries,
    )
    stub_listener_task = asyncio.create_task(
        run_stub_notify_listener(str(settings.database_url), pact_stub_cache, stop_event=stop_event)
    )

    session_store = create_session_store(settings, pool)
    # Expired Postgres sessions are deleted here, in batches, never on the request path (#7209).
    session_sweeper_task: asyncio.Task[None] | None = None
    if isinstance(session_store, PostgresSessionStore):
        session_sweeper_task = asyncio.create_task(
            run_session_expiry_sweeper(
                session_store,
                stop_event,
                interval_seconds=settings.session_purge_interval_seconds,
                batch_size=settings.session_purge_batch_size,
            )
        )
    # Expired consumer captures are deleted here, in batches, never on the request path (#7319).
    capture_sweeper_task = asyncio.create_task(
        run_capture_expiry_sweeper(
            pool,
            stop_event,
            interval_seconds=settings.consumer_capture_purge_interval_seconds,
            batch_size=settings.consumer_capture_purge_batch_size,
        )
    )
    callback_dispatcher = build_dispatcher(
        enabled=settings.callbacks_enabled,
        allow_private_destinations=settings.callback_allow_private,
        timeout_seconds=settings.callback_timeout_seconds,
    )
    capture_proxy = build_capture_proxy(
        enabled=settings.capture_enabled,
        allow_private_upstreams=settings.capture_allow_private_upstreams,
        timeout_seconds=settings.capture_timeout_seconds,
        max_body_bytes=settings.capture_max_body_bytes,
        retention_hours=settings.capture_retention_hours,
    )

    # Kafka broker producer (#5736, XPC-2.2): only the periodic producer publishes, and only the
    # mock's own synthesised records (#7759); it runs only when enabled (turn it off on all but one
    # replica).
    broker_publisher = BrokerPublisher(pool=pool, settings=settings)
    periodic_producer: PeriodicBrokerProducer | None = None
    producer_task: asyncio.Task[None] | None = None
    if settings.broker_producer_enabled:

        async def _load_spec(tenant: str, project: str, version: str) -> object:
            from apiome_mock.event_transport import _resolve_canonical_spec

            resolved = await _resolve_canonical_spec(
                pool=pool, cache=canonical_cache, tenant=tenant, project=project, version=version, api_key=None
            )
            return None if isinstance(resolved, Response) else resolved

        periodic_producer = PeriodicBrokerProducer(publisher=broker_publisher, load_spec=_load_spec, settings=settings)
        producer_task = asyncio.create_task(periodic_producer.run())

    app.state.db_pool = pool
    app.state.spec_cache = cache
    app.state.broker_publisher = broker_publisher
    app.state.canonical_spec_cache = canonical_cache
    app.state.session_store = session_store
    app.state.callback_dispatcher = callback_dispatcher
    app.state.capture_proxy = capture_proxy
    app.state.capture_recorder = capture_recorder
    app.state.grpc_runtime = grpc_runtime
    app.state.pact_stub_cache = pact_stub_cache
    yield {
        MOCK_DB_POOL_KEY: pool,
        MOCK_SPEC_CACHE_KEY: cache,
        MOCK_CANONICAL_CACHE_KEY: canonical_cache,
        MOCK_SESSION_STORE_KEY: session_store,
        MOCK_CALLBACK_DISPATCHER_KEY: callback_dispatcher,
        MOCK_CAPTURE_PROXY_KEY: capture_proxy,
    }

    stop_event.set()
    if periodic_producer is not None:
        await periodic_producer.stop()
    if producer_task is not None:
        producer_task.cancel()
        try:
            await producer_task
        except asyncio.CancelledError:
            pass
    stub_listener_task.cancel()
    try:
        await stub_listener_task
    except asyncio.CancelledError:
        pass
    capture_sweeper_task.cancel()
    try:
        await capture_sweeper_task
    except asyncio.CancelledError:
        pass
    if session_sweeper_task is not None:
        session_sweeper_task.cancel()
        try:
            await session_sweeper_task
        except asyncio.CancelledError:
            pass
    await broker_publisher.close()
    await grpc_runtime.stop()
    if callback_dispatcher is not None:
        await callback_dispatcher.aclose()
    if capture_proxy is not None:
        await capture_proxy.aclose()
    if listener_task is not None:
        listener_task.cancel()
        try:
            await listener_task
        except asyncio.CancelledError:
            pass
    await close_usage_recorder(pool)
    await close_capture_recorder(pool)
    await close_audit_writer(pool)
    _log.info("database_pool_closing")
    await pool.close()


async def _capture_link(pool: AsyncConnectionPool, token: str | None) -> CaptureLink | CaptureHeaderProblem | None:
    """The link a capture URL token names, the problem with it, or ``None`` without a token (#7319)."""
    if token is None:
        return None
    return await resolve_capture_link(pool, token) or CaptureHeaderProblem(
        "unknown-link", REFUSAL_REASONS["unknown-link"]
    )


def create_app() -> FastAPI:
    app = FastAPI(title="Apiome Mock", lifespan=lifespan)

    # Body-size cap + internal-token gate in front of every route, before any body is read (#7729).
    app.add_middleware(
        BodyLimitMiddleware,
        max_body_bytes=lambda: get_settings().max_request_body_bytes,
        internal_routes={
            PREVIEW_PATH: InternalRoute(
                "Mock preview is disabled: set APIOME_MOCK_INTERNAL_TOKEN to enable it (#5528, MSC-1.2).",
                get_settings().max_internal_body_bytes,
            ),
            SANDBOX_PATH: InternalRoute(
                "Sandbox serving is disabled: set APIOME_MOCK_INTERNAL_TOKEN to enable it (#5532, MSC-2.2).",
                get_settings().max_internal_body_bytes,
            ),
        },
        internal_token=lambda: get_settings().internal_token,
    )

    # Before the rest: every route, limit and audit row sees the caller a relay signed for (#7736, RMK-12).
    app.add_middleware(ClientAddressMiddleware, secret=lambda: get_settings().client_address_secret)

    # Around everything: a spec chooses its media types, so no response may run as a page here (#7735).
    app.add_middleware(MockResponseSecurityMiddleware)

    # Outermost: every request is timed and counted, refusals by the layers above included (OPS-1.3, #8174).
    app.add_middleware(HttpMetricsMiddleware, metrics=mock_metrics, route=route_label)

    # The opt-in dev broker (#5735, XPC-2.1): reported only while its host resolves, so a stack
    # started without `--profile broker` answers exactly as before.
    dev_broker = DevBrokerHealth(get_settings().dev_broker_bootstrap)

    @app.get("/health")
    async def health() -> JSONResponse:
        body = {"status": "ok"}
        broker = await dev_broker.state()
        if broker is not None:
            body["broker"] = broker
        return JSONResponse(body)

    # Internal dry-run preview (#5528, MSC-1.2). Registered before the data-plane catch-alls: its
    # path is a single reserved segment, so it could not be shadowed by the three-segment mock
    # routes anyway, but declaring it first keeps the reserved surface visible in one place.
    app.include_router(create_preview_router())

    # Internal sandbox serving (#5532, MSC-2.2). apiome-rest's ``/v1/mock/{id}/…`` data plane no
    # longer resolves anything itself; it forwards here, so the ephemeral instances it provisions
    # are answered by the same engine as every other mock request.
    app.include_router(create_sandbox_router())

    # Pact stubs (#7325, PFX-9.7): `/{t}/~pacts/{provider}/{name}/…` answers with what the stub's pacts
    # promise. Declared before every three-segment route; a project slug never starts with `~`.
    @app.api_route(
        f"/{{tenant}}/{STUB_URL_SEGMENT}/{{provider}}/{{name}}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    )
    @app.api_route(
        f"/{{tenant}}/{STUB_URL_SEGMENT}/{{provider}}/{{name}}/{{path:path}}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    )
    async def pact_stub_route(request: Request, tenant: str, provider: str, name: str, path: str = "") -> Response:
        pool: AsyncConnectionPool = app.state.db_pool
        settings = get_settings()
        stub_version = f"{provider}/{name}"
        admission = await admit_mock_request(
            request,
            tenant=tenant,
            project=STUB_URL_SEGMENT,
            version=stub_version,
            pool=pool,
            settings=settings,
        )
        if isinstance(admission, Response):
            return admission
        limits, validated_key = admission.limits, admission.api_key

        async def spec_fallback(project: str, version: str) -> Response:
            return await serve_rest(request, tenant, project, version, path, admission)

        # A stub answers with the workspace's pacts, so a key that may read them opens it.
        may_read_pacts = validated_key is not None and validated_key.allows(SCOPE_PACT_READ)
        response = await serve_pact_stub(
            request,
            tenant=tenant,
            provider=provider,
            name=name,
            path=path,
            pool=pool,
            cache=app.state.pact_stub_cache,
            api_key_tenant=validated_key.tenant_slug if validated_key is not None and may_read_pacts else None,
            spec_fallback=spec_fallback,
        )
        if response.headers.get(STUB_HEADER) == "pact" and limits is not None:
            record_mock_request(
                pool=pool,
                request=request,
                tenant=tenant,
                project=STUB_URL_SEGMENT,
                version=stub_version,
                path=path,
                status_code=response.status_code,
                tenant_id=limits.tenant_id,
                api_key_id=validated_key.id if validated_key is not None else None,
                settings=settings,
            )
        return response

    @app.websocket("/{tenant}/{project}/{version}/events/ws/{channel_key:path}")
    @app.websocket(
        f"/{{tenant}}/{{project}}/{{version}}/{CAPTURE_URL_SEGMENT}/{{token}}/events/ws/{{channel_key:path}}"
    )
    async def event_websocket(
        websocket: WebSocket,
        tenant: str,
        project: str,
        version: str,
        channel_key: str,
        token: str | None = None,
    ) -> None:
        pool: AsyncConnectionPool = app.state.db_pool
        cache: CanonicalSpecCache = app.state.canonical_spec_cache
        settings = get_settings()
        admission = await admit_mock_request(
            websocket,
            tenant=tenant,
            project=project,
            version=version,
            pool=pool,
            settings=settings,
            transport="websocket",
        )
        if isinstance(admission, Response):
            await websocket.close(code=1013, reason="rate limit exceeded")
            return
        await handle_event_websocket(
            websocket,
            tenant=tenant,
            project=project,
            version=version,
            channel_key=channel_key,
            pool=pool,
            cache=cache,
            api_key=admission.api_key,
            limits=admission.limits,
            settings=settings,
            capture=consumer_for(
                websocket.headers.get(CAPTURE_HEADER),
                await _capture_link(pool, token),
                caller=CaptureCaller.of(websocket, api_key=admission.api_key, limits=admission.limits),
            ),
            capture_recorder=getattr(app.state, "capture_recorder", None),
        )

    @app.get("/{tenant}/{project}/{version}/events/sse/{channel_key:path}")
    @app.get(f"/{{tenant}}/{{project}}/{{version}}/{CAPTURE_URL_SEGMENT}/{{token}}/events/sse/{{channel_key:path}}")
    async def event_sse(
        request: Request,
        tenant: str,
        project: str,
        version: str,
        channel_key: str,
        token: str | None = None,
    ) -> Response:
        pool: AsyncConnectionPool = app.state.db_pool
        cache: CanonicalSpecCache = app.state.canonical_spec_cache
        settings = get_settings()
        admission = await admit_mock_request(
            request, tenant=tenant, project=project, version=version, pool=pool, settings=settings, transport="sse"
        )
        if isinstance(admission, Response):
            return admission
        return await handle_event_sse(
            request,
            tenant=tenant,
            project=project,
            version=version,
            channel_key=channel_key,
            pool=pool,
            cache=cache,
            api_key=admission.api_key,
            limits=admission.limits,
            settings=settings,
            capture=consumer_for(
                request.headers.get(CAPTURE_HEADER),
                await _capture_link(pool, token),
                caller=CaptureCaller.of(request, api_key=admission.api_key, limits=admission.limits),
            ),
            capture_recorder=getattr(app.state, "capture_recorder", None),
        )

    async def serve_rest(
        request: Request,
        tenant: str,
        project: str,
        version: str,
        path: str,
        admission: Admission | None = None,
        capture_token: str | None = None,
    ) -> Response:
        """Serve one request through the REST (OpenAPI) mock path: limits, resolution, usage.

        ``admission`` is set by a route that already admitted this request (the GraphQL route
        falling through to REST, a pact stub falling back to the spec mock, #7325), so a request
        is counted and its key checked once (#7207).
        ``capture_token`` is the token of a private capture URL (#7319); the call is served for
        the path after it and recorded for the link's consumer.
        """
        pool: AsyncConnectionPool = app.state.db_pool
        cache: SpecCache = app.state.spec_cache
        session_store = getattr(app.state, "session_store", None)
        callback_dispatcher = getattr(app.state, "callback_dispatcher", None)
        capture_proxy = getattr(app.state, "capture_proxy", None)
        settings = get_settings()
        if admission is None:
            admitted = await admit_mock_request(
                request, tenant=tenant, project=project, version=version, pool=pool, settings=settings
            )
            if isinstance(admitted, Response):
                return admitted
            admission = admitted
        limits, api_key = admission.limits, admission.api_key

        capture_link = await _capture_link(pool, capture_token)
        response = await handle_mock_request(
            request,
            tenant=tenant,
            project=project,
            version=version,
            path=path,
            pool=pool,
            cache=cache,
            api_key=api_key,
            session_store=session_store,
            callback_dispatcher=callback_dispatcher,
            capture_proxy=capture_proxy,
            capture_recorder=getattr(app.state, "capture_recorder", None),
            capture_link=capture_link,
            limits=limits,
        )
        resolved = getattr(request.state, "mock_resolved", None)
        if resolved is None:
            # No servable version (unknown project/version, bad key, disabled): not metered, not
            # audited; bounded by an address-keyed probe bucket instead (#7728, RMK-4).
            return (
                check_unresolved_probe(request, tenant=tenant, project=project, version=version, settings=settings)
                or response
            )
        if limits is not None:
            record_mock_request(
                pool=pool,
                request=request,
                tenant=tenant,
                project=resolved[0],
                version=resolved[1],
                path=path,
                status_code=response.status_code,
                tenant_id=limits.tenant_id,
                api_key_id=api_key.id if api_key is not None else None,
                settings=settings,
            )
        return response

    # Event channel control route (#5736, XPC-2.2): the channel listing. Declared before the REST
    # catch-all; `__channels__` is a reserved segment. There is no on-demand publish (#7759): the
    # mock never sends what a caller sends to a broker.
    @app.get(f"/{{tenant}}/{{project}}/{{version}}/{CHANNELS_SEGMENT}")
    async def list_channels_route(request: Request, tenant: str, project: str, version: str) -> Response:
        pool: AsyncConnectionPool = app.state.db_pool
        admission = await admit_mock_request(
            request, tenant=tenant, project=project, version=version, pool=pool, settings=get_settings()
        )
        if isinstance(admission, Response):
            return admission
        return await handle_list_channels(
            tenant=tenant,
            project=project,
            version=version,
            pool=pool,
            cache=app.state.canonical_spec_cache,
            api_key=admission.api_key,
        )

    # Field usage and the browser recorder (#7326, PFX-9.8). Declared before the REST catch-all and
    # the capture URL routes; `__capture__` is a reserved segment.
    @app.get(f"/{{tenant}}/{{project}}/{{version}}/{FIELD_USAGE_SEGMENT}/{RECORDER_FILE}")
    async def field_usage_recorder(tenant: str, project: str, version: str) -> Response:
        return recorder_script()

    @app.options(f"/{{tenant}}/{{project}}/{{version}}/{FIELD_USAGE_SEGMENT}/{{name}}")
    @app.options(f"/{{tenant}}/{{project}}/{{version}}/{CAPTURE_URL_SEGMENT}/{{token}}/{FIELD_USAGE_SEGMENT}/{{name}}")
    async def field_usage_preflight(tenant: str, project: str, version: str, name: str, token: str = "") -> Response:
        return preflight()

    @app.post(f"/{{tenant}}/{{project}}/{{version}}/{FIELD_USAGE_SEGMENT}/{REPORT_FILE}")
    @app.post(
        f"/{{tenant}}/{{project}}/{{version}}/{CAPTURE_URL_SEGMENT}/{{token}}/{FIELD_USAGE_SEGMENT}/{REPORT_FILE}"
    )
    async def field_usage_report(
        request: Request, tenant: str, project: str, version: str, token: str | None = None
    ) -> Response:
        pool: AsyncConnectionPool = app.state.db_pool
        settings = get_settings()
        admission = await admit_mock_request(
            request, tenant=tenant, project=project, version=version, pool=pool, settings=settings
        )
        if isinstance(admission, Response):
            return admission
        validated_key = admission.api_key

        async def resolve_templates(method: str, path: str) -> str | None:
            try:
                compiled = await resolve_compiled_spec(
                    pool, app.state.spec_cache, tenant=tenant, project=project, version=version, api_key=validated_key
                )
            except Exception:  # noqa: BLE001 - a version without a REST spec names operations itself
                return None
            if compiled is None:
                return None
            operation, _, _ = match_request(compiled.operations, method, path)
            return operation.path_template if operation is not None else None

        return await handle_field_usage_report(
            request,
            tenant=tenant,
            project=project,
            version=version,
            pool=pool,
            api_key=validated_key,
            recorder=getattr(app.state, "capture_recorder", None),
            resolve_templates=resolve_templates,
            capture_link=await _capture_link(pool, token),
            limits=admission.limits,
        )

    # GraphQL mock route (#5729, XPC-1.1). Declared before the REST catch-all so it wins for
    # GraphQL versions; any other version falls through to the REST path, so a REST API with its
    # own ``/graphql`` operation is served exactly as before.
    @app.api_route("/{tenant}/{project}/{version}/graphql", methods=["GET", "POST"])
    async def graphql_route(request: Request, tenant: str, project: str, version: str) -> Response:
        return await serve_graphql_or_rest(request, tenant, project, version)

    async def serve_graphql_or_rest(
        request: Request, tenant: str, project: str, version: str, capture_token: str | None = None
    ) -> Response:
        """Serve ``…/graphql``: the GraphQL mock for a GraphQL version, else the REST path.

        ``capture_token`` is a private capture URL's token (#7319); a GraphQL operation sent
        through it is recorded for the link's consumer (PFX-9.8, #7326).
        """
        pool: AsyncConnectionPool = app.state.db_pool
        cache: CanonicalSpecCache = app.state.canonical_spec_cache
        settings = get_settings()
        admission = await admit_mock_request(
            request, tenant=tenant, project=project, version=version, pool=pool, settings=settings
        )
        if isinstance(admission, Response):
            return admission
        capture_link = await _capture_link(pool, capture_token)
        response = await handle_graphql_request(
            request,
            tenant=tenant,
            project=project,
            version=version,
            pool=pool,
            cache=cache,
            api_key=admission.api_key,
            limits=admission.limits,
            settings=settings,
            capture_recorder=getattr(app.state, "capture_recorder", None),
            capture_link=capture_link,
        )
        if response is not None:
            return response
        return await serve_rest(request, tenant, project, version, "graphql", admission, capture_token=capture_token)

    # Private capture URLs (#7319, PFX-9.1): `/{t}/{p}/{v}/~capture/{token}/…` serves the path
    # after the token and records the call for the link's consumer. Declared before the catch-all.
    @app.api_route(
        f"/{{tenant}}/{{project}}/{{version}}/{CAPTURE_URL_SEGMENT}/{{token}}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    )
    @app.api_route(
        f"/{{tenant}}/{{project}}/{{version}}/{CAPTURE_URL_SEGMENT}/{{token}}/{{path:path}}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    )
    async def capture_url_route(
        request: Request,
        tenant: str,
        project: str,
        version: str,
        token: str,
        path: str = "",
    ) -> Response:
        if path.strip("/") == "graphql" and request.method in ("GET", "POST"):
            return await serve_graphql_or_rest(request, tenant, project, version, capture_token=token)
        return await serve_rest(request, tenant, project, version, path, capture_token=token)

    @app.api_route(
        "/{tenant}/{project}/{version}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    )
    @app.api_route(
        "/{tenant}/{project}/{version}/{path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    )
    async def mock_route(
        request: Request,
        tenant: str,
        project: str,
        version: str,
        path: str = "",
    ) -> Response:
        return await serve_rest(request, tenant, project, version, path)

    return app
