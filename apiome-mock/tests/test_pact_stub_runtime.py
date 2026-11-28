"""Serve pacts as a mock — the hosted stub (PFX-9.7, #7325).

Through the real app, with the database answered from memory:

* every interaction of the served pacts (the REST suite's golden corpus: real pact-js / pact-go /
  pact-jvm files and two edge-case pacts) is answered exactly — status, headers, body — marked
  ``X-Mock-Stub: pact``; ``X-Mock-Scenario`` picks the provider state;
* a request no interaction matches falls back to the spec mock (``X-Mock-Stub: fallback-spec``) or
  is a 501 problem (``no-match``), with the reason in ``X-Mock-Stub-Reason``;
* the stub is compiled once: many requests read the stub, the publications and the content once;
* no key, another tenant's key and an unknown stub are refused;
* the cache shares one compilation, expires, forgets a tenant on notification, and the listener
  clears it on every (re)connect.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

import bcrypt
import pytest
from app.pact_interaction_reader import read_body, read_headers, read_query
from app.pact_stub import SCENARIO_HEADER, CompiledStub, StubPact, compile_stub
from fastapi.testclient import TestClient

from apiome_mock.api_key import clear_api_key_cache
from apiome_mock.pact_stub_runtime import LoadedStub, PactStubCache, run_stub_notify_listener
from test_mock_request_integration import _compiled as rest_compiled
from test_request_path_no_db import SECRET, TENANT_ID, CountingPool, World

REST_TESTS = Path(__file__).resolve().parents[2] / "apiome-rest" / "tests"
CORPUS = sorted(
    [
        *(REST_TESTS / "fixtures" / "pact_verifier").glob("*.json"),
        *(REST_TESTS / "golden" / "pact_stub" / "pacts").glob("*.json"),
    ]
)
PROVIDER_ID = str(uuid4())
STUB = "/demo/~pacts/billing-service/main"
KEY = {"X-Api-Key": SECRET}


class StubWorld(World):
    """:class:`World` plus a stub serving ``documents``, each published by its own consumer."""

    def __init__(self, documents: list[dict[str, Any]], *, fallback: str = "spec", fallback_mock: bool = True) -> None:
        super().__init__()
        self.documents = documents
        self.fallback = fallback
        self.fallback_mock = fallback_mock
        self.key_rows = [
            {
                "id": str(uuid4()),
                "tenant_id": str(TENANT_ID),
                "key_hash": bcrypt.hashpw(SECRET.encode(), bcrypt.gensalt(rounds=4)).decode(),
                "tenant_slug": "demo",
            }
        ]
        self.stub_exists = True

    def respond(self, sql: str, params: Any) -> list[dict[str, Any]]:
        if "FROM apiome.pact_stub s" in sql:
            if not self.stub_exists or params != ("demo", "billing-service", "main"):
                return []
            return [
                {
                    "id": "s-1",
                    "tenant_id": str(TENANT_ID),
                    "provider_id": PROVIDER_ID,
                    "sources": [{"kind": "main"}],
                    "fallback": self.fallback,
                    "fallback_project": "petstore" if self.fallback_mock else None,
                    "fallback_version": "1.0.0" if self.fallback_mock else None,
                }
            ]
        if "FROM apiome.pact_publication p" in sql:
            return [
                {
                    "consumer_id": f"c-{index}",
                    "consumer_slug": f"consumer-{index}",
                    "consumer_name": document["consumer"]["name"],
                    "consumer_main_branch": "main",
                    "version_id": f"v-{index}",
                    "version_number": "1.0.0",
                    "version_seq": index,
                    "sha": f"{index:064d}",
                    "branches": ["main"],
                    "tags": [],
                    "deployed_to": [],
                    "released_in": [],
                    "published_at": None,
                }
                for index, document in enumerate(self.documents)
            ]
        if "FROM apiome.pact_version pv" in sql:
            return [
                {"consumer_id": f"c-{index}", "sha": f"{index:064d}", "content": document}
                for index, document in enumerate(self.documents)
            ]
        return super().respond(sql, params)


@pytest.fixture(autouse=True)
def app_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("APIOME_MOCK_DATABASE_URL", "postgresql://localhost/db")
    monkeypatch.setenv("APIOME_MOCK_AUDIT_SAMPLE_RATE", "0")
    monkeypatch.setenv("APIOME_MOCK_USAGE_FLUSH_INTERVAL_SECONDS", "60")
    from apiome_mock.settings import get_settings

    get_settings.cache_clear()
    clear_api_key_cache()
    yield
    get_settings.cache_clear()
    clear_api_key_cache()


def _serve(world: StubWorld, requests: Any) -> tuple[CountingPool, Any]:
    pool = CountingPool(responder=world.respond)
    from apiome_mock.server import create_app

    with (
        patch("apiome_mock.server.create_async_pool", return_value=pool),
        patch("apiome_mock.handler.load_compiled_spec", return_value=rest_compiled()),
    ):
        with TestClient(create_app()) as client:
            return pool, requests(client)


def _request_of(document: dict[str, Any], pointer: str) -> tuple[str, str, str, dict[str, str], bytes]:
    v4 = str(document["metadata"]["pactSpecification"]["version"]).startswith("4")
    request = document["interactions"][int(pointer.rsplit("/", 1)[1])]["request"]
    headers = {name: value for name, value in read_headers(request).values()}
    query = urlencode([(name, value) for name, values in read_query(request).items() for value in values])
    body = read_body(request, pointer, v4)
    content = b""
    if body.present:
        content = (body.value if isinstance(body.value, str) else json.dumps(body.value)).encode("utf-8")
    return request["method"], request["path"], query, headers, content


@pytest.mark.parametrize("path", CORPUS, ids=lambda p: p.stem)
def test_every_interaction_of_a_served_pact_is_answered_exactly(path: Path) -> None:
    document = json.loads(path.read_text(encoding="utf-8"))
    compiled = compile_stub([StubPact(document["consumer"]["name"], "1.0.0", "0" * 64, document)])
    assert compiled.interactions, "the corpus pact serves something"

    def requests(client: TestClient) -> list[tuple[Any, Any]]:
        answered = []
        for item in compiled.interactions:
            method, api_path, query, headers, body = _request_of(document, item.pointer)
            if item.states:
                headers[SCENARIO_HEADER] = item.states[0]
            url = f"{STUB}{api_path}" + (f"?{query}" if query else "")
            answered.append((item, client.request(method, url, headers={**headers, **KEY}, content=body)))
        return answered

    _, answered = _serve(StubWorld([document]), requests)
    for item, response in answered:
        assert response.status_code == item.status, item.label
        assert response.headers["X-Mock-Stub"] == "pact"
        assert response.headers["X-Mock-Stub-Interaction"] == item.label.encode("ascii", "replace").decode()
        assert response.content == item.body
        for name, value in item.headers:
            assert response.headers[name] == value


def test_the_stub_is_compiled_once_and_requests_read_nothing_after() -> None:
    document = json.loads((REST_TESTS / "fixtures" / "pact_verifier" / "pact-js-v3.json").read_text())

    def requests(client: TestClient) -> list[int]:
        return [client.get(f"{STUB}/invoices/9999", headers=KEY).status_code for _ in range(25)]

    pool, statuses = _serve(StubWorld([document]), requests)
    assert statuses == [404] * 25  # the pact's own 404 example, not a stub refusal
    tables = ("pact_stub s", "pact_publication p", "pact_version pv")
    stub_reads = [sql for sql, _ in pool.statements if any(table in sql for table in tables)]
    assert len(stub_reads) == 3


def test_an_unmatched_request_falls_back_to_the_spec_mock() -> None:
    document = json.loads((REST_TESTS / "fixtures" / "pact_verifier" / "pact-js-v3.json").read_text())

    def requests(client: TestClient) -> Any:
        return client.get(f"{STUB}/pets", headers=KEY)

    _, response = _serve(StubWorld([document]), requests)
    assert response.headers["X-Mock-Stub"] == "fallback-spec"
    assert response.headers["X-Mock-Stub-Reason"] == "No interaction of the served pacts answers GET /pets."
    assert response.status_code == 200
    assert isinstance(response.json(), list)  # the petstore spec mock answered


def test_an_unknown_scenario_falls_back_and_names_the_states() -> None:
    document = json.loads((REST_TESTS / "golden" / "pact_stub" / "pacts" / "edge-cases-v3.json").read_text())

    def requests(client: TestClient) -> Any:
        return client.get(f"{STUB}/invoices/inv-7", headers={**KEY, SCENARIO_HEADER: "on the moon"})

    _, response = _serve(StubWorld([document], fallback="not-implemented"), requests)
    assert response.status_code == 501
    assert response.headers["X-Mock-Stub"] == "no-match"
    assert response.headers["X-Mock-Stub-Scenarios"] == "invoice inv-7 exists; no invoice exists"
    body = response.json()
    assert body["type"].endswith("/pact-stub-no-match")
    assert "on the moon" in body["detail"]
    assert body["scenarios"] == ["invoice inv-7 exists", "no invoice exists"]


def test_a_spec_fallback_whose_version_is_gone_answers_501_and_says_why() -> None:
    document = json.loads((REST_TESTS / "fixtures" / "pact_verifier" / "pact-js-v3.json").read_text())

    def requests(client: TestClient) -> Any:
        return client.get(f"{STUB}/pets", headers=KEY)

    _, response = _serve(StubWorld([document], fallback_mock=False), requests)
    assert response.status_code == 501
    assert "no longer exists" in response.headers["X-Mock-Stub-Reason"]


def test_a_stub_needs_the_tenants_key_and_must_exist() -> None:
    document = json.loads((REST_TESTS / "fixtures" / "pact_verifier" / "pact-go-v2.json").read_text())
    world = StubWorld([document])

    def requests(client: TestClient) -> list[int]:
        return [
            client.get(f"{STUB}/anything").status_code,
            client.get(f"{STUB}/anything", headers={"X-Api-Key": "sk_" + "cd" * 32}).status_code,
            client.get("/other/~pacts/billing-service/main/x", headers=KEY).status_code,
            client.get("/demo/~pacts/billing-service/elsewhere/x", headers=KEY).status_code,
        ]

    pool, statuses = _serve(world, requests)
    assert statuses == [401, 401, 401, 404]
    # Refused callers never compile anything.
    assert sum("FROM apiome.pact_publication p" in sql for sql, _ in pool.statements) == 0


def test_a_project_mock_is_not_shadowed() -> None:
    def requests(client: TestClient) -> Any:
        return client.get("/demo/petstore/1.0.0/pets")

    _, response = _serve(StubWorld([]), requests)
    assert response.status_code == 200
    assert "X-Mock-Stub" not in response.headers


# --- the cache and the listener -----------------------------------------------------------------


def _loaded(tenant: str = "t-1") -> LoadedStub:
    return LoadedStub(tenant, CompiledStub(), "spec", "p", "1", 0.0)


def test_concurrent_first_requests_share_one_compilation() -> None:
    calls = []

    async def loader(_pool: Any, tenant: str, provider: str, name: str) -> LoadedStub:
        calls.append((tenant, provider, name))
        await asyncio.sleep(0.01)
        return _loaded()

    cache = PactStubCache(loader=loader)

    async def scenario() -> list[LoadedStub | None]:
        return list(await asyncio.gather(*(cache.get(None, "a", "b", "c") for _ in range(10))))  # type: ignore[arg-type]

    results = asyncio.run(scenario())
    assert len(calls) == 1 and all(result is results[0] for result in results)


def test_the_cache_expires_forgets_a_tenant_and_remembers_a_missing_stub_briefly() -> None:
    calls: list[str] = []

    async def loader(_pool: Any, tenant: str, provider: str, name: str) -> LoadedStub | None:
        calls.append(name)
        return None if name == "missing" else _loaded(tenant)

    cache = PactStubCache(loader=loader, ttl_seconds=60, negative_ttl_seconds=60, max_entries=2)

    async def scenario() -> None:
        await cache.get(None, "t-1", "p", "a")  # type: ignore[arg-type]
        await cache.get(None, "t-1", "p", "a")  # type: ignore[arg-type]
        await cache.get(None, "t-1", "p", "missing")  # type: ignore[arg-type]
        await cache.get(None, "t-1", "p", "missing")  # type: ignore[arg-type]
        assert calls == ["a", "missing"]
        cache.invalidate_tenant("t-1")
        assert len(cache) == 0
        await cache.get(None, "t-2", "p", "b")  # type: ignore[arg-type]
        await cache.get(None, "t-2", "p", "c")  # type: ignore[arg-type]
        await cache.get(None, "t-2", "p", "d")  # type: ignore[arg-type]
        assert len(cache) == 2  # least recently used dropped
        cache.ttl_seconds = 0
        await cache.get(None, "t-2", "p", "d")  # type: ignore[arg-type]
        assert calls[-1] == "d" and calls.count("d") == 2

    asyncio.run(scenario())


def test_a_failed_compilation_is_not_remembered() -> None:
    attempts = 0

    async def loader(*_: Any) -> LoadedStub:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("database went away")
        return _loaded()

    cache = PactStubCache(loader=loader)

    async def scenario() -> LoadedStub | None:
        with pytest.raises(RuntimeError):
            await cache.get(None, "a", "b", "c")  # type: ignore[arg-type]
        return await cache.get(None, "a", "b", "c")  # type: ignore[arg-type]

    assert asyncio.run(scenario()) is not None and attempts == 2


class _Notify:
    def __init__(self, payload: str) -> None:
        self.payload = payload


class _ListenConn:
    def __init__(self, payloads: list[str], stop: asyncio.Event) -> None:
        self.payloads = payloads
        self.stop = stop
        self.executed: list[str] = []

    async def __aenter__(self) -> _ListenConn:
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    async def execute(self, sql: str) -> None:
        self.executed.append(sql)

    async def notifies(self) -> AsyncIterator[_Notify]:
        for payload in self.payloads:
            yield _Notify(payload)
        self.stop.set()


def test_the_listener_clears_on_connect_and_drops_a_notified_tenant() -> None:
    cache = PactStubCache()

    async def scenario() -> tuple[list[str], int]:
        stop = asyncio.Event()
        cache._entries[("a", "p", "x")] = (_loaded("t-1"), 1e12)
        conn = _ListenConn(["t-2"], stop)
        cleared: list[int] = []
        original = cache.clear

        def clear() -> None:
            cleared.append(len(cache))
            original()
            cache._entries[("a", "p", "x")] = (_loaded("t-1"), 1e12)
            cache._entries[("b", "p", "y")] = (_loaded("t-2"), 1e12)

        cache.clear = clear  # type: ignore[method-assign]

        async def connect(_url: str) -> _ListenConn:
            return conn

        await run_stub_notify_listener("postgresql://x", cache, stop_event=stop, connect=connect)
        return conn.executed, len(cache)

    executed, left = asyncio.run(scenario())
    assert executed == ["LISTEN apiome_pact_stub_changed"]
    assert left == 1 and ("a", "p", "x") in cache._entries
