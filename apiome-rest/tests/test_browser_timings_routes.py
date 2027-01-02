"""Where the web app's and Browse's servers pass on what a browser measured (OPS-1.15, #8188).

Pins :mod:`app.browser_timings` and :mod:`app.browser_timings_routes`:

* a report is counted by app and page template, in seconds;
* the body takes an app, a template and the two timings, and nothing else;
* nothing a report could name a person or a workspace with reaches a label;
* the route has a rate limit of its own, and does not use up the global one;
* the page templates kept are bounded.
"""

from __future__ import annotations

from typing import Any, Dict

import pytest
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

from app import browser_timings_routes, rate_limit
from app.browser_timings import (
    APPS,
    CLICK_DELAY_BUCKETS,
    MAX_ROUTES,
    MAX_TIMING_MS,
    OTHER_ROUTE,
    PAGE_LOAD_BUCKETS,
    BrowserMetrics,
)
from app.config import settings
from app.main import app
from app.prometheus_metrics import ServiceCollector, build_registry, render
from app.rate_limit import FixedWindowRateLimiter

client = TestClient(app)

_PATH = "/v1/internal/browser-timings"


@pytest.fixture
def metrics(monkeypatch) -> BrowserMetrics:
    """Fresh metrics behind the route."""
    fresh = BrowserMetrics()
    monkeypatch.setattr(browser_timings_routes, "browser_metrics", fresh)
    return fresh


def _report(**changes: Any) -> Dict[str, Any]:
    body = {"app": "ui", "route": "/ade/dashboard/projects", "page_load_ms": 1450.5, "click_delay_ms": 112}
    body.update(changes)
    return {key: value for key, value in body.items() if value is not None}


def _samples(metrics: BrowserMetrics) -> Dict[tuple, float]:
    """The timings as the metrics database reads them, by name and labels."""
    registry = build_registry(
        browser=metrics, service=ServiceCollector(tasks=lambda: [], queue_reader=lambda _w: ([], [], []))
    )
    return {
        (sample.name, *sorted(sample.labels.items())): sample.value
        for family in text_string_to_metric_families(render(registry).decode())
        for sample in family.samples
        if sample.name.startswith("apiome_browser_")
    }


def test_a_report_is_counted_by_app_and_by_page(metrics):
    assert client.post(_PATH, json=_report()).status_code == 204
    found = _samples(metrics)
    assert found[("apiome_browser_page_load_seconds_bucket", ("app", "ui"), ("le", "1.25"))] == 0
    assert found[("apiome_browser_page_load_seconds_bucket", ("app", "ui"), ("le", "1.5"))] == 1
    assert found[("apiome_browser_click_delay_seconds_bucket", ("app", "ui"), ("le", "0.1"))] == 0
    assert found[("apiome_browser_click_delay_seconds_bucket", ("app", "ui"), ("le", "0.125"))] == 1
    page = (("app", "ui"), ("route", "/ade/dashboard/projects"))
    assert found[("apiome_browser_route_page_load_seconds_count", *page)] == 1
    assert found[("apiome_browser_route_page_load_seconds_sum", *page)] == pytest.approx(1.4505)
    assert found[("apiome_browser_route_click_delay_seconds_sum", *page)] == pytest.approx(0.112)
    assert found[("apiome_browser_page_load_seconds_count", ("app", "browse"))] == 0


@pytest.mark.parametrize("missing, counted", [("click_delay_ms", "page_load"), ("page_load_ms", "click_delay")])
def test_one_timing_is_enough_and_the_other_is_not_counted(metrics, missing, counted):
    assert client.post(_PATH, json=_report(app="browse", **{missing: None})).status_code == 204
    found = _samples(metrics)
    for name in ("page_load", "click_delay"):
        assert found[(f"apiome_browser_{name}_seconds_count", ("app", "browse"))] == (1 if name == counted else 0)


