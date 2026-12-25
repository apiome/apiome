"""Rate-limit and quota enforcement for mock data-plane requests (#4420, SIM-1.5).

The order is what keeps a refused request cheap (#7736, RMK-12): the tenant's limits first (they
need only the slug and the address, and are cached), then the API key. A key that is not cached
costs a statement and perhaps bcrypt, so wrong ones are counted in a bucket of their own.

Every bucket is per process: N replicas allow N times the rate.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol
from uuid import UUID
from weakref import WeakValueDictionary

from fastapi import Request, WebSocket
from fastapi.responses import Response
from psycopg_pool import AsyncConnectionPool

from apiome_mock.api_key import ValidatedApiKey, key_check_needs_lookup, validate_api_key_for_tenant
from apiome_mock.audit import schedule_mock_access_audit
from apiome_mock.client_address import rate_limit_address
from apiome_mock.problems import too_many_requests
from apiome_mock.rate_limit import TokenBucketRateLimiter
from apiome_mock.settings import Settings, get_settings
from apiome_mock.tenant_limits import (
    TenantLimits,
    bump_monthly_usage_cache,
    resolve_monthly_usage,
    resolve_tenant_limits,
)
from apiome_mock.usage import schedule_mock_usage

_limiter = TokenBucketRateLimiter()


class _ClientHost(Protocol):
    @property
    def host(self) -> str | None: ...


class _ClientHostSource(Protocol):
    @property
    def client(self) -> _ClientHost | None: ...


def _client_ip(source: Request | WebSocket | _ClientHostSource) -> str:
    client = source.client
    return client.host if client and client.host else "unknown"


def _rate_limit_key(tenant_slug: str, client_ip: str) -> str:
    return f"{tenant_slug}:{rate_limit_address(client_ip)}"


TENANT_BUCKET_PREFIX = "tenant-total:"
"""Bucket namespace for a tenant's requests from every address together (#7736)."""


FAILED_KEY_BUCKET_PREFIX = "failed-key:"
"""Bucket namespace for API keys that did not validate, keyed by the client address (#7736)."""


_key_check_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
"""One lock per failed-key bucket, dropped once no request holds or awaits it."""


@dataclass(frozen=True)
class Admission:
    """A request inside its limits.

    Attributes:
        limits: The tenant's limits; ``None`` when no such tenant exists.
        api_key: The validated key, if a good one was presented.
    """

    limits: TenantLimits | None
    api_key: ValidatedApiKey | None


def _rate_limited(tenant: str, project: str, version: str, retry_after: int) -> Response:
    """The 429 problem for an empty bucket."""
    return too_many_requests(
        "Mock request rate limit exceeded.",
        instance=f"/{tenant}/{project}/{version}",
        retry_after=retry_after,
        limit_type="rps",
    )


UNKNOWN_TENANT_BUCKET_PREFIX = "unknown-tenant:"
"""Bucket namespace for requests naming a tenant that does not exist (#7207).

Keyed by the client address alone, not the slug: a prober cycling random slugs shares one bucket.
"""


UNRESOLVED_BUCKET_PREFIX = "unresolved-version:"
"""Bucket namespace for requests that named a real tenant but no servable version (#7728).

Keyed by the client address alone, so probing junk projects or versions can neither exhaust the
tenant's monthly quota nor create usage and audit rows keyed by caller-chosen text.
"""


def check_unresolved_probe(
    request: Request, *, tenant: str, project: str, version: str, settings: Settings
) -> Response | None:
    """Charge a request that resolved no version to its address-keyed probe bucket.

    Args:
        request: The incoming request (its client address keys the bucket).
        tenant: Tenant slug from the URL.
        project: Project slug from the URL.
        version: Version label from the URL.
        settings: Settings supplying the bucket rate (``unknown_tenant_rps``).

    Returns:
        A 429 problem response when the address probes too fast, else ``None``.
    """
    if not settings.rate_limit_enabled:
        return None
    allowed, retry_after = _limiter.check(
        f"{UNRESOLVED_BUCKET_PREFIX}{rate_limit_address(_client_ip(request))}",
        settings.unknown_tenant_rps,
        time.monotonic(),
    )
    return None if allowed else _rate_limited(tenant, project, version, retry_after)


async def _over_monthly_quota(pool: AsyncConnectionPool, limits: TenantLimits, settings: Settings) -> bool:
    """Whether the tenant used up its monthly quota (``0`` means it has none)."""
    if limits.mock_requests_per_month <= 0:
        return False
    monthly_count = await resolve_monthly_usage(pool, tenant_id=limits.tenant_id, settings=settings)
    return monthly_count >= limits.mock_requests_per_month


