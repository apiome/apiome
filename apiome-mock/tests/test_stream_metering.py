"""An event stream costs its tenant one request, however long it stays open (RMK-34, #7758).

Before the fix every pushed SSE / WebSocket frame, and every inbound WebSocket frame, counted as one
request: one idle subscription to a one-message channel spent the default 10,000-a-month quota in
about 5.5 hours, and kept flowing once the tenant's real traffic was being refused.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from starlette.requests import Request

from apiome_mock.canonical_spec_cache import CanonicalSpecCache
from apiome_mock.event_transport import handle_event_sse
from apiome_mock.guard import Admission, admit_mock_request
from apiome_mock.usage import usage_recorder_for
from test_event_transport import _compiled_event_spec
from test_request_path_no_db import TENANT_ID, CountingPool, World, _settings, app_env  # noqa: F401

CHANNEL = "user/signedup"


@dataclass
class QuotaWorld(World):
    """A database whose tenant has a monthly quota (``0`` = unlimited) and a stored usage total."""

    quota: int = 0
    used: int = 0

    def respond(self, sql: str, params: Any) -> list[dict[str, Any]]:
        if "AS seats" in sql:
            return [{"tenant_id": TENANT_ID, "seats": {"mock_rps": 1_000_000, "mock_requests_per_month": self.quota}}]
        if "monthly_count" in sql:
            return [{"monthly_count": self.used}]
        return super().respond(sql, params)


def fast_spec(interval: float = 0.001) -> Any:
    """The one-message event spec, pushing every ``interval`` seconds instead of every two."""
    compiled = _compiled_event_spec()
    for route in compiled.event_channels:
        object.__setattr__(route, "periodic_interval_seconds", interval)
    return compiled


def sse_request(address: str = "203.0.113.7") -> Request:
    """An SSE subscription request from ``address``."""
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": f"/demo/events/1.0.0/events/sse/{CHANNEL}",
            "headers": [],
            "query_string": b"",
            "client": (address, 1),
        }
    )


async def subscribe(world: World, pool: CountingPool, settings: Any, *, address: str = "203.0.113.7") -> Any:
    """Open one SSE subscription to the fast spec, admitted as the route does, and return the response."""
    cache = CanonicalSpecCache(max_entries=8, ttl_seconds=60.0)
    cache.put(fast_spec())
    request = sse_request(address)
    admission = await admit_mock_request(
        request,
        tenant="demo",
        project="events",
        version="1.0.0",
        pool=pool,  # type: ignore[arg-type]
        settings=settings,
        transport="sse",
    )
    assert isinstance(admission, Admission)
    with patch("apiome_mock.event_transport.get_canonical_access_status", AsyncMock(return_value="ok")):
        return await handle_event_sse(
            request,
            tenant="demo",
            project="events",
            version="1.0.0",
            channel_key=CHANNEL,
            pool=pool,  # type: ignore[arg-type]
            cache=cache,
            api_key=admission.api_key,
            limits=admission.limits,
            settings=settings,
        )


@contextmanager
def event_app(world: World, compiled: Any | None = None) -> Iterator[TestClient]:
    """The hosted app over ``world``, serving the fast event spec for every version."""
    from apiome_mock.server import create_app

    pool = CountingPool(responder=world.respond)
    with (
        patch("apiome_mock.server.create_async_pool", return_value=pool),
        patch(
            "apiome_mock.event_transport._resolve_canonical_spec",
            AsyncMock(return_value=compiled or fast_spec()),
        ),
        TestClient(create_app()) as client,
    ):
        yield client


def test_an_sse_subscription_counts_as_one_request_however_many_messages_it_sends() -> None:
    world = QuotaWorld()
    pool = CountingPool(responder=world.respond)

    async def scenario() -> int:
        response = await subscribe(world, pool, _settings(audit_sample_rate=0.0))
        iterator = response.body_iterator
        sent = 0
        async for chunk in iterator:
            sent += "event: message" in chunk
            if sent == 30:
                break
        await iterator.aclose()
        await usage_recorder_for(pool).close()  # type: ignore[arg-type]
        return sent

    assert asyncio.run(scenario()) == 30
    assert world.served() == 1


@pytest.mark.usefixtures("app_env")
def test_a_websocket_subscription_counts_as_one_request_in_both_directions() -> None:
    world = QuotaWorld()
    with event_app(world) as client:
        with client.websocket_connect(f"/demo/events/1.0.0/events/ws/{CHANNEL}") as socket:
            for _ in range(5):
                socket.send_text('{"userId": "u1"}')
            for _ in range(10):
                socket.receive_text()
    assert world.served() == 1
