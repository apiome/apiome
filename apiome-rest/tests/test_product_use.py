"""The hourly product-use counts: what may be told, and what a run writes (OPS-1.16, #8189).

The statements run against PostgreSQL in ``test_product_use_db.py``; here a fake database answers them:

* a number that covers too few is never written, nor can it be worked out from its neighbours;
* nothing written holds a name, an id or an address;
* a failed run writes that it failed, and no count: never a zero.
"""

from __future__ import annotations

import contextlib
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import pytest

from app import product_use
from app.config import settings
from app.monitor_metrics import MetricsUnavailableError
from app.product_use import Counts, fold_formats, format_family, process_product_use, withhold
from app.scheduled_jobs import SCHEDULED_JOBS

NOW = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
STAMP = int(NOW.timestamp()) * 1000


def _uses(family: str, workspaces: range, each: int = 1) -> List[Dict[str, Any]]:
    """``each`` projects of ``family`` in every one of ``workspaces``."""
    return [{"format": family, "workspace": f"ws-{i}", "n": each} for i in workspaces]


#: What the statements answer: an installation of 40 workspaces.
ANSWERS: Dict[str, List[Dict[str, Any]]] = {
    product_use.Q_LEFT_OUT: [{"n": 1}],
    product_use.Q_WORKSPACES: [
        {"plan": "free", "used": 0, "n": 12},
        {"plan": "free", "used": 5, "n": 11},
        {"plan": "free", "used": 9, "n": 2},
        {"plan": "paid", "used": 30, "n": 15},
    ],
    product_use.Q_FREE_LIMIT: [{"allowed": 5}],
    product_use.Q_ACTIVE: [{"hour": 3, "day": 14, "week": 22}],
    product_use.Q_FORMATS: _uses("openapi-3.1", range(20), 2) + _uses("raml", range(20, 32)),
    product_use.Q_VERSIONS: [{"n": 1_234_567, "workspaces": 32}],
    product_use.Q_QUALITY: [{"median": 78.5, "lowest_tenth": 41.0, "workspaces": 25}],
    product_use.Q_IMPORTS: [{"before": 0, "n": 18, "workspaces": 16}],
    product_use.Q_SIGN_UPS: [
        {"signed_up": 30, "first_import": 20, "quality_score": 18, "second_version": 4, "agent": 0}
    ],
}


#: What the Adoption statements answer (``tests/test_adoption.py`` counts them): nobody did anything.
ANSWERS.update(
    {
        product_use.Q_ADOPTION["workspaces"]: [{"workspace": f"ws-{i}", "first_import": None} for i in range(40)],
        product_use.Q_ADOPTION["weeks"]: [],
        product_use.Q_ADOPTION["imports"]: [],
        product_use.Q_ADOPTION["per_project"]: [{"mean": None, "median": None, "top_tenth": None, "workspaces": 0}],
        product_use.Q_ADOPTION["sign_ups"]: [{"n": 0}],
        product_use.Q_ADOPTION["first_value"]: [{"imported": 0, "to_import": None, "scored": 0, "to_score": None}],
    }
)


class FakeDb:
    """Answers each statement from ``answers``; ``broken`` raises instead."""

    def __init__(self, answers: Optional[Dict[str, Any]] = None, broken: str = "") -> None:
        self.answers = {**ANSWERS, **(answers or {})}
        self.broken = broken
        self.asked: List[Any] = []
        self.read_only = False

    @contextlib.contextmanager
    def read_tx(self):
        self.read_only = True
        yield
        self.read_only = False

    def execute_query(self, query: str, params: Any = None) -> List[Dict[str, Any]]:
        assert self.read_only, "outside the read-only transaction"
        self.asked.append((query, params))
        if query == self.broken:
            raise TimeoutError("canceling statement due to statement timeout")
        return self.answers.get(query, [{}])


class FakeStore:
    """Keeps what is written."""

    def __init__(self, configured: bool = True, down: bool = False) -> None:
        self.configured = configured
        self.down = down
        self.lines: List[str] = []
        self.writes: List[Any] = []

    def write(self, lines: List[str], backfill: bool = False) -> None:
        if self.down:
            raise MetricsUnavailableError("stopped")
        self.lines += lines
        self.writes.append((lines, backfill))


@pytest.fixture(autouse=True)
def defaults(monkeypatch):
    monkeypatch.setattr(settings, "product_use_min_group", 10)
    monkeypatch.setattr(settings, "product_use_excluded_workspaces", "apiome, Demo ,")


