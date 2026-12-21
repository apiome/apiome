"""Tests for per-tenant rate limiting (#3612).

Two layers are exercised:

* the :class:`FixedWindowRateLimiter` counter and :func:`resolve_identity`
  key/tier logic, in isolation; and
* the middleware end-to-end on a tiny FastAPI app, asserting the ``429`` and
  the ``X-RateLimit-*`` / ``Retry-After`` headers, per-tenant isolation, the
  public-vs-authenticated tiers, and the disable switch.
"""

import base64
import time

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from app import rate_limit
from app.config import settings
from app.rate_limit import (
    FixedWindowRateLimiter,
    RateLimitMiddleware,
    note_verified_credential,
    resolve_identity,
)


@pytest.fixture(autouse=True)
def _fresh_verified_credentials():
    """Every test starts with no verified credential and no trusted proxy."""
    rate_limit.forget_verified_credentials()
    original = settings.trusted_proxies
    yield
    settings.trusted_proxies = original
    rate_limit.forget_verified_credentials()


def _make_request(path: str, headers: dict | None = None, client: str = "203.0.113.7") -> Request:
    """Build a minimal ASGI ``Request`` for identity-resolution unit tests."""
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "headers": raw_headers,
        "client": (client, 12345),
        "query_string": b"",
    }
    return Request(scope)


def _jwt(sub: str = "user-1", **extra) -> str:
    """A session JWT signed with the service's secret, as the web app mints them."""
    claims = {"sub": sub, "exp": int(time.time()) + 600, **extra}
    return jwt.encode(claims, settings.effective_jwt_secret, algorithm=settings.jwt_algorithm)


# ===========================================================================
# FixedWindowRateLimiter
# ===========================================================================


def test_limiter_allows_up_to_limit_then_blocks():
    limiter = FixedWindowRateLimiter()
    results = [limiter.check("k", limit=3, window_seconds=60, now=100.0) for _ in range(4)]
    allowed = [r[0] for r in results]
    assert allowed == [True, True, True, False]
    # remaining counts down to zero and does not go negative.
    assert [r[1] for r in results] == [2, 1, 0, 0]


def test_limiter_resets_after_window():
    limiter = FixedWindowRateLimiter()
    assert limiter.check("k", 1, 60, now=100.0)[0] is True
    assert limiter.check("k", 1, 60, now=120.0)[0] is False  # same window
    assert limiter.check("k", 1, 60, now=161.0)[0] is True   # window rolled over


def test_limiter_isolates_distinct_keys():
    limiter = FixedWindowRateLimiter()
    assert limiter.check("a", 1, 60, now=100.0)[0] is True
    assert limiter.check("a", 1, 60, now=100.0)[0] is False
    # A different key has its own budget.
    assert limiter.check("b", 1, 60, now=100.0)[0] is True


def test_limiter_retry_after_zero_when_allowed_and_positive_when_blocked():
    limiter = FixedWindowRateLimiter()
    allowed, _, _, retry_after = limiter.check("k", 1, 60, now=100.0)
    assert allowed and retry_after == 0
    blocked, _, _, retry_after2 = limiter.check("k", 1, 60, now=100.0)
    assert not blocked and retry_after2 > 0


# ===========================================================================
# resolve_identity — key source and tier
# ===========================================================================


def test_exhausted_answers_from_the_key_alone_once_the_limit_is_used_up():
    """RCH-42 (#7565): a caller over budget can be refused before its limit is looked up."""
    limiter = FixedWindowRateLimiter()
    assert limiter.exhausted("k", 0.0) is None  # no window yet
    limiter.check("k", 2, 60, 0.0)
    assert limiter.exhausted("k", 1.0) is None  # one request left
    limiter.check("k", 2, 60, 1.0)
    assert limiter.exhausted("k", 2.0) == (2, 58)
    assert limiter.exhausted("k", 60.0) is None  # the window has reset
    assert limiter.exhausted("other", 2.0) is None


def test_exhausted_uses_the_limit_last_applied():
    limiter = FixedWindowRateLimiter()
    limiter.check("k", 1, 60, 0.0)
    assert limiter.exhausted("k", 0.0) == (1, 60)
    allowed, *_ = limiter.check("k", 5, 60, 0.0)  # the limit was raised
    assert allowed
    assert limiter.exhausted("k", 0.0) is None


