"""The Adoption counts against a live Postgres (OPS-1.24, #8199, V526).

As ``test_product_use_db.py``: each test adds rows it can count by hand and compares, every statement runs
as the role ``apiome_product_use``, and the one transaction is always rolled back. "Now" is noon, 90 days
ahead, so week 0 is the seven days before that day and nothing the database held is in any week.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Dict, Optional, Tuple

import pytest

from app import adoption, product_use
from app.config import settings
from tests.test_product_use_db import DAY, HOUR, NOW, World, world  # noqa: F401 - `world` is the fixture

pytestmark = pytest.mark.requires_db

TODAY = NOW.date()


@pytest.fixture(autouse=True)
def _needs_v526(world):  # noqa: F811
    world.cursor.execute("SELECT to_regclass('apiome.workspace_activity_day') AS t")
    if not world.cursor.fetchone()["t"]:
        pytest.skip("V526 is not applied")


def did(world: World, tenant: str, action: str, days_ago: int, times: int = 1) -> None:  # noqa: F811
    """What REST or the MCP server recorded: ``action`` on the day ``days_ago`` before today."""
    world.cursor.execute(
        "INSERT INTO apiome.workspace_activity_day (tenant_id, day, action, times) VALUES (%s, %s, %s, %s)",
        (tenant, TODAY - timedelta(days=days_ago), action, times),
    )


def active_in(world: World, tenant: str, *weeks: int) -> None:  # noqa: F811
    """Make ``tenant`` active in each of ``weeks``: the library browsed on two of its days."""
    for week in weeks:
        did(world, tenant, "library", 7 * week + 1)
        did(world, tenant, "library", 7 * week + 2)


def imported(world: World, tenant: str, person: str, days_ago: float, project: Optional[str] = None) -> str:  # noqa: F811
    """A version imported at noon, ``days_ago`` days before today's noon. Returns its project."""
    project = project or world.project(tenant, person)
    world.version(project, person, days_ago * DAY, source_format="raml")
    return project


def count(world: World) -> Tuple[Dict[Tuple[str, str], float], Dict[Tuple[str, str], float], set]:  # noqa: F811
    """One run: the plain numbers, the numbers with labels of their own (joined by ``:``), and what was too few."""
    try:
        counts = product_use.count(world.db, NOW)
    finally:
        world.cursor.execute("RESET ROLE")
    told = {(metric, of): number for metric, _, of, number in counts.told}
    cells = {(metric, ":".join(labels.values())): number for metric, labels, number in counts.cells}
    return told, cells, set(counts.too_few)


def test_active_is_something_done_on_two_different_days_of_a_week(world):  # noqa: F811
    ada = world.person()
    once = world.workspace()
    did(world, once, "library", 1, times=50)  # one day, however often
    asked = world.workspace()
    did(world, asked, "mcp_question", 1)  # over MCP, on two days
    did(world, asked, "mcp_question", 3)
    same_day = world.workspace()
    imported(world, same_day, ada, 2)  # two things, one day
    did(world, same_day, "quality_score", 2)
    mixed = world.workspace()
    imported(world, mixed, ada, 1)  # an import one day, the mock another
    world.cursor.execute(
        "INSERT INTO apiome.mock_usage (tenant_id, project_slug, version_label, usage_date, request_count) "
        "VALUES (%s, 'p', '1', %s, 4)",
        (mixed, TODAY - 5 * DAY),
    )
    today = world.workspace()
    did(world, today, "library", 0)  # today is not over: it is in no week yet
    did(world, today, "library", 1)
    across = world.workspace()
    did(world, across, "library", 7)  # the last day of week 0 and the first of week 1
    did(world, across, "library", 8)
    own = world.workspace(slug="own-8189")  # the owner's own
    active_in(world, own, 0)

    told, cells, too_few = count(world)
    assert too_few == set()
    assert [told["adoption_workspaces_last_active", when] for when in ("week", "four_weeks", "longer")] == [2, 0, 4]
    # What the two active ones did this week.
    assert {action: n for (metric, action), n in cells.items() if metric == "adoption_did"} == {
        "import": 1,
        "quality_score": 0,
        "library": 0,
        "mcp_question": 1,
        "export": 0,
        "mock": 1,
        "contract_test": 0,
    }


