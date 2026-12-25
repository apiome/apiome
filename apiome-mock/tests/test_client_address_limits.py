"""Limits follow the real client and run before the key check (#7736, RMK-12).

Behind a proxy or a relay every caller used to share the proxy's bucket, the API-key lookup and
bcrypt ran before any limit, one address could be rotated into unlimited buckets, and a narrow key
opened private draft mocks.
"""

from __future__ import annotations

import asyncio
import secrets
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from fastapi import Request, Response
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from apiome_mock import guard
from apiome_mock.canonical_spec_cache import CanonicalSpecCache
from apiome_mock.settings import Settings, get_settings
from test_mock_request_integration import _compiled as rest_compiled
from test_request_path_no_db import SECRET, TENANT_ID, CountingPool, World, _GrpcContext, _key_row

RELAY_SECRET = secrets.token_hex()
URL = "/demo/petstore/1.0.0/pets"


@dataclass
class LimitedWorld(World):
    """A database whose tenant has a small ``mock_rps``."""

    rps: float = 1.0

    def respond(self, sql: str, params: Any) -> list[dict[str, Any]]:
        if "AS seats" in sql:
            return [{"tenant_id": TENANT_ID, "seats": {"mock_rps": self.rps, "mock_requests_per_month": 0}}]
        return super().respond(sql, params)


def _key_lookups(pool: CountingPool) -> int:
    return sum("apiome.api_keys" in sql for sql, _ in pool.statements)


def _random_key() -> str:
    return "sk_" + uuid4().hex * 2


@pytest.fixture(autouse=True)
def _fresh_limiter(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Full buckets for every test, on a clock that stands still (nothing refills mid-test)."""
    monkeypatch.setattr(guard, "_limiter", guard.TokenBucketRateLimiter())
    monkeypatch.setattr(guard, "time", MagicMock(monotonic=lambda: 1000.0))
    monkeypatch.setenv("APIOME_MOCK_DATABASE_URL", "postgresql://localhost/db")
    monkeypatch.setenv("APIOME_MOCK_AUDIT_SAMPLE_RATE", "0")
    monkeypatch.setenv("APIOME_MOCK_CLIENT_ADDRESS_SECRET", RELAY_SECRET)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@contextmanager
def _client(world: World, *, trusted_proxies: str | None = None) -> Iterator[tuple[TestClient, CountingPool]]:
    """A hosted runtime over a counting pool, optionally behind uvicorn's proxy-header handling."""
    from apiome_mock.server import create_app

    pool = CountingPool(responder=world.respond)
    with (
        patch("apiome_mock.server.create_async_pool", return_value=pool),
        patch("apiome_mock.handler.load_compiled_spec", return_value=rest_compiled()),
    ):
        app: Any = create_app()
        if trusted_proxies is not None:
            app = ProxyHeadersMiddleware(app, trusted_hosts=trusted_proxies)
        with TestClient(app, client=("10.0.0.5", 50000)) as client:
            yield client, pool


def _settings(**overrides: Any) -> Settings:
    return Settings(database_url="postgresql://localhost/db", **overrides)


def _enforce(address: str, settings: Settings, world: World) -> Any:
    request = Request({"type": "http", "method": "GET", "path": "/", "headers": [], "client": (address, 1)})
    return asyncio.run(
        guard.enforce_mock_limits(
            request,
            tenant="demo",
            project="p",
            version="v",
            pool=CountingPool(responder=world.respond),  # type: ignore[arg-type]
            settings=settings,
        )
    )


# -- Gate order ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        URL,
        "/demo/petstore/1.0.0/graphql",
        "/demo/petstore/1.0.0/__channels__",
        "/demo/petstore/1.0.0/events/sse/orders",
        "/demo/~pacts/provider/stub/pets",
    ],
)
def test_a_limited_caller_costs_no_key_lookup(path: str) -> None:
    with _client(LimitedWorld(rps=1.0)) as (client, pool):
        client.get(URL)  # spends the only token
        statuses = [client.get(path, headers={"X-Api-Key": _random_key()}).status_code for _ in range(10)]
        assert statuses == [429] * 10
        assert _key_lookups(pool) == 0


