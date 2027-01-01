"""Recording the alert rules and incidents in PostgreSQL (OPS-1.17, #8190, V524).

A fake metrics database plays a history minute by minute; the scheduled job records it. Every test
runs in one transaction that is always rolled back. Skipped when no database is reachable or V524
is not applied.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Tuple

import psycopg2
import pytest
from psycopg2.extras import RealDictCursor

from app import ops_incidents, ops_rules
from app.config import settings
from app.database import Database
from app.monitor_metrics import MetricsUnavailableError, Sample, SeriesData
from app.ops_incidents import list_incidents, process_alert_rules, read_record, read_rule_periods, set_lines
from tests.test_usage_index_db import _NoCommitConnection

pytestmark = pytest.mark.requires_db

M = 60
T0 = int(datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc).timestamp())


class Metrics:
    """A metrics database that began at T0. ``no_worker`` and ``dark`` hold minutes after it."""

    configured = True

    def __init__(self) -> None:
        self.no_worker: List[range] = []
        self.dark: List[range] = []
        self.down = False

    def query(self, _expr: str, _at: int) -> List[Sample]:
        return [Sample({}, float(T0))]

    def query_range(self, expr: str, start: int, end: int, step: int) -> List[SeriesData]:
        if self.down:
            raise MetricsUnavailableError("stopped")
        if expr != ops_rules.Q_RULE_WORKER_UP:
            return []
        minutes = [(t, (t - T0) // M) for t in range(start, end + 1, step)]
        points = {
            t: 0.0 if any(m in span for span in self.no_worker) else 1.0
            for t, m in minutes
            if not any(m in span for span in self.dark)
        }
        return [SeriesData({}, points)]


@pytest.fixture
def db(monkeypatch) -> Iterator[Database]:
    """A database over one transaction that is always rolled back, with nothing recorded in it."""
    try:
        conn = psycopg2.connect(settings.database_url, cursor_factory=RealDictCursor, connect_timeout=3)
    except psycopg2.OperationalError:
        pytest.skip("no database is reachable")
    with conn.cursor() as cursor:
        cursor.execute("SELECT to_regclass('apiome.ops_incident') AS t")
        if cursor.fetchone()["t"] is None:
            conn.close()
            pytest.skip("V524 is not applied")
        cursor.execute(
            "DELETE FROM apiome.ops_incident; DELETE FROM apiome.ops_rule_period; "
            "DELETE FROM apiome.ops_rule_evaluation; DELETE FROM apiome.ops_event"
        )
    database = Database()
    wrapped = _NoCommitConnection(conn)
    monkeypatch.setattr(database, "connect", lambda: wrapped)
    monkeypatch.setattr(settings, "backup_dir", None)
    yield database
    conn.rollback()
    conn.close()


def _run(db: Database, metrics: Metrics, minute: int) -> Dict[str, Any]:
    """Run the job so that ``minute`` (after T0) is the last one it works out."""
    now = datetime.fromtimestamp(T0 + (minute + 1) * M + 5, tz=timezone.utc)
    return process_alert_rules(db, metrics, now)  # type: ignore[arg-type]


def _times(incident: Dict[str, Any]) -> Tuple[Any, ...]:
    """Started, noticed and ended, in minutes after T0."""
    return tuple(
        None if incident[key] is None else int(datetime.fromisoformat(incident[key]).timestamp() - T0) // M
        for key in ("started_at", "noticed_at", "ended_at")
    )


def test_a_rule_made_to_fire_is_recorded_for_its_minutes_and_as_an_incident(db):
    metrics = Metrics()
    metrics.no_worker = [range(10, 25)]
    for minute in range(1, 41):
        _run(db, metrics, minute)
        if minute == 11:
            assert list_incidents(db) == []  # crossed, not fired yet
        if minute == 15:
            assert [_times(i) for i in list_incidents(db)] == [(10, 12, None)]
    (incident,) = list_incidents(db)
    assert _times(incident) == (10, 12, 25)
    assert incident["rules"] == [{"id": "no_worker", "name": "No worker answering"}]
    recorded = read_rule_periods(db, datetime.fromtimestamp(T0, tz=timezone.utc))
    (period,) = [p for p in recorded["periods"] if p.rule == "no_worker"]
    assert ((period.started - T0) // M, (period.fired - T0) // M, (period.ended - T0) // M) == (10, 12, 25)


def test_minutes_missed_while_nothing_ran_are_worked_out_by_the_next_run(db):
    metrics = Metrics()
    metrics.no_worker = [range(10, 25)]
    _run(db, metrics, 5)
    # The worker that records is the one that was down: nothing ran until minute 40.
    assert _run(db, metrics, 40)["minutes"] == 35
    assert [_times(i) for i in list_incidents(db)] == [(10, 12, 25)]


def test_a_catch_up_too_long_for_one_run_is_finished_by_the_next(db, monkeypatch):
    metrics = Metrics()
    metrics.no_worker = [range(1430, 1450)]  # over the end of the first day
    monkeypatch.setattr(ops_incidents, "RUN_SECONDS", 0.0)
    assert [_run(db, metrics, 3000)["minutes"] for _ in range(4)] == [1440, 1440, 120, 0]
    assert [_times(i) for i in list_incidents(db)] == [(1430, 1432, 1450)]


def test_a_metrics_database_that_does_not_answer_leaves_the_minutes_for_later(db):
    metrics = Metrics()
    metrics.no_worker = [range(10, 25)]
    _run(db, metrics, 5)
    metrics.down = True
    assert _run(db, metrics, 30)["skipped"] == "the metrics database did not answer"
    metrics.down = False
    _run(db, metrics, 31)
    assert [_times(i) for i in list_incidents(db)] == [(10, 12, 25)]


def test_an_incident_keeps_its_lines_while_it_grows_and_when_it_starts_again(db):
    metrics = Metrics()
    metrics.no_worker = [range(10, 25), range(28, 33), range(60, 70)]
    _run(db, metrics, 15)
    (incident,) = list_incidents(db)
    set_lines(db, incident["id"], {"saw": "Imports stood still"})
    _run(db, metrics, 27)
    assert _times(list_incidents(db)[0]) == (10, 12, 25)
    _run(db, metrics, 90)
    later, first = list_incidents(db)
    assert first["id"] == incident["id"] and first["saw"] == "Imports stood still"
    assert _times(first) == (10, 12, 33)
    assert _times(later) == (60, 62, 70) and later["saw"] is None


def test_a_gap_in_the_history_is_not_quiet_and_ends_an_incident(db):
    metrics = Metrics()
    metrics.no_worker = [range(10, 25)]
    metrics.dark = [range(20, 40)]
    _run(db, metrics, 60)
    assert [_times(i) for i in list_incidents(db)] == [(10, 12, 20)]
    recorded = read_rule_periods(db, datetime.fromtimestamp(T0, tz=timezone.utc))
    assert [p.state for p in recorded["periods"] if p.rule == "no_worker"] == ["off_target", "not_read"]
    # 60 minutes worked out, 20 of them not read, 10 off target.
    assert read_record(db)["figures"]["time_on_target"] == pytest.approx(100 * (1 - 10 / 40))


def test_two_runs_at_once_record_the_minutes_once(db, monkeypatch):
    metrics = Metrics()
    metrics.no_worker = [range(10, 25)]
    _run(db, metrics, 5)
    real = ops_incidents.evaluate_rules

    def beaten(*args: Any) -> Any:
        monkeypatch.setattr(ops_incidents, "evaluate_rules", real)
        _run(db, metrics, 40)  # another worker finishes while this one reads
        return real(*args)

    monkeypatch.setattr(ops_incidents, "evaluate_rules", beaten)
    assert _run(db, metrics, 40)["minutes"] == 0
    assert len(list_incidents(db)) == 1


def test_the_lines_are_written_changed_and_cleared_with_the_time(db):
    metrics = Metrics()
    metrics.no_worker = [range(10, 25)]
    _run(db, metrics, 40)
    (incident,) = list_incidents(db)
    assert incident["lines_updated_at"] is None
    written = set_lines(db, incident["id"], {"saw": " Imports\nstood still ", "cause": "Killed for memory"})
    assert (written["saw"], written["cause"], written["changed"]) == ("Imports stood still", "Killed for memory", None)
    assert written["lines_updated_at"] is not None
    changed = set_lines(db, incident["id"], {"cause": "", "changed": "More memory"})
    assert (changed["saw"], changed["cause"], changed["changed"]) == ("Imports stood still", None, "More memory")
    assert set_lines(db, "00000000-0000-4000-8000-0000000000ff", {"saw": "x"}) is None


def test_the_track_record_adds_up_the_recorded_incidents(db):
    metrics = Metrics()
    metrics.no_worker = [range(10, 25), range(100, 130)]
    deploy = datetime.fromtimestamp(T0, tz=timezone.utc)
    for service, version, after in (("rest-api", "1.0", 0), ("rest-worker", "1.0", 1), ("rest-api", "1.1", 90)):
        db.execute_query(
            "INSERT INTO apiome.ops_event (occurred_at, kind, service, summary, version) "
            "VALUES (%s, 'deploy', %s, 'deployed', %s) RETURNING id",
            (deploy + timedelta(minutes=after), service, version),
        )
    _run(db, metrics, 199)
    record = read_record(db)
    figures = record["figures"]
    by_hand = sum(_times(i)[2] - _times(i)[0] for i in list_incidents(db))
    assert by_hand == 45 == figures["minutes_off"]
    # The record began a minute after the first reading and holds 199 minutes.
    assert figures["time_on_target"] == pytest.approx(100 * (1 - 45 / 199))
    assert (figures["deploys"], figures["deploys_needing_fix"]) == (2, 2)
    assert [i["rules"][0]["id"] for i in record["incidents"]] == ["no_worker", "no_worker"]


def test_old_periods_are_deleted_and_incidents_are_kept(db):
    metrics = Metrics()
    metrics.no_worker = [range(10, 25)]
    _run(db, metrics, 40)
    db.execute_query(
        "UPDATE apiome.ops_rule_evaluation SET evaluated_until = %s RETURNING singleton",
        (datetime.fromtimestamp(T0 + 101 * 86400, tz=timezone.utc),),
    )
    _run(db, metrics, 101 * 1440 + 1)
    recorded = read_rule_periods(db, datetime.fromtimestamp(T0, tz=timezone.utc))
    assert not [p for p in recorded["periods"] if p.state == "off_target"]
    assert len(list_incidents(db)) == 1