@pytest.mark.parametrize(
    "body",
    [
        _report(user="ada@example.com"),
        _report(workspace="acme-corp"),
        _report(url="https://app.example.com/ade?token=x"),
        _report(app="docs"),
        _report(page_load_ms=None, click_delay_ms=None),
        _report(page_load_ms=-1),
        _report(page_load_ms=MAX_TIMING_MS + 1),
        _report(page_load_ms="1450"),
        _report(click_delay_ms=True),
        _report(route="https://app.example.com/ade"),
        _report(route="/ade?tenant=acme-corp"),
        _report(route="/login#ada"),
        _report(route="/people/ada@example.com"),
        _report(route="/people/ada%40example.com"),
        _report(route="ade"),
        _report(route="/" + "a" * 160),
        [],
    ],
)
def test_anything_but_a_template_and_the_two_timings_is_refused(metrics, body):
    before = _samples(metrics)
    assert client.post(_PATH, json=body).status_code == 422
    assert _samples(metrics) == before


@pytest.mark.parametrize("route", ["/", "/login/2fa", "/tenant/[tenantSlug]/products", "/ade/dashboard/[...missing]"])
def test_a_template_is_accepted_as_next_writes_it(metrics, route):
    assert client.post(_PATH, json=_report(route=route)).status_code == 204


def test_a_series_has_an_app_and_a_template_and_no_other_label(metrics):
    client.post(_PATH, json=_report(), headers={"X-Forwarded-For": "203.0.113.7", "User-Agent": "Ada's browser"})
    labels = {name for key in _samples(metrics) for name, _ in key[1:]}
    assert labels == {"app", "route", "le"}
    assert "203.0.113.7" not in str(_samples(metrics))


def test_the_route_has_a_limit_of_its_own_and_leaves_the_global_one_alone(metrics, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "browser_timings_rate_limit_per_minute", 2)
    monkeypatch.setattr(browser_timings_routes, "_limiter", FixedWindowRateLimiter())
    assert [client.post(_PATH, json=_report()).status_code for _ in range(3)] == [204, 204, 429]
    refused = client.post(_PATH, json=_report())
    assert int(refused.headers["Retry-After"]) > 0
    assert _samples(metrics)[("apiome_browser_page_load_seconds_count", ("app", "ui"))] == 2
    # The global limit counts neither: the app's server has other calls to make from the same address.
    assert "X-RateLimit-Limit" not in refused.headers
    assert _PATH in rate_limit._EXEMPT_PATHS


def test_the_page_templates_kept_are_bounded():
    metrics = BrowserMetrics()
    for i in range(MAX_ROUTES + 5):
        metrics.record("ui", f"/page-{i}", page_load_ms=100)
    metrics.record("ui", "/page-0", page_load_ms=100)
    found = _samples(metrics)
    counts = {key: value for key, value in found.items() if key[0] == "apiome_browser_route_page_load_seconds_count"}
    assert len(counts) == MAX_ROUTES + 1
    name = "apiome_browser_route_page_load_seconds_count"
    assert counts[(name, ("app", "ui"), ("route", OTHER_ROUTE))] == 5
    assert counts[(name, ("app", "ui"), ("route", "/page-0"))] == 2
    assert found[("apiome_browser_page_load_seconds_count", ("app", "ui"))] == MAX_ROUTES + 6


def test_the_good_lines_are_bucket_bounds_and_no_timing_is_past_the_last():
    assert 2.5 in PAGE_LOAD_BUCKETS and 0.2 in CLICK_DELAY_BUCKETS
    assert PAGE_LOAD_BUCKETS[-1] == CLICK_DELAY_BUCKETS[-1] == MAX_TIMING_MS / 1000


def test_rest_serves_the_timings_to_the_metrics_database_from_the_start():
    text = client.get("/v1/internal/metrics").text
    for app_id, _ in APPS:
        assert f'apiome_browser_page_load_seconds_count{{app="{app_id}"}}' in text
        assert f'apiome_browser_click_delay_seconds_count{{app="{app_id}"}}' in text