def test_identity_api_key_is_authenticated_and_hashed():
    note_verified_credential("secret")
    key, authed = resolve_identity(_make_request("/v1/primitives/acme", {"X-API-Key": "secret"}))
    assert authed is True
    assert key.startswith("key:")
    assert "secret" not in key  # never leak the raw key into the bucket id


def test_identity_jwt_tenant_path_keys_by_tenant():
    key, authed = resolve_identity(
        _make_request("/v1/primitives/acme/123", {"Authorization": f"Bearer {_jwt()}"})
    )
    assert authed is True
    assert key == "tenant:acme"


def test_identity_public_tenant_path_keys_by_tenant_unauthenticated():
    key, authed = resolve_identity(_make_request("/v1/schema/acme/proj/1.0.0"))
    assert authed is False
    # RCH-5 (#7528): anonymous traffic never shares the tenant's bucket — it is keyed by address.
    assert key == "ip:203.0.113.7:tenant:acme"


def test_identity_non_tenant_area_falls_back_to_ip():
    key, authed = resolve_identity(_make_request("/v1/browse/specs"))
    assert authed is False
    assert key == "ip:203.0.113.7"


def test_identity_webhook_ingress_buckets_by_ip_not_by_a_bogus_tenant():
    """REPO-4.3: the second segment is the literal "webhook", not a tenant slug.

    Keying it as a tenant would put every provider delivery for every tenant in one bucket,
    so one busy repository's push storm would throttle everybody else's.
    """
    key, authed = resolve_identity(_make_request("/v1/repositories/webhook/github"))
    assert authed is False
    assert key == "ip:203.0.113.7"


# ===========================================================================
# Middleware end-to-end
# ===========================================================================


def _build_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RateLimitMiddleware)

    @app.get("/v1/primitives/{tenant_slug}")
    async def _list(tenant_slug: str):
        return {"tenant": tenant_slug}

    @app.get("/health")
    async def _health():
        return {"status": "ok"}

    return app


def _configure(monkeypatch, *, public=2, authed=5, enabled=True):
    monkeypatch.setattr(settings, "rate_limit_enabled", enabled)
    monkeypatch.setattr(settings, "rate_limit_public_per_minute", public)
    monkeypatch.setattr(settings, "rate_limit_authenticated_per_minute", authed)
    monkeypatch.setattr(settings, "rate_limit_window_seconds", 60)


def test_middleware_returns_429_with_headers_over_public_limit(monkeypatch):
    _configure(monkeypatch, public=2)
    client = TestClient(_build_app())

    r1 = client.get("/v1/primitives/acme")
    r2 = client.get("/v1/primitives/acme")
    r3 = client.get("/v1/primitives/acme")

    assert r1.status_code == 200 and r2.status_code == 200
    assert r3.status_code == 429
    assert r3.json()["detail"].startswith("Rate limit exceeded")
    assert r3.headers["Retry-After"]
    assert r3.headers["X-RateLimit-Limit"] == "2"
    assert r1.headers["X-RateLimit-Remaining"] == "1"
    assert r3.headers["X-RateLimit-Remaining"] == "0"


def test_middleware_isolates_tenants(monkeypatch):
    _configure(monkeypatch, public=1)
    client = TestClient(_build_app())

    assert client.get("/v1/primitives/tenant-a").status_code == 200
    assert client.get("/v1/primitives/tenant-a").status_code == 429
    # tenant-b is unaffected by tenant-a exhausting its budget.
    assert client.get("/v1/primitives/tenant-b").status_code == 200


def test_middleware_authenticated_tier_has_higher_limit(monkeypatch):
    _configure(monkeypatch, public=1, authed=3)
    client = TestClient(_build_app())
    headers = {"X-API-Key": "k-acme"}
    note_verified_credential("k-acme")  # what Database.validate_api_key does on success

    statuses = [client.get("/v1/primitives/acme", headers=headers).status_code for _ in range(4)]
    # 3 allowed under the authenticated tier, the 4th blocked.
    assert statuses == [200, 200, 200, 429]


