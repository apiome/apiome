"""The request metrics MCP and the mock share (OPS-1.3, #8174): ``apiome_mcp.service_metrics``."""

from __future__ import annotations

import asyncio
import socket
import time
import urllib.request
from typing import Any

import pytest
from app.prometheus_metrics import REQUEST_DURATION_BUCKETS as REST_BUCKETS
from app.prometheus_metrics import HttpMetrics as RestHttpMetrics
from prometheus_client import generate_latest
from prometheus_client.parser import text_string_to_metric_families
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from apiome_mcp.service_metrics import (
    LOOP_DELAY_BUCKETS,
    HttpMetrics,
    HttpMetricsMiddleware,
    start_metrics_server,
)


def _ok(_request: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


def _boom(_request: Request) -> PlainTextResponse:
    raise RuntimeError("secret detail")


def _client(metrics: HttpMetrics) -> TestClient:
    app = Starlette(routes=[Route("/items/{item_id}", _ok), Route("/boom", _boom)])

    def route(scope: Any) -> str:
        endpoint = scope.get("endpoint")
        return {_ok: "/items/{item_id}", _boom: "/boom"}.get(endpoint, "unmatched")

    return TestClient(HttpMetricsMiddleware(app, metrics=metrics, route=route), raise_server_exceptions=False)


def _text(metrics: HttpMetrics) -> str:
    return generate_latest(metrics.registry).decode()


def _sample(text: str, name: str, **labels: str) -> float | None:
    """The value of one sample in the text format, or ``None`` when there is none."""
    for family in text_string_to_metric_families(text):
        for sample in family.samples:
            if sample.name == name and sample.labels == labels:
                return float(sample.value)
    return None


def test_names_labels_and_buckets_match_rest() -> None:
    """One query covers every service: same names, label names and buckets as REST (OPS-1.2)."""
    ours, rest = HttpMetrics(), RestHttpMetrics()
    assert ours.duration._name == rest.duration._name == "apiome_http_request_duration_seconds"
    assert ours.duration._labelnames == rest.duration._labelnames == ("route", "method", "status_class")
    assert ours.server_errors._name == rest.server_errors._name == "apiome_http_server_errors"
    assert ours.server_errors._labelnames == rest.server_errors._labelnames
    assert tuple(ours.duration._upper_bounds[:-1]) == REST_BUCKETS
    assert "apiome_http_requests_in_flight 0.0" in _text(ours)


def test_a_service_says_which_release_it_runs_when_it_gives_one() -> None:
    assert _sample(_text(HttpMetrics("1.2.3")), "apiome_build_info", version="1.2.3") == 1
    assert "apiome_build_info" not in _text(HttpMetrics())


def test_a_request_is_recorded_by_route_template_method_and_status_class() -> None:
    metrics = HttpMetrics()
    client = _client(metrics)
    assert client.get("/items/acme-corp").status_code == 200
    assert client.post("/nowhere/acme-corp?key=sk_secret").status_code == 404
    text = _text(metrics)
    assert (
        _sample(
            text,
            "apiome_http_request_duration_seconds_count",
            route="/items/{item_id}",
            method="GET",
            status_class="2xx",
        )
        == 1.0
    )
    assert (
        _sample(
            text, "apiome_http_request_duration_seconds_count", route="unmatched", method="POST", status_class="4xx"
        )
        == 1.0
    )
    # No label holds a workspace, a key or a URL.
    for secret in ("acme-corp", "sk_secret", "/nowhere"):
        assert secret not in text


def test_a_failed_request_counts_as_a_server_error() -> None:
    metrics = HttpMetrics()
    assert _client(metrics).get("/boom").status_code == 500
    text = _text(metrics)
    assert _sample(text, "apiome_http_server_errors_total", route="/boom", method="GET") == 1.0
    assert "secret detail" not in text
    assert _sample(text, "apiome_http_requests_in_flight") == 0.0


def test_an_unknown_method_is_other() -> None:
    metrics = HttpMetrics()
    metrics.started()
    metrics.finished(route="/x", method="BREW", status_code=200, seconds=0.01)
    assert (
        _sample(
            _text(metrics), "apiome_http_request_duration_seconds_count", route="/x", method="other", status_class="2xx"
        )
        == 1.0
    )


def test_a_request_is_in_flight_until_it_ends_even_when_the_caller_goes_away() -> None:
    metrics = HttpMetrics()
    release = asyncio.Event()

    async def slow_app(scope: Any, receive: Any, send: Any) -> None:
        await release.wait()

    middleware = HttpMetricsMiddleware(slow_app, metrics=metrics, route=lambda _scope: "/stream")

    async def scenario() -> tuple[float | None, float | None, float | None]:
        async def receive() -> dict[str, Any]:
            return {"type": "http.disconnect"}

        async def send(_message: Any) -> None:
            return None

        scope = {"type": "http", "method": "GET", "path": "/stream"}
        open_one = asyncio.create_task(middleware(scope, receive, send))
        cancelled = asyncio.create_task(middleware(scope, receive, send))
        await asyncio.sleep(0.01)
        during = _sample(_text(metrics), "apiome_http_requests_in_flight")
        cancelled.cancel()  # the caller went away: the server cancels the request
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        after_cancel = _sample(_text(metrics), "apiome_http_requests_in_flight")
        release.set()
        await open_one
        return during, after_cancel, _sample(_text(metrics), "apiome_http_requests_in_flight")

    during, after_cancel, after = asyncio.run(scenario())
    assert (during, after_cancel, after) == (2.0, 1.0, 0.0)
    text = _text(metrics)
    # The caller who went away is a 4xx (499), never a server error; the one answered is a 5xx here
    # only because the test app sent nothing.
    assert (
        _sample(text, "apiome_http_request_duration_seconds_count", route="/stream", method="GET", status_class="4xx")
        == 1.0
    )


def test_websocket_and_lifespan_scopes_pass_through_uncounted() -> None:
    metrics = HttpMetrics()
    seen: list[str] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        seen.append(scope["type"])

    middleware = HttpMetricsMiddleware(app, metrics=metrics, route=lambda _scope: "/x")
    for kind in ("websocket", "lifespan"):
        asyncio.run(middleware({"type": kind}, None, None))  # type: ignore[arg-type]
    assert seen == ["websocket", "lifespan"]
    assert "apiome_http_request_duration_seconds_count" not in _text(metrics)


def test_a_busy_event_loop_is_late_and_a_free_one_is_not() -> None:
    def count(text: str, le: str) -> float:
        return _sample(text, "apiome_event_loop_delay_seconds_bucket", le=le) or 0.0

    async def watched(metrics: HttpMetrics, hold: float) -> str:
        watch = asyncio.create_task(metrics.watch_event_loop(interval=0.01))
        await asyncio.sleep(0.03)
        time.sleep(hold)  # a call that holds the loop
        await asyncio.sleep(0.03)
        watch.cancel()
        return _text(metrics)

    busy = asyncio.run(watched(HttpMetrics(), 0.3))
    assert count(busy, "+Inf") - count(busy, "0.128") >= 1.0
    free = asyncio.run(watched(HttpMetrics(), 0.0))
    assert count(free, "+Inf") >= 2.0
    assert len(LOOP_DELAY_BUCKETS) == 13


def test_the_event_loop_is_watched_while_the_app_is_up() -> None:
    metrics = HttpMetrics()
    up = asyncio.Event()

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await up.wait()

    async def scenario() -> tuple[float, int]:
        middleware = HttpMetricsMiddleware(app, metrics=metrics, route=lambda _scope: "/x")
        running = asyncio.create_task(middleware({"type": "lifespan"}, None, None))  # type: ignore[arg-type]
        await asyncio.sleep(0.15)
        up.set()
        await running
        return _sample(_text(metrics), "apiome_event_loop_delay_seconds_count") or 0.0, len(asyncio.all_tasks())

    readings, tasks = asyncio.run(scenario())
    assert readings >= 1.0
    assert tasks == 1, "the watch ends with the app"


def test_a_failing_route_label_never_fails_the_request() -> None:
    metrics = HttpMetrics()

    def broken(_scope: Any) -> str:
        raise ValueError("no")

    app = Starlette(routes=[Route("/", _ok)])
    client = TestClient(HttpMetricsMiddleware(app, metrics=metrics, route=broken))
    assert client.get("/").status_code == 200
    assert (
        _sample(
            _text(metrics),
            "apiome_http_request_duration_seconds_count",
            route="unmatched",
            method="GET",
            status_class="2xx",
        )
        == 1.0
    )


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_the_metrics_server_serves_the_registry_on_its_own_port() -> None:
    metrics = HttpMetrics()
    port = _free_port()
    assert start_metrics_server(metrics.registry, port, host="127.0.0.1") is True
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=5) as response:  # noqa: S310
        body = response.read().decode()
        assert response.headers["Content-Type"].startswith("text/plain")
    assert "apiome_http_requests_in_flight" in body


def test_no_port_serves_nothing_and_a_taken_port_does_not_stop_the_service() -> None:
    metrics = HttpMetrics()
    assert start_metrics_server(metrics.registry, None) is False
    assert start_metrics_server(metrics.registry, 0) is False
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        assert start_metrics_server(metrics.registry, taken.getsockname()[1], host="127.0.0.1") is False
