"""The alert rules, minute by minute (OPS-1.17, #8190).

Pins :mod:`app.ops_rules`: when each of the ten rules crosses its line, what it says when nothing
was read, how long a line must be crossed before a rule fires, and the strip drawn from it.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence

import pytest

from app import ops_rules
from app.job_metrics import AlertThresholds
from app.monitor_metrics import SeriesData
from app.ops_rules import (
    FIRING,
    MINUTE,
    NOT_READ,
    OFF_TARGET,
    QUIET,
    RULES,
    RULES_BY_ID,
    WARNING,
    Period,
    advance,
    evaluate_rules,
    levels,
    rule_name,
)
from tests.test_monitor_panels import _COLLECTED, _PUBLISHED

T0 = int(datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc).timestamp())
LIMITS = AlertThresholds(queue_age_seconds=600, lease_expiries=3, scheduler_lag_seconds=300)


def _times(count: int, start: int = T0) -> List[int]:
    return [start + i * MINUTE for i in range(count)]


class History:
    """Answers a query by the metric it names, with the readings a test gives it."""

    def __init__(self, count: int = 3) -> None:
        self.times = _times(count)
        self.by_query: Dict[str, List[SeriesData]] = {}
        self.asked: List[str] = []

    def set(self, expr: str, values: Sequence[Optional[float]], **labels: str) -> "History":
        points = {t: v for t, v in zip(self.times, values) if v is not None}
        self.by_query.setdefault(expr, []).append(SeriesData(labels=labels, points=points))
        return self

    def flags(self, rule: str, backups: Optional[Mapping[str, Any]] = None, limits: AlertThresholds = LIMITS):
        def query(expr: str) -> List[SeriesData]:
            self.asked.append(expr)
            return self.by_query.get(expr, [])

        return evaluate_rules(query, self.times, backups or {}, limits)[rule]


# ----- each rule's line -----------------------------------------------------------------------


def test_the_rules_are_the_ten_of_the_design_in_its_order():
    assert [rule_name(rule.id, LIMITS) for rule in RULES] == [
        "Database unreachable",
        "Job waiting over 10 min",
        "Job leases expiring",
        "Scheduler lag over 5 min",
        "No worker answering",
        "p99 over 1 s",
        "5xx over 1%",
        "Disk over 90%",
        "Certificate under 30 days",
        "Backup missed",
    ]


def test_a_name_carries_this_installations_limit():
    assert rule_name("scheduler_lag", AlertThresholds(scheduler_lag_seconds=60)) == "Scheduler lag over 60 s"
    assert rule_name("job_waiting", AlertThresholds(queue_age_seconds=300)) == "Job waiting over 5 min"
    assert rule_name("job_waiting", AlertThresholds(queue_age_seconds=0)) == "Job waiting"
    assert rule_name("a_later_release's_rule") == "a_later_release's_rule"


def test_nothing_read_is_not_quiet():
    flags = evaluate_rules(lambda expr: [], _times(2), {}, LIMITS)
    assert flags == {rule.id: [None, None] for rule in RULES}


def test_the_database_is_unreachable_when_both_readers_say_so():
    from app.monitor_panels import Q_POSTGRES_UP

    assert History().set(Q_POSTGRES_UP, [1, 0, None]).flags("database_unreachable") == [False, True, None]


def test_a_job_waits_too_long_by_its_own_kinds_limit():
    limits = AlertThresholds(queue_age_seconds=600, queue_age_by_kind={"export.run": 60, "sweep.slow": 0})
    history = (
        History(4)
        .set(ops_rules.Q_RULE_QUEUE_READ, [1, 1, 1, 0])
        .set(ops_rules.Q_RULE_OLDEST_WAITING, [50, 61, 0, 900], kind="export.run")
        .set(ops_rules.Q_RULE_OLDEST_WAITING, [600, 100, 601, 900], kind="import.spec")
        .set(ops_rules.Q_RULE_OLDEST_WAITING, [9000, 0, 0, 0], kind="sweep.slow")
    )
    # The limit itself is not over it; a queue that could not be read says nothing.
    assert history.flags("job_waiting", limits=limits) == [False, True, True, None]


def test_leases_expiring_counts_from_the_limit_on():
    history = History().set(ops_rules.Q_RULE_QUEUE_READ, [1, 1, 1]).set(ops_rules.Q_RULE_LEASES, [2, 3, None])
    assert history.flags("job_leases_expiring") == [False, True, False]


def test_a_scheduler_that_lags_or_is_gone_both_count():
    history = (
        History(4)
        .set(ops_rules.Q_RULE_SCHEDULER_UP, [1, 1, 0, None])
        .set(ops_rules.Q_RULE_SCHEDULER_LAG, [300, 301, None, None])
    )
    assert history.flags("scheduler_lag") == [False, True, True, None]


def test_no_worker_answers():
    assert History().set(ops_rules.Q_RULE_WORKER_UP, [1, 0, None]).flags("no_worker") == [False, True, None]


def test_slow_requests_need_requests_and_a_rest_that_was_read():
    history = History(4).set(ops_rules.Q_RULE_REST_UP, [1, 1, 1, 0]).set(ops_rules.Q_RULE_P99, [1.0, 1.01, None, 5.0])
    # A minute nobody asked for anything is on target; one REST was not read in is not known.
    assert history.flags("slow_requests") == [False, True, False, None]


def test_failed_requests_are_a_share_of_all():
    history = (
        History(4)
        .set(ops_rules.Q_RULE_REST_UP, [1, 1, 1, 1])
        .set(ops_rules.Q_RULE_REQUESTS, [99, 98, None, 50], status_class="2xx")
        .set(ops_rules.Q_RULE_REQUESTS, [1, 2, None, None], status_class="5xx")
    )
    assert history.flags("failed_requests") == [False, True, False, False]


def test_a_disk_and_a_certificate():
    from app.monitor_panels import Q_CERTIFICATE_DAYS

    history = (
        History()
        .set(ops_rules.Q_RULE_DISK, [90.0, 90.1, None])
        .set(Q_CERTIFICATE_DAYS, [30, 29.9, None], hostname="a.example")
        .set(Q_CERTIFICATE_DAYS, [60, 60, None], hostname="b.example")
    )
    assert history.flags("disk_full") == [False, True, None]
    assert history.flags("certificate_ending") == [False, True, None]


def _backups(*days: str, missed: Sequence[str] = (), kind: str = "full") -> Dict[str, Any]:
    taken = [{"kind": kind, "created_at": f"{day}T02:10:00+00:00"} for day in sorted(days, reverse=True)]
    return {"status": "ok", "backups": taken, "missed_nights": list(missed)}


def test_a_missed_backup_fires_from_midnight_until_the_next_one_is_taken():
    history = History()
    day = int(datetime(2027, 1, 3, tzinfo=timezone.utc).timestamp())
    history.times = [day - MINUTE, day, day + 129 * MINUTE, day + 130 * MINUTE]
    backups = _backups("2027-01-01", "2027-01-03", missed=["2027-01-02"])
    assert history.flags("backup_missed", backups) == [False, True, True, False]
    # An export of records is no backup: the night stays missed all day.
    later = _backups("2027-01-01", missed=["2027-01-02"])
    later["backups"] += _backups("2027-01-03", kind="tenant")["backups"]
    assert history.flags("backup_missed", later) == [False, True, True, True]


@pytest.mark.parametrize(
    "backups", [{}, {"status": "unconfigured"}, {"status": "ok", "backups": [], "missed_nights": []}]
)
def test_without_any_backup_the_rule_is_not_read(backups):
    assert History().flags("backup_missed", backups) == [None] * 3


def test_a_setting_of_zero_turns_its_rule_off():
    off = AlertThresholds(queue_age_seconds=0, lease_expiries=0, scheduler_lag_seconds=0)
    history = (
        History()
        .set(ops_rules.Q_RULE_QUEUE_READ, [1, 1, 1])
        .set(ops_rules.Q_RULE_LEASES, [99, 99, 99])
        .set(ops_rules.Q_RULE_OLDEST_WAITING, [9999] * 3, kind="export.run")
        .set(ops_rules.Q_RULE_SCHEDULER_UP, [0, 0, 0])
        .set(ops_rules.Q_RULE_SCHEDULER_LAG, [9999] * 3)
    )
    assert history.flags("job_waiting", limits=off) == [False] * 3
    assert history.flags("job_leases_expiring", limits=off) == [None] * 3
    assert history.flags("scheduler_lag", limits=off) == [None] * 3


def test_two_rules_that_read_the_same_query_ask_once():
    history = History()
    history.flags("job_waiting")
    assert len(history.asked) == len(set(history.asked))


def test_every_query_reads_a_metric_that_is_published():
    queries = [value for name, value in vars(ops_rules).items() if name.startswith("Q_")]
    named = {m for q in queries for m in re.findall(r"\b(?:apiome_\w+|node_\w+|up)\b", q)}
    # Two the panels do not read: the scheduler's own gauges (app.prometheus_metrics).
    assert named <= _PUBLISHED | _COLLECTED | {"apiome_scheduler_leader", "apiome_jobs_lease_expiries_in_window"}
    assert not any("$" in q or "vector(0)" in q for q in queries)


# ----- from flags to periods --------------------------------------------------------------------

SLOW = RULES_BY_ID["slow_requests"]  # fires after 5 minutes


def _advance(flags: List[Optional[bool]], open_period: Optional[Period] = None, start: int = T0) -> List[Period]:
    return advance(SLOW, flags, _times(len(flags), start), open_period)


def test_a_rule_fires_after_its_hold_and_ends_with_the_first_quiet_minute():
    (period,) = _advance([False, True, True, True, True, True, True, True, False])
    assert period == Period("slow_requests", OFF_TARGET, T0 + 60, T0 + 6 * 60, T0 + 8 * 60)


def test_a_blip_shorter_than_the_hold_never_fires():
    (period,) = _advance([True] * 5 + [False])
    assert (period.fired, period.ended) == (None, T0 + 300)


def test_minutes_not_read_are_a_period_of_their_own():
    off, dark, again = _advance([True, None, None, True])
    assert [p.state for p in (off, dark, again)] == [OFF_TARGET, NOT_READ, OFF_TARGET]
    assert (dark.started, dark.ended, again.ended) == (T0 + 60, T0 + 180, None)


@pytest.mark.parametrize("cut", range(1, 12))
def test_worked_out_in_two_parts_it_is_the_same(cut):
    flags: List[Optional[bool]] = [False, True, True, True, True, True, True, False, None, True, True, True]
    whole = _advance(flags)
    first = _advance(flags[:cut])
    still_open = first[-1] if first and first[-1].ended is None else None
    second = _advance(flags[cut:], still_open, T0 + cut * 60)
    assert (first[:-1] if still_open else first) + second == whole


def test_a_rule_that_only_warns_never_fires():
    rule = RULES_BY_ID["certificate_ending"]
    (period,) = advance(rule, [True] * 30, _times(30))
    assert period.fired is None and rule.incident is False


# ----- the strip --------------------------------------------------------------------------------


def _strip(periods: Sequence[Period], step: int, count: int, start: int = T0, until: int = T0 + 3600, since: int = 0):
    return levels(periods, start, step, count, since, until)


def test_the_strip_fires_for_the_minutes_the_rule_did():
    period = Period("slow_requests", OFF_TARGET, T0 + 120, T0 + 240, T0 + 360)
    assert _strip([period], 60, 8) == [QUIET, QUIET, WARNING, WARNING, FIRING, FIRING, QUIET, QUIET]


def test_a_wider_step_shows_the_worst_of_its_minutes():
    period = Period("slow_requests", OFF_TARGET, T0 + 120, T0 + 240, T0 + 300)
    # Each time holds the two minutes that end at it.
    assert _strip([period], 120, 4) == [QUIET, WARNING, FIRING, QUIET]


def test_a_step_finer_than_a_minute_repeats_the_minute():
    period = Period("slow_requests", OFF_TARGET, T0 + 60, T0 + 60, T0 + 120)
    assert _strip([period], 30, 6) == [QUIET, QUIET, FIRING, FIRING, QUIET, QUIET]


def test_a_gap_shows_only_when_the_whole_step_was_not_read():
    dark = Period("slow_requests", NOT_READ, T0 + 60, None, T0 + 240)
    assert _strip([dark], 60, 5) == [QUIET, None, None, None, QUIET]
    assert _strip([dark], 120, 3) == [QUIET, None, QUIET]


def test_before_and_after_what_was_worked_out_there_is_no_level():
    assert _strip([], 60, 5, since=T0 + 60, until=T0 + 180) == [None, QUIET, QUIET, QUIET, None]