def test_middleware_health_is_exempt(monkeypatch):
    _configure(monkeypatch, public=1)
    client = TestClient(_build_app())
    for _ in range(5):
        assert client.get("/health").status_code == 200


def test_middleware_disabled_passes_everything(monkeypatch):
    _configure(monkeypatch, public=1, enabled=False)
    client = TestClient(_build_app())
    for _ in range(5):
        r = client.get("/v1/primitives/acme")
        assert r.status_code == 200
        assert "X-RateLimit-Limit" not in r.headers


# ===========================================================================
# RCH-5 (#7528): unverified credentials, tenant lock-out, table bounds, proxies
# ===========================================================================


def test_a_made_up_api_key_per_request_does_not_escape_the_public_limit(monkeypatch):
    """Defect 1: a fresh random key per request used to get a fresh authenticated bucket."""
    _configure(monkeypatch, public=2, authed=50)
    client = TestClient(_build_app())
    statuses = [
        client.get("/v1/primitives/acme", headers={"X-API-Key": f"made-up-{i}"}).status_code for i in range(4)
    ]
    assert statuses == [200, 200, 429, 429]


def test_a_junk_authorization_header_is_the_public_tier(monkeypatch):
    _configure(monkeypatch, public=1, authed=50)
    client = TestClient(_build_app())
    headers = {"Authorization": "x"}
    assert client.get("/v1/primitives/acme", headers=headers).status_code == 200
    assert client.get("/v1/primitives/acme", headers=headers).status_code == 429


def test_anonymous_and_junk_traffic_cannot_lock_a_tenant_out(monkeypatch):
    """Defect 2: one client exhausting ``tenant:acme`` used to 429 every user of the workspace."""
    _configure(monkeypatch, public=1, authed=3)
    client = TestClient(_build_app())
    for headers in ({}, {"Authorization": "x"}, {"X-API-Key": "nope"}):
        for _ in range(5):
            client.get("/v1/primitives/acme", headers=headers)
    signed_in = {"Authorization": f"Bearer {_jwt()}"}
    assert [client.get("/v1/primitives/acme", headers=signed_in).status_code for _ in range(4)] == [
        200,
        200,
        200,
        429,
    ]


def test_one_address_does_not_spend_another_addresses_public_budget():
    a, _ = resolve_identity(_make_request("/v1/schema/acme/p/1", client="198.51.100.1"))
    b, _ = resolve_identity(_make_request("/v1/schema/acme/p/1", client="198.51.100.2"))
    assert a != b


def test_an_expired_or_wrongly_signed_jwt_is_the_public_tier():
    expired = jwt.encode(
        {"sub": "u", "exp": int(time.time()) - 10}, settings.effective_jwt_secret, algorithm=settings.jwt_algorithm
    )
    forged = jwt.encode({"sub": "u", "exp": int(time.time()) + 600}, "not-the-secret", algorithm="HS256")
    for token in (expired, forged):
        key, authed = resolve_identity(_make_request("/v1/primitives/acme", {"Authorization": f"Bearer {token}"}))
        assert authed is False and key.startswith("ip:")


def test_a_verified_jwt_off_a_tenant_path_is_keyed_by_its_user():
    key, authed = resolve_identity(_make_request("/v1/browse/specs", {"Authorization": f"Bearer {_jwt('u-7')}"}))
    assert authed is True and key == "user:u-7"


def test_a_key_is_public_until_it_verifies_then_gets_its_own_bucket():
    request = _make_request("/v1/primitives/acme", {"X-API-Key": "sk_live_123"})
    assert resolve_identity(request) == ("ip:203.0.113.7:tenant:acme", False)
    note_verified_credential("sk_live_123")
    key, authed = resolve_identity(request)
    assert authed is True and key.startswith("key:") and "sk_live_123" not in key


def test_a_verified_key_in_basic_auth_or_a_bearer_token_counts_too():
    note_verified_credential("sk_basic")
    note_verified_credential("mcpk_bearer")
    basic = "Basic " + base64.b64encode(b"ci:sk_basic").decode()
    assert resolve_identity(_make_request("/v1/tenants/acme/pact-broker/x", {"Authorization": basic}))[1] is True
    bearer = {"Authorization": "Bearer mcpk_bearer"}
    assert resolve_identity(_make_request("/v1/tenants/acme/mcp-registry/x", bearer))[1] is True


