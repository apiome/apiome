"""What a callback delivery may cost, where it may go, and who may trigger one (#7734, RMK-10).

One mocked request must not hold its connection for minutes or flood a receiver, a path with dot
segments must not leave the allowed path, and only a caller with an API key may trigger a delivery
by hand.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from app.mock_bundle import BundleIdentity, build_bundle, bundle_bytes
from app.mock_callbacks import MAX_TOTAL_DELIVERY_MS
from fastapi.testclient import TestClient

from apiome_mock.bundle import load_bundle_document
from apiome_mock.callback_dispatch import (
    CALLBACK_HEADER,
    CallbackDispatcher,
    DeliveryRecord,
    DispatchRequest,
    HttpxCallbackTransport,
    OutboundRequest,
)
from apiome_mock.callbacks import CallbackDefinition, parse_callbacks
from apiome_mock.portable import create_portable_app
from apiome_mock.portable_config import PortableSettings
from apiome_mock.serverless import create_adapter
from apiome_mock.serverless_providers import FunctionRequest

DESTINATION = "https://hooks.example.com/orders"
SCOPE = ("demo", "orders", "1.0.0")

#: Every spelling of ``/orders/../admin`` that httpx or a receiver could resolve to ``/admin``.
ESCAPES = [
    "/orders/../admin",
    "/orders/./../admin",
    "/orders/%2e%2e/admin",
    "/orders/%2E./admin",
    "/orders/.%2e/admin",
    "/orders/..%2fadmin",
    "/orders/..\\admin",
    "/orders/..%5cadmin",
    "/orders/..;x=1/admin",
    "/orders/.\t./admin",
    "/orders/..",
]


def _definition(name: str = "order-created", **overrides: Any) -> CallbackDefinition:
    """Parse one definition through the runtime loader, with overrides applied."""
    raw = {"destinations": [DESTINATION], "retry": {"maxAttempts": 1}, **overrides}
    return parse_callbacks({"callbacks": {name: raw}})[name]


class GatedTransport:
    """Holds every send until released, and records how many were open at once."""

    def __init__(self) -> None:
        self.open = 0
        self.most_open = 0
        self.release = asyncio.Event()

    async def send(self, request: OutboundRequest) -> int:
        self.open += 1
        self.most_open = max(self.most_open, self.open)
        try:
            await self.release.wait()
        finally:
            self.open -= 1
        return 200


async def _settle() -> None:
    """Let every ready task run until it waits for something."""
    for _ in range(20):
        await asyncio.sleep(0)


# ---------------------------------------------------------------------------
# The stored schedule fits the delivery budget
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "retry",
    [
        {"maxAttempts": 10, "backoffMs": 60_000, "backoffMultiplier": 1.0},
        {"maxAttempts": 10, "timeoutMs": 30_000},
        {"maxAttempts": 999, "backoffMs": 10**9, "timeoutMs": 10**9},
        {"maxAttempts": 10, "backoffMultiplier": 1e300},
        {"maxAttempts": 10, "backoffMs": 0, "backoffMultiplier": float("inf")},
    ],
)
def test_a_schedule_that_was_never_validated_is_cut_to_the_budget(retry: dict[str, Any]) -> None:
    policy = _definition(retry=retry).retry
    assert policy.max_attempts == len(policy.delays_ms) + 1
    assert sum(policy.delays_ms) + policy.max_attempts * policy.timeout_ms <= MAX_TOTAL_DELIVERY_MS


def test_a_schedule_within_the_budget_is_kept_whole() -> None:
    # 10 attempts of 5 s and 9 waits of 1 s: 59 s.
    policy = _definition(retry={"maxAttempts": 10, "backoffMs": 1000, "backoffMultiplier": 1.0}).retry
    assert policy.max_attempts == 10
    assert policy.delays_ms == (1000,) * 9


# ---------------------------------------------------------------------------
# The allowed path cannot be left
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ESCAPES)
def test_a_path_with_dot_segments_is_never_authorized(path: str) -> None:
    assert _definition().authorized_destination(f"https://hooks.example.com{path}") is None


@pytest.mark.parametrize(
    "url",
    [
        f"{DESTINATION}/42?token=a/../b",
        f"{DESTINATION}/v1..2/...",
        f"{DESTINATION}/",
        "https://hooks.example.com:443/orders/a%20b",
    ],
)
def test_what_is_delivered_is_what_was_checked(url: str) -> None:
    """The authorized URL reaches the receiver's path unchanged by the HTTP client."""
    target = _definition().authorized_destination(url)
    assert target is not None
    assert httpx.URL(target) == httpx.URL(url)
    assert httpx.URL(target).path.startswith("/orders/")


