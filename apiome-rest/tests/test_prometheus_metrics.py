"""Metrics in the Prometheus format for REST, the worker and the scheduler (OPS-1.2, #8173)."""

from __future__ import annotations

import math
import random
import statistics
import time
import tomllib
import uuid
from pathlib import Path
from typing import Dict, List, Set, Tuple

import pytest
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

from app import outcome_metrics, request_threads
from app import prometheus_metrics as pm
from app.import_export_metrics import import_export_metrics
from app.main import app
from app.prometheus_metrics import (
    OTHER,
    REQUEST_DURATION_BUCKETS,
    UNMATCHED_ROUTE,
    HttpMetrics,
    ServiceCollector,
    build_registry,
    method_label,
    render,
    route_label,
    status_class,
)

client = TestClient(app, raise_server_exceptions=False)


def _quiet_service() -> ServiceCollector:
    """A collector that publishes no job metrics (no background task started)."""
    return ServiceCollector(tasks=lambda: [], queue_reader=lambda _w: ([], [], []))


def _samples(text: str) -> List[Tuple[str, Dict[str, str], float]]:
    """Every sample of an exposition: ``(name, labels, value)``."""
    return [
        (sample.name, dict(sample.labels), float(sample.value))
        for family in text_string_to_metric_families(text)
        for sample in family.samples
    ]


def _series(text: str) -> Set[Tuple[str, Tuple[Tuple[str, str], ...]]]:
    """The series of an exposition: name and sorted labels."""
    return {(name, tuple(sorted(labels.items()))) for name, labels, _ in _samples(text)}


def _rest_text() -> str:
    """What REST serves on ``/v1/internal/metrics`` now."""
    response = client.get("/v1/internal/metrics")
    assert response.status_code == 200
    return response.text


# ── Labels ──────────────────────────────────────────────────────────────────────────────────────


def test_request_buckets_are_the_heatmap_rows():
    assert len(REQUEST_DURATION_BUCKETS) == 12
    assert REQUEST_DURATION_BUCKETS[0] == 0.005
    assert REQUEST_DURATION_BUCKETS[-1] == 10.24
    for lower, upper in zip(REQUEST_DURATION_BUCKETS, REQUEST_DURATION_BUCKETS[1:]):
        assert upper == pytest.approx(lower * 2)


def test_route_label_is_the_template_or_unmatched():
    class Route:
        path = "/v1/projects/{tenant_id}"

    assert route_label({"route": Route()}) == "/v1/projects/{tenant_id}"
    assert route_label({}) == UNMATCHED_ROUTE
    assert route_label({"route": object()}) == UNMATCHED_ROUTE


def test_method_and_status_labels_are_bounded():
    assert method_label("get") == "GET"
    assert method_label("PROPFIND") == OTHER
    assert method_label(None) == OTHER
    assert status_class(204) == "2xx"
    assert status_class(503) == "5xx"
    assert status_class(999) == OTHER


# ── REST: /v1/internal/metrics ──────────────────────────────────────────────────────────────────