def _run(**answers: Any) -> Dict[str, str]:
    """One run's readings: the metric with its labels, without the prefix -> the value."""
    store = FakeStore()
    process_product_use(FakeDb({getattr(product_use, name): rows for name, rows in answers.items()}), store, NOW)
    found = {}
    for line in store.lines:
        name, value, stamp = line.rsplit(" ", 2)
        assert name.startswith(product_use.PREFIX) and int(stamp) == STAMP
        found[name[len(product_use.PREFIX) :]] = value
    return found


# ----- what may be told -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "key, family",
    [
        ("openapi-3.1", "openapi"),
        ("swagger-2.0", "openapi"),
        ("OpenAPI", "openapi"),
        ("grpc", "protobuf"),
        ("raml", "raml"),
        ("json-schema", "json-schema"),
        ("", "none"),
        (None, "none"),
        ("none", "none"),
        ('x"} 1\napiome_up', "other"),
        ("Acme Corp's own", "other"),
    ],
)
def test_a_format_is_told_by_its_family_and_a_key_that_is_no_label_is_other(key, family):
    assert format_family(key) == family


def test_small_parts_take_the_smallest_others_with_them_until_they_cover_enough():
    assert withhold({"free": 40, "paid": 3, "sponsor": 20}, 10) == {"paid", "sponsor"}
    # The whole less 40 would say that the two are 5 together.
    assert withhold({"free": 40, "paid": 3, "sponsor": 2}, 10) == {"free", "paid", "sponsor"}
    assert withhold({"free": 40, "paid": 6, "sponsor": 4}, 10) == {"paid", "sponsor"}
    assert withhold({"free": 40, "paid": 30, "sponsor": 0}, 10) == set()
    # Nobody else to hide behind, and nothing to work it out from.
    assert withhold({"free": 3, "paid": 0}, 10) == {"free"}


def test_formats_few_workspaces_use_are_counted_together():
    rows = _uses("openapi", range(30)) + _uses("raml", range(6), 2) + _uses("wsdl", range(6, 12))
    assert fold_formats(rows, 10) == ({"openapi": 30, "other": 18}, False)


def test_other_takes_in_the_smallest_told_format_until_it_covers_enough():
    rows = _uses("openapi", range(30)) + _uses("raml", range(12)) + _uses("wsdl", range(2))
    # Other alone would be two workspaces, and the total less the others would give it away.
    assert fold_formats(rows, 10) == ({"openapi": 30, "other": 14}, False)


def test_with_too_few_workspaces_in_all_no_format_is_told():
    assert fold_formats(_uses("openapi", range(5)) + _uses("raml", range(2)), 10) == ({}, True)


def test_no_project_at_all_is_nothing_to_tell_and_nothing_withheld():
    assert fold_formats([], 10) == ({}, False)


def test_zero_is_told_and_one_is_not():
    counts = Counts(10)
    counts.add("a", 0)
    counts.add("b", 1)
    counts.add("c", 10)
    counts.add("d", 500, covers=2)
    assert [metric for metric, *_ in counts.told] == ["a", "c"]
    assert counts.too_few == [("b", ""), ("d", "")]


# ----- a run ----------------------------------------------------------------------------------


def test_a_run_writes_each_count_at_its_own_moment():
    found = _run()
    assert found["counted"] == "1" and "failed" not in found
    assert found["workspaces_left_out"] == "1"
    assert found['workspaces{plan="all"}'] == "40"
    assert found['projects{format="openapi"}'] == "40" and found['projects{format="raml"}'] == "12"
    assert found["all_projects"] == "52"
    assert found["all_versions"] == "1234567", "a large count is exact"
    assert found['quality_score{part="median"}'] == "78.500"
    assert found['quality_score{part="lowest_tenth"}'] == "41"
    assert found['versions_imported{order="first"}'] == "18"
    assert found['versions_imported{order="second"}'] == "0", "none is zero: it covers nobody"
    assert found['workspaces_active{within="day"}'] == "14"


def test_a_run_says_it_counted_only_once_its_numbers_can_be_found():
    store = FakeStore()
    process_product_use(FakeDb(), store, NOW)
    (numbers, findable), (mark, _) = store.writes
    assert findable is True and mark == [f"apiome_product_use_counted 1 {STAMP}"]
    assert numbers and not [line for line in numbers if "counted" in line]


def test_a_number_that_covers_too_few_is_marked_and_not_written():
    found = _run()
    assert 'workspaces_active{within="hour"}' not in found
    assert found['too_few{count="workspaces_active",of="hour"}'] == "1"
    assert 'sign_ups{step="second_version"}' not in found
    assert found['too_few{count="sign_ups",of="second_version"}'] == "1"
    assert found['sign_ups{step="agent"}'] == "0"


