"""One caller cannot use up the mock's session room for everybody else (#7731, RMK-7)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from apiome_mock.memory_session_store import InMemorySessionStore
from apiome_mock.session_store import SessionCapacityError, SessionKey, SessionStore
from apiome_mock.session_store_factory import create_session_store
from apiome_mock.settings import Settings
from apiome_mock.spec_cache import SpecCache
from test_stateful_crud import _compiled

BASE = "/demo/petstore/1.0.0"


def _store(monkeypatch: pytest.MonkeyPatch, **env: str) -> SessionStore:
    """Build the memory store the way the runtime does, from ``APIOME_MOCK_SESSION_*`` settings."""
    monkeypatch.setenv("APIOME_MOCK_DATABASE_URL", "postgresql://localhost/db")
    for name, value in env.items():
        monkeypatch.setenv(f"APIOME_MOCK_SESSION_{name}", value)
    return create_session_store(Settings(_env_file=None), MagicMock())  # type: ignore[call-arg]


async def _fill(store: SessionStore, attempts: int, *, tenant: str = "noisy", blob: str = "") -> int:
    """Create a session per fresh token until ``attempts`` is reached; return how many were refused."""
    refused = 0
    for index in range(attempts):
        key = SessionKey(tenant, "petstore", "1.0.0", f"fresh-{index}")
        try:
            await store.create_resource(key, "/pets", lambda n: (str(n), {"id": n, "blob": blob}))
        except SessionCapacityError:
            refused += 1
    return refused


def test_one_tenant_cannot_fill_the_session_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(monkeypatch, MAX_SESSIONS="20", MAX_SESSIONS_PER_TENANT="10")

    async def _run() -> None:
        await _fill(store, 25)
        other = SessionKey("quiet", "petstore", "1.0.0", "s1")
        assert await store.next_integer_id(other, "/sequence") == 1
        assert await store.next_integer_id(other, "/sequence") == 2

    asyncio.run(_run())


def test_one_tenant_cannot_fill_the_byte_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(monkeypatch, MAX_TOTAL_BYTES="65536", MAX_BYTES_PER_TENANT="16384")

    async def _run() -> None:
        assert await _fill(store, 40, blob="x" * 4_000) > 0
        assert isinstance(store, InMemorySessionStore)
        assert store.live_bytes() <= 16_384
        assert await _fill(store, 1, tenant="quiet", blob="x" * 4_000) == 0

    asyncio.run(_run())


def test_the_total_byte_cap_comes_from_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tenants within their own byte cap are still held to the process-wide one."""
    store = _store(monkeypatch, MAX_TOTAL_BYTES="8192", MAX_BYTES_PER_TENANT="65536")

    async def _run() -> None:
        assert await _fill(store, 1, blob="x" * 5_000) == 0
        key = SessionKey("quiet", "petstore", "1.0.0", "s1")
        with pytest.raises(SessionCapacityError, match="8192 bytes together"):
            await store.create_resource(key, "/pets", lambda n: (str(n), {"id": n, "blob": "x" * 5_000}))

    asyncio.run(_run())


def test_a_refused_write_does_not_leave_an_empty_session(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(monkeypatch, MAX_SESSIONS="3", MAX_BYTES="1024")

    async def _run() -> None:
        assert await _fill(store, 3, blob="x" * 2_000) == 3
        assert await _fill(store, 3, tenant="quiet") == 0

    asyncio.run(_run())


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, mock_pool: object) -> Iterator[TestClient]:
    """The hosted runtime with room for one session per version and 1 KiB of data in it."""
    store = _store(monkeypatch, MAX_SESSIONS_PER_VERSION="1", MAX_BYTES="1024")
    monkeypatch.setenv("APIOME_MOCK_RATE_LIMIT_ENABLED", "false")
    from apiome_mock.settings import get_settings

    get_settings.cache_clear()
    from apiome_mock.server import create_app

    with (
        patch("apiome_mock.server.create_async_pool", return_value=mock_pool),
        patch("apiome_mock.guard.resolve_tenant_limits", new=AsyncMock(return_value=None)),
        patch("apiome_mock.server.record_mock_request"),
        patch("apiome_mock.handler.get_mock_access_status", new=AsyncMock(return_value="ok")),
        patch("apiome_mock.handler.load_compiled_spec", new=AsyncMock(return_value=_compiled())),
    ):
        app = create_app()
        with TestClient(app, raise_server_exceptions=False) as test_client:
            app.state.db_pool = mock_pool
            app.state.spec_cache = SpecCache(max_entries=8, ttl_seconds=300.0)
            app.state.session_store = store
            yield test_client
    get_settings.cache_clear()


def _post(client: TestClient, token: str, name: str = "Rex") -> Any:
    return client.post(f"{BASE}/pets", headers={"X-Mock-Session": token}, json={"name": name})


def test_too_many_sessions_answers_429(client: TestClient) -> None:
    assert _post(client, "first").status_code == 201
    refused = _post(client, "second")
    assert refused.status_code == 429
    assert int(refused.headers["Retry-After"]) > 0
    assert refused.json()["limitType"] == "sessions"
    # The session that holds the slot goes on working.
    assert _post(client, "first").status_code == 201


def test_a_full_session_answers_507(client: TestClient) -> None:
    refused = _post(client, "first", name="x" * 2_000)
    assert refused.status_code == 507
    assert refused.json()["type"].endswith("/session-storage-full")


def test_long_tokens_are_separate_sessions(client: TestClient) -> None:
    long_token = "t" * 5_000
    assert _post(client, long_token).status_code == 201
    listed = client.get(f"{BASE}/pets", headers={"X-Mock-Session": long_token})
    assert [pet["name"] for pet in listed.json()] == ["Rex"]
    # Same first 4,999 characters, another session.
    assert client.get(f"{BASE}/pets", headers={"X-Mock-Session": long_token[:-1] + "u"}).json() == []


@pytest.mark.parametrize("token", ["s1", "ci-42_a.b:c", "a" * 128])
def test_plain_tokens_are_kept(token: str) -> None:
    assert SessionKey.for_token("demo", "petstore", "1.0.0", token).session_token == token


@pytest.mark.parametrize("token", ["a" * 129, "two words", "caf\u00e9", "s1\n", "a/b"])
def test_other_tokens_are_hashed(token: str) -> None:
    stored = SessionKey.for_token("demo", "petstore", "1.0.0", token).session_token
    assert stored.startswith("sha256/")
    assert len(stored) <= 128
    # Sending the stored form does not open the session: it is hashed in turn.
    assert SessionKey.for_token("demo", "petstore", "1.0.0", stored).session_token != stored