async def monthly_quota_exceeded(pool: AsyncConnectionPool, *, tenant: str, settings: Settings) -> bool:
    """Re-check a tenant's monthly quota for a stream that is already open (#7758).

    Takes no token from the request-rate bucket: the stream was charged when it opened, and its
    messages must not compete with the caller's requests.

    Args:
        pool: Database pool used on a cache miss.
        tenant: Tenant slug.
        settings: Mock settings; with ``rate_limit_enabled`` off no quota applies.

    Returns:
        ``True`` when the quota is used up.
    """
    if not settings.rate_limit_enabled:
        return False
    limits = await resolve_tenant_limits(pool, tenant_slug=tenant, settings=settings)
    return limits is not None and await _over_monthly_quota(pool, limits, settings)


async def _check_mock_limits(
    *,
    client_ip: str,
    tenant: str,
    project: str,
    version: str,
    pool: AsyncConnectionPool,
    settings: Settings,
) -> TenantLimits | Response | None:
    limits = await resolve_tenant_limits(pool, tenant_slug=tenant, settings=settings)
    if not settings.rate_limit_enabled:
        return limits

    if limits is None:
        # Unknown tenant: the 404 that follows is cheap (the lookup is negatively cached), but it
        # still gets an address-keyed bucket so 404 probing is bounded (#7207, DBP-1.24).
        allowed, retry_after = _limiter.check(
            f"{UNKNOWN_TENANT_BUCKET_PREFIX}{rate_limit_address(client_ip)}",
            settings.unknown_tenant_rps,
            time.monotonic(),
        )
        return None if allowed else _rate_limited(tenant, project, version, retry_after)

    if await _over_monthly_quota(pool, limits, settings):
        return too_many_requests(
            "Monthly mock request quota exceeded for this tenant.",
            instance=f"/{tenant}/{project}/{version}",
            retry_after=_seconds_until_next_utc_month(),
            limit_type="monthly",
        )

    allowed, retry_after = _limiter.check(
        _rate_limit_key(tenant, client_ip),
        limits.mock_rps,
        time.monotonic(),
    )
    if allowed:
        # Second, so an address over its own rate cannot spend what the tenant's other callers share.
        allowed, retry_after = _limiter.check(
            f"{TENANT_BUCKET_PREFIX}{tenant}",
            limits.mock_rps * settings.tenant_rps_multiplier,
            time.monotonic(),
        )
    return limits if allowed else _rate_limited(tenant, project, version, retry_after)


async def enforce_mock_limits(
    request: Request | WebSocket,
    *,
    tenant: str,
    project: str,
    version: str,
    pool: AsyncConnectionPool,
    settings: Settings | None = None,
    transport: str = "http",
) -> TenantLimits | Response | None:
    """Count one request against its limits.

    Returns:
        A 429 problem response when a limit is exceeded, else the tenant's limits (so the caller
        need not read them again), or ``None`` when no such tenant exists.
    """
    cfg = settings or get_settings()
    return await _check_mock_limits(
        client_ip=_client_ip(request),
        tenant=tenant,
        project=project,
        version=version,
        pool=pool,
        settings=cfg,
    )


async def enforce_mock_limits_for_context(
    *,
    client_host: str,
    tenant: str,
    project: str,
    version: str,
    pool: AsyncConnectionPool,
    settings: Settings | None = None,
    transport: str = "grpc",
) -> TenantLimits | Response | None:
    """:func:`enforce_mock_limits` for a transport without an HTTP request."""
    cfg = settings or get_settings()
    return await _check_mock_limits(
        client_ip=client_host,
        tenant=tenant,
        project=project,
        version=version,
        pool=pool,
        settings=cfg,
    )


async def check_mock_api_key(
    *,
    raw_key: str | None,
    client_host: str,
    tenant: str,
    project: str,
    version: str,
    pool: AsyncConnectionPool,
    settings: Settings,
) -> ValidatedApiKey | Response | None:
    """Validate the caller's API key, bounding how many wrong ones an address may try.

    Only a check that needs the database counts: a cached verdict, good or bad, is free. The bucket
    is charged after a key fails rather than before the check, so a burst of requests with one good
    key is never refused. Uncached checks of one address run one at a time, so parallel wrong keys
    each see the charges of those before them.

    Args:
        raw_key: The key as presented, if any.
        client_host: The caller's address.
        tenant: Tenant slug from the URL.
        project: Project slug, for the problem's ``instance``.
        version: Version label, for the problem's ``instance``.
        pool: Database pool.
        settings: Settings supplying ``failed_key_rps``.

    Returns:
        The validated key; ``None`` without a usable one; a 429 problem response when the address
        has failed too often and this key's verdict is not cached.
    """
    bucket = f"{FAILED_KEY_BUCKET_PREFIX}{rate_limit_address(client_host)}"
    if settings.rate_limit_enabled and key_check_needs_lookup(raw_key, tenant):
        lock = _key_check_locks.setdefault(bucket, asyncio.Lock())
        async with lock:
            # The check ahead of this one may have cached this key's verdict.
            if key_check_needs_lookup(raw_key, tenant):
                allowed, retry_after = _limiter.peek(bucket, settings.failed_key_rps, time.monotonic())
                if not allowed:
                    return _rate_limited(tenant, project, version, retry_after)
                key = await validate_api_key_for_tenant(pool, api_key=raw_key, tenant_slug=tenant)
                if key is None:
                    _limiter.check(bucket, settings.failed_key_rps, time.monotonic())
                return key
    return await validate_api_key_for_tenant(pool, api_key=raw_key, tenant_slug=tenant)