def test_a_fragment_is_not_part_of_the_delivery_url() -> None:
    assert _definition().authorized_destination(f"{DESTINATION}/42?a=1#frag") == f"{DESTINATION}/42?a=1"


def test_an_allowlist_entry_with_dot_segments_is_dropped() -> None:
    raw = {"destinations": ["https://hooks.example.com/orders/../admin", DESTINATION]}
    assert parse_callbacks({"callbacks": {"cb": raw}})["cb"].destinations == (DESTINATION,)


# ---------------------------------------------------------------------------
# Concurrency and the deadline
# ---------------------------------------------------------------------------


def test_one_tenant_cannot_open_more_deliveries_than_its_share() -> None:
    async def _run() -> tuple[int, list[DeliveryRecord]]:
        transport = GatedTransport()
        dispatcher = CallbackDispatcher(
            transport=transport, allow_private_destinations=True, max_concurrent_per_tenant=3
        )
        tasks = [
            asyncio.create_task(dispatcher.dispatch(_definition(), DispatchRequest(scope=SCOPE))) for _ in range(10)
        ]
        await _settle()
        open_now = transport.open
        transport.release.set()
        records = await asyncio.gather(*tasks)
        assert transport.most_open == 3
        return open_now, records

    open_now, records = asyncio.run(_run())
    assert open_now == 3
    assert [record.outcome for record in records] == ["delivered"] * 10


def test_a_busy_tenant_does_not_hold_up_another() -> None:
    async def _run() -> None:
        transport = GatedTransport()
        dispatcher = CallbackDispatcher(
            transport=transport, allow_private_destinations=True, max_concurrent_per_tenant=1
        )
        tasks = [
            asyncio.create_task(dispatcher.dispatch(_definition(), DispatchRequest(scope=(tenant, "p", "v"))))
            for tenant in ("a", "a", "b")
        ]
        await _settle()
        assert transport.open == 2
        transport.release.set()
        await asyncio.gather(*tasks)
        assert dispatcher.tenants_delivering == 0

    asyncio.run(_run())


def test_a_delivery_past_its_deadline_is_a_timeout() -> None:
    async def _run() -> tuple[DeliveryRecord, GatedTransport]:
        transport = GatedTransport()
        dispatcher = CallbackDispatcher(
            transport=transport, allow_private_destinations=True, delivery_deadline_seconds=0.05
        )
        return await dispatcher.dispatch(_definition(), DispatchRequest(scope=SCOPE)), transport

    started = time.monotonic()
    record, transport = asyncio.run(_run())
    assert time.monotonic() - started < 5
    assert record.outcome == "timeout"
    assert transport.open == 0
    # The attempt that was cut off may have reached the receiver, so it is listed.
    assert [(a.attempt, a.status) for a in record.attempts] == [(1, None)]
    assert "deadline" in (record.attempts[0].error or "")


def test_a_delivery_that_never_got_a_slot_is_a_timeout_without_attempts() -> None:
    async def _run() -> DeliveryRecord:
        transport = GatedTransport()
        dispatcher = CallbackDispatcher(
            transport=transport, allow_private_destinations=True, max_concurrent_per_tenant=1
        )
        first = asyncio.create_task(dispatcher.dispatch(_definition(), DispatchRequest(scope=SCOPE)))
        await _settle()
        deadline = asyncio.get_running_loop().time() + 0.05
        waiting = await dispatcher.dispatch(_definition(), DispatchRequest(scope=SCOPE, deadline=deadline))
        transport.release.set()
        assert (await first).outcome == "delivered"
        return waiting

    record = asyncio.run(_run())
    assert record.outcome == "timeout"
    assert record.attempts == ()


def test_a_transport_timeout_error_is_not_mistaken_for_the_deadline() -> None:
    class BrokenTransport:
        async def send(self, request: OutboundRequest) -> int:
            raise TimeoutError("its own")

    dispatcher = CallbackDispatcher(transport=BrokenTransport(), allow_private_destinations=True)
    assert asyncio.run(dispatcher.dispatch(_definition(), DispatchRequest())).outcome == "error"


