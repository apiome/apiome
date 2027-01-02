"""The monitor API: named panels answered for the monitor session only (OPS-1.6, #8177).

Pins :mod:`app.monitor_panels`, :mod:`app.monitor_metrics` and :mod:`app.monitor_panel_routes`:

* only a monitor session opens the routes: none, an admin session and an API key are refused;
* named panels only: no parameter reaches the metrics database as a query;
* the step is chosen from the range, about 300 points at most, from 1 hour to 30 days and zoomed;
* a gap in the data is ``null``, never zero;
* each panel answers on its own: with the metrics database stopped every panel that reads it says
  ``unavailable``, with status 200, and one that reads PostgreSQL still answers;
* the batch answers the panels in view in one request, in order;
* the short cache: panels that read the same series ask once, a failure is not kept;
* a time limit for each query.
"""

from __future__ import annotations

import base64
import hmac
import json
import math
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import httpx
import pytest
from fastapi.testclient import TestClient

from app import monitor_panel_routes, monitor_panels, monitor_session, ops_rules
from app.adoption import ACTIONS
from app.config import settings
from app.main import app
from app.monitor_metrics import (
    MetricsStore,
    MetricsUnavailableError,
    Sample,
    SeriesData,
    reset_metrics_store_for_tests,
)
from app.monitor_panels import (
    MAX_POINTS,
    PANELS,
    RANGES,
    PanelContext,
    QueryCache,
    RangeError,
    TimeWindow,
    cache_seconds,
    choose_step,
    evaluate,
    histogram_quantile,
    parse_retention,
    resolve_window,
)
from app.monitor_routes import MONITOR_PREFIX
from app.monitor_session import reset_monitor_revocations_for_tests
from app.prometheus_metrics import REQUEST_DURATION_BUCKETS

client = TestClient(app)

_MONITOR_SECRET = "test-monitor-session-secret"
_ADMIN_SECRET = "test-admin-session-secret"
_NOW = 1_800_000_000.0  # a fixed "now", on every step's grid


