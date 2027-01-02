"""The Adoption counts: who is active, who stays, and what may be told (OPS-1.24, #8199).

The statements run against PostgreSQL in ``test_adoption_db.py``. Here :func:`app.adoption.tally` counts
rows written out by hand, and a fake database answers a whole run.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pytest

from app import adoption, product_use
from app.adoption import percentile, tally, week_of
from app.config import settings
from app.product_use import Counts, process_product_use
from tests.test_product_use import NOW, FakeDb, FakeStore

TODAY = date(2027, 1, 2)
EVERY = tuple(action for action, _ in adoption.ACTIONS)


def _week(workspace: str, week: int, days: int = 2, actions: Sequence[str] = ("library",), questions: int = 0):
    return {"workspace": workspace, "week": week, "days": days, "actions": list(actions), "questions": questions}


def _first(week: int) -> date:
    """A day in ``week``."""
    return TODAY - timedelta(days=7 * week + 3)


def _tally(
    workspaces: Dict[str, Optional[date]], weeks: List[Dict[str, Any]], least: int = 1
) -> Tuple[Dict[Tuple[str, str], float], Dict[Tuple[str, str], float], set]:
    counts = Counts(least)
    tally(counts, [{"workspace": key, "first_import": day} for key, day in workspaces.items()], weeks, TODAY)
    told = {(metric, of): number for metric, _, of, number in counts.told}
    cells = {(metric, ":".join(labels.values())): number for metric, labels, number in counts.cells}
    return told, cells, set(counts.too_few)


def test_a_week_is_the_seven_full_days_before_today():
    assert [week_of(TODAY - timedelta(days=ago), TODAY) for ago in (1, 7, 8, 14, 15)] == [0, 0, 1, 1, 2]


def test_percentiles_are_postgres_own():
    assert percentile([], 0.5) is None
    assert percentile([7], 0.9) == 7
    assert percentile([2, 4, 10, 10, 30, 100], 0.5) == 10
    assert percentile([2, 4, 10, 10, 30, 100], 0.9) == pytest.approx(65)


def test_one_day_is_not_active_and_two_are():
    told, cells, _ = _tally(
        {"one": None, "two": None, "none": None},
        [_week("one", 0, days=1, actions=EVERY), _week("two", 0, days=2, actions=("mcp_question",), questions=2)],
    )
    assert told["adoption_workspaces_last_active", "week"] == 1
    assert told["adoption_workspaces_last_active", "longer"] == 2
    assert cells["adoption_did", "mcp_question"] == 1
    assert cells["adoption_did", "import"] == 0, "what the one that is not active did is no share of the active"


def test_every_workspace_is_in_one_group_by_when_it_was_last_active():
    told, _, _ = _tally(
        {"now": None, "both": None, "lately": None, "edge": None, "long": None, "never": None},
        [
            _week("now", 0),
            _week("both", 0),
            _week("both", 2),
            _week("lately", 3),
            _week("edge", 4),
            _week("long", 12),
        ],
    )
    assert [told["adoption_workspaces_last_active", when] for when, _ in adoption.LAST_ACTIVE] == [2, 1, 3]
    assert [told["adoption_workspaces_changed", how] for how, _ in adoption.CHANGES] == [1, 1, 0]


def test_a_workspace_that_is_not_counted_is_in_nothing():
    # A week of a workspace that is left out, or deleted between two statements, and one outside the weeks read.
    told, cells, _ = _tally({"a": None}, [_week("gone", 0), _week("a", adoption.WEEKS)])
    assert [told["adoption_workspaces_last_active", when] for when, _ in adoption.LAST_ACTIVE] == [0, 0, 1]


def test_retention_is_how_many_of_a_week_were_active_in_each_week_after():
    workspaces = {f"w{i}": _first(4) for i in range(10)}
    workspaces["later"] = _first(1)
    weeks = [_week(f"w{i}", 4) for i in range(10)]  # all ten in their first week
    weeks += [_week(f"w{i}", 3) for i in range(6)]
    weeks += [_week(f"w{i}", 0) for i in range(4)]
    _, cells, too_few = _tally(workspaces, weeks, least=10)
    assert cells["adoption_cohort", "4"] == 10
    assert [cells["adoption_cohort_active", f"4:{after}"] for after in range(5)] == [10, 6, 0, 0, 4]
    # One workspace is no group to tell a share of.
    assert ("adoption_cohort", "1") in too_few and ("adoption_cohort_active", "1:1") in too_few
    assert not [key for key in cells if key[1].split(":")[0] == "1" and key[0].startswith("adoption_cohort")]
    # Nobody first imported in week 2: that is told, as nothing.
    assert cells["adoption_cohort", "2"] == 0


def test_no_share_is_told_of_a_group_that_is_not_told_itself():
    workspaces = {f"w{i}": None for i in range(15)}
    weeks = [_week(f"w{i}", 0, actions=("import",)) for i in range(12)]
    weeks += [_week(f"w{i}", 1) for i in range(12, 14)]  # two in the last four weeks: too few
    told, cells, too_few = _tally(workspaces, weeks, least=10)
    assert ("adoption_workspaces_last_active", "week") in too_few
    assert not [key for key in cells if key[0] == "adoption_did"]
    assert {("adoption_did", action) for action in EVERY} <= too_few


def test_a_run_writes_every_share_as_two_counts_and_never_a_percentage(monkeypatch):
    monkeypatch.setattr(settings, "product_use_min_group", 10)
    monkeypatch.setattr(settings, "product_use_excluded_workspaces", "apiome")
    sql = product_use.Q_ADOPTION
    first = NOW.date() - timedelta(days=10)
    answers = {
        sql["workspaces"]: [{"workspace": f"ws-{i}", "first_import": first if i < 20 else None} for i in range(40)],
        sql["weeks"]: [_week(f"ws-{i}", 0, actions=("import", "library"), questions=0) for i in range(15)]
        + [_week(f"ws-{i}", 1) for i in range(15)],
        sql["imports"]: [{"first": True, "n": 30, "workspaces": 12}, {"first": False, "n": 90, "workspaces": 14}],
        sql["per_project"]: [{"mean": 6.8, "median": 4.0, "top_tenth": 19.0, "workspaces": 30}],
        sql["sign_ups"]: [{"n": 74}],
        sql["first_value"]: [{"imported": 30, "to_import": 540.0, "scored": 4, "to_score": 700.0}],
    }
    store = FakeStore()
    result = process_product_use(FakeDb(answers), store, NOW)
    found = {line.rsplit(" ", 2)[0][len(product_use.PREFIX) :]: line.rsplit(" ", 2)[1] for line in store.lines}
    assert result["counts"] == len([name for name in found if not name.startswith(("too_few", "counted"))])
    assert found['adoption_cohort{cohort="1"}'] == "20"
    assert found['adoption_cohort_active{cohort="1",week="0"}'] == "15"
    assert found['adoption_cohort_active{cohort="1",week="1"}'] == "15"
    assert found['adoption_workspaces_last_active{when="week"}'] == "15"
    assert found['adoption_did{action="library"}'] == "15"
    assert found['adoption_did{action="export"}'] == "0"
    assert found['adoption_versions_imported{order="later"}'] == "90"
    assert found['adoption_versions_per_project{part="mean"}'] == "6.800"
    assert found["adoption_sign_ups"] == "74"
    assert found['adoption_seconds_to{step="first_import"}'] == "540"
    # Four people reached a score: their median is not told.
    assert 'adoption_seconds_to{step="quality_score"}' not in found
    assert 'too_few{count="adoption_seconds_to",of="quality_score"}' in found
    assert not [name for name in found if "pct" in name or "share" in name or "percent" in name]
    assert not [line for line in store.lines if "ws-" in line]