def test_exports_and_contract_runs_count_when_somebody_started_them(world):  # noqa: F811
    ada = world.person()

    def export(tenant: str, days_ago: int, actor: Optional[str]) -> None:
        at = NOW - days_ago * DAY
        world.cursor.execute(
            "INSERT INTO apiome.export_run_ledger (job_id, tenant_id, artifact_id, target, state, created_at, "
            "finished_at, actor_id) VALUES (%s, %s, 'a', 't', 'completed', %s, %s, %s)",
            (uuid.uuid4().hex, tenant, at, at, actor),
        )

    def contract_run(tenant: str, days_ago: int, number: int, contract: Dict[str, str]) -> None:
        if not contract:
            project = world.project(tenant, ada)
            contract["id"] = world.one(
                "INSERT INTO apiome.contract (tenant_id, slug, name, project_id) VALUES (%s, 'c', 'C', %s) "
                "RETURNING id::text AS id",
                (tenant, project),
            )
            contract["revision"] = world.one(
                "INSERT INTO apiome.contract_revision (tenant_id, contract_id, number, cases, case_count, "
                "content_hash) VALUES (%s, %s, 1, '[]', 0, %s) RETURNING id::text AS id",
                (tenant, contract["id"], "0" * 64),
            )
        world.cursor.execute(
            "INSERT INTO apiome.contract_run (tenant_id, contract_id, number, revision_id, revision_number, "
            "spec_ref, spec_sha256, profile, mode, case_count, started_at, actor_id) "
            "VALUES (%s, %s, %s, %s, 1, 's', %s, 'balanced', 'provider', 0, %s, %s)",
            (tenant, contract["id"], number, contract["revision"], "0" * 64, NOW - days_ago * DAY, ada),
        )

    exported = world.workspace()
    export(exported, 1, ada)
    export(exported, 2, ada)
    scheduled = world.workspace()
    export(scheduled, 1, None)  # nobody started these
    export(scheduled, 2, None)
    tested = world.workspace()
    contract: Dict[str, str] = {}
    contract_run(tested, 3, 1, contract)
    contract_run(tested, 4, 2, contract)

    told, cells, _ = count(world)
    assert told["adoption_workspaces_last_active", "week"] == 2
    assert (cells["adoption_did", "export"], cells["adoption_did", "contract_test"]) == (1, 1)


def test_retention_follows_the_workspaces_that_first_imported_in_a_week(world):  # noqa: F811
    ada = world.person()
    # Three first imported in week 2 (15 to 21 days ago).
    stayed, left, never = world.workspace(), world.workspace(), world.workspace()
    for tenant in (stayed, left, never):
        imported(world, tenant, ada, 18)
    active_in(world, stayed, 2, 1, 0)
    active_in(world, left, 2)
    # One first imported in week 1, and is active this week; an older one, long before the weeks read.
    newer = world.workspace()
    imported(world, newer, ada, 10)
    active_in(world, newer, 0)
    imported(world, world.workspace(), ada, 200)
    # An earlier import makes a later one no first import.
    imported(world, stayed, ada, 3)
    # No import at all: in no week's group.
    active_in(world, world.workspace(), 0)

    told, cells, too_few = count(world)
    assert too_few == set()
    groups = {int(cohort): n for (metric, cohort), n in cells.items() if metric == "adoption_cohort"}
    assert groups == {0: 0, 1: 1, 2: 3, 3: 0, 4: 0, 5: 0, 6: 0, 7: 0, 8: 0}
    still = {key: n for (metric, key), n in cells.items() if metric == "adoption_cohort_active"}
    # Week 2's three: two active in their first week, one a week later, one two weeks later (now).
    assert [still[f"2:{after}"] for after in range(3)] == [2, 1, 1]
    assert [still[f"1:{after}"] for after in range(2)] == [0, 1]
    assert len(still) == sum(range(1, 10)), "weeks 0 to 8, each with itself and every week after it"


def test_gained_came_back_and_went_quiet(world):  # noqa: F811
    new = world.workspace()
    active_in(world, new, 0)
    stays = world.workspace()
    active_in(world, stays, 1, 0)
    back = world.workspace()
    active_in(world, back, 5, 0)
    quiet = world.workspace()
    active_in(world, quiet, 2, 1)
    long_quiet = world.workspace()
    active_in(world, long_quiet, 6)
    world.workspace()

    told, _, _ = count(world)
    assert [told["adoption_workspaces_changed", how] for how in ("new", "came_back", "went_quiet")] == [1, 1, 1]
    assert [told["adoption_workspaces_last_active", when] for when in ("week", "four_weeks", "longer")] == [3, 1, 2]


def test_questions_over_mcp_per_workspace_that_asks(world):  # noqa: F811
    for questions in (2, 4, 10, 30, 100):
        tenant = world.workspace()
        did(world, tenant, "mcp_question", 2, times=questions - 1)
        did(world, tenant, "mcp_question", 6, times=1)
    one_day = world.workspace()
    did(world, one_day, "mcp_question", 1, times=10)  # asks, though not active
    did(world, world.workspace(), "mcp_question", 9, times=500)  # last week's

    told, _, _ = count(world)
    assert told["adoption_mcp_askers", ""] == 6
    assert told["adoption_mcp_questions", "median"] == 10  # of 2, 4, 10, 10, 30, 100
    assert told["adoption_mcp_questions", "top_tenth"] == pytest.approx(65)  # half way from 30 to 100