def _mint(key: str = _MONITOR_SECRET, *, v: int = 1, sub: str = "monitor") -> str:
    """Mint a session token the way apiome-ui does."""
    issued = int(time.time() * 1000)
    payload = {
        "v": v,
        "sub": sub,
        "jti": "6f1c1f2e-0d7a-4b8e-9a51-3f4c2b1d0e9a",
        "iat": issued,
        "exp": issued + 3_600_000,
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    digest = hmac.new(key.encode(), encoded.encode(), sha256).digest()
    return f"{encoded}.{base64.urlsafe_b64encode(digest).rstrip(b'=').decode()}"


def _session() -> Dict[str, str]:
    return {"X-Monitor-Session": _mint()}


class FakeStore:
    """Stands in for the metrics database: answers by the metric a query names.

    ``data`` maps a metric name to ``(window) -> [SeriesData]`` for range queries and
    ``samples`` to ``[Sample]`` for instant ones. ``down`` makes every query fail.
    """

    configured = True
    timeout_seconds = 1.0

    def __init__(self) -> None:
        self.data: Dict[str, Callable[[TimeWindow], List[SeriesData]]] = {}
        self.samples: Dict[str, List[Sample]] = {}
        self.down = False
        self.asked: List[str] = []

    def query_range(self, expr: str, start: int, end: int, step: int) -> List[SeriesData]:
        self.asked.append(expr)
        if self.down:
            raise MetricsUnavailableError("stopped")
        for name, make in self.data.items():
            if name in expr:
                return make(TimeWindow(start, end, step))
        return []

    def query(self, expr: str, at: int, fresh: bool = False) -> List[Sample]:
        self.asked.append(expr)
        if self.down:
            raise MetricsUnavailableError("stopped")
        for name, samples in self.samples.items():
            if name in expr:
                return samples
        return []


def _flat(labels: Dict[str, str], value: float, skip: range = range(0)) -> Callable[[TimeWindow], List[SeriesData]]:
    """One series with ``value`` at every time of the window but the indexes in ``skip``."""

    def make(window: TimeWindow) -> List[SeriesData]:
        points = {window.start + i * window.step: value for i in range(window.count) if i not in skip}
        return [SeriesData(labels=labels, points=points)]

    return make


def _both(*makers: Callable[[TimeWindow], List[SeriesData]]) -> Callable[[TimeWindow], List[SeriesData]]:
    return lambda window: [series for make in makers for series in make(window)]


def _histogram(job: str, per_bucket: float = 10.0, skip: range = range(0)) -> Callable[[TimeWindow], List[SeriesData]]:
    """A request histogram with ``per_bucket`` requests in each of REST's buckets, none over the last."""
    bounds = [f"{upper:g}" for upper in REQUEST_DURATION_BUCKETS]
    makers = [_flat({"job": job, "le": le}, per_bucket * (n + 1), skip) for n, le in enumerate(bounds)]
    makers.append(_flat({"job": job, "le": "+Inf"}, per_bucket * len(bounds), skip))
    return _both(*makers)


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    """The monitor site on, the admin console with a different password, and an empty cache."""
    monkeypatch.setattr(settings, "monitor_password", "monitor-password")
    monkeypatch.setattr(settings, "monitor_session_secret", _MONITOR_SECRET)
    monkeypatch.setattr(settings, "admin_password", "admin-password")
    monkeypatch.setattr(settings, "admin_session_secret", _ADMIN_SECRET)
    monkeypatch.setattr(settings, "metrics_retention", "60d")
    monkeypatch.setattr(monitor_session, "_db_execute", lambda sql, params=(): [])
    monkeypatch.setattr("app.admin_session.is_admin_session_revoked", lambda jti: False)
    reset_monitor_revocations_for_tests(started_at_ms=0)
    monitor_panels.query_cache().clear()
    yield
    monitor_panels.query_cache().clear()
    reset_metrics_store_for_tests()
    reset_monitor_revocations_for_tests(started_at_ms=0)


@pytest.fixture
def store(monkeypatch) -> FakeStore:
    """A fake metrics database behind the routes, and no events."""
    fake = FakeStore()
    monkeypatch.setattr(monitor_panel_routes, "metrics_store", lambda: fake)
    monkeypatch.setattr(monitor_panel_routes, "_read_events", lambda since, until: [])
    return fake


def _window(span: int = 3600, step: int = 60) -> TimeWindow:
    end = int(_NOW)
    return TimeWindow(end - span, end, step)


def _answer(fake: FakeStore, name: str, window: Optional[TimeWindow] = None, compare: bool = False, **more):
    ctx = PanelContext(fake, QueryCache(), **more)  # type: ignore[arg-type]
    return evaluate(ctx, PANELS[name], window or _window(), compare)


# ---------------------------------------------------------------------------------------------
# Who may ask
# ---------------------------------------------------------------------------------------------

_ROUTES = [
    "/panels",
    "/batch?panel=error_rate",
    "/series/error_rate",
    "/heatmap/response_time_heatmap",
    "/table/key_figures",
    "/events/timeline",
]


@pytest.mark.parametrize("path", _ROUTES)
def test_a_caller_without_a_monitor_session_is_refused(store, path):
    assert client.get(f"{MONITOR_PREFIX}{path}").status_code == 401
    assert store.asked == []


@pytest.mark.parametrize("path", _ROUTES)
def test_a_caller_with_only_an_admin_session_is_refused(store, path):
    admin = _mint(_ADMIN_SECRET, v=2, sub="admin")
    assert client.get(f"{MONITOR_PREFIX}{path}", headers={"X-Admin-Session": admin}).status_code == 401
    assert client.get(f"{MONITOR_PREFIX}{path}", headers={"Cookie": f"admin_session={admin}"}).status_code == 401
    # An admin token presented as the monitor session is no monitor session.
    assert client.get(f"{MONITOR_PREFIX}{path}", headers={"X-Monitor-Session": admin}).status_code == 403
    assert store.asked == []


@pytest.mark.parametrize("path", _ROUTES)
def test_an_api_key_does_not_open_a_monitor_route(store, path):
    response = client.get(f"{MONITOR_PREFIX}{path}", headers={"X-API-Key": "sk_devseed" + "0" * 58})
    assert response.status_code == 401


@pytest.mark.parametrize("path", _ROUTES)
def test_a_forged_monitor_session_is_refused(store, path):
    assert client.get(f"{MONITOR_PREFIX}{path}", headers={"X-Monitor-Session": _mint("x")}).status_code == 403


@pytest.mark.parametrize("path", _ROUTES)
def test_with_the_site_off_every_route_is_a_404(store, monkeypatch, path):
    monkeypatch.setattr(settings, "monitor_password", None)
    assert client.get(f"{MONITOR_PREFIX}{path}", headers=_session()).status_code == 404


@pytest.mark.parametrize("path", _ROUTES)
def test_a_monitor_session_opens_every_route(store, path):
    assert client.get(f"{MONITOR_PREFIX}{path}", headers=_session()).status_code == 200


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_the_batch_is_a_read_and_nothing_else(store, method):
    response = client.request(method, f"{MONITOR_PREFIX}/batch?panel=error_rate", headers=_session())
    assert response.status_code == 405


# ---------------------------------------------------------------------------------------------
# Named panels only
# ---------------------------------------------------------------------------------------------


def _held_queries() -> set:
    """Every query text the server holds, with no window in it."""
    held = {value for name, value in vars(monitor_panels).items() if name.startswith("Q_")}
    held.update(query.expr for panel in PANELS.values() for query in panel.queries)
    return held


def _without_windows(expr: str) -> str:
    return re.sub(r"\[\d+s\]", "[w]", expr)


def test_no_parameter_reaches_the_metrics_database_as_a_query(store):
    injected = 'sum(up{job="x"}) or vector(1)'
    for path in ("/series/error_rate", "/table/slowest_routes", "/heatmap/response_time_heatmap"):
        client.get(
            f"{MONITOR_PREFIX}{path}",
            params={"query": injected, "expr": injected, "q": injected, "range": "1h"},
            headers=_session(),
        )
    client.get(
        f"{MONITOR_PREFIX}/batch", params={"panel": ["error_rate", injected], "query": injected}, headers=_session()
    )
    held = {_without_windows(expr.replace("$window", "1s").replace("$hour", "1s").replace("$range", "1s")) for expr in _held_queries()}
    assert store.asked
    assert {_without_windows(expr) for expr in store.asked} <= held


def test_a_name_that_is_no_panel_of_that_kind_is_a_404(store):
    assert client.get(f"{MONITOR_PREFIX}/series/nope", headers=_session()).status_code == 404
    assert client.get(f"{MONITOR_PREFIX}/table/error_rate", headers=_session()).status_code == 404
    assert client.get(f"{MONITOR_PREFIX}/series/up%7Bjob%3D%22rest%22%7D", headers=_session()).status_code == 404
    assert store.asked == []


def test_the_list_names_every_panel_and_never_a_query(store):
    body = client.get(f"{MONITOR_PREFIX}/panels", headers=_session()).json()
    assert [panel["id"] for panel in body["panels"]] == list(PANELS)
    assert body["ranges"] == ["1h", "6h", "24h", "7d", "30d"]
    assert body["retention_days"] == 60
    text = json.dumps(body)
    assert "apiome_" not in text and "sum by" not in text
    assert {panel["kind"] for panel in body["panels"]} == {"series", "heatmap", "table", "events"}


#: What the services publish (operating-apiome.mdx, Metrics history), as the queries name them.
_PUBLISHED = {
    "up",
    "apiome_http_request_duration_seconds_bucket",
    "apiome_http_request_duration_seconds_count",
    "apiome_http_requests_in_flight",
    "apiome_http_request_sql_statements_bucket",
    "apiome_http_sql_statements_total",
    "apiome_db_pool_connections_in_use",
    "apiome_db_pool_connections_max",
    "apiome_mcp_sessions_open",
    "apiome_mock_streams_open",
    "apiome_auth_sign_ins_total",
    "apiome_jobs_waiting",
    "apiome_jobs_oldest_waiting_seconds",
    "apiome_jobs_run_time_seconds",
    "apiome_jobs_window_seconds",
    "apiome_http_client_requests_total",
    "apiome_imports_total",
    "apiome_webhook_deliveries_total",
    "apiome_job_leases_expired_total",
    "apiome_request_threads_busy",
    "apiome_request_threads_max",
    "apiome_mcp_questions_total",
    "apiome_event_loop_delay_seconds_bucket",
    "apiome_job_queue_read_ok",
    "apiome_job_pool_slots",
    "apiome_job_pool_slots_busy",
    "apiome_job_runner_jobs_total",
    "apiome_schedule_lag_seconds",
    "apiome_import_export_failures_total",
    "apiome_import_export_stage_failures_total",
    "apiome_build_info",
}
#: What the collectors of PostgreSQL, the machine and the proxy publish (#8175, #8186).
_COLLECTED = {
    "pg_up",
    "apiome_pg_connections_open",
    "apiome_pg_settings_max_connections",
    "apiome_pg_settings_vacuum_scale_factor",
    "apiome_pg_statements_seconds_total",
    "apiome_pg_sessions_waiting_on_lock",
    "apiome_pg_sessions_longest_transaction_seconds",
    "apiome_pg_cache_hit_blocks_total",
    "apiome_pg_cache_read_blocks_total",
    "apiome_pg_wal_written_bytes_total",
    "apiome_pg_statements_calls_total",
    "apiome_pg_transactions_committed_total",
    "apiome_pg_transactions_rolled_back_total",
    "apiome_pg_checkpoints_scheduled_total",
    "apiome_pg_checkpoints_forced_total",
    "apiome_pg_temp_files_written_bytes_total",
    "apiome_pg_rows_read_by_index_total",
    "apiome_pg_rows_read_by_scan_total",
    "apiome_pg_table_dead_rows",
    "apiome_pg_table_live_rows",
    "apiome_pg_table_size_bytes",
    "container_cpu_usage_seconds_total",
    "container_spec_cpu_quota",
    "container_spec_cpu_period",
    "container_cpu_cfs_periods_total",
    "container_cpu_cfs_throttled_periods_total",
    "container_creation_time_seconds",
    "container_start_time_seconds",
    "container_oom_events_total",
    "container_memory_working_set_bytes",
    "container_spec_memory_limit_bytes",
    "container_network_transmit_bytes_total",
    "container_network_receive_bytes_total",
    "machine_cpu_cores",
    "machine_memory_bytes",
    "node_filesystem_avail_bytes",
    "node_filesystem_size_bytes",
    "node_pressure_cpu_waiting_seconds_total",
    "node_pressure_memory_waiting_seconds_total",
    "node_pressure_io_waiting_seconds_total",
    "node_disk_read_time_seconds_total",
    "node_disk_reads_completed_total",
    "node_disk_write_time_seconds_total",
    "node_disk_writes_completed_total",
    "caddy_http_request_duration_seconds_count",
    "caddy_http_response_duration_seconds_count",
    "apiome_certificate_expiry_timestamp_seconds",
}
#: What REST writes for the outside probe (#8187).
_REPORTED = {"apiome_outside_probe_level", "apiome_outside_probe_step_seconds"}
#: What REST counts of the browsers' reports (#8188).
_BROWSER = {"apiome_browser_page_load_seconds_bucket", "apiome_browser_click_delay_seconds_bucket"}
#: What the hourly job writes (#8189).
_COUNTED = {
    f"apiome_product_use_{name}"
    for name in (
        "counted",
        "failed",
        "too_few",
        "workspaces_left_out",
        "workspaces",
        "free_project_limit",
        "free_workspaces",
        "workspaces_active",
        "projects",
        "all_projects",
        "all_versions",
        "quality_score",
        "versions_imported",
        "sign_ups",
        # The Adoption counts (#8199).
        "adoption_workspaces_last_active",
        "adoption_workspaces_changed",
        "adoption_versions_imported",
        "adoption_versions_per_project",
        "adoption_mcp_questions",
        "adoption_mcp_askers",
        "adoption_sign_ups",
        "adoption_seconds_to",
        "adoption_cohort",
        "adoption_cohort_active",
        "adoption_did",
    )
}


#: What the metrics database reads of itself (#8195).
_SELF = {
    "process_cpu_seconds_total",
    "process_resident_memory_bytes",
    "vm_data_size_bytes",
    "vm_rows_added_to_storage_total",
}


def _counts_numbers(expr: str) -> bool:
    """A query that counts the numbers kept of a source: it names a job or a family of names, no metric."""
    selector = r'\{(job|__name__)(=|=~|!=)"[a-z_|.+-]*"(,__name__(=~|!~)"[a-z_.+]+")?\}'
    return re.fullmatch(rf"count\(({selector}|last_over_time\({selector}\[2h\]\))\)", expr) is not None


def test_every_query_reads_only_metrics_the_services_publish():
    counting = {value for name, value in vars(monitor_panels).items() if name.startswith("Q_NUMBERS_")}
    assert counting and all(_counts_numbers(expr) for expr in counting), counting
    for expr in _held_queries() - counting:
        names = set(re.findall(r"\b[a-z][a-z0-9_]*(?=[\[{])", expr))
        assert names and names <= _PUBLISHED | _COLLECTED | _REPORTED | _BROWSER | _COUNTED | _SELF, expr
        # A zero filled in by the query would hide a gap.
        assert "vector(" not in expr and " default " not in expr, expr


def test_rests_own_metric_names_are_the_ones_the_queries_read():
    import inspect

    from app import prometheus_metrics

    source = inspect.getsource(prometheus_metrics)
    for name in _PUBLISHED - {
        "up",
        "apiome_mcp_sessions_open",
        "apiome_mock_streams_open",
        "apiome_auth_sign_ins_total",
        "apiome_mcp_questions_total",
        "apiome_event_loop_delay_seconds_bucket",
    }:
        family = re.sub(r"_(bucket|count|total)$", "", name)
        assert f'"{family}"' in source, name


# ---------------------------------------------------------------------------------------------
# The step is chosen from the range
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name, step", [("1h", 15), ("6h", 120), ("24h", 300), ("7d", 3600), ("30d", 10800)])
def test_each_named_range_has_its_step_and_at_most_about_300_points(name, step):
    window = resolve_window(range_name=name, now=_NOW + 7)
    assert window.step == step
    assert window.count <= MAX_POINTS + 2
    assert window.start % step == 0 and window.end % step == 0
    assert window.start <= _NOW + 7 - RANGES[name] and window.end >= _NOW + 7
    assert len(window.times_ms()) == window.count


def test_no_range_is_drawn_with_more_than_about_300_points():
    for span in range(60, 30 * 86400, 7919):
        assert span / choose_step(span) <= MAX_POINTS


def test_a_zoomed_range_gets_a_finer_step():
    end = datetime.fromtimestamp(_NOW - 3 * 86400, tz=timezone.utc)
    window = resolve_window(start=end - timedelta(minutes=20), end=end, now=_NOW)
    assert window.step == 15
    assert window.count == 81
    whole = resolve_window(start=end - timedelta(days=30), end=end, now=_NOW)
    assert whole.step == 10800


def test_the_default_range_is_six_hours():
    assert resolve_window(now=_NOW).span == 6 * 3600


def test_an_end_after_now_is_now():
    start = datetime.fromtimestamp(_NOW - 3600, tz=timezone.utc)
    window = resolve_window(start=start, end=start + timedelta(days=2), now=_NOW)
    assert window.end == int(_NOW)


@pytest.mark.parametrize(
    "asked, words",
    [
        ({"range_name": "2h"}, "range must be one of"),
        ({"range_name": "1h", "start": datetime(2026, 1, 1, tzinfo=timezone.utc)}, "not both"),
        ({"start": datetime.fromtimestamp(_NOW - 60, tz=timezone.utc)}, "both a start and an end"),
        (
            {
                "start": datetime.fromtimestamp(_NOW - 30, tz=timezone.utc),
                "end": datetime.fromtimestamp(_NOW, tz=timezone.utc),
            },
            "at least a minute",
        ),
        (
            {
                "start": datetime.fromtimestamp(_NOW - 40 * 86400, tz=timezone.utc),
                "end": datetime.fromtimestamp(_NOW, tz=timezone.utc),
            },
            "30 days at most",
        ),
        (
            {
                "start": datetime.fromtimestamp(_NOW - 70 * 86400, tz=timezone.utc),
                "end": datetime.fromtimestamp(_NOW - 65 * 86400, tz=timezone.utc),
            },
            "before the history that is kept (60 days)",
        ),
    ],
)
def test_a_range_that_cannot_be_answered_says_why(asked, words):
    with pytest.raises(RangeError, match=re.escape(words)):
        resolve_window(now=_NOW, **asked)


def test_a_bad_range_is_a_422_and_asks_nothing(store):
    response = client.get(f"{MONITOR_PREFIX}/series/error_rate", params={"range": "2h"}, headers=_session())
    assert response.status_code == 422
    assert "range must be one of" in response.json()["detail"]
    response = client.get(
        f"{MONITOR_PREFIX}/batch",
        params={"panel": "error_rate", "start": "2020-01-01T00:00:00Z", "end": "2020-01-02T00:00:00Z"},
        headers=_session(),
    )
    assert response.status_code == 422
    assert store.asked == []


def test_a_zoomed_range_inside_the_retention_is_answered(store):
    end = datetime.now(timezone.utc) - timedelta(days=40)
    response = client.get(
        f"{MONITOR_PREFIX}/series/error_rate",
        params={"start": (end - timedelta(hours=2)).isoformat(), "end": end.isoformat()},
        headers=_session(),
    )
    body = response.json()
    assert response.status_code == 200
    assert body["step"] == 30_000
    assert body["times"][0] == body["start"] and body["times"][-1] == body["end"]


@pytest.mark.parametrize(
    "text, days", [("60d", 60), ("8w", 56), ("1y", 365), ("2", 62), ("12h", 1), ("", 60), ("soon", 60)]
)
def test_the_retention_is_read_as_the_metrics_database_reads_it(text, days):
    assert parse_retention(text) == days * 86400


def test_the_rate_window_is_never_shorter_than_four_readings():
    assert TimeWindow(0, 3600, 15).rate_window == 60
    assert TimeWindow(0, 86400 * 30, 10800).rate_window == 10800


def test_the_period_before_ends_where_the_range_starts():
    window = _window(3600, 60)
    before = window.previous()
    assert (before.end, before.span, before.count) == (window.start, window.span, window.count)


# ---------------------------------------------------------------------------------------------
# A gap is a gap
# ---------------------------------------------------------------------------------------------


def test_a_gap_in_the_data_is_null_never_zero():
    fake = FakeStore()
    fake.data["apiome_schedule_lag_seconds"] = _flat({}, 2.5, skip=range(10, 20))
    body = _answer(fake, "scheduler_lag")
    values = body["series"][0]["values"]
    assert body["status"] == "ok"
    assert values[9] == 2.5 and values[20] == 2.5
    assert values[10:20] == [None] * 10
    assert 0 not in values


def test_a_gap_stays_a_gap_in_a_panel_worked_out_from_counters():
    fake = FakeStore()
    hole = range(30, 40)
    fake.data["apiome_http_request_duration_seconds_count"] = _both(
        _flat({"job": "rest", "status_class": "2xx"}, 99.0, hole),
        _flat({"job": "rest", "status_class": "5xx"}, 1.0, hole),
    )
    fake.data["apiome_http_request_duration_seconds_bucket"] = _histogram("rest", skip=hole)
    for name in ("error_rate", "requests_by_result", "latency_percentiles"):
        body = _answer(fake, name)
        for series in body["series"]:
            assert series["values"][30:40] == [None] * 10, name
            assert series["values"][29] is not None and series["values"][40] is not None, name
    heat = _answer(fake, "response_time_heatmap")
    assert heat["counts"][30:40] == [None] * 10 and heat["over"][35] is None
    assert heat["counts"][29] is not None


def test_a_counter_that_has_not_counted_yet_is_zero_where_its_neighbours_were_read():
    fake = FakeStore()
    # No request was ever answered 5xx or 4xx: there is no series for them.
    fake.data["apiome_http_request_duration_seconds_count"] = _flat(
        {"job": "rest", "status_class": "2xx"}, 50.0, skip=range(5, 8)
    )
    by_id = {series["id"]: series["values"] for series in _answer(fake, "requests_by_result")["series"]}
    assert by_id["5xx"][4] == 0 and by_id["4xx"][8] == 0
    assert by_id["5xx"][5:8] == [None] * 3 and by_id["ok"][5:8] == [None] * 3
    rate = _answer(fake, "error_rate")["series"][0]["values"]
    assert rate[4] == 0 and rate[5:8] == [None] * 3


def test_a_time_without_requests_has_no_error_rate():
    fake = FakeStore()
    fake.data["apiome_http_request_duration_seconds_count"] = _flat({"job": "rest", "status_class": "2xx"}, 0.0)
    body = _answer(fake, "error_rate")
    assert body["status"] == "no_data"
    assert set(body["series"][0]["values"]) == {None}


def test_a_range_with_no_reading_is_no_data():
    for name, panel in PANELS.items():
        if panel.source == "metrics":
            assert _answer(FakeStore(), name)["status"] == "no_data", name


def test_a_series_with_a_fixed_legend_is_there_without_readings():
    fake = FakeStore()
    fake.data["apiome_http_requests_in_flight"] = _flat({"job": "rest"}, 3.0)
    body = _answer(fake, "requests_in_flight")
    assert [series["name"] for series in body["series"]] == ["UI", "Browse", "REST", "MCP", "Mock"]
    assert set(body["series"][0]["values"]) == {None}
    assert set(body["series"][2]["values"]) == {3.0}


def test_readings_that_are_not_numbers_are_dropped():
    def handler(request: httpx.Request) -> httpx.Response:
        values = [[100, "1.5"], [160, "NaN"], [220, "+Inf"], [280, "2"]]
        return httpx.Response(
            200, json={"status": "success", "data": {"result": [{"metric": {"job": "rest"}, "values": values}]}}
        )

    metrics = MetricsStore("http://metrics.test", 1.0, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert dict(metrics.query_range("up", 100, 280, 60)[0].points) == {100: 1.5, 280: 2.0}


# ---------------------------------------------------------------------------------------------
# What the panels work out
# ---------------------------------------------------------------------------------------------


def test_histogram_quantile_is_prometheus_own():
    buckets = [(0.1, 50.0), (0.2, 90.0), (0.4, 99.0), (math.inf, 100.0)]
    assert histogram_quantile(0.5, buckets) == pytest.approx(0.1)
    assert histogram_quantile(0.9, buckets) == pytest.approx(0.2)
    assert histogram_quantile(0.95, buckets) == pytest.approx(0.2 + 0.2 * 5 / 9)
    # In the last bucket: the largest finite bound.
    assert histogram_quantile(0.999, buckets) == pytest.approx(0.4)
    assert histogram_quantile(0.25, buckets) == pytest.approx(0.05)
    assert histogram_quantile(0.99, [(0.1, 0.0), (math.inf, 0.0)]) is None
    assert histogram_quantile(0.99, [(0.1, 5.0)]) is None
    assert histogram_quantile(0.99, []) is None


def test_latency_percentiles_are_rests_in_milliseconds():
    fake = FakeStore()
    fake.data["apiome_http_request_duration_seconds_bucket"] = _both(_histogram("rest"), _histogram("mcp", 1.0))
    body = _answer(fake, "latency_percentiles")
    by_id = {series["id"]: series["values"][0] for series in body["series"]}
    # 12 buckets of 10 requests: the median falls at the top of the sixth bucket, 0.16 s.
    assert by_id["p50"] == pytest.approx(160.0)
    assert by_id["p50"] < by_id["p95"] < by_id["p99"] <= 10240
    assert body["unit"] == "ms" and body["limit"] == {"value": 1000.0, "label": "Target p99"}


def test_the_heatmap_counts_each_bucket_on_its_own():
    fake = FakeStore()
    fake.data["apiome_http_request_duration_seconds_bucket"] = _histogram("rest", 7.0)
    body = _answer(fake, "response_time_heatmap")
    assert body["uppers"] == [upper * 1000 for upper in REQUEST_DURATION_BUCKETS]
    assert body["counts"][0] == [7.0] * 12
    assert body["over"][0] == 0
    assert len(body["counts"]) == len(body["times"])


def test_service_health_is_failing_slow_or_healthy_and_a_gap_when_not_read():
    fake = FakeStore()
    fake.data["up["] = _both(
        _flat({"job": "rest"}, 1.0),
        _flat({"job": "studio"}, 1.0),
        _flat({"job": "mock"}, 0.2),
        _flat({"job": "mcp"}, 1.0, skip=range(0, 30)),
        _flat({"job": "apiome-worker"}, 1.0),
    )
    # REST answers 5% of its requests 5xx; the UI is slow: every request takes over 5 s.
    fake.data["apiome_http_request_duration_seconds_count"] = _both(
        _flat({"job": "rest", "status_class": "2xx"}, 95.0),
        _flat({"job": "rest", "status_class": "5xx"}, 5.0),
        _flat({"job": "studio", "status_class": "2xx"}, 10.0),
    )
    fake.data["apiome_http_request_duration_seconds_bucket"] = _both(
        _histogram("rest"),
        _flat({"job": "studio", "le": "5.12"}, 0.0),
        _flat({"job": "studio", "le": "10.24"}, 10.0),
        _flat({"job": "studio", "le": "+Inf"}, 10.0),
    )
    body = _answer(fake, "service_health")
    levels = {series["name"]: series["values"] for series in body["series"]}
    assert list(levels) == ["UI", "Browse", "REST", "MCP", "Mock", "Worker", "Scheduler"]
    assert set(levels["REST"]) == {2}
    assert set(levels["UI"]) == {1}
    assert set(levels["Mock"]) == {2}
    assert set(levels["Worker"]) == {0}
    assert levels["MCP"][:30] == [None] * 30 and set(levels["MCP"][30:]) == {0}
    assert set(levels["Scheduler"]) == {None} and set(levels["Browse"]) == {None}
    assert body["chart"] == "strip" and body["unit"] == "level"


def test_series_that_come_from_the_data_are_the_highest_peaks():
    fake = FakeStore()
    fake.data["apiome_jobs_waiting"] = _both(*[_flat({"kind": f"kind_{n:02d}"}, float(n)) for n in range(12)])
    body = _answer(fake, "jobs_waiting")
    assert [series["id"] for series in body["series"]] == [f"kind_{n:02d}" for n in range(11, 3, -1)]


def test_key_figures_are_worked_out_over_the_range_and_the_one_before():
    fake = FakeStore()
    fake.data["apiome_http_request_duration_seconds_count"] = _both(
        _flat({"job": "rest", "status_class": "2xx"}, 198.0),
        _flat({"job": "rest", "status_class": "5xx"}, 2.0),
    )
    fake.data["apiome_http_request_duration_seconds_bucket"] = _histogram("rest")
    fake.data["apiome_jobs_oldest_waiting_seconds"] = _both(
        _flat({"kind": "import"}, 12.0), _flat({"kind": "export"}, 40.0)
    )
    body = _answer(fake, "key_figures", compare=True)
    cells = {row["id"]: row["cells"] for row in body["rows"]}
    assert cells["availability"]["value"] == pytest.approx(99.0)
    assert cells["requests_per_second"]["value"] == pytest.approx(200.0)
    assert cells["longest_wait"]["value"] == 40.0
    assert cells["worst_p99"]["value"] > 5000
    assert cells["availability"]["previous"] == pytest.approx(99.0)
    assert [column["id"] for column in body["columns"]] == ["figure", "value", "previous", "of", "note"]
    assert body["previous_offset"] == 3_600_000
    # Without compare there is no column for the range before.
    alone = _answer(fake, "key_figures")
    assert [column["id"] for column in alone["columns"]] == ["figure", "value", "of", "note"]
    assert "previous" not in alone["rows"][0]["cells"] and "previous_offset" not in alone


def test_peak_connections_are_the_most_held_at_once_out_of_the_most_allowed():
    fake = FakeStore()

    def held(window: TimeWindow) -> List[SeriesData]:
        points = {window.start + i * window.step: float(10 + i % 7) for i in range(window.count)}
        return [SeriesData({}, points)]

    fake.data["apiome_db_pool_connections_in_use"] = held
    fake.data["apiome_db_pool_connections_max"] = _flat({}, 40.0)
    cells = {row["id"]: row["cells"] for row in _answer(fake, "key_figures")["rows"]}
    assert cells["peak_connections"] == {"figure": "Peak connections", "value": 16.0, "of": 40.0}
    # With no limit set (0) there is nothing to be out of.
    fake.data["apiome_db_pool_connections_max"] = _flat({}, 0.0)
    assert _answer(fake, "key_figures")["rows"][4]["cells"]["of"] is None


def test_the_last_backup_is_read_from_the_manifests_and_never_fails_the_figures():
    fake = FakeStore()
    fake.data["apiome_jobs_oldest_waiting_seconds"] = _flat({"kind": "import"}, 12.0)
    read = lambda: {"age_seconds": 25_920.0, "missed_nights": 1, "days": 30}  # noqa: E731
    body = _answer(fake, "key_figures", read_backups=read)
    assert [row["id"] for row in body["rows"]] == [
        "availability",
        "requests_per_second",
        "worst_p99",
        "longest_wait",
        "peak_connections",
        "last_backup",
    ]
    assert body["rows"][5] == {
        "id": "last_backup",
        "unit": "s",
        "cells": {"figure": "Last backup", "value": 25_920.0, "note": "1 night missed in 30"},
    }

    def broken() -> Dict[str, object]:
        raise OSError("the backup directory is gone")

    for reader in (broken, lambda: {"age_seconds": None, "missed_nights": 0, "days": 30}, None):
        body = _answer(fake, "key_figures", read_backups=reader)
        assert body["status"] == "ok"
        assert body["rows"][5]["cells"] == {"figure": "Last backup", "value": None}
    # A backup alone is not a reading of the range: without metrics there is still no data.
    assert _answer(FakeStore(), "key_figures", read_backups=read)["status"] == "no_data"


def _write_backup(
    directory, day: str, kind: str = "full", size: int = 21 * 1024**3, took: Optional[float] = 660.0
) -> None:
    """A backup manifest as the backup tooling writes it, taken at 02:10 UTC on ``day``."""
    manifest = {"id": f"{kind}-{day}", "kind": kind, "createdAt": f"{day}T02:10:00Z", "sizeBytes": size}
    if took is not None:
        manifest["durationSeconds"] = took
    (directory / f"{kind}-{day}.manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _backups(directory, today: str, monkeypatch) -> Dict[str, object]:
    """The ``backups`` panel, read from ``directory`` as at 09:00 UTC on ``today``."""
    from app.backup_status import collect_backup_history

    now = datetime.fromisoformat(f"{today}T09:00:00+00:00")

    class _Clock(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ANN001, ANN206
            return now

    monkeypatch.setattr(monitor_panels, "datetime", _Clock)
    read = lambda at: collect_backup_history(None if directory is None else str(directory), now=at)  # noqa: E731
    return _answer(FakeStore(), "backups", read_backup_history=read)


def test_a_skipped_backup_shows_as_missed_the_next_day(tmp_path, monkeypatch):
    for day in ("2026-12-20", "2026-12-21", "2026-12-22"):
        _write_backup(tmp_path, day)
    # The 23rd, before that night's backup: nothing is missed, and today is not judged yet.
    body = _backups(tmp_path, "2026-12-23", monkeypatch)
    assert body["status"] == "ok" and len(body["rows"]) == 30
    assert [row["id"] for row in body["rows"][-4:]] == ["2026-12-20", "2026-12-21", "2026-12-22", "2026-12-23"]
    assert [row["cells"]["state"] for row in body["rows"][-4:]] == ["taken", "taken", "taken", "none"]
    # The backup of the 23rd was skipped: the 24th says so.
    body = _backups(tmp_path, "2026-12-24", monkeypatch)
    assert [row["cells"]["state"] for row in body["rows"][-3:]] == ["taken", "missed", "none"]
    assert body["rows"][-2]["cells"] == {
        "night": "2026-12-23",
        "state": "missed",
        "size_bytes": None,
        "duration_seconds": None,
    }


def test_a_night_has_the_size_and_the_duration_of_its_last_full_backup(tmp_path, monkeypatch):
    _write_backup(tmp_path, "2026-12-20", size=20 * 1024**3, took=600.0)
    _write_backup(tmp_path, "2026-12-21", took=None)
    # A data-record export is no backup of the night.
    _write_backup(tmp_path, "2026-12-22", kind="tenant", size=4096)
    body = _backups(tmp_path, "2026-12-23", monkeypatch)
    rows = {row["id"]: row["cells"] for row in body["rows"]}
    assert rows["2026-12-20"] == {
        "night": "2026-12-20",
        "state": "taken",
        "size_bytes": 20 * 1024**3,
        "duration_seconds": 600.0,
    }
    assert rows["2026-12-21"]["duration_seconds"] is None
    assert rows["2026-12-22"]["state"] == "missed"
    # Before the first backup there is nothing to miss.
    assert rows["2026-12-19"]["state"] == "none"
    assert [column["id"] for column in body["columns"]] == ["night", "state", "size_bytes", "duration_seconds"]
    assert "restore" not in body


def test_the_backups_panel_carries_the_last_practised_restore(tmp_path, monkeypatch):
    _write_backup(tmp_path, "2026-12-20")
    record = {"backupId": "full-2026-12-20", "practisedAt": "2026-12-21T10:00:00Z", "result": "pass"}
    (tmp_path / "full-2026-12-20.drill.json").write_text(json.dumps(record), encoding="utf-8")
    body = _backups(tmp_path, "2026-12-23", monkeypatch)
    assert body["restore"] == {
        "backup_id": "full-2026-12-20",
        "practised_at": "2026-12-21T10:00:00+00:00",
        "result": "pass",
    }


def test_the_backups_panel_says_why_it_has_nothing(tmp_path, monkeypatch):
    body = _backups(None, "2026-12-23", monkeypatch)
    assert (body["status"], body["detail"]) == ("unavailable", "No backup directory is set for this installation.")
    body = _backups(tmp_path / "gone", "2026-12-23", monkeypatch)
    assert (body["status"], body["detail"]) == ("unavailable", "The backup directory could not be read.")
    # A directory with no backup in it yet: nothing to show, and nothing wrong.
    assert _backups(tmp_path, "2026-12-23", monkeypatch)["status"] == "no_data"
    # No reader at all (a caller that builds its own context).
    assert _answer(FakeStore(), "backups")["status"] == "unavailable"

    def broken(at):  # noqa: ANN001, ANN202
        raise OSError("the disk is gone")

    body = _answer(FakeStore(), "backups", read_backup_history=broken)
    assert (body["status"], body["detail"]) == ("unavailable", "The backup directory could not be read.")


def test_the_error_budget_is_what_is_left_of_one_failure_in_a_thousand():
    fake = FakeStore()
    fake.data["apiome_http_request_duration_seconds_count"] = _both(
        _flat({"status_class": "2xx"}, 99_950.0), _flat({"status_class": "5xx"}, 50.0)
    )
    body = _answer(fake, "error_budget")
    # 50 of 100,000 failed where 100 may: half the budget is left.
    assert body["series"][0]["values"][0] == pytest.approx(50.0)
    assert body["unit"] == "pct" and "[2592000s]" in fake.asked[0]
    burn = _answer(fake, "error_budget_burn")
    assert [series["id"] for series in burn["series"]] == ["hour", "six_hours"]
    assert burn["series"][0]["values"][0] == pytest.approx(0.5)
    assert burn["unit"] == "x" and burn["limit"] == {"value": 14.4, "label": "Page someone at"}


def test_the_error_budget_is_never_under_nothing_and_full_without_a_failure():
    fake = FakeStore()
    fake.data["apiome_http_request_duration_seconds_count"] = _both(
        _flat({"status_class": "2xx"}, 900.0), _flat({"status_class": "5xx"}, 100.0)
    )
    assert _answer(fake, "error_budget")["series"][0]["values"][0] == 0.0
    assert _answer(fake, "error_budget_burn")["series"][1]["values"][0] == pytest.approx(100.0)
    fake.data["apiome_http_request_duration_seconds_count"] = _flat({"status_class": "2xx"}, 900.0, skip=range(3))
    values = _answer(fake, "error_budget")["series"][0]["values"]
    # No request, no budget to speak of: a gap, not a full budget.
    assert values[:4] == [None, None, None, 100.0]


def test_collectors_are_the_share_of_collections_each_service_answered():
    fake = FakeStore()
    fake.data["up"] = _both(_flat({"job": "rest"}, 1.0), _flat({"job": "mock"}, 0.0, skip=range(2)))
    body = _answer(fake, "collectors")
    by_id = {series["id"]: series["values"] for series in body["series"]}
    assert [series["name"] for series in body["series"]][:3] == ["UI", "Browse", "REST"]
    assert by_id["rest"][0] == 100.0 and by_id["mock"][:3] == [None, None, 0.0]
    # A service the metrics database has never collected is a gap from end to end.
    assert set(by_id["studio"]) == {None}


def test_slowest_routes_carry_their_p99_over_time_and_their_statements():
    fake = FakeStore()
    samples = []
    for upper in ("0.02", "1.28", "+Inf"):
        samples.append(Sample({"route": "/v1/slow", "le": upper}, {"0.02": 20.0}.get(upper, 100.0)))
    fake.samples["apiome_http_request_duration_seconds_bucket"] = samples
    fake.samples["apiome_http_sql_statements_total"] = [Sample({"route": "/v1/slow"}, 1_250.0)]
    fake.data["apiome_http_request_duration_seconds_bucket"] = _both(
        _flat({"route": "/v1/slow", "le": "0.02"}, 20.0, skip=range(2)),
        _flat({"route": "/v1/slow", "le": "1.28"}, 100.0, skip=range(2)),
        _flat({"route": "/v1/slow", "le": "+Inf"}, 100.0, skip=range(2)),
        _flat({"route": "/v1/other", "le": "+Inf"}, 100.0),
    )
    window = _window(6 * 3600, 120)
    row = _answer(fake, "slowest_routes", window)["rows"][0]
    assert row["cells"]["statements"] == 12.5
    # About 24 points whatever the range, ending where the range ends; a gap stays a gap.
    assert len(row["trend"]) == 23
    assert row["trend"][:2] == [None, None] and row["trend"][2] == row["cells"]["p99"]
    trend_query = [expr for expr in fake.asked if "by (route, le)" in expr and "[960s]" in expr]
    assert len(trend_query) == 1
    # A route without statements counted has none to show, not zero.
    del fake.samples["apiome_http_sql_statements_total"]
    assert _answer(fake, "slowest_routes", window)["rows"][0]["cells"]["statements"] is None


def test_slowest_routes_are_ranked_by_p99():
    fake = FakeStore()
    samples = []
    for route, slow in (("/v1/fast", 0.0), ("/v1/slow", 80.0), ("/v1/unused", None)):
        for upper in ("0.02", "1.28", "+Inf"):
            count = 0.0 if slow is None else {"0.02": 100.0 - slow, "1.28": 100.0, "+Inf": 100.0}[upper]
            samples.append(Sample({"route": route, "le": upper}, count))
    fake.samples["apiome_http_request_duration_seconds_bucket"] = samples
    fake.samples["apiome_http_request_duration_seconds_count"] = [Sample({"route": "/v1/slow"}, 4.0)]
    body = _answer(fake, "slowest_routes")
    assert [row["id"] for row in body["rows"]] == ["/v1/slow", "/v1/fast"]
    slow = body["rows"][0]["cells"]
    assert slow["requests"] == 100 and slow["errors"] == 4.0 and slow["p99"] > 1000
    assert body["rows"][1]["cells"]["errors"] == 0


def test_comparing_returns_the_period_before_at_the_same_offsets():
    fake = FakeStore()

    def lag(window: TimeWindow) -> List[SeriesData]:
        # The reading is the hour it was taken in, so the two periods differ.
        return [SeriesData({}, {t: float(t // 3600) for t in range(window.start, window.end + 1, window.step)})]

    fake.data["apiome_schedule_lag_seconds"] = lag
    window = _window(3600, 60)
    body = _answer(fake, "scheduler_lag", window, compare=True)
    series = body["series"][0]
    assert len(series["previous"]) == len(series["values"]) == window.count
    assert series["previous"][0] == series["values"][0] - 1
    assert body["previous_offset"] == 3_600_000
    assert "previous" not in _answer(fake, "scheduler_lag", window)["series"][0]


# ---------------------------------------------------------------------------------------------
# Each panel answers on its own
# ---------------------------------------------------------------------------------------------


def _stopped(*_asked: Any) -> Any:
    """A reader of a PostgreSQL that does not answer."""
    raise TimeoutError("stopped")


def test_with_the_metrics_database_stopped_each_panel_says_it_is_unavailable(monkeypatch):
    # Nothing listens on port 1: the connection is refused, as for a stopped database.
    stopped = MetricsStore("http://127.0.0.1:1", 1.0)
    monkeypatch.setattr(monitor_panel_routes, "metrics_store", lambda: stopped)
    monkeypatch.setattr(monitor_panel_routes, "_read_events", lambda since, until: [])
    monkeypatch.setattr(monitor_panel_routes, "_read_rules", _stopped)
    monkeypatch.setattr(monitor_panel_routes, "_read_record", _stopped)
    monkeypatch.setattr(settings, "backup_dir", None)
    began = time.monotonic()
    for name, panel in PANELS.items():
        response = client.get(f"{MONITOR_PREFIX}/{panel.kind}/{name}", headers=_session())
        body = response.json()
        assert response.status_code == 200, name
        if panel.source == "metrics":
            assert body["status"] == "unavailable", name
            assert body["detail"] == "The metrics database did not answer."
            assert "times" not in body and "rows" not in body
        elif panel.source == "backups":
            # Not the metrics database's: it says what it is missing itself.
            assert body["detail"] == "No backup directory is set for this installation."
        elif panel.section == "record":
            # The record is PostgreSQL's, which is stopped here too.
            assert body["status"] == "unavailable", name
        else:
            assert body["status"] == "no_data", name
    statuses = {}
    names = list(PANELS)
    for first in range(0, len(names), monitor_panel_routes.MAX_BATCH_PANELS):
        asked = names[first : first + monitor_panel_routes.MAX_BATCH_PANELS]
        response = client.get(f"{MONITOR_PREFIX}/batch", params={"panel": asked}, headers=_session())
        assert response.status_code == 200
        statuses.update({answer["panel"]: answer["status"] for answer in response.json()["panels"]})
    assert statuses.pop("timeline") == "no_data"
    assert set(statuses.values()) == {"unavailable"}
    # A refusal is not waited for once for each query.
    assert time.monotonic() - began < 10
    stopped.close()


def test_without_a_metrics_database_set_the_panels_say_so(monkeypatch):
    monkeypatch.setattr(settings, "metrics_url", None)
    reset_metrics_store_for_tests()
    monkeypatch.setattr(monitor_panel_routes, "_read_events", lambda since, until: [])
    body = client.get(f"{MONITOR_PREFIX}/series/error_rate", headers=_session()).json()
    assert body["status"] == "unavailable"
    assert body["detail"] == "No metrics database is set for this installation."


def test_one_failure_never_blanks_the_page(store):
    store.data["apiome_schedule_lag_seconds"] = _flat({}, 1.0)

    def refuse_buckets(expr: str, start: int, end: int, step: int) -> List[SeriesData]:
        if "duration_seconds_bucket" in expr:
            raise MetricsUnavailableError("too slow")
        return FakeStore.query_range(store, expr, start, end, step)

    store.query_range = refuse_buckets  # type: ignore[method-assign]
    names = ["latency_percentiles", "scheduler_lag", "no_such_panel", "timeline", "scheduler_lag"]
    response = client.get(f"{MONITOR_PREFIX}/batch", params={"panel": names}, headers=_session())
    answers = response.json()["panels"]
    assert response.status_code == 200
    # In the order asked for, each name once.
    assert [answer["panel"] for answer in answers] == [
        "latency_percentiles",
        "scheduler_lag",
        "no_such_panel",
        "timeline",
    ]
    assert [answer["status"] for answer in answers] == ["unavailable", "ok", "unavailable", "no_data"]
    assert answers[2]["detail"] == "There is no panel of this name."


def test_a_panel_that_breaks_is_unavailable_and_says_nothing_of_why():
    fake = FakeStore()

    def broken(expr: str, start: int, end: int, step: int) -> List[SeriesData]:
        raise RuntimeError("secret internals at 10.0.0.7")

    fake.query_range = broken  # type: ignore[method-assign]
    body = _answer(fake, "scheduler_lag")
    assert body["status"] == "unavailable"
    assert "10.0.0.7" not in json.dumps(body)


def test_the_timeline_is_read_from_postgresql_oldest_first():
    events = [
        {
            "id": "b",
            "occurred_at": "2027-01-15T08:01:00+00:00",
            "kind": "change",
            "service": "rest-api",
            "summary": "Export pool raised from 2 to 4",
            "version": None,
            "note": "after the incident",
        },
        {
            "id": "a",
            "occurred_at": "2027-01-15T08:00:00+00:00",
            "kind": "deploy",
            "service": "rest-api",
            "summary": "rest-api 1.994.0 deployed",
            "version": "1.994.0",
            "note": None,
        },
    ]
    asked = []

    def read(since: datetime, until: datetime):
        asked.append((since, until))
        return events

    window = _window()
    body = _answer(FakeStore(), "timeline", window, read_events=read)
    assert body["status"] == "ok"
    assert [event["id"] for event in body["events"]] == ["a", "b"]
    assert body["events"][0] == {
        "id": "a",
        "t": int(datetime(2027, 1, 15, 8, 0, tzinfo=timezone.utc).timestamp() * 1000),
        "kind": "deploy",
        "service": "rest-api",
        "summary": "rest-api 1.994.0 deployed",
        "version": "1.994.0",
        "note": None,
    }
    assert asked == [
        (datetime.fromtimestamp(window.start, tz=timezone.utc), datetime.fromtimestamp(window.end, tz=timezone.utc))
    ]


def test_with_postgresql_stopped_the_timeline_is_unavailable_and_the_charts_are_not(store, monkeypatch):
    def stopped(since, until):
        raise ConnectionError("could not connect to server")

    monkeypatch.setattr(monitor_panel_routes, "_read_events", stopped)
    store.data["apiome_schedule_lag_seconds"] = _flat({}, 1.0)
    response = client.get(
        f"{MONITOR_PREFIX}/batch", params={"panel": ["timeline", "scheduler_lag"]}, headers=_session()
    )
    timeline, lag = response.json()["panels"]
    assert (timeline["status"], timeline["detail"]) == ("unavailable", "PostgreSQL did not answer.")
    assert lag["status"] == "ok"


def _stop_postgresql(fake: FakeStore, last_reading: Optional[float]) -> None:
    """PostgreSQL cannot be reached, and gave its last reading at ``last_reading`` (epoch seconds)."""
    fake.samples["tlast_over_time"] = [] if last_reading is None else [Sample({}, last_reading)]
    fake.samples["pg_up"] = [Sample({}, 0.0)]


def test_the_database_panel_says_whether_postgresql_answers_and_since_when_not():
    fake = FakeStore()
    assert _answer(fake, "database")["status"] == "no_data"  # nothing that reads it is collected
    fake.samples["pg_up"] = [Sample({}, 1.0)]
    body = _answer(fake, "database")
    assert body["status"] == "ok"
    assert body["rows"][0]["cells"] == {"database": "PostgreSQL", "state": "ok", "last_reading": None}
    _stop_postgresql(fake, _NOW - 600)
    cells = _answer(fake, "database")["rows"][0]["cells"]
    assert cells["state"] == "unreachable"
    assert datetime.fromisoformat(cells["last_reading"]).timestamp() == _NOW - 600
    _stop_postgresql(fake, None)
    cells = _answer(fake, "database")["rows"][0]["cells"]
    assert (cells["state"], cells["last_reading"]) == ("unreachable", None)


def test_a_scheduler_that_is_gone_does_not_hide_an_outage():
    """Its last "it answers" counts for a minute, not the five the metrics database would go back."""
    for metric in ("apiome_job_queue_read_ok", "pg_up"):
        assert f"last_over_time({metric}[1m])" in monitor_panels.Q_POSTGRES_UP


def test_the_state_of_postgresql_is_asked_for_now_with_the_newest_readings():
    """Not at the end of a range, and with the seconds the metrics database leaves out of a chart."""
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(dict(request.url.params))
        return httpx.Response(200, json={"status": "success", "data": {"result": []}})

    store = MetricsStore("http://metrics:8428", 1, httpx.Client(transport=httpx.MockTransport(handler)))
    evaluate(PanelContext(store, QueryCache()), PANELS["database"], _window())
    assert asked[0]["latency_offset"] == "1s"
    assert abs(int(asked[0]["time"]) - time.time()) < 60
    store.query("up", 1)
    assert "latency_offset" not in asked[1]


_FROM_POSTGRES = [name for name, panel in PANELS.items() if panel.from_postgres]


def test_the_panels_postgresql_feeds_are_its_own_and_the_job_tables():
    drawn = {name for name, panel in PANELS.items() if panel.section == "database" and panel.kind == "series"}
    assert drawn <= set(_FROM_POSTGRES)
    assert {"jobs_waiting", "jobs_oldest_waiting", "job_run_time", "scheduler_lag", "job_lease_expiries"} <= set(
        _FROM_POSTGRES
    )
    # The worker counts these itself.
    assert not {"jobs_finished", "worker_slots_in_use"} & set(_FROM_POSTGRES)


def test_connections_stop_at_the_last_reading_before_postgresql_stopped():
    fake = FakeStore()
    # A maximum over a window still has a value for a while after the last reading.
    fake.data["apiome_pg_connections_open"] = _flat({"application_name": "apiome-rest"}, 12.0, skip=range(54, 61))
    _stop_postgresql(fake, _NOW - 10 * 60 + 20)
    body = _answer(fake, "connections_by_service", compare=True)
    assert body["status"] == "ok"
    assert body["stopped_at"] == (_NOW - 10 * 60 + 20) * 1000
    for series in body["series"]:
        # A gap in every service, the ones that held no connection included: never a zero.
        assert series["values"][50] is not None and series["values"][51:] == [None] * 10, series["id"]
        assert None not in series["previous"][:50]
    rest = next(series for series in body["series"] if series["id"] == "rest")
    assert rest["values"][:51] == [12.0] * 51


@pytest.mark.parametrize("name", _FROM_POSTGRES)
def test_a_range_after_the_stop_has_no_reading_and_says_when_it_stopped(name):
    fake = FakeStore()
    _stop_postgresql(fake, _NOW - 7200)
    body = _answer(fake, name)
    assert (body["status"], body["stopped_at"]) == ("no_data", (_NOW - 7200) * 1000)


def test_a_panel_postgresql_does_not_feed_carries_on():
    fake = FakeStore()
    fake.data["apiome_mcp_sessions_open"] = _flat({}, 3.0)
    _stop_postgresql(fake, _NOW - 600)
    body = _answer(fake, "open_streams")
    assert "stopped_at" not in body
    assert body["series"][0]["values"] == [3.0] * 61


def test_with_postgresql_answering_nothing_is_cut():
    fake = FakeStore()
    fake.samples["pg_up"] = [Sample({}, 1.0)]
    fake.data["apiome_schedule_lag_seconds"] = _flat({}, 1.0)
    body = _answer(fake, "scheduler_lag")
    assert "stopped_at" not in body and None not in body["series"][0]["values"]


def test_while_postgresql_cannot_be_reached_the_page_does_not_ask_it(store, monkeypatch):
    asked = []
    monkeypatch.setattr(monitor_panel_routes, "_read_events", lambda since, until: asked.append(since) or [])
    _stop_postgresql(store, time.time() - 600)
    response = client.get(f"{MONITOR_PREFIX}/batch", params={"panel": ["timeline", "database"]}, headers=_session())
    timeline, database = response.json()["panels"]
    assert (timeline["status"], timeline["detail"]) == ("unavailable", "PostgreSQL did not answer.")
    assert database["rows"][0]["cells"]["state"] == "unreachable"
    assert asked == []


def test_a_postgresql_that_hangs_does_not_hold_the_charts(store, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(monitor_panel_routes, "POSTGRES_WAIT_SECONDS", 0.05)
    monkeypatch.setattr(monitor_panel_routes, "_read_events", lambda since, until: release.wait(10) and [])
    store.timeout_seconds = 4.0
    store.data["apiome_schedule_lag_seconds"] = _flat({}, 1.0)
    began = time.monotonic()
    try:
        # More requests than there are threads for it.
        for _ in range(4):
            response = client.get(
                f"{MONITOR_PREFIX}/batch", params={"panel": ["timeline", "scheduler_lag"]}, headers=_session()
            )
            timeline, lag = response.json()["panels"]
            assert timeline["status"] == "unavailable"
            assert lag["status"] == "ok"
        assert time.monotonic() - began < 3
    finally:
        release.set()


def test_a_batch_names_at_most_forty_panels(store):
    names = [f"panel_{n}" for n in range(monitor_panel_routes.MAX_BATCH_PANELS + 1)]
    assert client.get(f"{MONITOR_PREFIX}/batch", params={"panel": names}, headers=_session()).status_code == 422
    assert client.get(f"{MONITOR_PREFIX}/batch", headers=_session()).status_code == 422


def test_a_panel_not_answered_in_time_is_unavailable_and_the_rest_is_answered(store, monkeypatch):
    release = threading.Event()
    store.timeout_seconds = 0.05
    store.data["apiome_schedule_lag_seconds"] = _flat({}, 1.0)

    def hang_on_sign_ins(expr: str, start: int, end: int, step: int) -> List[SeriesData]:
        if "sign_ins" in expr:
            release.wait(10)
        return FakeStore.query_range(store, expr, start, end, step)

    store.query_range = hang_on_sign_ins  # type: ignore[method-assign]
    try:
        response = client.get(
            f"{MONITOR_PREFIX}/batch", params={"panel": ["sign_ins", "scheduler_lag"]}, headers=_session()
        )
    finally:
        release.set()
    slow, lag = response.json()["panels"]
    assert (slow["status"], slow["detail"]) == ("unavailable", "The panel was not answered in time.")
    assert lag["status"] == "ok"


# ---------------------------------------------------------------------------------------------
# The short cache and the time limit
# ---------------------------------------------------------------------------------------------


def test_panels_that_read_the_same_series_ask_once(store):
    store.data["apiome_http_request_duration_seconds_bucket"] = _histogram("rest")
    store.data["up["] = _flat({"job": "rest"}, 1.0)
    names = ["latency_percentiles", "response_time_heatmap", "service_health", "key_figures"]
    response = client.get(f"{MONITOR_PREFIX}/batch", params={"panel": names, "range": "24h"}, headers=_session())
    assert [answer["status"] for answer in response.json()["panels"]] == ["ok"] * 4
    assert len([expr for expr in store.asked if "duration_seconds_bucket" in expr]) == 1
    # Asked again within the cache's time: nothing is asked.
    asked = len(store.asked)
    client.get(f"{MONITOR_PREFIX}/batch", params={"panel": names, "range": "24h"}, headers=_session())
    assert len(store.asked) == asked


def test_an_answer_is_kept_for_a_short_time_only(monkeypatch):
    cache = QueryCache()
    clock = [100.0]
    monkeypatch.setattr(monitor_panels.time, "monotonic", lambda: clock[0])
    calls = []
    load = lambda: calls.append(1) or len(calls)  # noqa: E731
    assert cache.get("k", 15, load, 1) == 1
    clock[0] += 14
    assert cache.get("k", 15, load, 1) == 1
    clock[0] += 2
    assert cache.get("k", 15, load, 1) == 2


def test_a_failure_is_not_kept():
    cache = QueryCache()

    def fail():
        raise MetricsUnavailableError("stopped")

    with pytest.raises(MetricsUnavailableError):
        cache.get("k", 60, fail, 1)
    assert cache.get("k", 60, lambda: "back", 1) == "back"


def test_callers_at_the_same_moment_share_one_query():
    cache = QueryCache()
    started, release = threading.Event(), threading.Event()
    calls = []

    def slow():
        calls.append(1)
        started.set()
        release.wait(5)
        return "answer"

    results: List[str] = []
    first = threading.Thread(target=lambda: results.append(cache.get("k", 60, slow, 5)))
    first.start()
    assert started.wait(5)
    second = threading.Thread(target=lambda: results.append(cache.get("k", 60, slow, 5)))
    second.start()
    time.sleep(0.05)
    release.set()
    first.join(5)
    second.join(5)
    assert results == ["answer", "answer"] and calls == [1]


def test_the_cache_holds_a_bounded_number_of_answers():
    cache = QueryCache(max_entries=3)
    for key in range(5):
        cache.get(key, 60, lambda key=key: key, 1)
    assert len(cache._entries) == 3


@pytest.mark.parametrize("step, seconds", [(15, 15), (120, 15), (300, 30), (3600, 300), (10800, 300)])
def test_the_cache_time_follows_the_step(step, seconds):
    assert cache_seconds(step) == seconds


def test_each_query_has_a_time_limit_on_both_sides():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(request.url.params)
        raise httpx.ReadTimeout("too slow", request=request)

    metrics = MetricsStore("http://metrics.test/", 2.5, client=httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(MetricsUnavailableError):
        metrics.query_range("up", 0, 60, 15)
    assert seen["timeout"] == "2.5s"
    assert (seen["start"], seen["end"], seen["step"]) == ("0", "60", "15")


def test_an_error_from_the_metrics_database_is_unavailable():
    answers = iter(
        [
            httpx.Response(422, json={"status": "error", "error": "bad query"}),
            httpx.Response(200, json={"status": "error", "error": "timeout"}),
            httpx.Response(200, text="not json"),
            httpx.Response(
                200, json={"status": "success", "data": {"result": [{"metric": {"job": "rest"}, "value": [1, "3"]}]}}
            ),
        ]
    )
    metrics = MetricsStore(
        "http://metrics.test", 1.0, client=httpx.Client(transport=httpx.MockTransport(lambda request: next(answers)))
    )
    for _ in range(3):
        with pytest.raises(MetricsUnavailableError):
            metrics.query("up", 1)
    assert metrics.query("up", 1) == [Sample({"job": "rest"}, 3.0)]


def test_queries_to_the_metrics_database_are_not_logged_one_by_one(caplog):
    import logging

    answer = {"status": "success", "data": {"result": []}}
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=answer))
    metrics = MetricsStore("http://metrics.test", 1.0, client=httpx.Client(transport=transport))
    with caplog.at_level(logging.INFO, logger="httpx"):
        metrics.query("up", 1)
        httpx.Client(transport=transport).get("http://elsewhere.test/")
    lines = [record.getMessage() for record in caplog.records if record.name == "httpx"]
    assert len(lines) == 1 and "elsewhere.test" in lines[0]
    metrics.close()


def test_a_refused_connection_is_not_tried_again_at_once():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        raise httpx.ConnectError("refused", request=request)

    metrics = MetricsStore("http://metrics.test", 1.0, client=httpx.Client(transport=httpx.MockTransport(handler)))
    for _ in range(5):
        with pytest.raises(MetricsUnavailableError):
            metrics.query("up", 1)
    assert calls == [1]


# ---------------------------------------------------------------------------------------------
# Database, Machines and storage, and the proxy (OPS-1.4, #8175)
# ---------------------------------------------------------------------------------------------


def _series_of(answer: dict) -> Dict[str, dict]:
    return {series["id"]: series for series in answer["series"]}


def test_every_panel_of_database_and_machines_is_there():
    sections: Dict[str, set] = {}
    for name, panel in PANELS.items():
        sections.setdefault(panel.section, set()).add(name)
    assert sections["database"] == {
        "connections_by_service",
        "statement_time",
        "lock_waits",
        "cache_hit_ratio",
        "longest_transaction",
        "write_ahead_log",
        "dead_rows",
        "table_sizes",
        "transactions",
        "checkpoints",
        "temporary_files",
        "rows_read",
        "top_statements",
    }
    assert sections["machines"] == {
        "container_cpu",
        "container_memory",
        "disk_used",
        "proxy_network",
        "event_loop_delay",
        "rest_threads_busy",
        "held_back",
        "time_waiting",
        "disk_response_time",
        "containers",
    }
    assert sections["product"] == {
        "imports_by_outcome",
        "mcp_questions",
        "product_figures",
        "projects_by_format",
        "active_workspaces",
        "quality_scores",
        "versions_imported",
        "sign_up_steps",
        "free_plan_use",
    }
    assert sections["adoption"] == {"adoption_figures"}
    assert sections["retention"] == {
        "retention_by_first_import",
        "retention_after_first_import",
        "workspaces_by_last_active",
        "workspaces_gained_and_quiet",
    }
    assert sections["depth"] == {
        "versions_imported_per_week",
        "versions_per_project",
        "active_workspaces_did",
        "mcp_questions_per_workspace",
    }
    assert sections["growth"] == {"sign_ups_per_week", "time_to_first_value"}
    assert sections["safety"] == {"certificates", "backups", "proxy_refusals", "sign_ins", "alerts_firing"}
    assert sections["record"] == {"track_record", "days_on_target", "deploys_per_week", "incidents"}
    assert sections["outside"] == {
        "outside_reachable",
        "outside_first_byte_steps",
        "browser_page_load",
        "browser_click_delay",
    }


def test_connections_are_told_by_service_against_the_configured_limit():
    fake = FakeStore()
    fake.data["apiome_pg_connections_open"] = _both(
        _flat({"application_name": "apiome-rest"}, 9),
        _flat({"application_name": "apiome-worker"}, 4, skip=range(5, 9)),
        _flat({"application_name": "apiome-mcp-catalog"}, 3),
        _flat({"application_name": "apiome-mcp-agent"}, 2),
        _flat({"application_name": "apiome-metrics"}, 1),
        _flat({"application_name": "other"}, 2),
    )
    fake.data["apiome_pg_settings_max_connections"] = _flat({}, 250)
    answer = _answer(fake, "connections_by_service")
    assert answer["limit"] == {"value": 250, "label": "max_connections"}
    series = _series_of(answer)
    assert [s["name"] for s in answer["series"]] == [
        "REST", "Worker", "Scheduler", "MCP", "Mock", "UI", "Browse", "Other",
    ]  # fmt: skip
    assert series["mcp"]["values"][0] == 5  # both of its pools
    assert series["other"]["values"][0] == 3
    # A service with no connection open holds none; that is a zero, since PostgreSQL was read.
    assert series["worker"]["values"][6] == 0
    assert series["browse"]["values"][0] == 0


def test_a_configured_limit_that_was_not_read_draws_no_line():
    fake = FakeStore()
    fake.data["apiome_pg_connections_open"] = _flat({"application_name": "apiome-rest"}, 9)
    answer = _answer(fake, "connections_by_service")
    assert answer["status"] == "ok"
    assert "limit" not in answer


def test_connections_are_a_gap_when_postgresql_was_not_read():
    fake = FakeStore()
    fake.data["apiome_pg_connections_open"] = _flat({"application_name": "apiome-rest"}, 9, skip=range(3, 6))
    series = _series_of(_answer(fake, "connections_by_service"))
    assert series["rest"]["values"][2:7] == [9, None, None, None, 9]
    assert series["ui"]["values"][2:7] == [0, None, None, None, 0]


def test_statements_are_told_by_id_and_shown_by_their_short_name():
    fake = FakeStore()
    fake.data["apiome_pg_statements_seconds_total"] = _both(
        _flat({"queryid": "11", "name": "SELECT versions"}, 20),
        _flat({"queryid": "-7", "name": "SELECT versions"}, 90),
    )
    answer = _answer(fake, "statement_time")
    assert [(s["id"], s["name"]) for s in answer["series"]] == [("-7", "SELECT versions"), ("11", "SELECT versions")]


def test_the_largest_tables_are_named_and_the_rest_add_up():
    fake = FakeStore()
    fake.data["apiome_pg_table_size_bytes"] = _both(
        *(_flat({"table_name": f"table_{n}"}, 20 - n) for n in range(10)), _flat({"table_name": "other"}, 5)
    )
    answer = _answer(fake, "table_sizes")
    assert [s["id"] for s in answer["series"]] == [f"table_{n}" for n in range(7)] + ["other"]
    assert _series_of(answer)["other"]["values"][0] == 5 + 13 + 12 + 11


def _containers(fake: FakeStore, used: str, limits: Dict[str, Callable], machine: str, size: float) -> None:
    fake.data[used] = _both(
        _flat({"project": "apiome", "service": "rest"}, 2), _flat({"project": "apiome", "service": "cadvisor"}, 1)
    )
    fake.data.update(limits)
    fake.data[machine] = _flat({}, size)


def test_a_container_without_a_limit_shows_its_use_of_the_machine_and_says_so():
    fake = FakeStore()
    limit = _flat({"project": "apiome", "service": "cadvisor"}, 4)  # no quota, no series
    _containers(fake, "container_cpu_usage", {"container_spec_cpu_quota": limit}, "machine_cpu_cores", 8)
    series = _series_of(_answer(fake, "container_cpu"))
    assert (series["rest"]["name"], series["rest"]["values"][0]) == ("rest (of the machine)", 25)
    assert (series["cadvisor"]["name"], series["cadvisor"]["values"][0]) == ("cadvisor", 25)

    fake = FakeStore()
    limits = _both(
        _flat({"project": "apiome", "service": "rest"}, 0),  # cAdvisor's "no limit"
        _flat({"project": "apiome", "service": "cadvisor"}, 2),
    )
    _containers(fake, "container_memory_working_set", {"container_spec_memory": limits}, "machine_memory_bytes", 16)
    series = _series_of(_answer(fake, "container_memory"))
    assert (series["rest"]["name"], series["rest"]["values"][0]) == ("rest (of the machine)", 12.5)
    assert (series["cadvisor"]["name"], series["cadvisor"]["values"][0]) == ("cadvisor", 50)


def test_two_projects_with_a_service_of_one_name_are_told_apart():
    fake = FakeStore()
    fake.data["container_cpu_usage"] = _both(
        _flat({"project": "apiome", "service": "rest"}, 2), _flat({"project": "broker", "service": "rest"}, 1)
    )
    fake.data["machine_cpu_cores"] = _flat({}, 4)
    assert [s["name"] for s in _answer(fake, "container_cpu")["series"]] == [
        "apiome/rest (of the machine)",
        "broker/rest (of the machine)",
    ]


# ----- why the database or a container is slow (OPS-1.13, #8186)


@pytest.mark.parametrize(
    "name, unit, series",
    [
        (
            "transactions",
            "perSec",
            {
                "committed": "apiome_pg_transactions_committed_total",
                "rolled_back": "apiome_pg_transactions_rolled_back_total",
            },
        ),
        (
            "checkpoints",
            "n",
            {"scheduled": "apiome_pg_checkpoints_scheduled_total", "forced": "apiome_pg_checkpoints_forced_total"},
        ),
        ("temporary_files", "mbs", {"spilled": "apiome_pg_temp_files_written_bytes_total"}),
        (
            "rows_read",
            "perSec",
            {"index": "apiome_pg_rows_read_by_index_total", "scan": "apiome_pg_rows_read_by_scan_total"},
        ),
        (
            "time_waiting",
            "pct",
            {
                "processor": "node_pressure_cpu_waiting",
                "memory": "node_pressure_memory_waiting",
                "disk": "node_pressure_io_waiting",
            },
        ),
        (
            "disk_response_time",
            "ms",
            {"read": "node_disk_reads_completed_total", "write": "node_disk_writes_completed_total"},
        ),
    ],
)
def test_each_line_is_its_own_metric(name, unit, series):
    fake = FakeStore()
    for value, metric in enumerate(series.values(), start=3):
        fake.data[metric] = _flat({}, float(value), skip=range(4, 6))
    answer = _answer(fake, name)
    assert answer["unit"] == unit
    assert [s["id"] for s in answer["series"]] == list(series)
    for value, drawn in enumerate(answer["series"], start=3):
        assert drawn["values"][3:7] == [value, None, None, value]


def test_checkpoints_are_counted_over_an_hour_or_a_whole_step():
    for step, window in ((15, "3600s"), (10800, "10800s")):
        fake = FakeStore()
        _answer(fake, "checkpoints", _window(step * 10, step))
        assert len([expr for expr in fake.asked if "apiome_pg_checkpoints_" in expr and f"[{window}]" in expr]) == 2


def _statement_samples(*rows: tuple) -> Dict[str, List[Sample]]:
    """What the metrics database answers for statements: ``(queryid, name, calls, seconds)`` each."""
    return {
        "apiome_pg_settings_max_connections": [Sample({}, 1800.0)],
        "apiome_pg_statements_calls_total": [Sample({"queryid": q, "name": n}, c) for q, n, c, _ in rows],
        "apiome_pg_statements_seconds_total": [Sample({"queryid": q, "name": n}, s) for q, n, _, s in rows],
    }


def test_statements_have_their_calls_mean_time_and_share():
    fake = FakeStore()
    fake.samples = _statement_samples(
        ("11", "SELECT versions", 18_000.0, 90.0), ("-7", "UPDATE job", 900.0, 270.0), ("5", "SELECT users", 0.0, 0.0)
    )
    fake.data["apiome_pg_statements_seconds_total"] = _flat({"queryid": "-7", "name": "UPDATE job"}, 150.0)
    answer = _answer(fake, "top_statements")
    assert [row["id"] for row in answer["rows"]] == ["-7", "11"]  # the third took nothing in this range
    # PostgreSQL was read for half of the hour: the calls of a second are of that half.
    assert answer["rows"][0]["cells"] == {
        "statement": "UPDATE job",
        "calls_per_second": 0.5,
        "mean": 300.0,
        "share": 75.0,
        "time": 150.0,
    }
    assert answer["rows"][1]["cells"] == {
        "statement": "SELECT versions",
        "calls_per_second": 10.0,
        "mean": 5.0,
        "share": 25.0,
        "time": 50.0,
    }
    assert set(answer["rows"][0]["trend"]) == {150.0}
    assert set(answer["rows"][1]["trend"]) == {None}
    assert "time_previous" not in {column["id"] for column in answer["columns"]}


def test_statements_compare_with_the_range_before():
    fake = FakeStore()
    fake.samples = _statement_samples(("11", "SELECT versions", 18_000.0, 90.0))
    answer = _answer(fake, "top_statements", compare=True)
    assert answer["rows"][0]["cells"]["time_previous"] == 50.0
    assert "time_previous" in {column["id"] for column in answer["columns"]}


def test_ten_statements_are_listed_and_the_share_is_of_them_all():
    fake = FakeStore()
    fake.samples = _statement_samples(*((str(n), f"SELECT t{n}", 10.0, 5.0) for n in range(20)))
    rows = _answer(fake, "top_statements")["rows"]
    assert len(rows) == 10
    assert {row["cells"]["share"] for row in rows} == {5.0}


def test_statements_without_a_reading_of_postgresql_are_no_data():
    assert _answer(FakeStore(), "top_statements")["status"] == "no_data"


def _machine(**containers: dict) -> FakeStore:
    """The readings of some containers: ``started`` and ``read`` in seconds before now, and what else is given."""
    fake = FakeStore()
    samples: Dict[str, List[Sample]] = {
        "changes_prometheus(container_start": [],
        "tlast_over_time(container_start": [],
        "last_over_time(container_start": [],
        "container_oom_events_total": [],
        "apiome_build_info": [],
    }
    for name, given in containers.items():
        service = name.replace("_", "-")
        labels = {"project": "apiome", "service": service}
        versioned = {**labels, **({"version": given["image"]} if "image" in given else {})}
        samples["last_over_time(container_start"].append(Sample(versioned, _NOW - given["started"]))
        samples["tlast_over_time(container_start"].append(Sample(versioned, _NOW - given.get("read", 0)))
        samples["changes_prometheus(container_start"].append(Sample(labels, given.get("restarts", 0)))
        samples["container_oom_events_total"].append(Sample(labels, given.get("kills", 0)))
        for version, ago in given.get("says", ()):
            samples["apiome_build_info"].append(Sample({"job": service, "version": version}, _NOW - ago))
    fake.samples = samples
    fake.data["container_cpu_cfs_throttled"] = _flat({"project": "apiome", "service": "cadvisor"}, 7.5)
    fake.data["container_cpu_usage"] = _both(
        *(_flat({"project": "apiome", "service": name.replace("_", "-")}, 2.0) for name in containers)
    )
    fake.data["container_memory_working_set"] = _flat({"project": "apiome", "service": "cadvisor"}, 4.0)
    fake.data["machine_cpu_cores"] = _flat({}, 8.0)
    fake.data["machine_memory_bytes"] = _flat({}, 16.0)
    return fake


def _cells(fake: FakeStore) -> Dict[str, dict]:
    return {row["id"]: row["cells"] for row in _answer(fake, "containers")["rows"]}


def test_a_container_has_its_version_time_up_restarts_and_kills():
    cells = _cells(
        _machine(
            cadvisor={"started": 86_400, "image": "0.61.1"},
            apiome_worker={"started": 600, "restarts": 2, "kills": 1, "says": [("1.9.0", 7000), ("1.10.0", 5)]},
        )
    )
    assert cells["cadvisor"] == {
        "container": "cadvisor",
        "version": "0.61.1",
        "up": 86_400,
        "restarts": 0,
        "oom_kills": 0,
        "processor": 25,
        "memory": 25,
        "held_back": 7.5,
    }
    worker = cells["apiome-worker"]
    assert (worker["version"], worker["up"], worker["restarts"], worker["oom_kills"]) == ("1.10.0", 600, 2, 1)
    # No limit: it is never held back, which is not the same as 0.
    assert worker["held_back"] is None


def test_a_container_that_is_gone_is_not_listed_and_one_starting_again_is():
    cells = _cells(
        _machine(
            caddy={"started": 9000},
            mock={"started": 9000, "read": 400},
            mcp={"started": 9000, "read": 60},
        )
    )
    assert set(cells) == {"caddy", "mcp"}
    assert cells["mcp"]["up"] == 8940


def test_an_upgraded_container_is_listed_once_with_its_new_version():
    fake = _machine(caddy={"started": 30, "image": "2.9"})
    old = {"project": "apiome", "service": "caddy", "version": "2.8"}
    fake.samples["last_over_time(container_start"].append(Sample(old, _NOW - 9000))
    fake.samples["tlast_over_time(container_start"].append(Sample(old, _NOW - 45))
    cells = _cells(fake)
    assert (cells["caddy"]["version"], cells["caddy"]["up"]) == ("2.9", 30)


def test_containers_outlive_a_stop_of_their_collector():
    for query in (monitor_panels.Q_CONTAINER_STARTED, monitor_panels.Q_CONTAINER_LAST_READ):
        assert "container_start_time_seconds[1d]" in query


def test_containers_without_a_reading_are_no_data():
    assert _answer(FakeStore(), "containers")["status"] == "no_data"


def test_only_a_container_with_a_limit_is_held_back():
    fake = _machine(caddy={"started": 1}, cadvisor={"started": 1})
    answer = _answer(fake, "held_back")
    assert [(s["id"], s["values"][0]) for s in answer["series"]] == [("cadvisor", 7.5)]


def test_the_proxys_own_404_is_told_from_a_services():
    fake = FakeStore()
    fake.data["caddy_http_request_duration"] = _both(
        _flat({"code": "200"}, 600), _flat({"code": "404"}, 12), _flat({"code": "429"}, 3)
    )
    fake.data["caddy_http_response_duration"] = _both(_flat({"code": "200"}, 600), _flat({"code": "404"}, 10))
    series = _series_of(_answer(fake, "proxy_refusals"))
    assert [series[code]["values"][0] for code in ("404", "413", "429")] == [2, 0, 3]


def test_a_proxy_that_was_not_read_is_a_gap_and_a_quiet_one_is_zero():
    fake = FakeStore()
    fake.data["caddy_http_request_duration"] = _flat({"code": "200"}, 600, skip=range(2, 4))
    answer = _answer(fake, "proxy_refusals")
    assert answer["status"] == "ok"
    assert all(series["values"][1:5] == [0, None, None, 0] for series in answer["series"])


def test_certificates_are_listed_soonest_to_end_first():
    fake = FakeStore()
    fake.samples["apiome_certificate_expiry"] = [
        Sample(labels={"hostname": "api.example.com"}, value=61.0),
        Sample(labels={"hostname": "docs.customer.example"}, value=-1.5),
        Sample(labels={"hostname": "mcp.example.com"}, value=18.25),
    ]
    answer = _answer(fake, "certificates")
    assert [(row["id"], row["cells"]["days_left"]) for row in answer["rows"]] == [
        ("docs.customer.example", -1.5),
        ("mcp.example.com", 18.25),
        ("api.example.com", 61.0),
    ]


@pytest.mark.parametrize("range_name", ["1h", "30d"])
def test_certificates_outlive_a_stop_of_their_collector(range_name):
    """The last reading of a day counts on every range, so a collector that restarts does not empty the table."""
    fake = FakeStore()
    _answer(fake, "certificates", resolve_window(range_name=range_name))
    assert any("apiome_certificate_expiry_timestamp_seconds[1d]" in expr for expr in fake.asked)


# ---------------------------------------------------------------------------------------------
# Jobs: limits from the settings, a stopped worker, failures by format and stage (OPS-1.9, #8180)
# ---------------------------------------------------------------------------------------------

_CONFIGURED_LINES = [
    ("jobs_oldest_waiting", "job_alert_queue_age_seconds", "apiome_jobs_oldest_waiting_seconds", "Alert"),
    ("scheduler_lag", "job_alert_scheduler_lag_seconds", "apiome_schedule_lag_seconds", "Alert"),
    (
        "longest_transaction",
        "monitor_long_transaction_seconds",
        "apiome_pg_sessions_longest_transaction_seconds",
        "Warn",
    ),
]


@pytest.mark.parametrize("name,setting,metric,label", _CONFIGURED_LINES)
def test_a_limit_line_is_the_configured_value(monkeypatch, name, setting, metric, label):
    fake = FakeStore()
    fake.data[metric] = _flat({"kind": "export.run"}, 12.0)
    monkeypatch.setattr(settings, setting, 75)
    assert _answer(fake, name)["limit"] == {"value": 75.0, "label": label}
    listed = {panel["id"]: panel for panel in monitor_panels.catalogue()}
    assert listed[name]["limit"] == {"value": 75.0, "label": label}


@pytest.mark.parametrize("name,setting,metric,label", _CONFIGURED_LINES)
def test_a_limit_set_to_zero_draws_no_line(monkeypatch, name, setting, metric, label):
    fake = FakeStore()
    fake.data[metric] = _flat({"kind": "export.run"}, 12.0)
    monkeypatch.setattr(settings, setting, 0)
    answer = _answer(fake, name)
    assert answer["status"] == "ok"
    assert "limit" not in answer
    assert "limit" not in {panel["id"]: panel for panel in monitor_panels.catalogue()}[name]


@pytest.mark.parametrize(
    "name, metric, label, values",
    [
        ("requests_by_client", "apiome_http_client_requests_total", "client", ["web", "mcp", "api_key", "ci", "cli"]),
        ("imports_by_outcome", "apiome_imports_total", "outcome", ["imported", "imported_with_warnings", "failed"]),
        ("webhook_deliveries", "apiome_webhook_deliveries_total", "outcome", ["delivered", "retried", "gave_up"]),
        ("event_loop_delay", "apiome_event_loop_delay_seconds_bucket", "job", ["studio", "browse", "mcp", "mock"]),
    ],
)
def test_a_closed_set_is_drawn_band_by_band_and_other_is_not(name, metric, label, values):
    fake = FakeStore()
    fake.data[metric] = _both(*(_flat({label: value}, 2.0) for value in [*values, "other"]))
    answer = _answer(fake, name)
    assert answer["status"] == "ok"
    assert [series["id"] for series in answer["series"]] == values
    assert all(set(series["values"]) == {2.0} for series in answer["series"])


def test_questions_over_mcp_are_told_by_tool():
    fake = FakeStore()
    fake.data["apiome_mcp_questions_total"] = _both(
        _flat({"tool": "spec.search"}, 9.0), _flat({"tool": "spec.describe"}, 4.0)
    )
    assert {series["id"] for series in _answer(fake, "mcp_questions")["series"]} == {"spec.search", "spec.describe"}


def test_request_threads_are_a_share_of_the_most_over_every_replica():
    fake = FakeStore()
    fake.data["apiome_request_threads_busy"] = _flat({}, 22.0)
    answer = _answer(fake, "rest_threads_busy")
    assert answer["unit"] == "pct" and answer["series"][0]["values"][0] == 22.0
    (asked,) = fake.asked
    assert "apiome_request_threads_max" in asked


@pytest.mark.parametrize("step, window", [(15, "3600s"), (3600, "3600s"), (10800, "10800s")])
def test_a_count_per_hour_looks_back_an_hour_or_a_whole_step(step, window):
    for name in ("imports_by_outcome", "job_lease_expiries"):
        fake = FakeStore()
        _answer(fake, name, _window(step * 10, step))
        assert f"[{window}]" in fake.asked[0]
        assert "$" not in fake.asked[0]


def test_worker_slots_read_only_the_workers_that_answered_last():
    """A stopped worker keeps its last readings in the window: `up` leaves it out at once."""
    fake = FakeStore()
    fake.data["apiome_job_pool_slots"] = _flat({"pool": "default"}, 50.0)
    answer = _answer(fake, "worker_slots_in_use", _window(3600, 15))
    assert answer["series"][0]["id"] == "default"
    (asked,) = fake.asked
    assert asked.count("and on (job, instance) (last_over_time(up[60s]) == 1)") == 2


def _stage_failure(fmt: str, stage: str, count: float) -> Sample:
    return Sample(labels={"format": fmt, "stage": stage}, value=count)


def test_failures_are_told_by_format_and_step():
    fake = FakeStore()
    fake.samples["apiome_import_export_stage_failures_total"] = [
        _stage_failure("raml", "parse", 3.2),
        _stage_failure("openapi", "intake", 4.0),
        _stage_failure("openapi", "remote-refs", 2.0),
        _stage_failure("openapi", "packaging", 1.0),
    ]
    answer = _answer(fake, "failures_by_stage")
    assert answer["status"] == "ok"
    assert [column["id"] for column in answer["columns"]] == [
        "format", "fetch", "parse", "convert", "validate", "write", "deliver",
    ]  # fmt: skip
    first, second = [row["cells"] for row in answer["rows"]]
    assert first["format"] == "OpenAPI / Swagger"
    assert (first["fetch"], first["parse"], first["deliver"]) == (6, 0, 1)
    assert (second["format"], second["parse"]) == ("RAML", 3)


def test_a_failure_at_a_stage_nobody_recorded_has_a_column_of_its_own():
    fake = FakeStore()
    fake.samples["apiome_import_export_stage_failures_total"] = [_stage_failure("openapi", "other", 2.0)]
    answer = _answer(fake, "failures_by_stage")
    assert answer["columns"][-1]["name"] == "Not known"
    assert answer["rows"][0]["cells"]["unknown"] == 2


def test_the_formats_with_the_fewest_failures_count_together():
    fake = FakeStore()
    fake.samples["apiome_import_export_stage_failures_total"] = [
        _stage_failure(f"format-{n:02d}", "parse", 40.0 - n) for n in range(14)
    ] + [_stage_failure("other", "parse", 100.0)]
    rows = _answer(fake, "failures_by_stage")["rows"]
    assert len(rows) == monitor_panels.MAX_FAILURE_FORMATS + 1
    assert rows[-1]["cells"]["format"] == "Other"
    assert rows[-1]["cells"]["parse"] == 100 + 28 + 27


def test_no_failure_is_an_answer_and_nobody_asked_is_no_data():
    fake = FakeStore()
    fake.samples["up{"] = [Sample(labels={}, value=1.0)]
    answer = _answer(fake, "failures_by_stage")
    assert (answer["status"], answer["rows"]) == ("ok", [])
    fake.samples["up{"] = [Sample(labels={}, value=0.0)]
    assert _answer(fake, "failures_by_stage")["status"] == "no_data"


def test_every_stage_of_the_pipelines_has_a_step():
    from app.import_export_metrics import EXPORT_STAGES, IMPORT_STAGES, IMPORT_WORKER_STAGES

    told = [stage for stages in monitor_panels.FAILURE_STAGES.values() for stage in stages]
    assert len(told) == len(set(told))
    assert set(told) == IMPORT_STAGES | IMPORT_WORKER_STAGES | EXPORT_STAGES
    columns = {key for key, _, _ in PANELS["failures_by_stage"].columns}
    assert set(monitor_panels.FAILURE_STAGES) == columns - {"format", "unknown"}


def test_a_band_that_came_later_does_not_take_the_stack_away():
    """A stack with a gap in one band is a gap as a whole: a new job type or statement must not be one."""
    came_later, nothing_read = range(0, 30), range(50, 55)
    fake = FakeStore()
    fake.data["apiome_jobs_waiting"] = _both(
        _flat({"kind": "export.run"}, 4.0, skip=nothing_read),
        _flat({"kind": "sweep.new"}, 1.0, skip=range(0, 55)),
    )
    fake.data["apiome_pg_statements_seconds_total"] = _both(
        _flat({"queryid": "1", "name": "SELECT versions"}, 9.0, skip=nothing_read),
        _flat({"queryid": "2", "name": "INSERT job"}, 2.0, skip=range(0, 55)),
    )
    fake.data["apiome_pg_table_size_bytes"] = _both(
        _flat({"table_name": "versions"}, 9e9, skip=nothing_read),
        _flat({"table_name": "new_table"}, 2e9, skip=range(0, 55)),
    )
    for name, late in (
        ("jobs_waiting", "sweep.new"),
        ("statement_time", "2"),
        ("table_sizes", "new_table"),
        ("table_sizes", "other"),
    ):
        values = _series_of(_answer(fake, name))[late]["values"]
        assert [values[i] for i in came_later] == [0.0] * 30
        assert [values[i] for i in nothing_read] == [None] * 5, "nothing was read: still a gap"


# ---------------------------------------------------------------------------------------------
# Alert rules, and the record of incidents (OPS-1.17, #8190)
# ---------------------------------------------------------------------------------------------


@pytest.fixture
def at_now(monkeypatch) -> None:
    """The clock the alert rules' newest minute is taken from, at the windows' end."""
    monkeypatch.setattr(monitor_panels.time, "time", lambda: _NOW)


def _worker_down(minutes: range) -> FakeStore:
    """A store in which no worker answered in ``minutes``, counted from the window's first one."""
    fake = FakeStore()
    first = _window().start

    def make(window: TimeWindow) -> List[SeriesData]:
        times = range(window.start, window.end + 1, window.step)
        return [SeriesData(labels={}, points={t: 0.0 if (t - first) // 60 in minutes else 1.0 for t in times})]

    fake.data[ops_rules.Q_RULE_WORKER_UP] = make
    return fake


def test_a_firing_rule_shows_for_the_right_minutes_without_postgresql(at_now):
    answer = _answer(_worker_down(range(10, 25)), "alerts_firing", read_rules=_stopped)
    assert answer["status"] == "ok" and answer["unit"] == "level"
    assert [s["id"] for s in answer["series"]] == [rule.id for rule in ops_rules.RULES]
    worker = _series_of(answer)["no_worker"]
    assert worker["name"] == "No worker answering"
    # Two minutes of warning, then firing until a worker answers again.
    assert worker["values"][8:27] == [0, 0, 1, 1] + [2] * 13 + [0, 0]
    assert set(_series_of(answer)["slow_requests"]["values"]) == {None}


def test_recorded_minutes_come_from_postgresql_and_the_rest_from_the_metrics_database(at_now):
    start = _window().start // 60 * 60
    asked: List[Any] = []

    def recorded(since: Any) -> Dict[str, Any]:
        asked.append(since)
        fired = ops_rules.Period("no_worker", ops_rules.OFF_TARGET, start + 600, start + 720, None)
        return {"from": start - 86400, "until": start + 20 * 60, "periods": [fired]}

    # The metrics database would say the worker was down from minute 0: those are recorded already.
    fake = _worker_down(range(0, 25))
    values = _series_of(_answer(fake, "alerts_firing", read_rules=recorded))["no_worker"]["values"]
    assert values[8:27] == [0, 0, 1, 1] + [2] * 13 + [0, 0]
    assert asked[0].timestamp() == _window().start


def test_a_record_more_than_a_day_behind_keeps_its_history_and_shows_a_gap(at_now):
    """The worker stopped recording 30 hours ago: the record, a gap of six hours, then the last day."""
    hour, now = 3600, int(_NOW)
    window = _window(7 * 86400, 1800)

    def recorded(_since: Any) -> Dict[str, Any]:
        off, unread = ops_rules.OFF_TARGET, ops_rules.NOT_READ
        fired = now - 72 * hour
        periods = [
            ops_rules.Period("no_worker", off, fired, fired + 120, fired + 2 * hour),
            ops_rules.Period("no_worker", off, now - 31 * hour, now - 31 * hour + 120, None),
            ops_rules.Period("slow_requests", unread, now - 40 * hour, None, None),
        ]
        return {"from": now - 30 * 86400, "until": now - 30 * hour, "periods": periods}

    series = _series_of(_answer(_worker_down(range(0)), "alerts_firing", window, read_rules=recorded))

    def strip(rule: str) -> Dict[float, Any]:
        """Its level by the hours before now."""
        values = series[rule]["values"]
        return {(now - window.start - i * window.step) / hour: value for i, value in enumerate(values)}

    worker = strip("no_worker")
    assert [worker[h] for h in (100, 73, 71, 70.5, 69)] == [0, 0, 2, 2, 0], "what was recorded is kept"
    assert [worker[h] for h in (30.5, 30)] == [2, 2], "off target up to the last minute recorded"
    assert {worker[h / 2] for h in range(49, 60)} == {None}, "nobody recorded these"
    assert {worker[h / 2] for h in range(0, 48)} == {0}
    # Not read before, in and after the gap: one gap, without a quiet step where the parts meet.
    slow = strip("slow_requests")
    assert slow[41] == 0 and {slow[h / 2] for h in range(0, 80)} == {None}


_RECORD = {
    "figures": {
        "time_on_target": 99.9662,
        "minutes_off": 44,
        "incidents": 1,
        "noticed_after": 180,
        "back_after": None,
        "deploys": 26,
        "deploys_a_week": 2.02,
        "deploys_needing_fix": 1,
        "needing_fix_share": 3.8,
    },
    "days": [{"day": "2027-01-02", "state": "off_target", "minutes_off": 44, "incidents": 1, "longest": 44}],
    "weeks": [{"week": "2026-12-28", "deploys": 2, "needed_fix": 1}],
    "incidents": [
        {
            "id": "00000000-0000-4000-8000-0000000000a1",
            "started_at": "2027-01-02T10:00:00+00:00",
            "noticed_at": "2027-01-02T10:03:00+00:00",
            "ended_at": None,
            "rules": [{"id": "no_worker", "name": "No worker answering"}, {"id": "x", "name": "Scheduler lag"}],
            "saw": "Imports stood still",
            "cause": None,
            "changed": None,
            "lines_updated_at": "2027-01-02T11:00:00+00:00",
        }
    ],
}


def test_the_record_shows_figures_days_weeks_and_incidents_with_their_lines():
    reads: List[int] = []

    def read() -> Dict[str, Any]:
        reads.append(1)
        return _RECORD

    ctx = PanelContext(FakeStore(), QueryCache(), read_record=read)  # type: ignore[arg-type]
    names = ("track_record", "days_on_target", "deploys_per_week", "incidents")
    answers = {name: evaluate(ctx, PANELS[name], _window(), False) for name in names}
    assert {answer["status"] for answer in answers.values()} == {"ok"}
    assert len(reads) == 1, "four panels, read once"

    figures = {row["id"]: row["cells"] for row in answers["track_record"]["rows"]}
    assert figures["time_on_target"] == {"figure": "Time on target", "value": 99.9662, "note": "44 minutes off"}
    assert figures["deploys"]["note"] == "2.0 a week"
    assert figures["deploys_needing_fix"]["note"] == "4% of them"
    assert figures["back_after"] == {"figure": "Back to normal after", "value": None, "note": None}
    assert answers["deploys_per_week"]["rows"][0]["cells"]["needed_fix"] == 1

    (incident,) = answers["incidents"]["rows"]
    assert incident["cells"] == {
        "started": "2027-01-02T10:00:00+00:00",
        "ended": None,
        "saw": "Imports stood still",
        "noticed_after": 180.0,
        "back_after": None,
        "cause": None,
        "changed": None,
        "rules": "No worker answering, Scheduler lag",
        "lines_updated": "2027-01-02T11:00:00+00:00",
    }
    assert set(incident["cells"]) == {key for key, _, _ in PANELS["incidents"].columns}


def test_no_incident_is_an_answer_once_the_rules_are_worked_out():
    calm = {**_RECORD, "incidents": []}
    answer = _answer(FakeStore(), "incidents", read_record=lambda: calm)
    assert (answer["status"], answer["rows"]) == ("ok", [])
    unknown = {**calm, "figures": {**_RECORD["figures"], "time_on_target": None}}  # type: ignore[dict-item]
    assert _answer(FakeStore(), "incidents", read_record=lambda: unknown)["status"] == "no_data"


def test_the_record_is_unavailable_while_postgresql_does_not_answer():
    assert _answer(FakeStore(), "track_record", read_record=_stopped)["status"] == "unavailable"
    assert _answer(FakeStore(), "track_record")["status"] == "unavailable"


# ---------------------------------------------------------------------------------------------
# Seen from outside: the probe on another machine (OPS-1.14, #8187)
# ---------------------------------------------------------------------------------------------


def test_the_probe_writes_the_metrics_its_panels_read():
    from app import probe_readings

    assert {probe_readings.METRIC_LEVEL, probe_readings.METRIC_STEP_SECONDS} == _REPORTED


def test_each_address_is_in_time_slow_or_failed_and_one_never_reported_is_a_gap():
    fake = FakeStore()
    fake.data["apiome_outside_probe_level"] = _both(
        _flat({"address": "app"}, 0.0),
        _flat({"address": "api"}, 2.0),
        _flat({"address": "mcp"}, 1.0, skip=range(10, 20)),
    )
    answer = _answer(fake, "outside_reachable")
    assert (answer["status"], answer["unit"], answer["chart"]) == ("ok", "level", "strip")
    assert [series["id"] for series in answer["series"]] == ["app", "browse", "api", "mcp", "mock", "docs"]
    series = _series_of(answer)
    assert set(series["app"]["values"]) == {0.0}
    assert set(series["api"]["values"]) == {2.0}
    assert series["mcp"]["values"][9:21] == [1.0] + [None] * 10 + [1.0]
    # Nothing was reported for Browse: no reading, and never "answered in time".
    assert set(series["browse"]["values"]) == {None}


def test_a_probe_that_stopped_is_no_reading_after_two_minutes():
    fake = FakeStore()
    _answer(fake, "outside_reachable", _window(3600, 15))
    _answer(fake, "outside_reachable", _window(30 * 86400, 7200))
    # Two of the probe's minutes at a short step, and never less than the step.
    assert "max_over_time(apiome_outside_probe_level[120s])" in fake.asked[0]
    assert "max_over_time(apiome_outside_probe_level[7200s])" in fake.asked[1]
    assert _answer(fake, "outside_reachable")["status"] == "no_data"


def test_the_time_to_first_byte_is_a_stack_of_the_four_steps():
    fake = FakeStore()
    fake.data["apiome_outside_probe_step_seconds"] = _both(
        _flat({"step": "lookup"}, 7.0),
        _flat({"step": "connect"}, 2.0),
        _flat({"step": "wait"}, 40.0, skip=range(5, 8)),
    )
    answer = _answer(fake, "outside_first_byte_steps")
    assert (answer["unit"], answer["chart"]) == ("ms", "stack")
    assert [series["name"] for series in answer["series"]] == [
        "Name lookup",
        "Connect",
        "Secure handshake",
        "Waiting for Apiome",
    ]
    series = _series_of(answer)
    # No secure handshake over plain HTTP: zero where the others were read, so the stack has no hole.
    assert set(series["handshake"]["values"]) == {0.0}
    assert series["wait"]["values"][4:9] == [40.0, 0.0, 0.0, 0.0, 40.0]
    assert "1000 * avg by (step)" in fake.asked[0]


# ---------------------------------------------------------------------------------------------
# What visitors' browsers measured (OPS-1.15, #8188)
# ---------------------------------------------------------------------------------------------


def test_rest_publishes_the_timings_the_browser_panels_read():
    from app.browser_timings import BrowserMetrics

    metrics = BrowserMetrics()
    published = {sample.name for family in metrics.collectors() for m in family.collect() for sample in m.samples}
    assert _BROWSER <= published


@pytest.mark.parametrize(
    "panel, metric, good",
    [
        ("browser_page_load", "apiome_browser_page_load_seconds_bucket", 2500.0),
        ("browser_click_delay", "apiome_browser_click_delay_seconds_bucket", 200.0),
    ],
)
def test_the_browser_panels_are_the_p75_of_each_app_against_the_good_line(panel, metric, good):
    fake = FakeStore()
    fake.data[metric] = _both(_flat({"app": "ui"}, 145.0, skip=range(5, 8)))
    answer = _answer(fake, panel)
    assert (answer["status"], answer["unit"]) == ("ok", "ms")
    assert answer["limit"] == {"value": good, "label": "Good under"}
    assert [(series["id"], series["name"]) for series in answer["series"]] == [("ui", "Web app"), ("browse", "Browse")]
    series = _series_of(answer)
    # A quarter of an hour without a report is a gap, and never a fast page.
    assert series["ui"]["values"][4:9] == [145.0, None, None, None, 145.0]
    assert set(series["browse"]["values"]) == {None}
    assert "1000 * histogram_quantile(0.75, sum by (app, le)" in fake.asked[0]


def test_a_percentile_of_few_reports_is_taken_over_a_quarter_of_an_hour():
    fake = FakeStore()
    _answer(fake, "browser_page_load", _window(3600, 15))
    _answer(fake, "browser_page_load", _window(30 * 86400, 7200))
    assert "_bucket[900s]" in fake.asked[0]
    assert "_bucket[7200s]" in fake.asked[1]


# ---------------------------------------------------------------------------------------------
# What the hourly job counted (OPS-1.16, #8189)
# ---------------------------------------------------------------------------------------------


def _count(fake: FakeStore, age: float = 600, failed_age: Optional[float] = None, **numbers: List[Sample]) -> int:
    """The job counted ``age`` seconds ago and wrote ``numbers``; it failed ``failed_age`` seconds ago."""
    at = int(time.time() - age)
    fake.samples["(apiome_product_use_counted"] = [Sample({}, float(at))]
    if failed_age is not None:
        fake.samples["(apiome_product_use_failed"] = [Sample({}, time.time() - failed_age)]
    for name, samples in numbers.items():
        fake.samples[f"(apiome_product_use_{name}["] = samples
    return at * 1000


def _by(label: str, **numbers: float) -> List[Sample]:
    return [Sample({label: key}, value) for key, value in numbers.items()]


def _held(*numbers: str) -> List[Sample]:
    """Numbers, as ``metric/label value``, the run said only that they cover too few of."""
    return [Sample({"count": n.split("/")[0], "of": n.split("/")[1]}, 1.0) for n in numbers]


_PRODUCT_COUNTS = [
    "product_figures",
    "projects_by_format",
    "active_workspaces",
    "quality_scores",
    "versions_imported",
    "sign_up_steps",
    "free_plan_use",
    # The Adoption dashboard's (#8199).
    "adoption_figures",
    "retention_by_first_import",
    "retention_after_first_import",
    "workspaces_by_last_active",
    "workspaces_gained_and_quiet",
    "versions_imported_per_week",
    "versions_per_project",
    "active_workspaces_did",
    "mcp_questions_per_workspace",
    "sign_ups_per_week",
    "time_to_first_value",
]


def test_the_job_writes_every_metric_these_panels_read():
    import inspect

    from app import adoption, product_use

    source = inspect.getsource(product_use) + inspect.getsource(adoption)
    for name in _COUNTED:
        assert f'"{name.removeprefix(product_use.PREFIX)}"' in source, name


@pytest.mark.parametrize("name", _PRODUCT_COUNTS)
def test_before_the_first_count_there_is_no_data(name):
    answer = _answer(FakeStore(), name)
    assert answer["status"] == "no_data"
    assert "counted_at" not in answer


@pytest.mark.parametrize("name", _PRODUCT_COUNTS)
@pytest.mark.parametrize(
    "age, failed_age, old",
    [(600, None, False), (600, 4200, False), (4000, 400, True), (2 * 3600, None, True)],
    ids=["counted", "counted-after-a-failure", "failed-since", "overdue"],
)
def test_a_count_is_old_after_a_failed_run_or_when_the_next_is_overdue(name, age, failed_age, old):
    fake = FakeStore()
    at = _count(fake, age, failed_age)
    answer = _answer(fake, name)
    assert (answer["status"], answer["counted_at"], answer["old"]) == ("ok", at, old)


def test_after_a_failed_run_the_last_good_count_stays_and_is_never_zero():
    fake = FakeStore()
    _count(fake, 5 * 3600, 300, workspaces_active=_by("within", hour=12, day=40, week=77))
    # The line ends where its counts do; the numbers themselves stay.
    fake.data["apiome_product_use_workspaces_active"] = _both(
        *(_flat({"within": key}, value, skip=range(20, 61)) for key, value in (("hour", 12.0), ("week", 77.0)))
    )
    answer = _answer(fake, "active_workspaces")
    series = _series_of(answer)
    assert answer["old"] is True
    assert [series[key]["latest"] for key in ("hour", "day", "week")] == [12.0, 40.0, 77.0]
    assert series["week"]["values"][:20] == [77.0] * 20 and series["week"]["values"][20:] == [None] * 41


def test_a_number_that_covers_too_few_is_marked_and_has_no_value():
    fake = FakeStore()
    _count(
        fake,
        workspaces_active=_by("within", day=14, week=22),
        sign_ups=_by("step", signed_up=30, first_import=20, agent=0),
        too_few=_held("workspaces_active/hour", "sign_ups/quality_score", "sign_ups/second_version"),
    )
    series = _series_of(_answer(fake, "active_workspaces"))
    assert series["hour"]["too_few"] is True and "latest" not in series["hour"]
    assert series["day"]["latest"] == 14.0 and "too_few" not in series["day"]
    rows = _answer(fake, "sign_up_steps")["rows"]
    assert [(row["id"], row["cells"]["people"], row.get("too_few", False)) for row in rows] == [
        ("signed_up", 30.0, False),
        ("first_import", 20.0, False),
        ("quality_score", None, True),
        ("second_version", None, True),
        ("agent", 0.0, False),
    ]


def test_formats_are_ranked_by_the_last_count_and_the_rest_are_other():
    fake = FakeStore()
    numbers = {"openapi": 90.0, "graphql": 30.0, "raml": 20.0, "wsdl": 9.0, "avro": 8.0, "none": 7.0, "odata": 6.0}
    numbers.update({"smithy": 5.0, "cddl": 4.0, "other": 3.0})
    _count(fake, projects=_by("format", **numbers))
    fake.data["apiome_product_use_projects"] = _both(*(_flat({"format": key}, n) for key, n in numbers.items()))
    answer = _answer(fake, "projects_by_format")
    assert answer["chart"] == "stack"
    assert [series["name"] for series in answer["series"]][0] == "OpenAPI"
    series = _series_of(answer)
    assert list(series) == ["openapi", "graphql", "raml", "wsdl", "avro", "none", "odata", "other"]
    assert series["none"]["name"] == "No source format"
    assert series["other"]["values"][-1] == series["other"]["latest"] == 12.0
    assert sum(entry["latest"] for entry in answer["series"]) == sum(numbers.values())


def test_a_format_the_last_run_did_not_tell_is_a_gap_and_never_zero():
    fake = FakeStore()
    _count(fake, projects=_by("format", openapi=30), too_few=_held("projects/other"))
    fake.data["apiome_product_use_projects"] = _both(
        _flat({"format": "openapi"}, 30.0), _flat({"format": "raml"}, 12.0, skip=range(40, 61))
    )
    series = _series_of(_answer(fake, "projects_by_format"))
    assert series["raml"]["values"][39:42] == [12.0, None, None]
    assert series["raml"]["latest"] is None
    assert series["other"]["too_few"] is True
    assert set(series["other"]["values"]) == {None}


def test_the_free_plan_panel_lists_every_number_up_to_the_limit():
    fake = FakeStore()
    _count(
        fake,
        free_project_limit=[Sample({}, 3.0)],
        free_workspaces=_by("projects", **{"0": 40, "3": 12}),
        too_few=_held("free_workspaces/2"),
    )
    answer = _answer(fake, "free_plan_use")
    assert answer["limit"] == {"value": 3, "label": "Free plan"}
    assert [(row["cells"]["used"], row["cells"]["workspaces"]) for row in answer["rows"]] == [
        ("0 of 3", 40.0),
        ("1 of 3", 0.0),
        ("2 of 3", None),
        ("3 of 3, the limit", 12.0),
    ]
    assert answer["rows"][2]["too_few"] is True


def test_a_large_free_plan_limit_lists_only_the_numbers_in_use():
    fake = FakeStore()
    _count(fake, free_project_limit=[Sample({}, 500.0)], free_workspaces=_by("projects", **{"0": 40, "12": 11}))
    assert [row["id"] for row in _answer(fake, "free_plan_use")["rows"]] == ["0", "12", "500"]


def test_without_a_project_limit_the_free_plan_panel_has_nothing_to_draw():
    fake = FakeStore()
    _count(fake, free_project_limit=[Sample({}, 0.0)])
    answer = _answer(fake, "free_plan_use")
    assert (answer["status"], answer["rows"]) == ("ok", [])
    assert "limit" not in answer


def test_the_figures_are_the_last_counts_and_the_agents_connected_now():
    fake = FakeStore()
    _count(
        fake,
        workspaces=_by("plan", all=1120, paid=64),
        all_projects=[Sample({}, 10234.0)],
        all_versions=[Sample({}, 48120.0)],
        quality_score=_by("part", median=78.5, lowest_tenth=41),
        workspaces_left_out=[Sample({}, 1.0)],
    )
    fake.samples["apiome_mcp_sessions_open"] = [Sample({}, 7.0)]
    cells = {row["id"]: row["cells"] for row in _answer(fake, "product_figures")["rows"]}
    assert {key: cell["value"] for key, cell in cells.items()} == {
        "workspaces": 1120.0,
        "projects": 10234.0,
        "versions": 48120.0,
        "quality_score": 78.5,
        "left_out": 1.0,
        "agents": 7.0,
    }
    assert cells["workspaces"]["note"] == "64 on a paid plan"


def test_the_numbers_are_those_of_one_run_however_old():
    fake = FakeStore()
    asked_at = []
    query = fake.query
    fake.query = lambda expr, at, fresh=False: asked_at.append((expr, at)) or query(expr, at, fresh)  # type: ignore
    at = _count(fake, 3 * 86400, sign_ups=_by("step", signed_up=30))
    answer = _answer(fake, "sign_up_steps")
    assert answer["old"] is True and answer["rows"][0]["cells"]["people"] == 30.0
    assert {moment * 1000 for expr, moment in asked_at if "[1s]" in expr} == {at}


def test_the_route_answers_with_the_age_of_the_count(store):
    at = _count(store, 4000, 100, sign_ups=_by("step", signed_up=30), too_few=_held("sign_ups/agent"))
    body = client.get(f"{MONITOR_PREFIX}/table/sign_up_steps", headers=_session()).json()
    assert (body["counted_at"], body["old"]) == (at, True)
    assert body["rows"][4]["too_few"] is True and "too_few" not in body["rows"][0]
    body = client.get(f"{MONITOR_PREFIX}/table/key_figures", headers=_session()).json()
    assert "counted_at" not in body and "old" not in body


# ---------------------------------------------------------------------------------------------
# The Adoption counts of the same job (OPS-1.24, #8199)
# ---------------------------------------------------------------------------------------------


def _active_later(**numbers: float) -> List[Sample]:
    """How many of a week's workspaces were active a number of weeks later: ``w4_1=6`` is week 4, a week later."""
    out = []
    for key, value in numbers.items():
        cohort, week = key[1:].split("_")
        out.append(Sample({"cohort": cohort, "week": week}, value))
    return out


def test_the_retention_table_has_every_share_with_its_count_oldest_week_first():
    fake = FakeStore()
    at = _count(
        fake,
        adoption_cohort=_by("cohort", **{"0": 0, "1": 40, "2": 20}),
        adoption_cohort_active=_active_later(w1_0=30, w1_1=10, w2_0=20, w2_1=5, w2_2=1),
        too_few=_held("adoption_cohort/3", "adoption_cohort_active/3:0"),
    )
    answer = _answer(fake, "retention_by_first_import")
    assert [column["id"] for column in answer["columns"]] == ["week_of", "workspaces", *(f"week_{n}" for n in range(8))]
    rows = {row["id"]: row for row in answer["rows"]}
    assert list(rows) == ["7", "6", "5", "4", "3", "2", "1", "0"]
    assert rows["2"]["cells"] == {
        "week_of": rows["2"]["cells"]["week_of"],
        "workspaces": 20.0,
        "week_0": 100.0,
        "week_1": 25.0,
        "week_2": 5.0,
    }
    assert rows["2"]["counts"] == {"week_0": 20.0, "week_1": 5.0, "week_2": 1.0}
    assert (rows["1"]["cells"]["week_0"], rows["1"]["cells"]["week_1"]) == (75.0, 25.0)
    # Each week starts seven days before the next, at a midnight, and the newest ended before the count.
    starts = [rows[str(week)]["cells"]["week_of"] for week in range(8)]
    assert {a - b for a, b in zip(starts, starts[1:])} == {7 * 86400 * 1000}
    assert starts[0] % 86_400_000 == 0 and 7 * 86_400_000 <= at - starts[0] < 8 * 86_400_000
    # Too few to tell: no number at all. Nobody: no share. A week the run did not tell: nothing.
    assert rows["3"]["too_few"] is True and rows["3"]["cells"]["workspaces"] is None and "counts" not in rows["3"]
    assert rows["0"]["cells"]["workspaces"] == 0.0 and rows["0"]["cells"]["week_0"] is None
    assert rows["5"]["cells"]["workspaces"] is None


def test_the_retention_lines_are_the_shares_over_time_with_the_last_counts():
    fake = FakeStore()
    _count(
        fake,
        adoption_cohort=_by("cohort", **{"1": 40, "4": 20}),
        adoption_cohort_active=_active_later(w1_1=10, w4_4=5, w4_1=19),
        too_few=_held("adoption_cohort/8"),
    )
    fake.data["apiome_product_use_adoption_cohort["] = _both(
        _flat({"cohort": "1"}, 40.0), _flat({"cohort": "4"}, 0.0), _flat({"cohort": "8"}, 10.0, skip=range(0, 30))
    )
    fake.data["apiome_product_use_adoption_cohort_active["] = _both(
        _flat({"cohort": "1", "week": "1"}, 10.0),
        _flat({"cohort": "1", "week": "0"}, 40.0),
        _flat({"cohort": "4", "week": "4"}, 0.0),
        _flat({"cohort": "8", "week": "8"}, 4.0, skip=range(0, 30)),
    )
    answer = _answer(fake, "retention_after_first_import")
    assert (answer["status"], answer["unit"]) == ("ok", "pct")
    series = _series_of(answer)
    assert [(key, entry["name"]) for key, entry in series.items()] == [
        ("1", "1 week later"),
        ("4", "4 weeks later"),
        ("8", "8 weeks later"),
    ]
    assert set(series["1"]["values"]) == {25.0}
    assert set(series["4"]["values"]) == {None}, "a share of nobody is a gap, never 0%"
    assert series["8"]["values"][29:31] == [None, 40.0]
    assert (series["1"]["latest"], series["1"]["count"], series["1"]["of"]) == (25.0, 10.0, 40.0)
    assert (series["4"]["latest"], series["4"]["count"], series["4"]["of"]) == (25.0, 5.0, 20.0)
    assert series["8"]["too_few"] is True and "latest" not in series["8"]


def test_what_the_active_did_is_a_share_of_them_with_its_count():
    fake = FakeStore()
    _count(
        fake,
        adoption_workspaces_last_active=_by("when", week=50, four_weeks=20, longer=30),
        adoption_did=_by("action", library=40, mcp_question=19, export=0, **{"import": 42}),
    )
    answer = _answer(fake, "active_workspaces_did")
    assert answer["of"] == 50.0
    rows = {row["id"]: row["cells"] for row in answer["rows"]}
    assert list(rows)[:4] == ["import", "quality_score", "library", "mcp_question"]
    assert rows["import"] == {"action": "Imported a version", "workspaces": 42.0, "share": 84.0}
    assert rows["mcp_question"]["share"] == 38.0
    assert rows["export"]["share"] == 0.0

    fake = FakeStore()
    held = ["adoption_workspaces_last_active/week", *(f"adoption_did/{action}" for action, _ in ACTIONS)]
    _count(fake, too_few=_held(*held))
    answer = _answer(fake, "active_workspaces_did")
    assert answer["of"] is None
    assert all(row["too_few"] and row["cells"]["share"] is None for row in answer["rows"])


def test_the_counted_adoption_lines_have_their_last_count():
    fake = FakeStore()
    _count(
        fake,
        adoption_workspaces_changed=_by("how", new=8, came_back=3),
        adoption_sign_ups=[Sample({}, 74.0)],
        adoption_versions_per_project=_by("part", mean=6.8, median=4, top_tenth=19),
        too_few=_held("adoption_workspaces_changed/went_quiet"),
    )
    series = _series_of(_answer(fake, "workspaces_gained_and_quiet"))
    assert (series["new"]["latest"], series["came_back"]["latest"]) == (8.0, 3.0)
    assert series["went_quiet"]["too_few"] is True
    (signed_up,) = _answer(fake, "sign_ups_per_week")["series"]
    assert (signed_up["id"], signed_up["name"], signed_up["latest"]) == ("signed_up", "Signed up", 74.0)
    assert list(_series_of(_answer(fake, "versions_per_project"))) == ["median", "top_tenth"]

    fake = FakeStore()
    _count(fake, too_few=_held("adoption_sign_ups/"))
    (signed_up,) = _answer(fake, "sign_ups_per_week")["series"]
    assert signed_up["too_few"] is True and "latest" not in signed_up


def test_the_adoption_figures_are_the_last_counts_each_with_what_it_is_of():
    fake = FakeStore()
    _count(
        fake,
        workspaces=_by("plan", all=214, free=179, paid=35),
        workspaces_left_out=[Sample({}, 2.0)],
        adoption_workspaces_last_active=_by("when", week=151, four_weeks=38, longer=25),
        adoption_cohort=_by("cohort", **{"4": 39}),
        adoption_cohort_active=_active_later(w4_4=16),
        adoption_versions_per_project=_by("part", mean=6.8, median=4, top_tenth=19),
        adoption_mcp_questions=_by("part", median=23, top_tenth=140),
        adoption_mcp_askers=[Sample({}, 57.0)],
    )
    fake.samples["offset 30d"] = [Sample({}, 183.0)]
    answer = _answer(fake, "adoption_figures")
    rows = {row["id"]: row for row in answer["rows"]}
    assert list(rows) == [
        "workspaces",
        "active",
        "retained_4_weeks",
        "versions_per_project",
        "mcp_questions",
        "paid",
        "left_out",
    ]
    cells = {key: (row["cells"]["value"], row["cells"]["note"], row["unit"]) for key, row in rows.items()}
    assert cells["workspaces"] == (214.0, "31 more than 30 days ago", "n")
    assert cells["active"] == (151.0, "71% of all workspaces", "n")
    value, note, unit = cells["retained_4_weeks"]
    assert (round(value, 1), note, unit) == (41.0, "16 of the 39 workspaces that first imported 4 weeks ago", "pct")
    assert cells["versions_per_project"] == (6.8, "half have 4 or more", "n")
    assert cells["mcp_questions"] == (23.0, "a week, in each of the 57 workspaces that ask", "n")
    assert cells["paid"] == (35.0, "16% of workspaces", "n")
    assert cells["left_out"] == (2.0, "the owner's own, in no count", "n")


def test_without_four_weeks_of_first_imports_the_figure_says_so_and_has_no_number():
    fake = FakeStore()
    _count(fake, workspaces=_by("plan", all=12), adoption_cohort=_by("cohort", **{"0": 3, "4": 0}))
    rows = {row["id"]: row for row in _answer(fake, "adoption_figures")["rows"]}
    assert rows["retained_4_weeks"]["cells"] == {
        "figure": "Still active after 4 weeks",
        "value": None,
        "note": "no workspace first imported 4 weeks ago",
        "without": "group",
    }
    # Too few first imported then: no number, and nothing that gives one away.
    fake = FakeStore()
    _count(fake, too_few=_held("adoption_cohort/4", "adoption_cohort_active/4:4"))
    row = {row["id"]: row for row in _answer(fake, "adoption_figures")["rows"]}["retained_4_weeks"]
    assert row["too_few"] is True and row["cells"]["value"] is None and row["cells"]["note"] is None


def test_with_under_four_weeks_of_counts_the_figure_says_so_and_has_no_number():
    fake = FakeStore()
    # Asked before the counts themselves: nothing was counted four weeks ago.
    fake.samples["offset 28d"] = []
    _count(
        fake,
        workspaces=_by("plan", all=214),
        adoption_cohort=_by("cohort", **{"4": 39}),
        adoption_cohort_active=_active_later(w4_4=16),
    )
    row = {row["id"]: row for row in _answer(fake, "adoption_figures")["rows"]}["retained_4_weeks"]
    assert row["cells"] == {
        "figure": "Still active after 4 weeks",
        "value": None,
        "note": "under four weeks of counts so far",
        "without": "history",
    }
    assert "too_few" not in row
    # The same while the group is too small to tell: the history comes first.
    fake = FakeStore()
    fake.samples["offset 28d"] = []
    _count(fake, too_few=_held("adoption_cohort/4", "adoption_cohort_active/4:4"))
    row = {row["id"]: row for row in _answer(fake, "adoption_figures")["rows"]}["retained_4_weeks"]
    assert row["cells"]["without"] == "history" and row["cells"]["value"] is None and "too_few" not in row


def test_the_cost_to_run_is_the_bill_for_each_workspace_active_in_four_weeks(monkeypatch):
    monkeypatch.setattr(settings, "hosting_bill_monthly_usd", 189.0)
    fake = FakeStore()
    fake.data["apiome_product_use_adoption_workspaces_last_active"] = _both(
        _flat({"when": "week"}, 150.0), _flat({"when": "four_weeks"}, 39.0, skip=range(2))
    )
    _count(fake, adoption_workspaces_last_active=_by("when", week=151, four_weeks=38, longer=25))
    answer = _answer(fake, "cost_per_active_workspace")
    assert (answer["status"], answer["unit"]) == ("ok", "usd")
    (series,) = answer["series"]
    assert (series["id"], series["name"]) == ("per_workspace", "Hosting bill ÷ workspaces active in the last 4 weeks")
    # A time without both counts is a gap, never the bill for fewer workspaces.
    assert series["values"][:3] == [None, None, 1.0]
    assert (series["latest"], series["of"]) == (1.0, 189.0)
    assert "counted_at" in answer


def test_the_cost_to_run_gives_no_count_away(monkeypatch):
    monkeypatch.setattr(settings, "hosting_bill_monthly_usd", 189.0)
    fake = FakeStore()
    _count(
        fake,
        adoption_workspaces_last_active=_by("when", week=151),
        too_few=_held("adoption_workspaces_last_active/four_weeks"),
    )
    (series,) = _answer(fake, "cost_per_active_workspace")["series"]
    assert series["too_few"] is True and "latest" not in series and "of" not in series
    # Nobody active in four weeks: no cost, rather than a division by nothing.
    fake = FakeStore()
    _count(fake, adoption_workspaces_last_active=_by("when", week=0, four_weeks=0))
    (series,) = _answer(fake, "cost_per_active_workspace")["series"]
    assert series["latest"] is None


def test_without_a_hosting_bill_the_cost_panel_has_nothing_to_draw(monkeypatch):
    monkeypatch.setattr(settings, "hosting_bill_monthly_usd", 0.0)
    fake = FakeStore()
    _count(fake, adoption_workspaces_last_active=_by("when", week=151, four_weeks=38))
    answer = _answer(fake, "cost_per_active_workspace")
    assert (answer["status"], answer["series"]) == ("ok", [])


def test_the_routes_answer_with_the_counts_behind_every_share(store):
    _count(
        store,
        adoption_cohort=_by("cohort", **{"1": 40}),
        adoption_cohort_active=_active_later(w1_0=30, w1_1=10),
        adoption_workspaces_last_active=_by("when", week=50),
        adoption_did=_by("action", library=40),
        workspaces=_by("plan", all=80),
    )
    body = client.get(f"{MONITOR_PREFIX}/table/retention_by_first_import", headers=_session()).json()
    row = {row["id"]: row for row in body["rows"]}["1"]
    assert (row["cells"]["week_1"], row["counts"]["week_1"], row["cells"]["workspaces"]) == (25.0, 10.0, 40.0)
    body = client.get(f"{MONITOR_PREFIX}/series/retention_after_first_import", headers=_session()).json()
    later = {series["id"]: series for series in body["series"]}["1"]
    assert (later["latest"], later["count"], later["of"]) == (25.0, 10.0, 40.0)
    body = client.get(f"{MONITOR_PREFIX}/table/active_workspaces_did", headers=_session()).json()
    assert body["of"] == 50.0
    assert body["rows"][2]["cells"] == {"action": "Browsed the library", "workspaces": 40.0, "share": 80.0}
    body = client.get(f"{MONITOR_PREFIX}/table/adoption_figures", headers=_session()).json()
    rows = {row["id"]: row for row in body["rows"]}
    assert (rows["retained_4_weeks"]["unit"], rows["active"]["unit"]) == ("pct", "n")
    listed = {panel["id"]: panel for panel in client.get(f"{MONITOR_PREFIX}/panels", headers=_session()).json()["panels"]}
    assert listed["retention_by_first_import"]["columns"][0] == {
        "id": "week_of",
        "name": "First import in the week of",
        "unit": "date",
    }


# ---------------------------------------------------------------------------------------------
# Cost of watching (OPS-1.22, #8195)
# ---------------------------------------------------------------------------------------------


def _one_sample(value: float) -> List[Sample]:
    return [Sample(labels={}, value=value)]


def test_the_cost_section_has_its_five_panels():
    assert {name for name, panel in PANELS.items() if panel.section == "cost"} == {
        "watching_cost",
        "number_sources",
        "metrics_database_processor",
        "metrics_database_memory",
        "history_on_disk",
    }


@pytest.mark.parametrize(
    "name, metric, setting, budget",
    [
        ("metrics_database_processor", "process_cpu_seconds_total", "monitor_budget_processor_percent", 2.0),
        ("metrics_database_memory", "process_resident_memory_bytes", "monitor_budget_memory_mb", 256.0),
        ("history_on_disk", "vm_data_size_bytes", "monitor_budget_disk_mb", 2048.0),
    ],
)
def test_the_metrics_database_is_drawn_from_its_own_readings_against_its_budget(monkeypatch, name, metric, setting, budget):
    fake = FakeStore()
    fake.data[metric] = _flat({}, 140.0)
    answer = _answer(fake, name)
    assert answer["status"] == "ok"
    assert answer["series"][0]["values"][-1] == 140.0
    assert answer["limit"] == {"value": budget, "label": "Budget"}
    # Only what the metrics database reads of itself is asked for.
    assert all('job="victoria-metrics"' in expr for expr in fake.asked)
    # The budget is a setting; at 0 there is no line.
    monkeypatch.setattr(settings, setting, 0.0)
    assert "limit" not in _answer(fake, name)


def test_a_metrics_database_that_does_not_read_itself_has_no_reading_and_is_never_zero():
    answer = _answer(FakeStore(), "metrics_database_memory")
    assert answer["status"] == "no_data"
    assert not any(value is not None for line in answer.get("series", []) for value in line["values"])


def test_the_cost_of_watching_is_what_was_read_beside_each_budget(monkeypatch):
    monkeypatch.setattr(settings, "metrics_retention", "100d")
    monkeypatch.setattr(settings, "monitor_budget_memory_mb", 300.0)
    monkeypatch.setattr(settings, "monitor_budget_processor_percent", 0.0)
    fake = FakeStore()
    fake.samples['__name__!=""'] = _one_sample(1840)
    fake.samples["vm_rows_added_to_storage_total"] = _one_sample(7360.4)
    fake.samples["vm_data_size_bytes"] = _one_sample(410.26)
    fake.samples["process_cpu_seconds_total"] = _one_sample(0.61)
    fake.samples["process_resident_memory_bytes"] = _one_sample(141.7)
    answer = _answer(fake, "watching_cost")
    assert answer["status"] == "ok"
    rows = {row["id"]: row for row in answer["rows"]}
    assert list(rows) == [
        "numbers_kept",
        "readings_per_minute",
        "history_kept_days",
        "history_on_disk",
        "metrics_database_processor",
        "metrics_database_memory",
    ]
    assert rows["numbers_kept"]["cells"]["value"] == 1840
    assert rows["readings_per_minute"]["cells"]["value"] == pytest.approx(7360.4)
    assert rows["history_kept_days"]["cells"]["value"] == 100
    assert rows["history_on_disk"]["cells"] == {"figure": "History on disk", "value": pytest.approx(410.26), "budget": 2048.0}
    assert rows["history_on_disk"]["unit"] == "mb"
    assert rows["metrics_database_memory"]["cells"]["budget"] == 300.0
    # A budget that is off is no budget, not a budget of nothing.
    assert rows["metrics_database_processor"]["cells"]["budget"] is None
    assert rows["metrics_database_processor"]["unit"] == "pct"


def test_the_cost_of_watching_without_a_reading_has_the_settings_and_no_number():
    answer = _answer(FakeStore(), "watching_cost")
    assert answer["status"] == "no_data"
    rows = {row["id"]: row["cells"] for row in answer["rows"]}
    assert rows["numbers_kept"]["value"] is None and rows["metrics_database_memory"]["value"] is None
    assert rows["history_kept_days"]["value"] == 60


def test_the_numbers_kept_of_each_source_add_up_to_all_that_is_kept():
    fake = FakeStore()
    fake.samples['__name__!=""'] = _one_sample(1910)
    fake.samples['job="postgres",__name__!~'] = _one_sample(120)
    fake.samples['job="postgres",__name__=~'] = _one_sample(40)
    fake.samples['job="cadvisor"'] = _one_sample(300)
    fake.samples['job="node"'] = _one_sample(20)
    fake.samples['job=~"caddy|certificates"'] = _one_sample(16)
    fake.samples["apiome_outside_probe_"] = _one_sample(30)
    # The hourly counts were written 40 minutes ago: none of them is among what was read in the last five.
    fake.samples['last_over_time({__name__=~"apiome_product_use_'] = _one_sample(90)
    fake.samples['job="victoria-metrics"'] = _one_sample(950)
    answer = _answer(fake, "number_sources")
    assert answer["status"] == "ok"
    rows = {row["id"]: row["cells"] for row in answer["rows"]}
    assert [row["id"] for row in answer["rows"]] == [key for key, _, _ in monitor_panels.NUMBER_SOURCES]
    assert rows["containers"] == {"source": "containers", "numbers": 300, "every": 15}
    assert rows["postgres"]["every"] == 30 and rows["probe"]["every"] == 60 and rows["counts"]["every"] == 3600
    # No browser has reported: none is kept, and it is not read on a clock.
    assert rows["browser"] == {"source": "browser", "numbers": 0, "every": None}
    # The services' own counters are what the other sources leave.
    assert rows["services"]["numbers"] == 2000 - (120 + 40 + 300 + 20 + 16 + 30 + 90 + 950)
    assert rows["counts"]["numbers"] == 90
    assert sum(cells["numbers"] for cells in rows.values()) == 2000
    # The figure above the table is the same total.
    kept = {row["id"]: row["cells"]["value"] for row in _answer(fake, "watching_cost")["rows"]}
    assert kept["numbers_kept"] == 2000


def test_hourly_counts_written_in_the_last_minutes_are_not_counted_twice():
    fake = FakeStore()
    fake.samples['__name__!=""'] = _one_sample(2000)
    fake.samples['last_over_time({__name__=~"apiome_product_use_'] = _one_sample(90)
    fake.samples['count({__name__=~"apiome_product_use_'] = _one_sample(90)
    rows = {row["id"]: row["cells"] for row in _answer(fake, "number_sources")["rows"]}
    assert rows["counts"]["numbers"] == 90 and rows["services"]["numbers"] == 1910
    assert sum(cells["numbers"] for cells in rows.values()) == 2000


def test_the_sources_are_unavailable_with_the_metrics_database_and_have_no_number_without_a_count():
    fake = FakeStore()
    assert _answer(fake, "number_sources")["status"] == "no_data"
    assert all(row["cells"]["numbers"] is None for row in _answer(fake, "number_sources")["rows"])
    fake.down = True
    assert _answer(fake, "number_sources")["status"] == "unavailable"
    assert _answer(fake, "watching_cost")["status"] == "unavailable"


def test_each_source_is_read_as_often_as_the_collection_says():
    import yaml

    scrape = yaml.safe_load((Path(__file__).resolve().parents[2] / "deploy" / "metrics" / "scrape.yml").read_text())
    every = {job["job_name"]: job.get("scrape_interval", scrape["global"]["scrape_interval"]) for job in scrape["scrape_configs"]}
    sources = {key: seconds for key, _, seconds in monitor_panels.NUMBER_SOURCES}
    for source, jobs in {
        "services": ("rest", "apiome-worker", "apiome-scheduler", "mcp", "mock", "studio", "browse"),
        "postgres": ("postgres",),
        "statements": ("postgres",),
        "containers": ("cadvisor",),
        "machine": ("node",),
        "proxy": ("caddy", "certificates"),
    }.items():
        assert {every[job] for job in jobs} == {f"{sources[source]}s"}, source
