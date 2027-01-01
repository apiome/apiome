"""Incidents and the track record (OPS-1.17, #8190): what needs no database.

Pins :mod:`app.ops_incidents` (which periods make an incident, which deploys needed a fix, the 90
days against a hand count) and who may use :mod:`app.ops_incident_routes`. The recording itself runs
against PostgreSQL in ``test_ops_incidents_db.py``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import pytest
from fastapi.testclient import TestClient

from app import ops_incident_routes
from app.config import settings
from app.main import app
from app.monitor_metrics import MetricsUnavailableError
from app.ops_incidents import (
    MAX_LINE_LENGTH,
    Incident,
    deploys_from_events,
    group_incidents,
    process_alert_rules,
    set_lines,
    track_record,
    unread_spans,
)
from app.ops_rules import NOT_READ, OFF_TARGET, RULES, Period
from tests.test_monitor_panels import _ADMIN_SECRET, _MONITOR_SECRET, _mint

M = 60
DAY = 86400
T0 = int(datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc).timestamp())


def _off(rule: str, start: int, fired: Optional[int], end: Optional[int]) -> Period:
    """A period in minutes after T0."""
    at = [None if m is None else T0 + m * M for m in (start, fired, end)]
    return Period(rule, OFF_TARGET, at[0] or 0, at[1], at[2])


# ----- incidents ----------------------------------------------------------------------------


def test_an_incident_starts_with_the_line_and_is_noticed_when_a_rule_fires():
    (incident,) = group_incidents([_off("slow_requests", 0, 5, 44)])
    assert incident == Incident(T0, T0 + 5 * M, T0 + 44 * M, ("slow_requests",))


def test_rules_that_overlap_are_one_incident():
    (incident,) = group_incidents(
        [_off("slow_requests", 3, 8, 40), _off("job_waiting", 0, 9, 20), _off("failed_requests", 30, 35, 50)]
    )
    assert incident == Incident(T0, T0 + 8 * M, T0 + 50 * M, ("job_waiting", "slow_requests", "failed_requests"))


def test_five_minutes_apart_is_one_and_six_is_two():
    first = _off("no_worker", 0, 2, 10)
    assert len(group_incidents([first, _off("no_worker", 15, 17, 20)])) == 1
    assert len(group_incidents([first, _off("no_worker", 16, 18, 20)])) == 2


def test_an_incident_goes_on_while_one_of_its_rules_does():
    (incident,) = group_incidents([_off("no_worker", 0, 2, None), _off("job_waiting", 10, 11, 12)])
    assert incident.ended is None


def test_what_makes_no_incident():
    periods = [
        _off("slow_requests", 0, None, 4),  # never fired
        _off("backup_missed", 0, 0, 130),  # nobody is badly served yet
        _off("disk_full", 0, 5, None),
        _off("certificate_ending", 0, None, None),
        _off("a_rule_of_another_release", 0, 1, 2),
        Period("slow_requests", NOT_READ, T0, None, None),
    ]
    assert group_incidents(periods) == []


# ----- deploys ------------------------------------------------------------------------------


def _deploys(*events: Any, incidents: Any = ()) -> List[Any]:
    rows = [{"occurred_at": datetime.fromtimestamp(T0 + m * M, tz=timezone.utc), "version": v} for m, v in events]
    found = deploys_from_events(rows, [Incident(T0 + m * M, T0 + m * M, None, ("no_worker",)) for m in incidents])
    return [(d["version"], d["needed_fix"]) for d in found]


def test_the_services_of_one_release_are_one_deploy():
    assert _deploys((0, "1.0"), (1, "1.0"), (59, "1.0"), (200, "1.1")) == [("1.0", False), ("1.1", False)]


def test_going_back_to_an_earlier_version_says_the_deploy_needed_a_fix():
    assert _deploys((0, "1.0"), (100, "1.1"), (130, "1.0")) == [("1.0", False), ("1.1", True), ("1.0", False)]


def test_an_incident_in_the_hour_after_counts_against_the_latest_deploy():
    events = ((0, "1.0"), (100, "1.1"), (130, "1.2"))
    assert _deploys(*events, incidents=[190]) == [("1.0", False), ("1.1", False), ("1.2", True)]
    assert _deploys(*events, incidents=[191, 99]) == [(v, False) for v in ("1.0", "1.1", "1.2")]


# ----- the 90 days ----------------------------------------------------------------------------


def _at(days_ago: int, minute: int = 0) -> int:
    midnight = T0 - T0 % DAY
    return midnight - days_ago * DAY + minute * M


def test_time_on_target_matches_a_hand_count():
    """44, 18 and 71 minutes off in the last 90 days: 133 of them, counted by hand."""
    incidents = [
        Incident(_at(61, 600), _at(61, 612), _at(61, 671), ("database_unreachable",)),
        Incident(_at(23, 300), _at(23, 303), _at(23, 318), ("failed_requests",)),
        Incident(_at(0, 60), _at(0, 68), _at(0, 104), ("job_waiting",)),
    ]
    record = track_record(incidents, [], _at(200), T0)
    figures = record["figures"]
    # Today up to noon, and the 89 days before it.
    watched = 89 * 1440 + 720
    assert figures["minutes_off"] == 133
    assert figures["time_on_target"] == pytest.approx(100 * (1 - 133 / watched))
    assert (figures["incidents"], figures["noticed_after"], figures["back_after"]) == (3, 8 * M, 44 * M)

    days = record["days"]
    assert len(days) == 90 and days[-1]["day"] == "2027-01-02" and days[0]["day"] == "2026-10-05"
    assert sum(day["minutes_off"] for day in days) == 133
    assert [d["day"] for d in days if d["state"] == "off_target"] == ["2026-11-02", "2026-12-10", "2027-01-02"]
    assert days[-1] == {"day": "2027-01-02", "state": "off_target", "minutes_off": 44, "incidents": 1, "longest": 44}


def test_an_incident_over_midnight_is_split_between_its_days():
    record = track_record([Incident(_at(3, 1430), _at(3, 1431), _at(2, 20), ("no_worker",))], [], _at(50), T0)
    off = {d["day"]: (d["minutes_off"], d["longest"]) for d in record["days"] if d["state"] == "off_target"}
    assert off == {"2026-12-30": (10, 30), "2026-12-31": (20, 30)}
    assert record["figures"]["minutes_off"] == 30 and record["figures"]["incidents"] == 1


def test_an_incident_that_goes_on_counts_up_to_the_last_minute_worked_out():
    record = track_record([Incident(T0 - 30 * M, T0 - 28 * M, None, ("no_worker",))], [], _at(5), T0)
    assert record["figures"]["minutes_off"] == 30
    assert record["figures"]["back_after"] is None


def test_a_young_installation_is_measured_over_the_time_it_has():
    record = track_record([Incident(T0 - 60 * M, T0 - 59 * M, T0 - 30 * M, ("no_worker",))], [], T0 - 300 * M, T0)
    assert record["figures"]["time_on_target"] == pytest.approx(90.0)
    assert [d["state"] for d in record["days"][-2:]] == ["none", "off_target"]


def _unread(start: int, end: Optional[int], but: str = "") -> List[Period]:
    """Every incident rule but one not read, in epoch seconds."""
    return [Period(r.id, NOT_READ, start, None, end) for r in RULES if r.incident and r.id != but]


def test_a_time_is_unread_only_while_no_incident_rule_was_read():
    assert unread_spans(_unread(T0, T0 + 10 * M), T0 + 60 * M) == [(T0, T0 + 10 * M)]
    assert unread_spans(_unread(T0, None), T0 + 60 * M) == [(T0, T0 + 60 * M)]
    partly = _unread(T0, T0 + 30 * M, but="no_worker")
    assert unread_spans(partly, T0 + 60 * M) == []
    late = Period("no_worker", NOT_READ, T0 + 20 * M, None, T0 + 50 * M)
    assert unread_spans([*partly, late], T0 + 60 * M) == [(T0 + 20 * M, T0 + 30 * M)]


def test_time_nothing_was_read_for_counts_neither_way():
    incident = Incident(_at(1, 0), _at(1, 2), _at(1, 72), ("no_worker",))
    # Nine whole days and half of another were not read.
    unread = unread_spans(_unread(_at(20), _at(11, 720)), T0)
    record = track_record([incident], [], _at(200), T0, unread)
    watched = 89 * 1440 + 720 - 9 * 1440 - 720
    assert record["figures"]["time_on_target"] == pytest.approx(100 * (1 - 72 / watched))
    days = {d["day"]: (d["state"], d["minutes_off"]) for d in record["days"]}
    assert [day for day, (state, _) in days.items() if state == "none"] == [f"2026-12-{n}" for n in range(13, 22)]
    assert days["2026-12-13"] == ("none", None)
    assert days["2026-12-22"] == ("on_target", 0), "half of it was read"


def test_an_unread_minute_inside_an_incident_stays_off_target():
    incident = Incident(T0 - 60 * M, T0 - 58 * M, T0 - 30 * M, ("no_worker",))
    record = track_record([incident], [], T0 - 100 * M, T0, [(T0 - 50 * M, T0 - 47 * M), (T0 - 20 * M, T0 - 10 * M)])
    assert record["figures"]["minutes_off"] == 30
    assert record["figures"]["time_on_target"] == pytest.approx(100 * (1 - 30 / 90))


def test_nothing_read_at_all_has_no_time_on_target():
    record = track_record([], [], _at(200), T0, [(_at(200), T0)])
    assert record["figures"]["time_on_target"] is None and record["figures"]["incidents"] is None
    assert {d["state"] for d in record["days"]} == {"none"}


def test_nothing_worked_out_has_no_time_on_target():
    figures = track_record([], [], None, T0)["figures"]
    assert figures["time_on_target"] is None and figures["incidents"] is None


def test_deploys_are_counted_by_week_from_monday():
    monday = int(datetime(2026, 12, 28, tzinfo=timezone.utc).timestamp())  # T0 is a Saturday
    at = [monday - 13 * 7 * DAY, monday - 1, monday, monday + DAY]
    deploys = [{"at": t, "version": str(t), "needed_fix": t == monday} for t in at]
    record = track_record([], deploys, _at(200), T0)
    weeks = record["weeks"]
    assert len(weeks) == 13
    assert weeks[-1] == {"week": "2026-12-28", "deploys": 2, "needed_fix": 1}
    assert weeks[-2] == {"week": "2026-12-21", "deploys": 1, "needed_fix": 0}
    figures = record["figures"]
    assert (figures["deploys"], figures["deploys_needing_fix"]) == (3, 1)
    assert figures["needing_fix_share"] == pytest.approx(100 / 3)


# ----- when the metrics database is not there ---------------------------------------------------


class _NoStore:
    configured = False


class _Silent:
    configured = True

    def query(self, *_a: Any) -> List[Any]:
        raise MetricsUnavailableError("stopped")


class _EmptyDb:
    def execute_query(self, *_a: Any) -> List[Any]:
        return []


def test_without_metrics_the_job_does_nothing_and_says_why():
    assert process_alert_rules(None, _NoStore()) == {"skipped": "APIOME_METRICS_URL is not set"}  # type: ignore[arg-type]
    result = process_alert_rules(_EmptyDb(), _Silent())  # type: ignore[arg-type]
    assert result["skipped"] == "the metrics database did not answer"


# ----- the admin routes -------------------------------------------------------------------------

client = TestClient(app)
_ID = "00000000-0000-4000-8000-0000000000a1"
_URL = f"/v1/admin/incidents/{_ID}/lines"


@pytest.fixture(autouse=True)
def _sites(monkeypatch):
    """Both sites on, each with its own password and key."""
    monkeypatch.setattr(settings, "monitor_password", "monitor-password")
    monkeypatch.setattr(settings, "monitor_session_secret", _MONITOR_SECRET)
    monkeypatch.setattr(settings, "admin_password", "admin-password")
    monkeypatch.setattr(settings, "admin_session_secret", _ADMIN_SECRET)
    monkeypatch.setattr("app.admin_session.is_admin_session_revoked", lambda jti: False)


@pytest.fixture
def written(monkeypatch) -> List[Any]:
    """What the routes were asked to write; only the incident ``_ID`` exists."""
    calls: List[Any] = []

    def write(_db: Any, incident_id: str, lines: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        calls.append((incident_id, lines))
        if incident_id != _ID:
            return None
        now = datetime(2027, 1, 2, tzinfo=timezone.utc)
        times = {"started_at": now, "noticed_at": now, "ended_at": now + timedelta(hours=1), "lines_updated_at": now}
        return {"id": incident_id, **times, "rules": [], "saw": None, "cause": None, "changed": None, **lines}

    monkeypatch.setattr(ops_incident_routes, "set_lines", write)
    monkeypatch.setattr(ops_incident_routes, "list_incidents", lambda _db, limit: [])
    return calls


def _admin() -> Dict[str, str]:
    return {"X-Admin-Session": _mint(_ADMIN_SECRET, v=2, sub="admin")}


def test_an_admin_session_writes_the_lines(written):
    response = client.put(_URL, json={"saw": "Search was slow", "cause": ""}, headers=_admin())
    assert response.status_code == 200
    assert response.json()["saw"] == "Search was slow" and response.json()["lines_updated_at"]
    assert written == [(_ID, {"saw": "Search was slow", "cause": ""})]
    assert client.get("/v1/admin/incidents", headers=_admin()).json() == {"incidents": []}


def test_the_same_request_with_a_monitor_session_is_refused(written):
    body = {"saw": "Search was slow"}
    monitor = _mint()
    assert client.put(_URL, json=body, headers={"X-Monitor-Session": monitor}).status_code == 405
    assert client.put(_URL, json=body, headers={"Cookie": f"monitor_session={monitor}"}).status_code == 405
    # Nor does a monitor token pass for an admin session, or help one along.
    assert client.put(_URL, json=body, headers={"X-Admin-Session": monitor}).status_code == 403
    assert client.put(_URL, json=body, headers={**_admin(), "X-Monitor-Session": monitor}).status_code == 405
    assert client.get("/v1/admin/incidents", headers={"X-Monitor-Session": monitor}).status_code == 401
    assert written == []


def test_nobody_else_writes_either(written):
    assert client.put(_URL, json={"saw": "x"}).status_code == 401
    assert client.put(_URL, json={"saw": "x"}, headers={"X-API-Key": "sk_devseed" + "0" * 58}).status_code == 401
    assert written == []


def test_a_line_too_long_or_an_unknown_incident(written):
    assert client.put(_URL, json={"saw": "x" * (MAX_LINE_LENGTH + 1)}, headers=_admin()).status_code == 422
    other = _URL.replace(_ID, _ID[:-1] + "2")
    assert client.put(other, json={"saw": "x"}, headers=_admin()).status_code == 404
    assert client.put(_URL.replace(_ID, "nope"), json={"saw": "x"}, headers=_admin()).status_code == 422


@pytest.mark.parametrize("lines", [{}, {"started_at": "2027-01-01"}, {"saw": "x" * (MAX_LINE_LENGTH + 1)}])
def test_lines_that_cannot_be_written(lines):
    with pytest.raises(ValueError):
        set_lines(_EmptyDb(), _ID, lines)


def test_an_empty_body_is_a_422():
    assert client.put(_URL, json={}, headers=_admin()).status_code == 422
