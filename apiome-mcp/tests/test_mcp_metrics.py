"""MCP publishes its metrics: requests and open sessions (OPS-1.3, #8174)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from fastmcp import FastMCP
from prometheus_client import generate_latest
from prometheus_client.parser import text_string_to_metric_families

from apiome_mcp.http_app import build_http_app
from apiome_mcp.mcp_metrics import (
    ROUTES,
    McpSessionMiddleware,
    SessionCounter,
    instrument,
    mcp_metrics,
    route_label,
    server_of,
    sessions,
)
from apiome_mcp.service_metrics import HttpMetrics

HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "metrics-test", "version": "1"},
    },
}


def _sample(text: str, name: str, **labels: str) -> float | None:
    """The value of one sample in the text format, or ``None`` when there is none."""
    for family in text_string_to_metric_families(text):
        for sample in family.samples:
            if sample.name == name and sample.labels == labels:
                return float(sample.value)
    return None


@pytest.mark.parametrize(
    ("path", "label"),
    [
        ("/mcp", "/mcp"),
        ("/mcp/", "/mcp"),
        ("/agent/mcp", "/agent/mcp"),
        ("/health", "/health"),
        ("/.well-known/oauth-protected-resource/mcp", "/.well-known"),
        ("/v1/tenants/acme-corp", "unmatched"),
        ("/", "unmatched"),
    ],
)
def test_the_route_label_is_a_fixed_name_never_the_path(path: str, label: str) -> None:
    assert route_label({"path": path}) == label
    assert label in ROUTES or label == "unmatched"


def test_only_the_mcp_endpoints_open_a_session() -> None:
    assert server_of({"path": "/mcp"}) == "catalog"
    assert server_of({"path": "/agent/mcp/"}) == "agent"
    assert server_of({"path": "/health"}) is None


def test_a_session_that_closes_is_no_longer_counted() -> None:
    counter = SessionCounter()
    release = asyncio.Event()

    async def app(scope: Any, receive: Any, send: Any) -> None:
        if scope["path"] != "/health":
            await release.wait()

    middleware = McpSessionMiddleware(app, counter=counter)

    async def scenario() -> list[dict[str, int]]:
        seen = [counter.counts()]
        catalog = asyncio.create_task(middleware({"type": "http", "path": "/mcp"}, None, None))
        agent = asyncio.create_task(middleware({"type": "http", "path": "/agent/mcp"}, None, None))
        await middleware({"type": "http", "path": "/health"}, None, None)
        await asyncio.sleep(0.01)
        seen.append(counter.counts())
        agent.cancel()  # the agent went away
        with pytest.raises(asyncio.CancelledError):
            await agent
        seen.append(counter.counts())
        release.set()
        await catalog
        seen.append(counter.counts())
        return seen

    assert asyncio.run(scenario()) == [
        {"catalog": 0, "agent": 0},
        {"catalog": 1, "agent": 1},
        {"catalog": 1, "agent": 0},
        {"catalog": 0, "agent": 0},
    ]
    text = "".join(f"{metric.name} {[s.value for s in metric.samples]}" for metric in counter.collect())
    assert text == "apiome_mcp_sessions_open [0.0, 0.0]"


def test_the_process_registry_has_requests_and_sessions() -> None:
    text = generate_latest(mcp_metrics.registry).decode()
    assert _sample(text, "apiome_mcp_sessions_open", server="catalog") is not None
    assert _sample(text, "apiome_mcp_sessions_open", server="agent") is not None
    assert _sample(text, "apiome_http_requests_in_flight") is not None


def test_the_real_http_app_records_each_mount_and_lets_its_lifespan_run() -> None:
    metrics = HttpMetrics()
    counter = SessionCounter()
    metrics.registry.register(counter)
    inner = build_http_app(FastMCP("catalog-probe"), FastMCP("agent-probe"))
    app = instrument(inner, metrics=metrics, counter=counter)

    async def scenario() -> list[int]:
        statuses = []
        async with inner.router.lifespan_context(inner):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://mcp.test") as client:
                for path in ("/mcp", "/agent/mcp"):
                    response = await client.post(path, headers=HEADERS, content=json.dumps(INITIALIZE))
                    statuses.append(response.status_code)
                statuses.append((await client.get("/tenants/acme-corp/secret")).status_code)
        return statuses

    statuses = asyncio.run(scenario())
    text = generate_latest(metrics.registry).decode()
    for path, status in zip(("/mcp", "/agent/mcp", "unmatched"), statuses, strict=True):
        status_class = f"{status // 100}xx"
        count = _sample(
            text,
            "apiome_http_request_duration_seconds_count",
            route=path,
            method=("GET" if path == "unmatched" else "POST"),
            status_class=status_class,
        )
        assert count == 1.0, (path, status, text)
    assert _sample(text, "apiome_mcp_sessions_open", server="catalog") == 0.0
    assert _sample(text, "apiome_mcp_sessions_open", server="agent") == 0.0
    assert _sample(text, "apiome_http_requests_in_flight") == 0.0
    assert "acme-corp" not in text
    assert sessions is not counter  # the process counter is untouched by this test