# ---------------------------------------------------------------------------
# The served runtimes
# ---------------------------------------------------------------------------

SPEC: dict[str, Any] = {
    "openapi": "3.1.0",
    "info": {"title": "Orders", "version": "1.0.0"},
    "paths": {
        "/orders": {
            "post": {
                "responses": {
                    "201": {"description": "ok", "content": {"application/json": {"example": {"id": "order-1"}}}}
                }
            }
        }
    },
}

CALLBACKS = {
    name: {
        "trigger": {"operation": "POST /orders"},
        "destinations": [DESTINATION],
        "retry": {"maxAttempts": 1},
    }
    for name in ("a", "b", "c")
}

BASE = "/demo/orders/1.0.0"
TRIGGER = f"{BASE}/__mock__/callbacks/a/trigger"


def _document() -> dict[str, Any]:
    """A bundle whose one operation fires three callbacks."""
    return build_bundle(
        identity=BundleIdentity(tenant="demo", project="orders", version="1.0.0", revision_id=str(uuid4())),
        spec=SPEC,
        mock_settings={"callbacks": CALLBACKS},
    )


def _settings(bundle: str = "unused") -> PortableSettings:
    """Default settings with callbacks switched on."""
    return PortableSettings.isolated(bundle=bundle).model_copy(
        update={"callbacks_enabled": True, "callback_allow_private": True}
    )


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[OutboundRequest]:
    """Replace the network with a receiver that answers 200, and return what it was sent."""
    received: list[OutboundRequest] = []

    async def _send(self: HttpxCallbackTransport, request: OutboundRequest) -> int:
        received.append(request)
        return 200

    monkeypatch.setattr(HttpxCallbackTransport, "send", _send)
    return received


@pytest.fixture
def portable_client(sent: list[OutboundRequest]) -> Iterator[TestClient]:
    """The portable runtime with callbacks on."""
    with TestClient(create_portable_app(load_bundle_document(_document()), _settings())) as client:
        yield client


def test_every_callback_of_a_request_shares_one_deadline(
    portable_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _never(self: HttpxCallbackTransport, request: OutboundRequest) -> int:
        await asyncio.Event().wait()
        return 200

    monkeypatch.setattr(HttpxCallbackTransport, "send", _never)
    app: Any = portable_client.app
    monkeypatch.setattr(app.state.callback_dispatcher, "_delivery_deadline_seconds", 0.1)

    started = time.monotonic()
    response = portable_client.post(f"{BASE}/orders")
    assert time.monotonic() - started < 5
    assert response.status_code == 201
    assert response.headers[CALLBACK_HEADER] == "a=timeout, b=timeout, c=timeout"
    records = portable_client.get(f"{BASE}/__mock__/callbacks/deliveries").json()["deliveries"]
    # Only the first was sent; the others found the shared deadline already over.
    assert [len(record["attempts"]) for record in records] == [1, 0, 0]


def test_the_portable_runtime_still_triggers_without_a_key(
    portable_client: TestClient, sent: list[OutboundRequest]
) -> None:
    """It has no API keys: whoever started it with ``--callbacks`` decides who can reach it."""
    response = portable_client.post(TRIGGER, json={"payload": {"id": "mine"}})
    assert response.status_code == 200, response.text
    assert sent[0].body == '{"id": "mine"}'


def test_a_function_refuses_every_trigger(tmp_path: Path, sent: list[OutboundRequest]) -> None:
    """A function has a public address and no API keys, so nobody can be told apart from anybody."""
    path = tmp_path / "bundle.json"
    path.write_bytes(bundle_bytes(_document()))
    adapter = create_adapter(_settings(str(path)))
    try:
        refused = adapter.invoke(FunctionRequest(method="POST", path=TRIGGER))
        fired = adapter.invoke(FunctionRequest(method="POST", path=f"{BASE}/orders"))
    finally:
        adapter.close()
    assert refused.status == 401
    assert json.loads(refused.body)["title"] == "Unauthorized"
    # A served operation still fires its callbacks.
    assert fired.status == 201
    assert len(sent) == 3