def test_internal_metrics_answers_the_prometheus_format():
    client.get("/livez")
    response = client.get("/v1/internal/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    names = {name for name, _, _ in _samples(response.text)}
    for expected in (
        "apiome_http_request_duration_seconds_bucket",
        "apiome_http_request_sql_statements_bucket",
        "apiome_http_requests_in_flight",
        "apiome_db_pool_connections_in_use",
        "apiome_db_pool_connections_max",
        "apiome_db_pool_exhausted_total",
    ):
        assert expected in names
    assert not any(name.endswith("_created") for name in names)


def test_internal_metrics_is_not_in_the_published_api():
    assert "/v1/internal/metrics" not in app.openapi()["paths"]


def test_a_request_is_recorded_under_its_route_template():
    route = next(
        r for r in app.routes
        if "{" in getattr(r, "path", "") and "GET" in (getattr(r, "methods", None) or ())
        and r.path.startswith("/v1/")
    )
    concrete = route.path
    for name in route.param_convertors:
        concrete = concrete.replace("{" + name + "}", "abc").replace("{" + name + ":path}", "abc")
    client.get(concrete)
    routes = {labels.get("route") for _, labels, _ in _samples(_rest_text())}
    assert route.path in routes
    assert concrete not in routes


def test_an_unknown_path_adds_no_new_series():
    client.get(f"/no/such/path/{uuid.uuid4().hex}")  # the first one may add the `unmatched` series
    before = _series(_rest_text())
    secrets = [uuid.uuid4().hex for _ in range(20)]
    for secret in secrets:
        assert client.get(f"/v1/does-not-exist/{secret}").status_code == 404
        client.get(f"/no/such/path/{secret}?workspace={secret}")
    text = _rest_text()
    added = _series(text) - before
    assert added == set(), added
    assert not any(secret in text for secret in secrets)
    assert UNMATCHED_ROUTE in {labels.get("route") for _, labels, _ in _samples(text)}


def _by_client(text: str) -> Dict[str, float]:
    """Requests by client in an exposition."""
    return {labels["client"]: v for n, labels, v in _samples(text) if n == "apiome_http_client_requests_total"}


def test_requests_are_counted_by_the_kind_of_client_that_sent_them():
    before = _by_client(_rest_text())
    assert set(before) == set(outcome_metrics.CLIENTS)
    jwt = {"Authorization": "Bearer aaa.bbb.ccc"}
    client.get("/livez", headers=jwt)
    client.get("/livez", headers={"X-API-Key": "sk_x"})
    client.get("/livez", headers={"X-API-Key": "sk_x", "User-Agent": "apiome-cli/1.2.3"})
    client.get("/livez", headers={**jwt, "User-Agent": "apiome-cli/1.2.3 (ci)"})
    after = _by_client(_rest_text())
    grown = {name: after[name] - before[name] for name in after}
    # `other`: the first reading of the metrics itself.
    assert grown == {"web": 1.0, "api_key": 1.0, "cli": 1.0, "ci": 1.0, "other": 1.0}


def test_a_made_up_client_adds_no_new_series():
    client.get("/livez", headers={"User-Agent": "first"})
    before = _series(_rest_text())
    for _ in range(20):
        made_up = uuid.uuid4().hex
        client.get("/livez", headers={"User-Agent": f"{made_up}/1.0", "Authorization": f"{made_up} x"})
        client.get("/livez", headers={"User-Agent": f"apiome-cli/{made_up}", "X-API-Key": made_up})
    text = _rest_text()
    assert _series(text) - before == set()
    assert made_up not in text


def test_a_failing_recorder_never_fails_the_request(monkeypatch):
    def boom(**_kwargs):
        raise RuntimeError("broken metric")

    monkeypatch.setattr(pm.http_metrics, "observe", boom)
    assert client.get("/livez").status_code == 200


def test_a_5xx_is_counted():
    metrics = HttpMetrics()
    metrics.observe(route="/v1/x", method="GET", status_code=502, seconds=0.1, sql_statements=4)
    metrics.observe(route="/v1/x", method="GET", status_code=200, seconds=0.1, sql_statements=0)
    samples = _samples(render(build_registry(http=metrics, service=_quiet_service())).decode())
    errors = [v for n, labels, v in samples if n == "apiome_http_server_errors_total"]
    assert errors == [1.0]
    statements = {v for n, _, v in samples if n == "apiome_http_request_sql_statements_sum"}
    assert statements == {4.0}
    by_route = [(labels, v) for n, labels, v in samples if n == "apiome_http_sql_statements_total"]
    assert by_route == [({"route": "/v1/x", "method": "GET"}, 4.0)]


# ── Two replicas add up to one correct p99 ──────────────────────────────────────────────────────


def _histogram_quantile(q: float, buckets: Dict[float, float]) -> float:
    """PromQL's ``histogram_quantile`` over cumulative bucket counts (``le`` → count)."""
    bounds = sorted(buckets)
    total = buckets[math.inf]
    rank = q * total
    lower, below = 0.0, 0.0
    for bound in bounds:
        count = buckets[bound]
        if count >= rank:
            if bound == math.inf:
                return lower
            return lower + (bound - lower) * (rank - below) / max(count - below, 1e-12)
        lower, below = bound, count
    return lower


def _bucket_counts(texts: List[str]) -> Dict[float, float]:
    """The request-time buckets of several replicas, summed by ``le`` (PromQL ``sum by (le)``)."""
    summed: Dict[float, float] = {}
    for text in texts:
        for name, labels, value in _samples(text):
            if name == "apiome_http_request_duration_seconds_bucket":
                le = float(labels["le"])
                summed[le] = summed.get(le, 0.0) + value
    return summed


def test_two_rest_replicas_add_up_to_one_correct_p99():
    rng = random.Random(8173)
    fast = [rng.uniform(0.004, 0.06) for _ in range(5000)]  # replica A: quick reads
    slow = [rng.uniform(0.2, 2.4) for _ in range(500)]  # replica B: a few slow exports
    replicas = []
    for samples in (fast, slow):
        metrics = HttpMetrics()
        for seconds in samples:
            metrics.observe(route="/v1/x", method="GET", status_code=200, seconds=seconds, sql_statements=1)
        replicas.append(render(build_registry(http=metrics, service=_quiet_service())).decode())

    combined = sorted(fast + slow)
    true_p99 = combined[math.ceil(0.99 * len(combined)) - 1]
    estimate = _histogram_quantile(0.99, _bucket_counts(replicas))

    # The estimate lies in the same bucket as the true p99: as exact as the buckets allow.
    bounds = (0.0, *REQUEST_DURATION_BUCKETS, math.inf)
    bucket_of = next(i for i in range(1, len(bounds)) if true_p99 <= bounds[i])
    assert bounds[bucket_of - 1] <= estimate <= bounds[bucket_of]
    # Averaging each replica's own p99, the only thing a per-replica percentile allows, is far off.
    per_replica = [sorted(s)[math.ceil(0.99 * len(s)) - 1] for s in (fast, slow)]
    assert abs(statistics.mean(per_replica) - true_p99) > abs(estimate - true_p99)


# ── Collection adds under 1% to p95 request time ────────────────────────────────────────────────


def test_collection_costs_under_one_percent_of_p95_request_time():
    # The headers a browser's request reaches REST with: the client is worked out from them.
    headers = [(f"x-header-{i}".encode(), b"a value of some length") for i in range(12)]
    headers += [(b"user-agent", b"node"), (b"authorization", b"Bearer " + b"a" * 300 + b"." + b"b" * 600 + b".c")]
    scope = {"route": app.routes[0], "path": "/livez", "headers": headers}
    for _ in range(200):  # warm up: the series exists, as it does after a replica's first request
        pm.observe_request(scope, method="GET", status_code=200, seconds=0.01, sql_statements=3)
    calls = 20000
    started = time.perf_counter()
    for i in range(calls):
        pm.observe_request(scope, method="GET", status_code=200, seconds=0.001 * (i % 50), sql_statements=3)
    cost = (time.perf_counter() - started) / calls

    # The cheapest request REST answers (no database), timed end to end; a real one is slower.
    durations = []
    for _ in range(400):
        started = time.perf_counter()
        client.get("/livez")
        durations.append(time.perf_counter() - started)
    p95 = sorted(durations)[int(0.95 * len(durations)) - 1]
    measured = f"recording costs {cost * 1e6:.1f} µs, p95 of /livez is {p95 * 1e6:.0f} µs"
    print(measured)
    assert cost < 0.01 * p95, measured


# ── Every process: pool, import and export ──────────────────────────────────────────────────────


def test_import_and_export_failures_by_format_and_stage():
    import_export_metrics.reset()
    try:
        import_export_metrics.record_stage(kind="export", stage="emitting", duration_ms=5, outcome="failed")
        import_export_metrics.record_job(
            kind="export", adapter_or_target="no-such-target", format_key="no-such", outcome="failed"
        )
        import_export_metrics.record_failure(kind="import", code="not-a-code", adapter_or_target="nope")
        samples = _samples(render(build_registry(service=_quiet_service())).decode())
    finally:
        import_export_metrics.reset()
    stages = [(labels, v) for n, labels, v in samples if n == "apiome_import_export_stage_runs_total"]
    assert stages == [({"kind": "export", "stage": "emitting", "outcome": "failed"}, 1.0)]
    jobs = [labels for n, labels, _ in samples if n == "apiome_import_export_jobs_total"]
    assert jobs == [{"kind": "export", "adapter": OTHER, "format": OTHER, "outcome": "failed"}]
    failures = [labels for n, labels, _ in samples if n == "apiome_import_export_failures_total"]
    assert failures == [{"kind": "import", "code": OTHER, "adapter": OTHER}]
    by_stage = [(labels, v) for n, labels, v in samples if n == "apiome_import_export_stage_failures_total"]
    assert by_stage == [({"kind": "import", "format": OTHER, "stage": OTHER}, 1.0)]


def test_imports_and_webhook_deliveries_by_outcome_and_no_made_up_one():
    def read() -> Dict[Tuple[str, str], float]:
        return {
            (n, labels["outcome"]): v
            for n, labels, v in _samples(render(build_registry(service=_quiet_service())).decode())
            if n in ("apiome_imports_total", "apiome_webhook_deliveries_total")
        }

    outcome_metrics.imports.reset()
    outcome_metrics.webhook_deliveries.reset()
    try:
        before = read()
        outcome_metrics.imports.add("imported_with_warnings")
        outcome_metrics.imports.add(f"made-up-{uuid.uuid4().hex}")
        outcome_metrics.count_webhook_delivery("retrying", 3)
        outcome_metrics.count_webhook_delivery("dead_letter")
        outcome_metrics.count_webhook_delivery("made-up")
        after = read()
    finally:
        outcome_metrics.imports.reset()
        outcome_metrics.webhook_deliveries.reset()
    assert set(before) == {
        *(("apiome_imports_total", o) for o in ("imported", "imported_with_warnings", "failed", OTHER)),
        *(("apiome_webhook_deliveries_total", o) for o in ("delivered", "retried", "gave_up", OTHER)),
    }
    assert set(before.values()) == {0.0}
    assert {key: v for key, v in after.items() if v} == {
        ("apiome_imports_total", "imported_with_warnings"): 1.0,
        ("apiome_imports_total", OTHER): 1.0,
        ("apiome_webhook_deliveries_total", "retried"): 3.0,
        ("apiome_webhook_deliveries_total", "gave_up"): 1.0,
        ("apiome_webhook_deliveries_total", OTHER): 1.0,
    }
    assert set(after) == set(before)


def test_request_threads_busy_out_of_the_most(monkeypatch):
    import anyio

    def read() -> Dict[str, float]:
        text = render(build_registry(http=HttpMetrics(), service=_quiet_service())).decode()
        return {n: v for n, _, v in _samples(text) if n.startswith("apiome_request_threads_")}

    monkeypatch.setattr(request_threads, "_pool", None)
    assert read() == {}, "a process that serves no requests has no such series"

    async def busy() -> Dict[str, float]:
        pool = anyio.CapacityLimiter(8)
        monkeypatch.setattr(request_threads, "_pool", pool)
        for borrower in range(4):
            pool.acquire_on_behalf_of_nowait(borrower)
        return read()

    # The thread that answers the collection is not counted.
    assert anyio.run(busy) == {"apiome_request_threads_busy": 3.0, "apiome_request_threads_max": 8.0}


def test_the_request_threads_published_are_the_pool_rest_sized(monkeypatch):
    import anyio
    import anyio.to_thread

    monkeypatch.setattr(request_threads, "_pool", None)

    async def serve() -> Tuple[int, Tuple[int, int]]:
        limit = request_threads.configure_request_thread_pool()
        # Read where REST answers a collection: on a thread of that pool.
        return limit, await anyio.to_thread.run_sync(request_threads.request_threads_in_use)

    limit, in_use = anyio.run(serve)
    assert in_use == (1, limit)


def test_pool_exhaustion_is_counted(monkeypatch):
    from app import database
    from app.config import settings

    monkeypatch.setattr(settings, "db_pool_max_in_use", 1)
    counter = database._InUseCounter()
    monkeypatch.setattr(database, "_IN_USE", counter)
    counter.take()
    with pytest.raises(database.ConnectionPoolExhausted):
        counter.take()
    samples = _samples(render(build_registry(service=_quiet_service())).decode())
    values = {n: v for n, _, v in samples if n.startswith("apiome_db_pool_")}
    assert values == {
        "apiome_db_pool_connections_in_use": 1.0,
        "apiome_db_pool_connections_max": 1.0,
        "apiome_db_pool_exhausted_total": 1.0,
    }


# ── Worker, scheduler and the job queue ─────────────────────────────────────────────────────────


def test_every_process_says_which_release_it_runs():
    from importlib.metadata import version

    text = render(build_registry(service=_quiet_service())).decode()
    told = [labels for name, labels, value in _samples(text) if name == "apiome_build_info" and value == 1]
    assert told == [{"version": version("apiome-rest")}]


@pytest.fixture
def not_installed(monkeypatch):
    """apiome-rest as the image has it: its source, and no installed package."""

    def missing(name: str) -> str:
        raise pm.PackageNotFoundError(name)

    monkeypatch.setattr(pm, "version", missing)
    pm._running_release.cache_clear()
    yield
    pm._running_release.cache_clear()


def _releases_told() -> List[str]:
    text = render(build_registry(service=_quiet_service())).decode()
    return [labels["version"] for name, labels, _ in _samples(text) if name == "apiome_build_info"]


def test_the_release_comes_from_pyproject_when_the_package_is_not_installed(not_installed):
    manifest = Path(__file__).resolve().parents[1] / "pyproject.toml"
    assert _releases_told() == [tomllib.loads(manifest.read_text())["project"]["version"]]


@pytest.mark.parametrize("text", [None, "not toml [", "[project]\n"])
def test_no_release_is_told_when_nothing_names_it(not_installed, monkeypatch, tmp_path, text):
    manifest = tmp_path / "pyproject.toml"
    if text is not None:
        manifest.write_text(text)
    monkeypatch.setattr(pm, "_MANIFEST", manifest)
    assert _releases_told() == []


def test_no_job_metrics_without_job_tasks():
    names = {n for n, _, _ in _samples(render(build_registry(service=_quiet_service())).decode())}
    assert not any(n.startswith(("apiome_job", "apiome_scheduler", "apiome_schedule_")) for n in names)


@pytest.mark.parametrize("task", ["job_runner", "job_scheduler"])
def test_leases_that_ran_out_by_kind_and_no_made_up_one(task):
    service = ServiceCollector(tasks=lambda: [task], queue_reader=lambda _w: ([], [], []))

    def read() -> Dict[str, float]:
        text = render(build_registry(service=service)).decode()
        return {labels["kind"]: v for n, labels, v in _samples(text) if n == "apiome_job_leases_expired_total"}

    outcome_metrics.job_leases_expired.reset()
    try:
        before = read()
        outcome_metrics.job_leases_expired.add("export.run", 2)
        outcome_metrics.job_leases_expired.add("made.up")
        outcome_metrics.job_leases_expired.add("made.up.too")
        after = read()
    finally:
        outcome_metrics.job_leases_expired.reset()
    assert set(before.values()) == {0.0} and {"export.run", OTHER} <= set(before)
    assert set(after) == set(before)
    assert {kind: v for kind, v in after.items() if v} == {"export.run": 2.0, OTHER: 2.0}


def test_worker_publishes_jobs_by_outcome_and_slots_by_pool(monkeypatch):
    from app import job_runner

    monkeypatch.setattr(
        job_runner,
        "runner_status",
        lambda: {
            "running": ["export.run"],
            "succeeded_total": 7,
            "failed_total": 2,
            "cancelled_total": 0,
            "timed_out_total": 1,
            "memory_killed_total": 0,
            "released_total": 0,
            "pools": {"default": {"size": 4, "running": 1}, "heavy": {"size": 1, "running": 1}},
            "listening": True,
        },
    )
    service = ServiceCollector(tasks=lambda: ["job_runner"], queue_reader=lambda _w: ([], [], []))
    samples = _samples(render(build_registry(service=service)).decode())
    finished = {labels["outcome"]: v for n, labels, v in samples if n == "apiome_job_runner_jobs_total"}
    assert finished["succeeded"] == 7.0 and finished["failed"] == 2.0 and finished["timed_out"] == 1.0
    slots = {labels["pool"]: v for n, labels, v in samples if n == "apiome_job_pool_slots"}
    busy = {labels["pool"]: v for n, labels, v in samples if n == "apiome_job_pool_slots_busy"}
    assert slots == {"default": 4.0, "heavy": 1.0}
    assert busy == {"default": 1.0, "heavy": 1.0}
    assert ("apiome_job_runner_listening", {}, 1.0) in samples


def _queue_rows():
    live = [
        {"kind": "export.run", "tenant_id": None, "all_tenants": 1, "queued": 5, "queued_due": 3,
         "running": 2, "oldest_queued_seconds": 42.5},
        {"kind": "export.run", "tenant_id": "00000000-0000-4000-8000-000000000002", "all_tenants": 0,
         "queued": 5, "queued_due": 3, "running": 2, "oldest_queued_seconds": 42.5},
        {"kind": "retired.kind", "tenant_id": None, "all_tenants": 1, "queued": 1, "queued_due": 1,
         "running": 0, "oldest_queued_seconds": 9.0},
    ]
    window = [
        {"kind": "export.run", "tenant_id": None, "all_tenants": 1, "succeeded": 10, "failed": 1,
         "cancelled": 0, "attempts": 13, "retried": 2, "lease_expiries": 0,
         "duration_percentiles": [1.5, 4.0, 6.0], "duration_max": 7.25},
    ]
    schedules = [
        {"name": "known.sweep", "lag_seconds": 12.0},
        {"name": "someone-elses.sweep", "lag_seconds": 99.0},
    ]
    return live, window, schedules


@pytest.fixture
def leader(monkeypatch):
    from app import job_metrics, job_scheduler

    monkeypatch.setattr(job_metrics, "registered_kind_names", lambda: ("export.run", "lint.run"))
    monkeypatch.setattr(job_metrics, "scheduled_names", lambda: ("known.sweep",))
    state = {"leader": True, "last_tick_at": time.time() - 3, "enqueued_total": 4, "skipped_total": 1}
    monkeypatch.setattr(job_scheduler, "scheduler_status", lambda: dict(state))
    return state


def test_the_active_scheduler_publishes_the_job_queue(leader):
    service = ServiceCollector(tasks=lambda: ["job_scheduler"], queue_reader=lambda _w: _queue_rows())
    text = render(build_registry(service=service)).decode()
    samples = _samples(text)

    def by_kind(name: str) -> Dict[str, float]:
        return {labels["kind"]: v for n, labels, v in samples if n == name}

    assert by_kind("apiome_jobs_waiting") == {"export.run": 3.0, "lint.run": 0.0, OTHER: 1.0}
    assert by_kind("apiome_jobs_running") == {"export.run": 2.0, "lint.run": 0.0, OTHER: 0.0}
    assert by_kind("apiome_jobs_oldest_waiting_seconds")["export.run"] == 42.5
    assert by_kind("apiome_jobs_retried_in_window")["export.run"] == 2.0
    finished = {(lb["kind"], lb["outcome"]): v for n, lb, v in samples if n == "apiome_jobs_finished_in_window"}
    assert finished[("export.run", "succeeded")] == 10.0 and finished[("export.run", "failed")] == 1.0
    run_time = {lb["quantile"]: v for n, lb, v in samples if n == "apiome_jobs_run_time_seconds"}
    assert run_time == {"0.5": 1.5, "0.95": 4.0, "0.99": 6.0, "1": 7.25}
    lag = {lb["schedule"]: v for n, lb, v in samples if n == "apiome_schedule_lag_seconds"}
    assert lag == {"known.sweep": 12.0}
    assert ("apiome_scheduler_leader", {}, 1.0) in samples
    assert ("apiome_scheduler_enqueued_total", {}, 4.0) in samples
    assert ("apiome_job_queue_read_ok", {}, 1.0) in samples
    # Never a tenant, never a kind this release does not know.
    assert "00000000-0000-4000-8000-000000000002" not in text
    assert "retired.kind" not in text and "someone-elses.sweep" not in text


def test_a_standby_scheduler_does_not_publish_the_queue(leader):
    leader["leader"] = False
    service = ServiceCollector(tasks=lambda: ["job_scheduler"], queue_reader=lambda _w: _queue_rows())
    samples = _samples(render(build_registry(service=service)).decode())
    assert ("apiome_scheduler_leader", {}, 0.0) in samples
    assert not any(n.startswith("apiome_jobs_") for n, _, _ in samples)


def test_an_unreadable_queue_is_reported_not_raised(leader):
    def broken(_window):
        raise RuntimeError("connection refused")

    service = ServiceCollector(tasks=lambda: ["job_scheduler"], queue_reader=broken)
    samples = _samples(render(build_registry(service=service)).decode())
    assert ("apiome_job_queue_read_ok", {}, 0.0) in samples
    assert not any(n.startswith("apiome_jobs_") for n, _, _ in samples)
    assert "apiome_db_pool_connections_in_use" in {n for n, _, _ in samples}


def test_role_app_serves_prometheus_on_metrics_and_json_on_status(monkeypatch):
    from app import ops_routes
    from app.role_runner import build_role_app

    monkeypatch.setattr(ops_routes, "_readiness_payload", lambda: (200, {"status": "ready"}))
    with TestClient(build_role_app("worker", run_lifespan=False)) as role_client:
        response = role_client.get("/metrics")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/plain")
        names = {n for n, _, _ in _samples(response.text)}
        assert "apiome_db_pool_connections_in_use" in names
        assert not any(n.startswith("apiome_http_") for n in names)
        assert role_client.get("/status").json()["role"] == "worker"
