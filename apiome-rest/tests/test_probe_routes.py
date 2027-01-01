"""Where the outside probe reports (OPS-1.14, #8187).

Pins :mod:`app.probe_routes`, :mod:`app.probe_readings` and :meth:`app.monitor_metrics.MetricsStore.write`:

* a wrong or missing probe token is refused and nothing is recorded; no other credential opens the route;
* a reading is written at its own time, as answered in time, answered slowly or failed;
* only an address and a step of the fixed lists reach the metrics database;
* a reading too old, or ahead of the clock, is left out;
* when the metrics database does not take the readings, the answer is 503 and the probe sends again.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List

import httpx
import pytest
from fastapi.testclient import TestClient

from app import probe_readings, probe_routes
from app.config import settings
from app.main import app
from app.monitor_metrics import MetricsStore, MetricsUnavailableError
from app.probe_readings import LEVEL_FAILED, LEVEL_IN_TIME, LEVEL_SLOW, level_of, to_lines

client = TestClient(app)

_TOKEN = "probe-token-of-at-least-32-characters"
_PATH = "/v1/admin/probe-readings"


class RecordingStore:
    """Stands in for the metrics database: keeps what was written."""

    def __init__(self) -> None:
        self.writes: List[Dict[str, Any]] = []
        self.down = False

    def write(self, lines, backfill: bool = False) -> None:
        if self.down:
            raise MetricsUnavailableError("stopped")
        self.writes.append({"lines": list(lines), "backfill": backfill})


@pytest.fixture
def store(monkeypatch) -> RecordingStore:
    fake = RecordingStore()
    monkeypatch.setattr(settings, "probe_token", _TOKEN)
    monkeypatch.setattr(settings, "probe_slow_seconds", 1.0)
    monkeypatch.setattr(probe_routes, "metrics_store", lambda: fake)
    return fake


def _answered(address: str = "app", at: int = 0, wait: float = 0.05, status: int = 200) -> Dict[str, Any]:
    return {
        "address": address,
        "at": at or int(time.time()),
        "status": status,
        "failed_at": None,
        "lookup_seconds": 0.007,
        "connect_seconds": 0.002,
        "handshake_seconds": 0.004,
        "wait_seconds": wait,
    }


def _failed(address: str = "app", at: int = 0, step: str = "connect") -> Dict[str, Any]:
    at = at or int(time.time())
    return {"address": address, "at": at, "status": None, "failed_at": step, "lookup_seconds": 0.007}


def _post(readings, **headers):
    return client.post(_PATH, json={"readings": readings}, headers=headers)


# ---------------------------------------------------------------------------------------------
# Who may report
# ---------------------------------------------------------------------------------------------


def test_a_report_without_a_token_is_refused_and_nothing_is_recorded(store):
    response = _post([_answered()])
    assert response.status_code == 401
    assert store.writes == []


@pytest.mark.parametrize("token", ["wrong", _TOKEN[:-1], _TOKEN + "x", "tökén"])
def test_a_wrong_token_is_refused_and_nothing_is_recorded(store, token):
    response = client.post(_PATH, json={"readings": [_answered()]}, headers={"X-Probe-Token": token.encode("utf-8")})
    assert response.status_code == 403
    assert store.writes == []


def test_a_wrong_token_is_refused_before_the_report_is_read(store):
    assert client.post(_PATH, content=b"not json", headers={"X-Probe-Token": "wrong"}).status_code == 403
    assert client.post(_PATH, json={"readings": [{"address": "nowhere"}]}).status_code == 401
    assert store.writes == []


def test_no_other_credential_opens_the_route(store, monkeypatch):
    monkeypatch.setattr(settings, "internal_service_token", "internal-service-token")
    for headers in (
        {"X-Internal-Service-Token": "internal-service-token"},
        {"X-API-Key": "sk_devseed" + "0" * 58},
        {"Authorization": f"Bearer {_TOKEN}"},
        {"X-Admin-Session": _TOKEN},
    ):
        assert _post([_answered()], **headers).status_code == 401, headers
    assert store.writes == []


def test_without_a_configured_token_the_route_is_closed(store, monkeypatch):
    for unset in (None, "", "   "):
        monkeypatch.setattr(settings, "probe_token", unset)
        assert _post([_answered()], **{"X-Probe-Token": _TOKEN}).status_code == 503
        assert _post([_answered()], **{"X-Probe-Token": ""}).status_code == 503
    assert store.writes == []


def test_a_short_or_shared_token_stops_the_service_from_starting(monkeypatch):
    monkeypatch.setattr(settings, "probe_token", None)
    assert probe_routes.probe_settings_problem() is None
    monkeypatch.setattr(settings, "probe_token", "short")
    with pytest.raises(RuntimeError, match="shorter than 32"):
        probe_routes.validate_probe_settings()
    monkeypatch.setattr(settings, "probe_token", _TOKEN)
    assert probe_routes.probe_settings_problem() is None
    for name in ("internal_service_token", "admin_password", "monitor_password"):
        monkeypatch.setattr(settings, name, _TOKEN)
        assert "a token of its own" in (probe_routes.probe_settings_problem() or ""), name
        monkeypatch.setattr(settings, name, None)


def test_only_a_post_is_accepted(store):
    for method in ("GET", "PUT", "DELETE"):
        assert client.request(method, _PATH, headers={"X-Probe-Token": _TOKEN}).status_code == 405


# ---------------------------------------------------------------------------------------------
# What is recorded
# ---------------------------------------------------------------------------------------------


def test_a_report_is_written_at_each_readings_own_time(store):
    now = int(time.time())
    response = _post([_answered("app", now - 60), _failed("api", now)], **{"X-Probe-Token": _TOKEN})
    assert response.status_code == 200
    assert response.json() == {"recorded": 2, "refused": 0}
    (write,) = store.writes
    assert write["backfill"] is False
    assert write["lines"] == [
        f'apiome_outside_probe_level{{address="app"}} 0 {(now - 60) * 1000}',
        f'apiome_outside_probe_step_seconds{{address="app",step="lookup"}} 0.007000 {(now - 60) * 1000}',
        f'apiome_outside_probe_step_seconds{{address="app",step="connect"}} 0.002000 {(now - 60) * 1000}',
        f'apiome_outside_probe_step_seconds{{address="app",step="handshake"}} 0.004000 {(now - 60) * 1000}',
        f'apiome_outside_probe_step_seconds{{address="app",step="wait"}} 0.050000 {(now - 60) * 1000}',
        # Nothing answered: failed, and no time to a first byte.
        f'apiome_outside_probe_level{{address="api"}} 2 {now * 1000}',
    ]


def test_in_time_slow_and_failed():
    assert level_of(_answered(wait=0.05), 1.0) == LEVEL_IN_TIME
    assert level_of(_answered(status=302), 1.0) == LEVEL_IN_TIME
    # 0.007 + 0.002 + 0.004 + 0.99 is over a second: all steps count, not the wait alone.
    assert level_of(_answered(wait=0.99), 1.0) == LEVEL_SLOW
    assert level_of(_answered(wait=0.99), 2.0) == LEVEL_IN_TIME
    for status in (404, 500, 502, 503):
        assert level_of(_answered(status=status), 1.0) == LEVEL_FAILED
    for step in ("lookup", "connect", "handshake", "wait"):
        assert level_of(_failed(step=step), 1.0) == LEVEL_FAILED
    # An answer that was not HTTP: a status is missing though no step is named.
    assert level_of({"status": None, "failed_at": None}, 1.0) == LEVEL_FAILED


def test_the_slow_limit_is_the_installations(store, monkeypatch):
    monkeypatch.setattr(settings, "probe_slow_seconds", 0.01)
    _post([_answered()], **{"X-Probe-Token": _TOKEN})
    assert store.writes[0]["lines"][0].split()[1] == "1"


def test_readings_kept_while_the_proxy_was_down_arrive_late_and_are_written(store):
    now = int(time.time())
    late = [_failed("app", now - 3600 + minute * 60, "connect") for minute in range(3)]
    response = _post(late + [_answered("app", now)], **{"X-Probe-Token": _TOKEN})
    assert response.json() == {"recorded": 4, "refused": 0}
    (write,) = store.writes
    # The metrics database is told to forget the answers it gave about those minutes.
    assert write["backfill"] is True
    assert [line.split()[-1] for line in write["lines"][:3]] == [str((now - 3600 + m * 60) * 1000) for m in range(3)]


def test_a_reading_of_another_day_or_ahead_of_the_clock_is_left_out(store):
    now = int(time.time())
    response = _post(
        [_answered("app", now - 2 * 86400), _answered("api", now + 3600), _answered("mcp", now)],
        **{"X-Probe-Token": _TOKEN},
    )
    assert response.json() == {"recorded": 1, "refused": 2}
    assert all('address="mcp"' in line for line in store.writes[0]["lines"])


def test_nothing_a_caller_sent_is_written_as_text(store):
    bad = [
        dict(_answered(), address='app"} 0\napiome_jobs_waiting{kind="x'),
        dict(_answered(), address="status"),
        dict(_answered(), failed_at='wait",x="'),
        dict(_answered(), wait_seconds="1e3"),
        dict(_answered(), wait_seconds=-1),
        dict(_answered(), status=99),
        dict(_answered(), at="now"),
        dict(_answered(), job="rest"),
    ]
    for reading in bad:
        assert _post([reading], **{"X-Probe-Token": _TOKEN}).status_code == 422, reading
    assert store.writes == []
    # The free text a probe may send is not stored.
    _post([dict(_failed(), error='x"} 1\nup{job="rest')], **{"X-Probe-Token": _TOKEN})
    (line,) = store.writes[0]["lines"]
    assert line.startswith('apiome_outside_probe_level{address="app"} 2 ')
    # Nor is an address the lines are not built for, should one get past the route.
    lines, refused, _ = to_lines([dict(_answered(), address='x"y')], time.time(), 1.0)
    assert (lines, refused) == ([], 1)


def test_a_report_is_bounded(store):
    assert _post([], **{"X-Probe-Token": _TOKEN}).status_code == 422
    many = [_answered()] * (probe_routes.MAX_READINGS + 1)
    assert _post(many, **{"X-Probe-Token": _TOKEN}).status_code == 422
    assert store.writes == []


def test_when_the_metrics_database_does_not_take_them_the_probe_is_told_to_send_again(store):
    store.down = True
    response = _post([_answered()], **{"X-Probe-Token": _TOKEN})
    assert response.status_code == 503
    assert "Send them again" in response.json()["detail"]


def test_the_route_is_in_the_published_api():
    operation = app.openapi()["paths"][_PATH]["post"]
    assert operation["tags"] == ["ops"]
    assert {"401", "403", "503"} <= set(operation["responses"])


# ---------------------------------------------------------------------------------------------
# The write to the metrics database
# ---------------------------------------------------------------------------------------------


def _metrics_database(requests: List[httpx.Request], status: int = 204) -> MetricsStore:
    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status, text="" if status == 204 else "cannot parse")

    return MetricsStore("http://metrics.test:8428/", 1.0, client=httpx.Client(transport=httpx.MockTransport(handle)))


def test_readings_go_to_the_import_path_in_the_prometheus_text_format():
    requests: List[httpx.Request] = []
    database = _metrics_database(requests)
    database.write(['apiome_outside_probe_level{address="app"} 0 1800000000000'])
    (request,) = requests
    assert (request.method, str(request.url)) == ("POST", "http://metrics.test:8428/api/v1/import/prometheus")
    assert request.content == b'apiome_outside_probe_level{address="app"} 0 1800000000000\n'


def test_late_readings_are_made_findable_and_then_the_kept_answers_are_forgotten():
    requests: List[httpx.Request] = []
    database = _metrics_database(requests)
    database.write(['apiome_outside_probe_level{address="app"} 2 1800000000000'], backfill=True)
    # In this order, and each a POST: the database answers 405 to a GET on the last two.
    assert [(request.method, request.url.path) for request in requests] == [
        ("POST", "/api/v1/import/prometheus"),
        ("POST", "/internal/force_flush"),
        ("POST", "/internal/resetRollupResultCache"),
    ]


def test_late_readings_stay_written_when_the_database_will_not_forget_its_answers():
    asked: List[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(204 if request.url.path.startswith("/api/") else 405)

    database = MetricsStore("http://metrics.test:8428", 1.0, client=httpx.Client(transport=httpx.MockTransport(handle)))
    database.write(["x 1 1"], backfill=True)  # Does not raise: the readings are in.
    assert asked == ["/api/v1/import/prometheus", "/internal/force_flush"]


def test_nothing_to_write_asks_nothing():
    requests: List[httpx.Request] = []
    _metrics_database(requests).write([])
    assert requests == []


def test_a_refusal_or_no_address_is_an_error():
    with pytest.raises(MetricsUnavailableError, match="answered 400"):
        _metrics_database([], status=400).write(["x 1 1"])
    with pytest.raises(MetricsUnavailableError, match="APIOME_METRICS_URL"):
        MetricsStore(None, 1.0).write(["x 1 1"])


def test_record_readings_counts_what_was_written():
    fake = RecordingStore()
    now = 1_800_000_000
    readings = [_answered("app", now), _answered("api", now - 3 * 86400)]
    assert probe_readings.record_readings(fake, readings, now) == (1, 1)  # type: ignore[arg-type]