def test_a_verified_credential_expires(monkeypatch):
    note_verified_credential("sk_old", now=100.0)
    monkeypatch.setattr(rate_limit.time, "monotonic", lambda: 100.0 + rate_limit._VERIFIED_TTL_SECONDS + 1)
    assert resolve_identity(_make_request("/v1/primitives/acme", {"X-API-Key": "sk_old"}))[1] is False


def test_the_verified_set_is_capped(monkeypatch):
    monkeypatch.setattr(rate_limit, "_VERIFIED_MAX", 3)
    for i in range(10):
        note_verified_credential(f"k{i}", now=1.0)
    assert rate_limit.verified_credential_count() == 3


def test_a_distinct_key_flood_is_capped_and_prunes_at_most_once_a_second(monkeypatch):
    """Defect 3: past 10,000 keys every request used to scan the whole table under the lock."""
    monkeypatch.setattr(rate_limit, "_MAX_WINDOWS", 1_000)
    limiter = FixedWindowRateLimiter()
    prunes = []
    original = limiter._prune
    monkeypatch.setattr(limiter, "_prune", lambda now: prunes.append(now) or original(now))
    for i in range(5_000):
        limiter.check(f"flood-{i}", 10, 60, now=100.0 + i / 10_000)  # all within half a second
    assert len(limiter) == 1_000
    assert len(prunes) <= 1
    # The newest keys survive; the oldest were evicted.
    assert limiter.check("flood-4999", 10, 60, now=100.6)[1] == 8


def test_a_reset_window_counts_as_new_for_eviction(monkeypatch):
    monkeypatch.setattr(rate_limit, "_MAX_WINDOWS", 2)
    limiter = FixedWindowRateLimiter()
    limiter.check("a", 10, 1, now=0.0)
    limiter.check("b", 10, 60, now=0.0)
    limiter.check("a", 10, 1, now=5.0)  # a's window reset: it is now the newest
    limiter.check("c", 10, 60, now=5.0)  # evicts b, not a
    assert limiter.check("a", 10, 1, now=5.0)[1] == 8


def test_forwarded_for_is_ignored_from_an_untrusted_peer():
    settings.trusted_proxies = ""
    request = _make_request("/v1/browse/specs", {"X-Forwarded-For": "1.2.3.4"}, client="10.0.0.5")
    assert rate_limit._client_ip(request) == "10.0.0.5"


def test_forwarded_for_names_the_client_behind_a_trusted_proxy():
    """Defect 4: behind the ingress every request used to share the proxy's bucket."""
    settings.trusted_proxies = "10.0.0.0/8, 192.168.1.1"
    request = _make_request(
        "/v1/browse/specs", {"X-Forwarded-For": "6.6.6.6, 198.51.100.9, 192.168.1.1"}, client="10.0.0.5"
    )
    # Walk from the right, skipping trusted hops; the first untrusted one is the client. The
    # left-most value is whatever the client chose to send and is not believed.
    assert rate_limit._client_ip(request) == "198.51.100.9"


def test_a_malformed_forwarded_for_falls_back_to_the_peer():
    settings.trusted_proxies = "10.0.0.0/8"
    for value in ("not-an-ip", "", "  ,  "):
        request = _make_request("/v1/browse/specs", {"X-Forwarded-For": value}, client="10.0.0.5")
        assert rate_limit._client_ip(request) == "10.0.0.5"


def test_every_hop_trusted_falls_back_to_the_left_most_address():
    settings.trusted_proxies = "10.0.0.0/8"
    request = _make_request("/v1/browse/specs", {"X-Forwarded-For": "10.1.1.1, 10.2.2.2"}, client="10.0.0.5")
    assert rate_limit._client_ip(request) == "10.1.1.1"


def test_an_invalid_trusted_proxies_entry_is_ignored():
    settings.trusted_proxies = "nonsense, 10.0.0.0/8"
    request = _make_request("/v1/browse/specs", {"X-Forwarded-For": "198.51.100.9"}, client="10.0.0.5")
    assert rate_limit._client_ip(request) == "198.51.100.9"