def test_a_limited_websocket_is_closed_before_the_key_lookup() -> None:
    from starlette.websockets import WebSocketDisconnect

    with _client(LimitedWorld(rps=1.0)) as (client, pool):
        client.get(URL)
        with pytest.raises(WebSocketDisconnect) as closed:
            with client.websocket_connect(
                "/demo/petstore/1.0.0/events/ws/orders", headers={"X-Api-Key": _random_key()}
            ):
                pass
        assert closed.value.code == 1013
        assert _key_lookups(pool) == 0


def test_a_limited_grpc_call_is_refused_before_the_key_lookup() -> None:
    from apiome_mock.grpc_transport import GrpcMockRuntime

    class AbortedError(Exception):
        pass

    class _Context(_GrpcContext):
        async def abort(self, code: Any, details: str) -> None:
            raise AbortedError(details)

    pool = CountingPool(responder=LimitedWorld(rps=1.0).respond)
    runtime = GrpcMockRuntime(
        pool=pool,  # type: ignore[arg-type]
        cache=CanonicalSpecCache(max_entries=8, ttl_seconds=300.0),
        settings=_settings(audit_sample_rate=0.0),
    )
    metadata = {
        "x-apiome-tenant": "demo",
        "x-apiome-project": "echo",
        "x-apiome-version": "1.0.0",
        "x-api-key": _random_key(),
    }

    async def scenario() -> None:
        assert guard._limiter.check("demo:127.0.0.1", 1.0, 1000.0)[0]
        with pytest.raises(AbortedError, match="rate limit"):
            await runtime._resolve_compiled(_Context(metadata), method_name="Echo")  # type: ignore[arg-type]

    asyncio.run(scenario())
    assert _key_lookups(pool) == 0


# -- Failed keys -----------------------------------------------------------------------------------


def test_failed_keys_have_their_own_address_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_MOCK_FAILED_KEY_RPS", "3")
    get_settings.cache_clear()
    with _client(LimitedWorld(rps=1000.0)) as (client, pool):
        statuses = [client.get(URL, headers={"X-Api-Key": _random_key()}).status_code for _ in range(10)]
        assert statuses == [401] * 3 + [429] * 7
        assert _key_lookups(pool) == 3
        # Callers without a key are not affected.
        assert client.get(URL).status_code == 200


def _check_keys_at_once(keys: list[str], pool: CountingPool, *, failed_key_rps: float) -> list[Any]:
    async def scenario() -> list[Any]:
        return await asyncio.gather(
            *(
                guard.check_mock_api_key(
                    raw_key=key,
                    client_host="203.0.113.1",
                    tenant="demo",
                    project="petstore",
                    version="1.0.0",
                    pool=pool,  # type: ignore[arg-type]
                    settings=_settings(failed_key_rps=failed_key_rps),
                )
                for key in keys
            )
        )

    return asyncio.run(scenario())


def test_parallel_failed_keys_cannot_pass_their_bucket() -> None:
    # The keys share a real key's prefix, so each check reaches bcrypt in a worker thread.
    pool = CountingPool(responder=LimitedWorld(key_rows=[_key_row()]).respond)
    keys = [SECRET[:12] + uuid4().hex for _ in range(10)]
    results = _check_keys_at_once(keys, pool, failed_key_rps=3)
    assert [getattr(result, "status_code", None) for result in results] == [None] * 3 + [429] * 7
    assert _key_lookups(pool) == 3


def test_a_parallel_burst_with_one_good_key_is_never_refused() -> None:
    pool = CountingPool(responder=LimitedWorld(key_rows=[_key_row()]).respond)
    results = _check_keys_at_once([SECRET] * 10, pool, failed_key_rps=1)
    assert [getattr(result, "tenant_slug", None) for result in results] == ["demo"] * 10
    assert _key_lookups(pool) == 1