def test_first_and_later_versions_of_the_week_and_versions_per_project(world):  # noqa: F811
    ada = world.person()
    tenant = world.workspace()
    first = imported(world, tenant, ada, 3)  # a first version this week,
    imported(world, tenant, ada, 2, first)  # and two later ones
    imported(world, tenant, ada, 1, first)
    older = imported(world, tenant, ada, 30)
    world.version(older, ada, 2 * DAY)  # made in Apiome: no import
    imported(world, tenant, ada, 1, older)
    imported(world, tenant, ada, 0.25)  # this morning: the day is not over
    imported(world, world.workspace(slug="own-8189"), ada, 2)
    world.project(tenant, ada)  # no version: in no average

    told, _, _ = count(world)
    assert (told["adoption_versions_imported", "first"], told["adoption_versions_imported", "later"]) == (1, 3)
    # Three projects with 3, 3 and 1 versions.
    assert told["adoption_versions_per_project", "mean"] == pytest.approx(7 / 3)
    assert told["adoption_versions_per_project", "median"] == 3
    assert told["adoption_versions_per_project", "top_tenth"] == 3


def test_sign_ups_of_the_week_and_the_time_to_first_value(world):  # noqa: F811
    def arrive(days_ago: float) -> Tuple[str, str]:
        person = world.person(days_ago * DAY)
        return person, world.project(world.workspace(member=person), person)

    def scored(project: str, person: str, ago: timedelta, snapshot_after: Optional[timedelta] = None) -> None:
        version = world.version(project, person, ago, source_format="raml", score=70)
        if snapshot_after is not None:
            world.cursor.execute(
                "INSERT INTO apiome.quality_snapshot (tenant_id, project_id, version_id, score, grade, source, "
                "taken_at) SELECT tenant_id, id, %s, 70, 'C', 'import', %s FROM apiome.projects WHERE id = %s",
                (version, NOW - ago + snapshot_after, project),
            )

    arrive(3)  # signed up this week, nothing more
    quick, project = arrive(5)
    scored(project, quick, 5 * DAY - 10 * 60 * timedelta(seconds=1), snapshot_after=timedelta(minutes=2))
    slow, project = arrive(20)
    world.version(project, slow, 20 * DAY - HOUR, source_format="raml")  # no score
    scored(project, slow, 19 * DAY)  # a day later, with one
    arrive(0.25)  # this morning
    early, project = arrive(40)  # before the 30 days
    scored(project, early, 39 * DAY)
    world.workspace(slug="own-8189", member=world.person(2 * DAY))

    told, _, _ = count(world)
    assert told["adoption_sign_ups", ""] == 2
    # To a first import: 10 minutes and an hour. To a first score: 12 minutes and a day.
    assert told["adoption_seconds_to", "first_import"] == pytest.approx((600 + 3600) / 2)
    assert told["adoption_seconds_to", "quality_score"] == pytest.approx((720 + 86400) / 2)


def test_a_group_under_the_set_size_has_no_share(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "product_use_min_group", 3)
    ada = world.person()
    for week, size in ((1, 2), (2, 3)):
        for _ in range(size):
            tenant = world.workspace()
            imported(world, tenant, ada, 7 * week + 3)
            active_in(world, tenant, week, 0)
    world.workspace()

    told, cells, too_few = count(world)
    # Week 1's two: neither how many they are nor how many stayed. Week 2's three: both.
    assert not [key for key in cells if key[0].startswith("adoption_cohort") and key[1].split(":")[0] == "1"]
    assert {("adoption_cohort", "1"), ("adoption_cohort_active", "1:0"), ("adoption_cohort_active", "1:1")} <= too_few
    assert cells["adoption_cohort", "2"] == 3
    assert [cells["adoption_cohort_active", f"2:{after}"] for after in range(3)] == [3, 0, 3]
    # Five are active, one is not: the one is too few, and so the five are withheld with it.
    assert ("adoption_workspaces_last_active", "week") in too_few
    assert not [key for key in cells if key[0] == "adoption_did"]
    assert {("adoption_did", action) for action, _ in adoption.ACTIONS} <= too_few


def test_what_the_services_record_is_added_to_the_day(world):  # noqa: F811
    from app.workspace_activity import ActivityDays, flush_activity_days

    tenant = world.workspace()
    buffer = ActivityDays()
    for _ in range(3):
        buffer.record(tenant, "library", at=NOW - DAY)
    buffer.record(tenant, "quality_score", at=NOW - DAY)
    buffer.record(str(uuid.uuid4()), "library", at=NOW - DAY)  # a workspace deleted since
    buffer.record(tenant, "sign_in", at=NOW - DAY)  # not something done
    assert flush_activity_days(world.db, buffer) == 2
    buffer.record(tenant, "library", at=NOW - DAY)
    assert flush_activity_days(world.db, buffer) == 1
    world.cursor.execute(
        "SELECT action, times FROM apiome.workspace_activity_day WHERE tenant_id = %s ORDER BY action", (tenant,)
    )
    assert [(row["action"], row["times"]) for row in world.cursor.fetchall()] == [("library", 4), ("quality_score", 1)]
