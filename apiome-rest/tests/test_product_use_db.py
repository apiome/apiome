"""The product-use counts against a live Postgres (OPS-1.16, #8189, V525).

Each test adds rows it can count by hand and compares. Every statement runs as the role
``apiome_product_use``, so a count that reads a column V525 does not grant fails here.

Everything runs in one transaction that is always rolled back. What the database held before is left
out: its workspaces are on the excluded list, and "now" is 90 days ahead, so its people are no new
sign-ups. Skipped when no database is reachable or V525 is not applied.
"""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, Optional, Tuple

import psycopg2
import pytest
from psycopg2.extras import RealDictCursor

from app import product_use
from app.config import settings
from app.database import Database
from tests.test_usage_index_db import _NoCommitConnection

pytestmark = pytest.mark.requires_db

NOW = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0) + timedelta(days=90)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


class World:
    """Rows to count, over one cursor."""

    def __init__(self, db: Database, cursor: Any) -> None:
        self.db = db
        self.cursor = cursor

    def one(self, sql: str, params: Any = ()) -> str:
        """Run an ``INSERT … RETURNING id::text AS id`` and return the id."""
        self.cursor.execute(sql, params)
        return self.cursor.fetchone()["id"]

    def person(self, ago: timedelta = 400 * DAY) -> str:
        """An account made ``ago`` before NOW."""
        return self.one(
            "INSERT INTO apiome.users (name, email, password, created_at) VALUES ('Ada', %s, 'x', %s) "
            "RETURNING id::text AS id",
            (f"{uuid.uuid4().hex}@example.com", NOW - ago),
        )

    def workspace(self, plan: str = "Free", slug: Optional[str] = None, member: Optional[str] = None) -> str:
        """A workspace on ``plan``, perhaps with one member."""
        tenant = self.one(
            "INSERT INTO apiome.tenants (name, slug, enabled, created_at) VALUES ('W', %s, true, %s) "
            "RETURNING id::text AS id",
            (slug or uuid.uuid4().hex, NOW - 400 * DAY),
        )
        self.cursor.execute("DELETE FROM apiome.tenant_licenses WHERE tenant_id = %s", (tenant,))
        self.cursor.execute(
            "INSERT INTO apiome.tenant_licenses (tenant_id, license_id) "
            "SELECT %s, id FROM apiome.licenses WHERE name = %s",
            (tenant, plan),
        )
        if member:
            self.cursor.execute(
                "INSERT INTO apiome.tenant_users (tenant_id, user_id) VALUES (%s, %s)", (tenant, member)
            )
        return tenant

    def project(self, tenant: str, person: str, sample: bool = False, deleted: bool = False) -> str:
        """A project, made long ago."""
        return self.one(
            "INSERT INTO apiome.projects (tenant_id, creator_id, name, slug, is_sample, deleted_at) "
            "VALUES (%s, %s, 'P', %s, %s, %s) RETURNING id::text AS id",
            (tenant, person, uuid.uuid4().hex, sample, NOW if deleted else None),
        )

    def version(
        self,
        project: str,
        person: str,
        ago: timedelta = 100 * DAY,
        source_format: Optional[str] = None,
        score: Optional[int] = None,
        snapshot: bool = False,
    ) -> str:
        """A version made ``ago`` before NOW; ``snapshot`` marks it as an OpenAPI import does."""
        version = self.one(
            "INSERT INTO apiome.versions "
            "(project_id, creator_id, version_id, created_at, source_format, quality_score) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id::text AS id",
            (project, person, uuid.uuid4().hex[:12], NOW - ago, source_format, score),
        )
        if snapshot:
            self.cursor.execute(
                "INSERT INTO apiome.version_import_snapshots "
                "(tenant_id, version_id, source_format, source_digest, canonical_document) "
                "SELECT tenant_id, %s, 'yaml', %s, '{}' FROM apiome.projects WHERE id = %s",
                (version, "0" * 64, project),
            )
        return version

    def count(self) -> Dict[Tuple[str, str], float]:
        """One run's counts, by metric and label value."""
        try:
            counts = product_use.count(self.db, NOW)
        finally:
            # The test's transaction goes on after the job's would have ended.
            self.cursor.execute("RESET ROLE")
        assert counts.too_few == []
        return {(metric, of): number for metric, _, of, number in counts.told}


@pytest.fixture
def world(monkeypatch) -> Iterator[World]:
    try:
        conn = psycopg2.connect(settings.effective_database_url, cursor_factory=RealDictCursor, connect_timeout=3)
    except psycopg2.OperationalError:
        pytest.skip("no database reachable")
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT to_regclass('apiome.tenants') AS t, "
                "EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'apiome_product_use') AS r"
            )
            found = cursor.fetchone()
            if not found["t"] or not found["r"]:
                pytest.skip("V525 is not applied")
            cursor.execute("SELECT slug FROM apiome.tenants")
            existing = [row["slug"] for row in cursor.fetchall()]
            monkeypatch.setattr(settings, "product_use_excluded_workspaces", ",".join([*existing, "own-8189"]))
            monkeypatch.setattr(settings, "product_use_min_group", 1)
            db = Database()
            db.connection = _NoCommitConnection(conn)
            yield World(db, cursor)
    finally:
        conn.rollback()
        conn.close()