def test_a_valid_key_is_never_charged(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_MOCK_FAILED_KEY_RPS", "1")
    monkeypatch.setenv("APIOME_MOCK_API_KEY_CACHE_TTL_SECONDS", "0")
    get_settings.cache_clear()
    with _client(LimitedWorld(rps=1000.0, key_rows=[_key_row()])) as (client, _pool):
        assert {client.get(URL, headers={"X-Api-Key": SECRET}).status_code for _ in range(10)} == {200}


def test_a_cached_valid_key_survives_an_exhausted_failed_key_bucket(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_MOCK_FAILED_KEY_RPS", "1")
    get_settings.cache_clear()
    with _client(LimitedWorld(rps=1000.0, key_rows=[_key_row()])) as (client, _pool):
        assert client.get(URL, headers={"X-Api-Key": SECRET}).status_code == 200
        for _ in range(3):
            client.get(URL, headers={"X-Api-Key": _random_key()})
        assert client.get(URL, headers={"X-Api-Key": SECRET}).status_code == 200


# -- Scopes ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scopes", "status"),
    [(["*"], 200), ([], 200), (None, 200), (["usage:ingest"], 404), (["pact:read"], 404), (["usage:ingest", "*"], 200)],
)
def test_only_a_full_access_key_opens_a_private_draft(scopes: list[str] | None, status: int) -> None:
    row = {**_key_row(), "scopes": scopes}
    world = LimitedWorld(rps=1000.0, published=False, mode="private", key_rows=[row])
    with _client(world) as (client, _pool):
        assert client.get(URL, headers={"X-Api-Key": SECRET}).status_code == status


def test_a_narrow_key_still_reaches_a_public_mock() -> None:
    world = LimitedWorld(rps=1000.0, key_rows=[{**_key_row(), "scopes": ["usage:ingest"]}])
    with _client(world) as (client, _pool):
        assert client.get(URL, headers={"X-Api-Key": SECRET}).status_code == 200


@pytest.mark.parametrize(("scopes", "opens"), [(["*"], True), (["pact:read"], True), (["usage:ingest"], False)])
def test_a_pact_stub_needs_a_key_that_may_read_pacts(scopes: list[str], opens: bool) -> None:
    world = LimitedWorld(rps=1000.0, key_rows=[{**_key_row(), "scopes": scopes}])
    seen: list[str | None] = []

    async def fake_stub(request: Any, **kwargs: Any) -> Any:
        seen.append(kwargs["api_key_tenant"])
        return Response(status_code=204)

    with patch("apiome_mock.server.serve_pact_stub", new=fake_stub), _client(world) as (client, _pool):
        client.get("/demo/~pacts/provider/stub/pets", headers={"X-Api-Key": SECRET})
    assert seen == ["demo" if opens else None]


def test_a_stubs_spec_fallback_does_not_open_a_private_draft_to_a_pact_key() -> None:
    row = {**_key_row(), "scopes": ["pact:read"]}
    world = LimitedWorld(rps=1000.0, published=False, mode="private", key_rows=[row])

    async def fake_stub(request: Any, **kwargs: Any) -> Any:
        return await kwargs["spec_fallback"]("petstore", "1.0.0")

    with patch("apiome_mock.server.serve_pact_stub", new=fake_stub), _client(world) as (client, _pool):
        response = client.get("/demo/~pacts/provider/stub/pets", headers={"X-Api-Key": SECRET})
    assert response.status_code == 404


def test_upstream_capture_needs_a_full_access_key() -> None:
    from apiome_mock.api_key import ValidatedApiKey
    from apiome_mock.capture import CaptureProxy

    transport = MagicMock(fetch=AsyncMock())
    proxy = CaptureProxy(transport=transport)
    key = ValidatedApiKey(id=uuid4(), tenant_id=TENANT_ID, tenant_slug="demo", scopes=("pact:read",))
    refused = asyncio.run(
        proxy.capture(
            MagicMock(),
            spec={},
            policy=MagicMock(state=lambda: "authorized"),
            operation=None,
            tenant="demo",
            project="petstore",
            version="1.0.0",
            relative_path="/pets",
            instance=URL,
            api_key=key,
            pool=MagicMock(),
        )
    )
    assert refused.status_code == 403
    transport.fetch.assert_not_called()


# -- Buckets ---------------------------------------------------------------------------------------


def test_ipv6_addresses_of_one_64_share_a_bucket() -> None:
    settings, world = _settings(), LimitedWorld(rps=1.0)
    assert getattr(_enforce("2001:db8:1:2::1", settings, world), "status_code", None) is None
    assert _enforce("2001:db8:1:2:ffff::9", settings, world).status_code == 429
    assert getattr(_enforce("2001:db8:1:3::1", settings, world), "status_code", None) is None


def test_ipv4_mapped_addresses_keep_their_own_buckets() -> None:
    settings, world = _settings(), LimitedWorld(rps=1.0)
    assert getattr(_enforce("::ffff:203.0.113.1", settings, world), "status_code", None) is None
    assert getattr(_enforce("::ffff:203.0.113.2", settings, world), "status_code", None) is None
    assert _enforce("203.0.113.1", settings, world).status_code == 429


def test_the_tenant_aggregate_bounds_address_rotation() -> None:
    settings, world = _settings(tenant_rps_multiplier=3.0), LimitedWorld(rps=2.0)
    results = [_enforce(f"203.0.113.{n}", settings, world) for n in range(20)]
    allowed = [r for r in results if not hasattr(r, "status_code")]
    assert len(allowed) == 6
    assert results[-1].headers["Retry-After"]


def test_one_limited_address_does_not_spend_the_tenants_aggregate() -> None:
    settings, world = _settings(tenant_rps_multiplier=2.0), LimitedWorld(rps=1.0)
    results = [_enforce("203.0.113.1", settings, world) for _ in range(20)]
    assert [getattr(r, "status_code", None) for r in results] == [None] + [429] * 19
    assert getattr(_enforce("203.0.113.2", settings, world), "status_code", None) is None


def test_the_limits_are_returned_so_they_are_read_once() -> None:
    limits = _enforce("203.0.113.1", _settings(), LimitedWorld(rps=5.0))
    assert (limits.tenant_id, limits.mock_rps) == (TENANT_ID, 5.0)
    disabled = _enforce("203.0.113.1", _settings(rate_limit_enabled=False), LimitedWorld(rps=5.0))
    assert disabled.tenant_id == TENANT_ID


# -- The client's address --------------------------------------------------------------------------


def _signed(address: str, *, at: float | None = None, secret: str = RELAY_SECRET) -> dict[str, str]:
    from app.mock_client_address import CLIENT_ADDRESS_HEADER, sign_client_address

    return {CLIENT_ADDRESS_HEADER: sign_client_address(address, secret, now=time.time() if at is None else at)}


def test_callers_behind_a_trusted_proxy_have_their_own_buckets() -> None:
    with _client(LimitedWorld(rps=1.0), trusted_proxies="10.0.0.0/8") as (client, _pool):
        first = [client.get(URL, headers={"X-Forwarded-For": "203.0.113.1"}).status_code for _ in range(2)]
        assert first == [200, 429]
        assert client.get(URL, headers={"X-Forwarded-For": "203.0.113.2"}).status_code == 200
        # A client-written hop left of the proxy's own is not believed.
        assert client.get(URL, headers={"X-Forwarded-For": "198.51.100.9, 203.0.113.1"}).status_code == 429


def test_forwarded_headers_from_an_untrusted_peer_are_ignored() -> None:
    with _client(LimitedWorld(rps=1.0), trusted_proxies="127.0.0.1") as (client, _pool):
        statuses = [client.get(URL, headers={"X-Forwarded-For": f"203.0.113.{n}"}).status_code for n in range(3)]
        assert statuses == [200, 429, 429]


def test_a_signed_client_address_names_the_caller_behind_a_relay() -> None:
    with _client(LimitedWorld(rps=1.0)) as (client, _pool):
        assert client.get(URL, headers=_signed("203.0.113.1")).status_code == 200
        assert client.get(URL, headers=_signed("203.0.113.2")).status_code == 200
        assert client.get(URL, headers=_signed("203.0.113.1")).status_code == 429


@pytest.mark.parametrize("fault", ["secret", "expired", "future", "tampered", "garbage", "non-ascii"])
def test_a_client_address_that_does_not_verify_is_ignored(fault: str) -> None:
    from app.mock_client_address import CLIENT_ADDRESS_HEADER

    def forged(address: str) -> dict[str, Any]:
        if fault == "secret":
            return _signed(address, secret=secrets.token_hex())
        if fault == "expired":
            return _signed(address, at=time.time() - 3600)
        if fault == "future":
            return _signed(address, at=time.time() + 3600)
        if fault == "tampered":
            return {CLIENT_ADDRESS_HEADER: _signed("192.0.2.1")[CLIENT_ADDRESS_HEADER].replace("192.0.2.1", address)}
        if fault == "non-ascii":
            return {CLIENT_ADDRESS_HEADER: f"{int(time.time())};{address};é".encode("latin-1")}
        return {CLIENT_ADDRESS_HEADER: address}

    with _client(LimitedWorld(rps=1.0)) as (client, _pool):
        assert client.get(URL, headers=forged("203.0.113.1")).status_code == 200
        assert client.get(URL, headers=forged("203.0.113.2")).status_code == 429


def test_without_a_secret_the_header_is_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_MOCK_CLIENT_ADDRESS_SECRET", "")
    get_settings.cache_clear()
    with _client(LimitedWorld(rps=1.0)) as (client, _pool):
        assert client.get(URL, headers=_signed("203.0.113.1")).status_code == 200
        assert client.get(URL, headers=_signed("203.0.113.2")).status_code == 429


def test_the_wire_format_matches_the_relays() -> None:
    """The same vector is asserted in apiome-rest (test_mock_client_address.py) and apiome-browse."""
    from apiome_mock.client_address import verify_client_address

    address = verify_client_address(VECTOR.encode(), "k" * 32, now=1_700_000_010)
    assert address == "203.0.113.7"


VECTOR = "1700000000;203.0.113.7;d9aea364519e90f729f331d84990e99c13b6765744bf981b2ce323921967deed"


def test_a_sandbox_sequence_counts_per_relayed_client(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.mock_bundle import BundleIdentity, build_bundle

    internal_token = secrets.token_hex()
    monkeypatch.setenv("APIOME_MOCK_INTERNAL_TOKEN", internal_token)
    get_settings.cache_clear()
    bundle = build_bundle(
        identity=BundleIdentity(
            tenant="demo",
            project="petstore",
            version="1.0.0",
            revision_id=str(uuid4()),
            published=True,
            protocol="openapi",
        ),
        spec=rest_compiled().spec,
        mock_settings={
            "scenarios": {
                "steps": {"operations": {"GET /pets": {"responses": [{"status": 202}, {"status": 200}]}}},
            }
        },
        secret=None,
    )
    payload = {"sandbox": "s-1", "bundle": bundle, "request": {"path": "/pets", "scenario": "steps"}}

    def serve(client: TestClient, address: str) -> int:
        headers = {"X-Internal-Service-Token": internal_token, **_signed(address)}
        response = client.post("/__sandbox__", json=payload, headers=headers)
        assert response.status_code == 200, response.text
        return int(response.json()["status"])

    with _client(LimitedWorld()) as (client, _pool):
        assert [serve(client, "203.0.113.1"), serve(client, "203.0.113.1")] == [202, 200]
        assert serve(client, "203.0.113.2") == 202


# -- Settings and the server command ---------------------------------------------------------------


def test_trusted_proxies_default_to_loopback_and_accept_networks() -> None:
    assert _settings().trusted_proxies == "127.0.0.1"
    assert _settings(trusted_proxies=" 10.0.0.0/8, 192.0.2.4 ,").trusted_proxies == "10.0.0.0/8,192.0.2.4"
    assert _settings(trusted_proxies="").trusted_proxies == ""


@pytest.mark.parametrize("value", ["*", "10.0.0.0/8,*", "proxy.internal", "0.0.0.0/0", "::/0"])
def test_trusted_proxies_refuse_trusting_everyone_and_unparseable_entries(value: str) -> None:
    with pytest.raises(ValueError, match="APIOME_MOCK_TRUSTED_PROXIES"):
        _settings(trusted_proxies=value)


def test_a_short_client_address_secret_is_refused() -> None:
    with pytest.raises(ValueError, match="at least 16"):
        _settings(client_address_secret="short")
    assert _settings(client_address_secret="  ").client_address_secret is None


def test_serve_passes_the_trusted_proxies_to_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    from apiome_mock.cli import main

    monkeypatch.setenv("APIOME_MOCK_TRUSTED_PROXIES", "10.0.0.0/8")
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    get_settings.cache_clear()
    with patch("uvicorn.run") as run:
        main(["serve"])
    assert run.call_args.kwargs["forwarded_allow_ips"] == "10.0.0.0/8"
    assert run.call_args.kwargs["proxy_headers"] is True


def test_grpc_peers_are_read_with_encoded_brackets() -> None:
    from apiome_mock.grpc_transport import GrpcMockRuntime

    runtime = GrpcMockRuntime(pool=MagicMock(), cache=MagicMock(), settings=_settings())

    def host(peer: str) -> str:
        return runtime._peer_host(AsyncMock(peer=lambda: peer))

    assert host("ipv4:192.0.2.1:5000") == "192.0.2.1"
    assert host("ipv6:[2001:db8::1]:5000") == "2001:db8::1"
    assert host("ipv6:%5B2001:db8::1%5D:5000") == "2001:db8::1"
    assert host("unix:/tmp/s") == "unknown"
