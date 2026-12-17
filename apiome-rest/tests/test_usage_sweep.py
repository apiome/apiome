"""The usage index sweep — RDG-1.1 (#5759).

Unit tests over a recording fake database: the advisory lock gates the tick and is always
released, the V290 / V503 functions run in order with the configured grace and batch — one rollup
statement per open day, each purge repeated until it comes back short or the time budget runs out
(RDB-23, #7792) — and
``python -m app.usage_sweep`` prints the tick as JSON. ``test_usage_index_db.py`` runs the same
tick against the real schema.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import pytest

from app import usage_sweep
from app.config import Settings
from app.usage_sweep import SWEEP_LOCK_KEY, UsageSweepResult, main, run_usage_sweep, run_usage_sweep_with_settings

PURGED = {"hourly": 3, "samples": 1, "daily": 2, "fields": 4, "unmatched": 5, "batches": 6}
AT = datetime(2026, 6, 16, 7, 0, tzinfo=timezone.utc)
DAYS = [date(2026, 6, 15), date(2026, 6, 16)]


class FakeDb:
    """Answers the sweep's statements and records every call.

    ``purged`` / ``unattributed`` / ``beacons`` are the answers of successive purge batches; once a
    list runs out, every further batch deletes nothing.
    """

    def __init__(
        self,
        *,
        locked: bool = True,
        purged: Any = None,
        unattributed: Optional[List[int]] = None,
        beacons: Optional[List[int]] = None,
        days: Optional[List[date]] = None,
        fail_on: Optional[str] = None,
    ) -> None:
        self.locked = locked
        self.purged = list(purged) if isinstance(purged, list) else [PURGED if purged is None else purged]
        self.unattributed = list(unattributed if unattributed is not None else [7])
        self.beacons = list(beacons if beacons is not None else [2])
        self.days = DAYS if days is None else days
        self.fail_on = fail_on
        self.calls: List[Tuple[str, Tuple[Any, ...]]] = []
        self.closed = False

    def execute_query(self, query: str, params: Tuple[Any, ...] = ()) -> List[Dict[str, Any]]:
        self.calls.append((query, params))
        if self.fail_on and self.fail_on in query:
            raise RuntimeError("boom")
        if "pg_try_advisory_lock" in query:
            return [{"locked": self.locked}]
        if "CURRENT_TIMESTAMP AS at" in query:
            return [{"at": AT}]
        if "usage_open_days" in query:
            return [{"day": day} for day in self.days]
        if "rollup_usage_open_day" in query:
            return [{"groups": 1}]
        if "purge_usage_sdk_beacons" in query:
            return [{"purged": self.beacons.pop(0) if self.beacons else 0}]
        if "purge_usage_unattributed" in query:
            return [{"purged": self.unattributed.pop(0) if self.unattributed else 0}]
        if "purge_usage" in query:
            return [{"purged": self.purged.pop(0) if self.purged else {}}]
        if "catalog_edges" in query:
            # CDG-3.5: the runtime-edge refresh lists tenants with usage; none here.
            return []
        if "sunset_still_used_alert" in query:
            # RDG-5.3: the sunset check lists revisions to alert about; none here.
            return []
        if "pg_advisory_unlock" in query:
            return [{"unlocked": True}]
        raise AssertionError(f"unexpected query {query}")

    def close(self) -> None:
        self.closed = True

    def statements(self) -> List[str]:
        names = (
            "pg_try_advisory_lock",
            "CURRENT_TIMESTAMP AS at",
            "rollup_usage_open_day",
            "usage_open_days",
            "purge_usage_unattributed",
            "purge_usage_sdk_beacons",
            "purge_usage",
            "catalog_edges",
            "sunset_still_used_alert",
            "pg_advisory_unlock",
        )
        return [next(n for n in names if n in q) for q, _ in self.calls]

    def params_of(self, name: str) -> List[Tuple[Any, ...]]:
        """The parameters of every call of the statement ``name`` (as :meth:`statements` names it)."""
        return [params for (_, params), statement in zip(self.calls, self.statements()) if statement == name]


class FakeClock:
    """Monotonic seconds that advance ``step`` on every read."""

    def __init__(self, step: float = 0.0) -> None:
        self.now = 0.0
        self.step = step

    def __call__(self) -> float:
        value = self.now
        self.now += self.step
        return value


def test_a_tick_rolls_up_one_day_per_statement_then_purges_under_the_lock() -> None:
    db = FakeDb()
    result = run_usage_sweep(db, finalize_grace=timedelta(hours=3), batch_size=50)
    assert db.statements() == [
        "pg_try_advisory_lock",
        "CURRENT_TIMESTAMP AS at",
        "usage_open_days",
        "rollup_usage_open_day",
        "rollup_usage_open_day",
        "purge_usage",
        "purge_usage_unattributed",
        "purge_usage_sdk_beacons",
        "catalog_edges",
        "sunset_still_used_alert",
        "pg_advisory_unlock",
    ]
    assert db.calls[0][1] == (SWEEP_LOCK_KEY,) and db.calls[-1][1] == (SWEEP_LOCK_KEY,)
    # One instant for the whole tick, read from the database once.
    assert db.params_of("usage_open_days") == [(AT,)]
    assert db.params_of("rollup_usage_open_day") == [(day, AT, timedelta(hours=3)) for day in DAYS]
    for name in ("purge_usage", "purge_usage_unattributed", "purge_usage_sdk_beacons"):
        assert db.params_of(name) == [(AT, 50)]
    assert result == UsageSweepResult(
        days_rolled_up=2,
        hourly_purged=3,
        samples_purged=1,
        daily_purged=2,
        fields_purged=4,
        unmatched_purged=5,
        batches_purged=6,
        unattributed_purged=7,
        sdk_beacons_purged=2,
        runtime_tenants=0,
        sunset_alerts=0,
        budget_exhausted=False,
    )


def test_a_purge_repeats_until_every_table_comes_back_short() -> None:
    """RDB-23 (#7792): ingest above one batch per tick is caught up within the tick."""
    full = {"hourly": 10, "samples": 0, "daily": 0, "fields": 0, "unmatched": 0, "batches": 0}
    db = FakeDb(
        purged=[full, {**full, "hourly": 4, "fields": 10}, {**full, "hourly": 0}],
        unattributed=[10, 10, 3],
        beacons=[10, 0],
    )
    result = run_usage_sweep(db, batch_size=10)
    assert len(db.params_of("purge_usage")) == 3
    assert len(db.params_of("purge_usage_unattributed")) == 3
    assert len(db.params_of("purge_usage_sdk_beacons")) == 2
    assert result is not None
    assert (result.hourly_purged, result.fields_purged) == (14, 10)
    assert (result.unattributed_purged, result.sdk_beacons_purged) == (23, 10)
    assert result.budget_exhausted is False


def test_the_time_budget_stops_full_batches_but_every_purge_runs_once() -> None:
    full = {"hourly": 10, "samples": 0, "daily": 0, "fields": 0, "unmatched": 0, "batches": 0}
    db = FakeDb(purged=[full] * 5, unattributed=[10] * 5, beacons=[1])
    result = run_usage_sweep(db, batch_size=10, time_budget=timedelta(seconds=1), clock=FakeClock(step=5))
    assert len(db.params_of("purge_usage")) == 1
    assert len(db.params_of("purge_usage_unattributed")) == 1
    assert len(db.params_of("purge_usage_sdk_beacons")) == 1
    assert result is not None and result.budget_exhausted is True
    assert (result.hourly_purged, result.unattributed_purged, result.sdk_beacons_purged) == (10, 10, 1)


def test_no_open_day_rolls_nothing_up() -> None:
    db = FakeDb(days=[])
    result = run_usage_sweep(db)
    assert "rollup_usage_open_day" not in db.statements()
    assert result is not None and result.days_rolled_up == 0


def test_another_replica_holding_the_lock_skips_the_tick() -> None:
    db = FakeDb(locked=False)
    assert run_usage_sweep(db) is None
    assert db.statements() == ["pg_try_advisory_lock"]


@pytest.mark.parametrize("failing", ["usage_open_days", "rollup_usage_open_day", "purge_usage"])
def test_the_lock_is_released_when_a_step_fails(failing: str) -> None:
    db = FakeDb(fail_on=failing)
    with pytest.raises(RuntimeError):
        run_usage_sweep(db)
    assert db.statements()[-1] == "pg_advisory_unlock"


def test_a_json_string_result_and_missing_keys_are_read() -> None:
    db = FakeDb(purged=json.dumps({"hourly": 7}))
    result = run_usage_sweep(db)
    assert result is not None and result.hourly_purged == 7 and result.batches_purged == 0


def test_batch_size_is_at_least_one() -> None:
    db = FakeDb(purged=[{}])
    run_usage_sweep(db, batch_size=0)
    assert db.params_of("purge_usage") == [(AT, 1)]


def test_negative_grace_is_refused_before_locking() -> None:
    db = FakeDb()
    with pytest.raises(ValueError):
        run_usage_sweep(db, finalize_grace=timedelta(hours=-1))
    assert db.calls == []


def test_settings_configure_the_tick() -> None:
    db = FakeDb()
    run_usage_sweep_with_settings(
        db,
        SimpleNamespace(usage_finalize_grace_hours=12, usage_sweep_batch_size=99, usage_sweep_time_budget_seconds=30),
    )
    assert db.params_of("rollup_usage_open_day")[0][2] == timedelta(hours=12)
    assert db.params_of("purge_usage") == [(AT, 99)]


def test_settings_defaults_and_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "APIOME_USAGE_SWEEP_INTERVAL_SECONDS",
        "APIOME_USAGE_FINALIZE_GRACE_HOURS",
        "APIOME_USAGE_SWEEP_BATCH_SIZE",
        "APIOME_USAGE_SWEEP_TIME_BUDGET_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)
    defaults = Settings()
    assert (defaults.usage_sweep_interval_seconds, defaults.usage_finalize_grace_hours) == (3600, 6)
    assert defaults.usage_sweep_batch_size == 10000
    assert defaults.usage_sweep_time_budget_seconds == 300
    monkeypatch.setenv("APIOME_USAGE_SWEEP_INTERVAL_SECONDS", "0")
    monkeypatch.setenv("APIOME_USAGE_FINALIZE_GRACE_HOURS", "1.5")
    monkeypatch.setenv("APIOME_USAGE_SWEEP_TIME_BUDGET_SECONDS", "45")
    configured = Settings()
    assert configured.usage_sweep_interval_seconds == 0
    assert configured.usage_finalize_grace_hours == 1.5
    assert configured.usage_sweep_time_budget_seconds == 45


def test_main_prints_the_tick(capsys: pytest.CaptureFixture[str]) -> None:
    db = FakeDb()
    assert main(["--grace-hours", "2", "--batch-size", "6", "--time-budget-seconds", "10"], database=db) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["skipped"] is False and printed["days_rolled_up"] == 2 and printed["unmatched_purged"] == 5
    assert printed["budget_exhausted"] is False
    assert db.params_of("rollup_usage_open_day")[0][2] == timedelta(hours=2)
    assert db.params_of("purge_usage")[0] == (AT, 6)
    assert db.closed is False  # a handle the caller passed in is the caller's to close


def test_main_reports_a_skipped_tick(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([], database=FakeDb(locked=False)) == 0
    assert json.loads(capsys.readouterr().out) == {"skipped": True}


def test_main_opens_and_closes_its_own_handle(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    opened: List[FakeDb] = []

    def _database() -> FakeDb:
        opened.append(FakeDb())
        return opened[-1]

    monkeypatch.setattr("app.database.Database", _database)
    assert main([]) == 0
    assert len(opened) == 1 and opened[0].closed is True
    capsys.readouterr()


def test_main_refuses_negative_grace() -> None:
    with pytest.raises(SystemExit):
        main(["--grace-hours", "-1"], database=FakeDb())


def test_main_refuses_a_negative_time_budget() -> None:
    with pytest.raises(SystemExit):
        main(["--time-budget-seconds", "-1"], database=FakeDb())


def test_the_module_is_runnable() -> None:
    """``python -m app.usage_sweep`` is the operator entry point."""
    assert usage_sweep.__name__ == "app.usage_sweep"
    source = open(usage_sweep.__file__, encoding="utf-8").read()
    assert 'if __name__ == "__main__":\n    raise SystemExit(main())' in source


def test_a_failed_runtime_edge_refresh_never_fails_the_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    """CDG-3.5: the graph refresh is a follow-on; the counters' rollup and pruning still report."""

    def boom(_db: Any) -> Dict[str, int]:
        raise RuntimeError("graph down")

    monkeypatch.setattr("app.runtime_graph.refresh_runtime_edges", boom)
    result = run_usage_sweep(FakeDb())
    assert result is not None and result.runtime_tenants == 0 and result.days_rolled_up == 2


def test_the_sunset_check_runs_inside_the_tick_and_reports_its_alerts(monkeypatch: pytest.MonkeyPatch) -> None:
    """RDG-5.3: the sweep runs the sunset still-used check after the rollup and counts its alerts."""
    seen: List[Any] = []

    def check(db: Any) -> int:
        seen.append(db)
        return 3

    monkeypatch.setattr("app.sunset_readiness_sweep.check_sunset_still_used", check)
    db = FakeDb()
    result = run_usage_sweep(db)
    assert seen == [db]
    assert result is not None and result.sunset_alerts == 3


def test_a_failed_sunset_check_never_fails_the_tick(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_db: Any) -> int:
        raise RuntimeError("sunset down")

    monkeypatch.setattr("app.sunset_readiness_sweep.check_sunset_still_used", boom)
    db = FakeDb()
    result = run_usage_sweep(db)
    assert result is not None and result.sunset_alerts == 0 and result.days_rolled_up == 2
    assert db.statements()[-1] == "pg_advisory_unlock"