def test_projects_are_counted_by_the_format_of_their_newest_marked_version(world):
    ada = world.person()
    a, b = world.workspace(), world.workspace("Paid")
    moved = world.project(a, ada)
    world.version(moved, ada, 9 * DAY, source_format="raml")
    world.version(moved, ada, 8 * DAY, snapshot=True)
    world.version(moved, ada, 7 * DAY)  # made in Apiome since: still an OpenAPI project
    world.version(world.project(b, ada), ada, source_format="asyncapi-3.0")
    world.version(world.project(b, ada), ada)
    world.project(b, ada)  # no version at all
    # None of these counts.
    world.version(world.project(a, ada, sample=True), ada, source_format="wsdl")
    world.version(world.project(a, ada, deleted=True), ada, source_format="wsdl")
    world.version(world.project(world.workspace(slug="own-8189"), ada), ada, source_format="wsdl")

    found = world.count()
    assert {of: n for (metric, of), n in found.items() if metric == "projects"} == {
        "openapi": 1,
        "asyncapi": 1,
        "none": 2,
    }
    assert found["all_projects", ""] == 4
    assert found["all_versions", ""] == 5


def test_workspaces_are_counted_by_plan_and_the_free_ones_by_projects_used(world):
    ada = world.person()
    world.workspace()
    full = world.workspace()
    for _ in range(7):
        world.project(full, ada)
    world.project(full, ada, sample=True)
    world.project(world.workspace("Paid"), ada)
    world.workspace(slug="own-8189")

    found = world.count()
    assert [found["workspaces", plan] for plan in ("all", "free", "paid", "sponsor")] == [3, 2, 1, 0]
    limit = int(found["free_project_limit", ""])
    assert limit == 5, "the Free plan's limit in the seeded licences"
    assert {of: n for (metric, of), n in found.items() if metric == "free_workspaces"} == {"0": 1, str(limit): 1}
    assert found["workspaces_left_out", ""] >= 1


def test_a_workspace_counts_in_the_windows_of_the_last_thing_it_did(world):
    ada = world.person()
    for ago in (HOUR / 2, 5 * HOUR, 3 * DAY, 8 * DAY):
        world.version(world.project(world.workspace(), ada), ada, ago)
    # A key was used, and a mock asked, which is counted by day.
    world.cursor.execute(
        "INSERT INTO apiome.mcp_api_keys (key_hash, prefix, label, tenant_id, last_used_at) "
        "VALUES (%s, 'p', 'l', %s, %s)",
        (uuid.uuid4().hex, world.workspace(), NOW - 2 * HOUR),
    )
    world.cursor.execute(
        "INSERT INTO apiome.mock_usage (tenant_id, project_slug, version_label, usage_date, request_count) "
        "VALUES (%s, 'p', '1', %s, 4)",
        (world.workspace(), NOW.date()),
    )
    # Somebody opened a quality report two days ago, which is recorded by day (V526): in the week, not in the day.
    world.cursor.execute(
        "INSERT INTO apiome.workspace_activity_day (tenant_id, day, action) VALUES (%s, %s, 'quality_score')",
        (world.workspace(), (NOW - 2 * DAY).date()),
    )
    # Work that no person or key started is nothing a workspace did.
    world.cursor.execute(
        "INSERT INTO apiome.workflow_audit (tenant_id, action, outcome, created_at) VALUES (%s, 'x', 'ok', %s)",
        (world.workspace(), NOW - HOUR / 2),
    )
    world.workspace()

    found = world.count()
    assert [found["workspaces_active", within] for within in ("hour", "day", "week")] == [1, 4, 6]


def test_the_quality_score_is_of_each_projects_newest_scored_version(world):
    ada = world.person()
    tenant = world.workspace()
    for score in (20, 60, 70, 80, 90):
        project = world.project(tenant, ada)
        world.version(project, ada, 9 * DAY, score=1)
        world.version(project, ada, 8 * DAY, score=score)
        world.version(project, ada, 7 * DAY)
    found = world.count()
    assert found["quality_score", "median"] == 70
    # A tenth of the way through the five: 20 + 0.4 * (60 - 20).
    assert found["quality_score", "lowest_tenth"] == pytest.approx(36)