def test_a_step_that_few_stopped_short_of_is_withheld():
    steps = {"signed_up": 214, "first_import": 213, "quality_score": 205, "second_version": 204, "agent": 190}
    found = _run(Q_SIGN_UPS=[steps])
    # Each against the last step told: 214 less 205 is 9, and 214 less 204 is 10.
    told = {name: value for name, value in found.items() if name.startswith("sign_ups")}
    assert told == {
        'sign_ups{step="signed_up"}': "214",
        'sign_ups{step="second_version"}': "204",
        'sign_ups{step="agent"}': "190",
    }
    assert found['too_few{count="sign_ups",of="first_import"}'] == "1"
    assert found['too_few{count="sign_ups",of="quality_score"}'] == "1"


def test_steps_that_nobody_stopped_between_are_told():
    found = _run(Q_SIGN_UPS=[dict.fromkeys((step for step, _ in product_use.SIGN_UP_STEPS), 30)])
    assert [found[f'sign_ups{{step="{step}"}}'] for step, _ in product_use.SIGN_UP_STEPS] == ["30"] * 5


def test_a_score_of_few_workspaces_is_withheld_and_none_at_all_is_absent():
    few = _run(Q_QUALITY=[{"median": 78.0, "lowest_tenth": 41.0, "workspaces": 9}])
    assert not [name for name in few if name.startswith("quality_score")]
    assert 'too_few{count="quality_score",of="median"}' in few
    none = _run(Q_QUALITY=[{"median": None, "lowest_tenth": None, "workspaces": 0}])
    assert not [name for name in none if name.startswith("quality_score")]


def test_a_workspace_over_the_limit_counts_as_at_it():
    found = _run()
    assert found["free_project_limit"] == "5"
    assert found['free_workspaces{projects="0"}'] == "12"
    assert found['free_workspaces{projects="5"}'] == "13"


def test_free_workspaces_by_projects_are_withheld_with_the_free_plans_count():
    found = _run(
        Q_WORKSPACES=[
            {"plan": "free", "used": 0, "n": 30},
            {"plan": "free", "used": 1, "n": 20},
            {"plan": "paid", "used": 9, "n": 3},
        ]
    )
    # 53 less the 30 and the 20 would say that 3 pay.
    assert found['workspaces{plan="all"}'] == "53"
    assert 'workspaces{plan="free"}' not in found and 'workspaces{plan="paid"}' not in found
    assert not [name for name in found if name.startswith("free_workspaces")]
    assert found['too_few{count="free_workspaces",of="0"}'] == "1"
    assert found['too_few{count="free_workspaces",of="1"}'] == "1"


def test_without_a_project_limit_no_free_workspace_is_counted_by_projects():
    found = _run(Q_FREE_LIMIT=[{"allowed": -1}])
    assert found["free_project_limit"] == "0"
    assert not [name for name in found if "free_workspaces" in name]


def test_the_minimum_group_is_a_setting(monkeypatch):
    monkeypatch.setattr(settings, "product_use_min_group", 1)
    found = _run()
    assert found['workspaces_active{within="hour"}'] == "3"
    assert not [name for name in found if name.startswith("too_few")]


def test_every_statement_runs_as_the_role_with_the_excluded_workspaces():
    db = FakeDb()
    product_use.count(db, NOW)
    (first, settings_asked), *statements = db.asked
    assert "set_config('role'" in first and settings_asked == ("10s", "apiome_product_use")
    assert {query for query, _ in statements} == set(ANSWERS)
    assert all(params["excluded"] == ["apiome", "demo"] for _, params in statements)


def test_nothing_written_names_a_workspace():
    store = FakeStore()
    process_product_use(FakeDb(), store, NOW)
    for line in store.lines:
        assert "ws-" not in line
        labels = set(re.findall(r"(\w+)=", line))
        own = {"plan", "projects", "within", "format", "part", "order", "step", "count", "of"}
        adoption = {"when", "how", "cohort", "week", "action"}
        assert labels <= own | adoption, line


# ----- a run that fails -----------------------------------------------------------------------


@pytest.mark.parametrize("broken", list(ANSWERS))
def test_a_failed_run_writes_that_it_failed_and_no_count(broken):
    store = FakeStore()
    with pytest.raises(TimeoutError):
        process_product_use(FakeDb(broken=broken), store, NOW)
    assert store.lines == [f"apiome_product_use_failed 1 {STAMP}"]


def test_a_metrics_database_that_is_down_fails_the_run():
    with pytest.raises(MetricsUnavailableError):
        process_product_use(FakeDb(), FakeStore(down=True), NOW)


def test_without_a_metrics_database_nothing_is_counted():
    db = FakeDb()
    assert "skipped" in process_product_use(db, FakeStore(configured=False), NOW)
    assert db.asked == []


def test_the_job_runs_once_an_hour():
    (job,) = [job for job in SCHEDULED_JOBS if job.name == "product_use"]
    assert job.interval(settings) == 3600