async def admit_mock_request(
    source: Request | WebSocket,
    *,
    tenant: str,
    project: str,
    version: str,
    pool: AsyncConnectionPool,
    settings: Settings,
    transport: str = "http",
) -> Admission | Response:
    """Gate one request: its limits first, then its API key (``X-Api-Key``).

    Args:
        source: The incoming request or WebSocket.
        tenant: Tenant slug from the URL.
        project: Project slug from the URL.
        version: Version label from the URL.
        pool: Database pool.
        settings: Runtime settings.
        transport: Transport name (``http``, ``sse``, ``websocket``).

    Returns:
        The admission, or the 429 problem response to send.
    """
    limits = await enforce_mock_limits(
        source, tenant=tenant, project=project, version=version, pool=pool, settings=settings, transport=transport
    )
    if isinstance(limits, Response):
        return limits
    key = await check_mock_api_key(
        raw_key=source.headers.get("X-Api-Key"),
        client_host=_client_ip(source),
        tenant=tenant,
        project=project,
        version=version,
        pool=pool,
        settings=settings,
    )
    return key if isinstance(key, Response) else Admission(limits=limits, api_key=key)


def _seconds_until_next_utc_month() -> int:
    """Return seconds until 00:00:00 UTC on the first day of next month."""
    now = datetime.now(tz=timezone.utc)
    if now.month == 12:
        next_month_start = datetime(now.year + 1, 1, 1, tzinfo=timezone.utc)
    else:
        next_month_start = datetime(now.year, now.month + 1, 1, tzinfo=timezone.utc)
    return max(1, int((next_month_start - now).total_seconds()))


def record_mock_transport_event(
    *,
    pool: AsyncConnectionPool,
    tenant: str,
    project: str,
    version: str,
    transport: str,
    channel: str,
    direction: str,
    tenant_id: UUID | None = None,
    api_key_id: UUID | None = None,
    settings: Settings | None = None,
) -> None:
    """Fire-and-forget usage rollup and sampled audit for a multi-protocol mock event.

    Called once per SSE / WebSocket subscription and gRPC call (``direction="subscribe"`` or
    ``"outbound"``), never per message (#7758), and once per record the Kafka producer publishes.
    """
    cfg = settings or get_settings()
    if tenant_id is None:
        return

    schedule_mock_usage(
        pool,
        tenant_id=tenant_id,
        project_slug=project,
        version_label=version,
    )
    bump_monthly_usage_cache(tenant_id)

    schedule_mock_access_audit(
        pool,
        tenant_id=tenant_id,
        client_ip="transport",
        project_slug=project,
        version_label=version,
        method=transport.upper(),
        path=f"{channel}:{direction}",
        status_code=200,
        sample_rate=cfg.audit_sample_rate,
        api_key_id=api_key_id,
    )


def record_mock_request(
    *,
    pool: AsyncConnectionPool,
    request: Request,
    tenant: str,
    project: str,
    version: str,
    path: str,
    status_code: int,
    tenant_id: UUID | None = None,
    api_key_id: UUID | None = None,
    settings: Settings | None = None,
) -> None:
    """Fire-and-forget usage rollup and sampled audit for a served mock request."""
    cfg = settings or get_settings()
    if tenant_id is None:
        return

    schedule_mock_usage(
        pool,
        tenant_id=tenant_id,
        project_slug=project,
        version_label=version,
    )
    bump_monthly_usage_cache(tenant_id)

    schedule_mock_access_audit(
        pool,
        tenant_id=tenant_id,
        client_ip=_client_ip(request),
        project_slug=project,
        version_label=version,
        method=request.method,
        path="/" + path.strip("/") if path.strip("/") else "/",
        status_code=status_code,
        sample_rate=cfg.audit_sample_rate,
        api_key_id=api_key_id,
    )


async def resolve_limits_for_tenant(
    pool: AsyncConnectionPool,
    tenant_slug: str,
    *,
    settings: Settings | None = None,
) -> TenantLimits | None:
    cfg = settings or get_settings()
    return await resolve_tenant_limits(pool, tenant_slug=tenant_slug, settings=cfg)