def test_first_and_second_imports_of_the_last_week(world):
    ada = world.person()
    tenant = world.workspace()
    both = world.project(tenant, ada)
    world.version(both, ada, 3 * DAY, snapshot=True)
    world.version(both, ada, 2 * DAY + HOUR)  # made in Apiome: no import
    world.version(both, ada, 2 * DAY, snapshot=True)
    world.version(both, ada, 1 * DAY, snapshot=True)  # the third
    later = world.project(tenant, ada)
    world.version(later, ada, 30 * DAY, source_format="raml")
    world.version(later, ada, 1 * DAY, source_format="raml")
    found = world.count()
    assert (found["versions_imported", "first"], found["versions_imported", "second"]) == (1, 2)


def test_each_sign_up_step_holds_the_people_who_took_every_step_before_it(world):
    def arrive(ago: timedelta = 10 * DAY) -> Tuple[str, str]:
        person = world.person(ago)
        return person, world.project(world.workspace(member=person), person)

    arrive()  # signed up only
    unscored, project = arrive()
    world.version(project, unscored, 9 * DAY, snapshot=True)
    world.version(project, unscored, 8 * DAY, snapshot=True)  # a second version, but no score
    scored, project = arrive()
    world.version(project, scored, 9 * DAY, source_format="raml", score=70)
    agent, project = arrive()
    world.version(project, agent, 9 * DAY, source_format="raml", score=70)
    world.version(project, agent, 8 * DAY, source_format="raml", score=75)
    world.cursor.execute(
        "INSERT INTO apiome.mcp_api_keys (key_hash, prefix, label, tenant_id, created_by, last_used_at) "
        "SELECT %s, 'p', 'l', tenant_id, %s, %s FROM apiome.projects WHERE id = %s",
        (uuid.uuid4().hex, agent, NOW - DAY, project),
    )
    early, project = arrive(31 * DAY)
    world.version(project, early, 9 * DAY, snapshot=True, score=70)
    # A member of the owner's own workspace only.
    world.workspace(slug="own-8189", member=world.person(10 * DAY))

    found = world.count()
    assert [found["sign_ups", step] for step, _ in product_use.SIGN_UP_STEPS] == [4, 3, 2, 1, 1]


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT email FROM apiome.users",
        "SELECT name FROM apiome.tenants",
        "SELECT name FROM apiome.projects",
        "SELECT key_hash FROM apiome.api_keys",
        "SELECT canonical_document FROM apiome.version_import_snapshots",
        "SELECT * FROM apiome.versions",
        "UPDATE apiome.projects SET is_sample = true",
        "DELETE FROM apiome.versions",
    ],
)
def test_the_role_reads_no_name_and_writes_nothing(world, statement):
    world.cursor.execute("SET LOCAL ROLE apiome_product_use")
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        world.cursor.execute(statement)


def test_the_role_ends_with_the_jobs_own_transaction(world):
    # A handle as the worker has: the connection goes back to the pool after the count.
    db = Database()
    try:
        product_use.count(db, NOW)
        (row,) = db.execute_query("SELECT current_user = session_user AS own_again")
        assert row["own_again"] is True
    finally:
        db.close()


def test_every_statement_takes_under_a_second(world, monkeypatch, capsys):
    """Nightly on the scale database (``.github/workflows/apiome-db-scale.yml``): every workspace.

    Counted twice: as of today, and as of the day after the scale seed's last day of activity
    (``ACTIVITY_LAST_DAY`` in ``apiome-db/src/seed-scale.ts``), when the 13 weeks the Adoption counts read hold
    every seeded version and every workspace's activity. A statement's time is the slower of the two.
    """
    monkeypatch.setattr(settings, "product_use_excluded_workspaces", "apiome")
    names = {
        text: name for name, text in vars(product_use).items() if name.startswith("Q_") and isinstance(text, str)
    }
    names.update({text: f"adoption.{name}" for name, text in product_use.Q_ADOPTION.items()})
    took: Dict[str, float] = {}
    best: Dict[str, float] = {}
    run = world.db.execute_query

    def timed(query: str, params: Any = None) -> Any:
        began = time.perf_counter()
        rows = run(query, params)
        name = names.get(query, "settings")
        # The best of two: the first may wait for the disk.
        best[name] = min(best.get(name, 9e9), time.perf_counter() - began)
        return rows

    monkeypatch.setattr(world.db, "execute_query", timed)
    for moment in (datetime.now(timezone.utc), datetime(2026, 1, 5, 12, tzinfo=timezone.utc)):
        best.clear()
        for _ in range(2):
            product_use.count(world.db, moment)
            world.cursor.execute("RESET ROLE")
        for name, seconds in best.items():
            took[name] = max(took.get(name, 0.0), seconds)
    with capsys.disabled():
        slowest = sorted(took.items(), key=lambda item: -item[1])[:5]
        print("\nslowest counts: " + ", ".join(f"{name} {seconds * 1000:.0f} ms" for name, seconds in slowest))
    assert set(names.values()) < set(took)
    assert {name: seconds for name, seconds in took.items() if seconds >= 1} == {}
