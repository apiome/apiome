"""The mock publishes its metrics: requests, open event streams, rate-limited requests (OPS-1.3, #8174)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from prometheus_client import generate_latest

from apiome_mock import __version__
from apiome_mock.metrics import LIMITS, StreamCollector, count_rate_limited, limit_label, mock_metrics
from apiome_mock.problems import too_many_requests
from apiome_mock.stream_budget import open_stream_count
from test_request_path_no_db import CountingPool, _settings, app_env  # noqa: F401
from test_stream_metering import CHANNEL, QuotaWorld, event_app, subscribe

SSE_URL = "/{tenant}/{project}/{version}/events/sse/{channel_key:path}"
WS_URL = f"/demo/events/1.0.0/events/ws/{CHANNEL}"


def _value(name: str, **labels: str) -> float:
    """A sample of the mock's registry; 0 when it has none yet."""
    return mock_metrics.registry.get_sample_value(name, labels) or 0.0


def _requests(route: str, method: str, status_class: str) -> float:
    return _value("apiome_http_request_duration_seconds_count", route=route, method=method, status_class=status_class)


def test_every_limit_has_a_series_from_the_start() -> None:
    text = generate_latest(mock_metrics.registry).decode()
    for limit in sorted(LIMITS):
        assert f'apiome_mock_rate_limited_total{{limit="{limit}"}}' in text
    assert "apiome_mock_streams_open " in text
    assert "apiome_http_requests_in_flight " in text


def test_the_mock_says_which_release_it_runs() -> None:
    assert _value("apiome_build_info", version=__version__) == 1


@pytest.mark.parametrize("limit_type", ["rps", "monthly", "sessions", "streams", "something-new"])
def test_each_429_of_a_mock_limit_is_counted_by_limit(limit_type: str) -> None:
    label = limit_label(limit_type)
    before = _value("apiome_mock_rate_limited_total", limit=label)
    response = too_many_requests("No.", instance="/acme-corp/orders-api/1.0.0", retry_after=3, limit_type=limit_type)
    assert response.status_code == 429
    assert _value("apiome_mock_rate_limited_total", limit=label) == before + 1
    assert label == (limit_type if limit_type in LIMITS else "other")


def test_count_rate_limited_never_takes_a_workspace_as_a_label() -> None:
    count_rate_limited("acme-corp")
    assert "acme-corp" not in generate_latest(mock_metrics.registry).decode()


def test_a_stream_too_many_is_counted_as_rate_limited() -> None:
    world, pool = QuotaWorld(), CountingPool(responder=QuotaWorld().respond)
    before = _value("apiome_mock_rate_limited_total", limit="streams")

    async def scenario() -> list[int]:
        settings = _settings(audit_sample_rate=0.0, stream_max_per_address=1)
        responses = [await subscribe(world, pool, settings) for _ in range(2)]
        return [response.status_code for response in responses]

    assert asyncio.run(scenario()) == [200, 429]
    assert _value("apiome_mock_rate_limited_total", limit="streams") == before + 1


def test_a_stream_that_closes_is_no_longer_counted_at_the_next_scrape() -> None:
    async def scenario() -> list[float]:
        world, pool = QuotaWorld(), CountingPool(responder=QuotaWorld().respond)
        scope = {"type": "http", "asgi": {"spec_version": "2.3"}}

        async def gone() -> dict[str, Any]:
            return {"type": "http.disconnect"}

        async def send(_message: Any) -> None:
            return None

        seen = [_value("apiome_mock_streams_open")]
        response = await subscribe(world, pool, _settings(audit_sample_rate=0.0))
        seen.append(_value("apiome_mock_streams_open"))
        await response(scope, gone, send)  # the subscriber goes away
        seen.append(_value("apiome_mock_streams_open"))
        return seen

    base = float(open_stream_count())
    assert asyncio.run(asyncio.wait_for(scenario(), timeout=20)) == [base, base + 1, base]


def test_the_stream_gauge_reads_its_count_at_each_scrape() -> None:
    counts = iter([3, 0])
    collector = StreamCollector(lambda: next(counts))
    assert [m.samples[0].value for m in collector.collect()] == [3.0]
    assert [m.samples[0].value for m in collector.collect()] == [0.0]


@pytest.mark.usefixtures("app_env")
def test_the_app_records_requests_by_route_template_never_by_path() -> None:
    health_before = _requests("/health", "GET", "2xx")
    with event_app(QuotaWorld()) as client:
        assert client.get("/health").status_code == 200
        client.get("/acme-corp/orders-api/1.0.0/pets/42?api_key=sk_secret")
    assert _requests("/health", "GET", "2xx") == health_before + 1
    text = generate_latest(mock_metrics.registry).decode()
    assert 'route="/{tenant}/{project}/{version}/{path:path}"' in text
    for secret in ("acme-corp", "orders-api", "pets/42", "sk_secret"):
        assert secret not in text
    assert _value("apiome_http_requests_in_flight") == 0.0
    assert _value("apiome_event_loop_delay_seconds_count") is not None


@pytest.mark.usefixtures("app_env")
def test_an_sse_stream_refused_by_the_limit_is_a_4xx_on_its_template(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_MOCK_STREAM_MAX_PER_TENANT", "1")
    before = _requests(SSE_URL, "GET", "4xx")
    with event_app(QuotaWorld()) as client, client.websocket_connect(WS_URL) as socket:
        socket.receive_text()  # the tenant's one stream is open
        response = client.get(f"/demo/events/1.0.0/events/sse/{CHANNEL}")
    assert response.status_code == 429, response.text
    assert json.loads(response.text)["limitType"] == "streams"
    assert _requests(SSE_URL, "GET", "4xx") == before + 1


@pytest.mark.usefixtures("app_env")
@pytest.mark.parametrize(("port", "expected"), [("9464", 9464), (None, None)])
def test_serve_opens_the_metrics_port_only_when_it_is_set(
    monkeypatch: pytest.MonkeyPatch, port: str | None, expected: int | None
) -> None:
    from unittest.mock import patch

    from apiome_mock.cli import main
    from apiome_mock.settings import get_settings

    if port is None:
        monkeypatch.delenv("APIOME_MOCK_METRICS_PORT", raising=False)
    else:
        monkeypatch.setenv("APIOME_MOCK_METRICS_PORT", port)
    get_settings.cache_clear()
    with patch("uvicorn.run"), patch("apiome_mcp.service_metrics.start_metrics_server") as start:
        assert main(["serve"]) == 0
    start.assert_called_once_with(mock_metrics.registry, expected)
