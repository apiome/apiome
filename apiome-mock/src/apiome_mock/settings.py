"""Environment-backed settings for the mock server process."""

from __future__ import annotations

import ipaddress
from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, PostgresDsn, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """Configuration loaded when ``apiome-mock serve`` starts (fail-fast validation)."""

    model_config = SettingsConfigDict(
        env_prefix="APIOME_MOCK_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    database_url: PostgresDsn = Field(
        ...,
        description="PostgreSQL connection URI for the Apiome database.",
    )
    log_level: LogLevel = Field(default="INFO")
    http_host: str = Field(default="127.0.0.1", min_length=1)
    http_port: int = Field(default=8775, ge=1, le=65535)
    metrics_port: int | None = Field(
        default=None,
        ge=1,
        le=65535,
        description=(
            "OPS-1.3 (#8174): port that serves `apiome-mock serve`'s metrics in the Prometheus format. "
            "Unset (the default): none. Publish it nowhere; no proxy routes to it."
        ),
    )
    database_pool_min_size: int = Field(default=1, ge=1, le=256)
    database_pool_max_size: int = Field(default=10, ge=1, le=256)
    database_pool_timeout: float = Field(default=30.0, gt=0, le=600.0)
    database_pool_max_waiting: int = Field(
        default=100,
        ge=0,
        le=100_000,
        description=(
            "Requests allowed to queue for a pooled connection before new ones fail fast (0 = unbounded) (#7207)."
        ),
    )
    database_statement_timeout_ms: int = Field(
        default=30_000,
        ge=0,
        le=600_000,
        description="Server-side statement_timeout for pooled connections in ms (0 disables) (#7207).",
    )
    database_application_name: str = Field(
        default="apiome-mock",
        min_length=1,
        max_length=63,
        description="application_name reported to PostgreSQL by pooled connections (#7207).",
    )
    access_cache_ttl_seconds: float = Field(
        default=5.0,
        ge=0,
        le=600.0,
        description=(
            "TTL for cached per-version access decisions (mock on/off, visibility, mode). A disabled "
            "mock stops being served within this window; 0 disables the cache (#7207)."
        ),
    )
    api_key_cache_ttl_seconds: float = Field(
        default=30.0,
        ge=0,
        le=3600.0,
        description=(
            "TTL for a verified API key. A revoked or expired key stops opening private mocks "
            "within this window; 0 disables the cache (#7207)."
        ),
    )
    api_key_negative_cache_ttl_seconds: float = Field(
        default=10.0,
        ge=0,
        le=3600.0,
        description="TTL for a rejected API key, so repeated bad keys skip the lookup (#7207).",
    )
    usage_flush_interval_seconds: float = Field(
        default=2.0,
        ge=0.1,
        le=60.0,
        description=(
            "How often in-process mock usage counters are written to the database in one "
            "multi-row upsert; counters are also flushed on shutdown (#7207)."
        ),
    )
    unknown_tenant_rps: float = Field(
        default=5.0,
        gt=0,
        description=(
            "Per-client-address request rate allowed for tenant slugs that do not exist, so 404 "
            "probing is bounded (#7207)."
        ),
    )
    failed_key_rps: float = Field(
        default=5.0,
        gt=0,
        description=(
            "API keys per second one client address may get wrong, across every tenant, before its "
            "unchecked keys are refused without a lookup (#7736)."
        ),
    )
    tenant_rps_multiplier: float = Field(
        default=10.0,
        ge=1.0,
        description=(
            "A tenant's rate over every client address together, as a multiple of its per-address mock_rps (#7736)."
        ),
    )
    trusted_proxies: str = Field(
        default="127.0.0.1",
        description=(
            "Comma-separated addresses and networks of the proxies in front of the mock. "
            "X-Forwarded-For and X-Forwarded-Proto are read only from them (#7736)."
        ),
    )
    client_address_secret: str | None = Field(
        default=None,
        description=(
            "Shared secret with which apiome-rest and Browse sign the caller's address when they "
            "relay a request to the mock; unset ignores the header (#7736)."
        ),
    )
    broker_producer_db_concurrency: int = Field(
        default=2,
        ge=1,
        le=64,
        description="Concurrent database operations the periodic Kafka producer may run (#7207).",
    )
    spec_cache_max_entries: int = Field(
        default=256,
        ge=1,
        le=10_000,
        description=(
            "Maximum compiled specs held in each in-process LRU cache (REST and canonical); was 128 before #7208."
        ),
    )
    pact_stub_cache_ttl_seconds: float = Field(
        default=300.0,
        gt=0,
        le=86_400.0,
        description=(
            "How long a compiled pact stub (PFX-9.7, #7325) is served before it is compiled again (seconds). "
            "The apiome_pact_stub_changed NOTIFY rebuilds it as soon as its pacts change; this is a backstop."
        ),
    )
    pact_stub_cache_max_entries: int = Field(
        default=256,
        ge=1,
        le=10_000,
        description="Compiled pact stubs held in memory; the least recently used goes first.",
    )
    spec_cache_ttl_seconds: float = Field(
        default=300.0,
        gt=0,
        le=86_400.0,
        description=(
            "How long a compiled spec is served before it is revalidated (seconds). At expiry one "
            "statement compares the version's updated_at and content_stamp; an unchanged spec is "
            "kept, a changed one is reloaded (#7208). NOTIFY invalidates sooner."
        ),
    )
    spec_notify_channel: str = Field(
        default="apiome_mock_spec_published",
        min_length=1,
        description="Postgres NOTIFY channel for publish-driven cache invalidation.",
    )
    internal_token: str | None = Field(
        default=None,
        description=(
            "Shared secret gating the internal dry-run preview endpoint (#5528, MSC-1.2). Must "
            "match APIOME_MOCK_INTERNAL_TOKEN on apiome-rest; unset disables the endpoint."
        ),
    )
    rate_limit_enabled: bool = Field(
        default=True,
        description="Enforce per-tenant RPS and monthly mock quotas from license tier.",
    )
    default_mock_rps: float = Field(
        default=5.0,
        gt=0,
        description="Fallback RPS when license seats omit mock_rps.",
    )
    default_mock_requests_per_month: int = Field(
        default=10_000,
        ge=0,
        description="Fallback monthly quota when license seats omit mock_requests_per_month.",
    )
    limits_cache_ttl_seconds: float = Field(
        default=60.0,
        gt=0,
        le=3600.0,
        description="TTL for cached tenant license limits (seconds).",
    )
    monthly_usage_cache_ttl_seconds: float = Field(
        default=30.0,
        gt=0,
        le=600.0,
        description="TTL for cached monthly usage totals (seconds).",
    )
    audit_sample_rate: float = Field(
        default=0.01,
        ge=0.0,
        le=1.0,
        description="Fraction of mock hits written to access_audit (0 disables).",
    )
    grpc_enabled: bool = Field(
        default=True,
        description="Start the gRPC reflection mock listener alongside the HTTP server.",
    )
    grpc_host: str = Field(default="127.0.0.1", min_length=1)
    grpc_port: int = Field(default=8776, ge=1, le=65535)
    grpc_max_concurrent_rpcs: int = Field(
        default=1000,
        ge=1,
        le=100_000,
        description="gRPC calls served at once; one more is refused with RESOURCE_EXHAUSTED (#7758).",
    )
    grpc_max_message_bytes: int = Field(
        default=1_048_576,
        ge=1024,
        le=104_857_600,
        description="Largest gRPC message the listener reads (#7758).",
    )
    grpc_keepalive_seconds: float = Field(
        default=60.0,
        ge=1.0,
        le=7200.0,
        description="Seconds between the pings that find dead gRPC connections (#7758).",
    )
    grpc_keepalive_timeout_seconds: float = Field(
        default=20.0,
        ge=1.0,
        le=600.0,
        description="Seconds a gRPC client has to answer a ping before its connection is closed (#7758).",
    )
    stream_max_per_tenant: int = Field(
        default=100,
        ge=1,
        le=100_000,
        description="SSE / WebSocket subscriptions and gRPC calls one tenant may have open, per process (#7758).",
    )
    stream_max_per_address: int = Field(
        default=20,
        ge=1,
        le=100_000,
        description="Subscriptions and gRPC calls one client address may have open, per process (#7758).",
    )
    stream_max_lifetime_seconds: float = Field(
        default=3600.0,
        gt=0,
        le=86_400.0,
        description="How long one stream may stay open before the mock ends it (#7758).",
    )
    stream_max_messages: int = Field(
        default=10_000,
        ge=1,
        le=10_000_000,
        description="Messages one stream may carry, both directions together (#7758).",
    )
    stream_recheck_messages: int = Field(
        default=20,
        ge=1,
        le=10_000,
        description="A stream re-checks its tenant's monthly quota every this many messages (#7758).",
    )
    stream_inbound_rps: float = Field(
        default=20.0,
        gt=0,
        le=10_000.0,
        description="WebSocket frames per second one address may send to one tenant's channels (#7758).",
    )
    ws_max_message_bytes: int = Field(
        default=65_536,
        ge=1024,
        le=16_777_216,
        description="Largest WebSocket frame a client may send; a bigger one closes the socket (1009) (#7758).",
    )
    http_keep_alive_seconds: int = Field(
        default=5,
        ge=1,
        le=3600,
        description="Seconds an idle HTTP keep-alive connection is kept open (#7758).",
    )
    http_max_connections: int = Field(
        default=1000,
        ge=0,
        le=1_000_000,
        description="Open HTTP and WebSocket connections past which the server answers 503 (0 = no limit) (#7758).",
    )
    callbacks_enabled: bool = Field(
        default=False,
        description="Deliver contract callbacks/webhooks outbound (#4746, PMR-2.3).",
    )
    callback_allow_private: bool = Field(
        default=False,
        description="Permit callback destinations on loopback/private addresses; public-only otherwise.",
    )
    callback_timeout_seconds: float = Field(
        default=5.0,
        gt=0,
        le=60.0,
        description="Ceiling on one callback delivery attempt (seconds).",
    )
    dev_broker_bootstrap: str | None = Field(
        default=None,
        description=(
            "The opt-in dev broker's host:port list (`docker compose --profile broker`, #5735); "
            "/health reports `broker: reachable|unreachable` while it resolves."
        ),
    )
    broker_producer_enabled: bool = Field(
        default=True,
        description=(
            "Publish example/synthesized messages to versions' bound Kafka brokers on each channel's "
            "interval (#5736, XPC-2.2). Turn off on all but one replica of a multi-replica deployment."
        ),
    )
    broker_refresh_seconds: float = Field(
        default=30.0,
        gt=0,
        le=3600.0,
        description="How often the producer re-reads which versions have a broker binding (#5736).",
    )
    capture_enabled: bool = Field(
        default=False,
        description="Permit guarded upstream proxy capture on this deployment (#4747, PMR-2.4).",
    )
    capture_allow_private_upstreams: bool = Field(
        default=False,
        description="Permit capture upstreams on loopback/private addresses; public-only otherwise.",
    )
    capture_timeout_seconds: float = Field(
        default=10.0,
        gt=0,
        le=60.0,
        description="Ceiling on one upstream capture fetch (seconds).",
    )
    capture_max_body_bytes: int = Field(
        default=65_536,
        ge=1024,
        le=1_048_576,
        description="Largest request/response body a capture stores; larger bodies are dropped.",
    )
    max_request_body_bytes: int = Field(
        default=1_048_576,
        ge=1024,
        le=104_857_600,
        description="Largest request body any mock route reads; bigger ones are refused with 413 (#7729).",
    )
    max_internal_body_bytes: int = Field(
        default=16_777_216,
        ge=1024,
        le=268_435_456,
        description="Largest body on the token-gated /__sandbox__ and /__preview__ routes (bundles).",
    )
    capture_retention_hours: int = Field(
        default=168,
        ge=1,
        le=8760,
        description="How long a recorded exchange survives before the retention sweep removes it.",
    )
    session_store_backend: Literal["memory", "postgres"] = Field(
        default="memory",
        description="Stateful CRUD store backend (X-Mock-Session); memory for single-node, postgres for multi-replica.",
    )
    session_ttl_seconds: float = Field(
        default=3600.0,
        gt=0,
        le=86_400.0,
        description="Sliding TTL for mock session state (seconds).",
    )
    session_max_resources: int = Field(
        default=200,
        ge=1,
        le=100_000,
        description="Maximum resources stored per X-Mock-Session.",
    )
    session_max_bytes: int = Field(
        default=1_048_576,
        ge=1024,
        le=100_000_000,
        description="Maximum JSON byte size stored per X-Mock-Session.",
    )
    session_max_sessions: int = Field(
        default=10_000,
        ge=1,
        le=1_000_000,
        description="Maximum concurrent mock sessions (process-wide for memory; global for postgres).",
    )
    session_max_sessions_per_tenant: int = Field(
        default=1_000,
        ge=1,
        le=1_000_000,
        description="Concurrent mock sessions one tenant may hold, within session_max_sessions (#7731).",
    )
    session_max_sessions_per_version: int = Field(
        default=500,
        ge=1,
        le=1_000_000,
        description="Concurrent mock sessions one version may hold, within its tenant's limit (#7731).",
    )
    session_max_total_bytes: int = Field(
        default=268_435_456,
        ge=1024,
        le=1_099_511_627_776,
        description="JSON bytes every session together may store in the process (memory backend only) (#7731).",
    )
    session_max_bytes_per_tenant: int = Field(
        default=67_108_864,
        ge=1024,
        le=1_099_511_627_776,
        description="JSON bytes one tenant's sessions together may store (memory backend only) (#7731).",
    )
    session_purge_interval_seconds: float = Field(
        default=60.0,
        gt=0,
        le=3600.0,
        description=(
            "Seconds between sweeps that delete expired sessions (postgres backend only; "
            "expired sessions are already invisible to requests before they are swept)."
        ),
    )
    session_purge_batch_size: int = Field(
        default=500,
        ge=1,
        le=100_000,
        description="Expired sessions one sweep statement deletes (postgres backend only).",
    )

    consumer_capture_flush_interval_seconds: float = Field(
        default=2.0,
        ge=0.1,
        le=60.0,
        description=(
            "How often consumer-tagged captures (X-Mock-Capture: <consumer>@<version>) queued in "
            "memory are redacted and written, in one transaction per flush (#7319)."
        ),
    )
    consumer_capture_max_pending: int = Field(
        default=10_000,
        ge=1,
        le=1_000_000,
        description="Tagged calls held between flushes; a call beyond it is answered as not recorded (#7319).",
    )
    consumer_capture_link_cache_ttl_seconds: float = Field(
        default=30.0,
        ge=0,
        le=3600.0,
        description="How long a resolved private capture URL is cached; a revoked link stops within it (#7319).",
    )
    consumer_capture_purge_interval_seconds: float = Field(
        default=300.0,
        gt=0,
        le=86_400.0,
        description=(
            "Seconds between sweeps that delete expired consumer captures (expired captures are "
            "already hidden from every read before they are swept) (#7319)."
        ),
    )
    consumer_capture_purge_batch_size: int = Field(
        default=1000,
        ge=1,
        le=100_000,
        description="Expired capture rows one sweep statement deletes (#7319).",
    )

    @model_validator(mode="after")
    def pool_size_bounds(self) -> Self:
        if self.database_pool_max_size < self.database_pool_min_size:
            raise ValueError(
                "database_pool_max_size must be greater than or equal to database_pool_min_size",
            )
        return self

    @field_validator("trusted_proxies")
    @classmethod
    def normalize_trusted_proxies(cls, value: str) -> str:
        """Accept addresses and networks only: trusting everyone lets any caller pick its address."""
        entries = [entry.strip() for entry in value.split(",") if entry.strip()]
        for entry in entries:
            try:
                trusts_everyone = ipaddress.ip_network(entry).prefixlen == 0
            except ValueError:
                trusts_everyone = True
            if trusts_everyone:
                raise ValueError(
                    f"APIOME_MOCK_TRUSTED_PROXIES takes IP addresses and networks of your proxies, not {entry!r}"
                )
        return ",".join(entries)

    @field_validator("client_address_secret")
    @classmethod
    def check_client_address_secret(cls, value: str | None) -> str | None:
        """Treat a blank secret as unset, and refuse one short enough to guess."""
        secret = (value or "").strip()
        if not secret:
            return None
        if len(secret) < 16:
            raise ValueError("APIOME_MOCK_CLIENT_ADDRESS_SECRET must be at least 16 characters")
        return secret

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: object) -> str:
        if isinstance(value, str):
            return value.upper()
        return str(value).upper()


@lru_cache
def get_settings() -> Settings:
    """Return process-wide settings (parsed once per interpreter)."""
    return Settings()  # type: ignore[call-arg]
