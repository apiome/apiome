"""The plan's project and API Library limits, against Postgres (REL-24, #8118).

A person on Free may have five projects and, counted on their own, five library items. The limits
used to be checked by the app's own write paths only, so ``POST /v1/projects/{tenant}``, an API key,
the CLI and every import that runs in this service went past them. Here each way in meets the limit,
two imports at one moment cannot both take the last place, and nothing already stored is touched.

Skips when no database with V518 is reachable.
"""

from __future__ import annotations

import base64
import threading
import uuid
from types import SimpleNamespace
from typing import Any, Dict, Iterator, List, Optional
from unittest.mock import AsyncMock, patch

import psycopg2
import pytest
from app import catalog_import_jobs, projects_routes
from app.auth import validate_authentication
from app.config import settings
from app.database import Database
from app.main import app
from app.plan_limits import PendingAdditions, PlanLimitReached, refuse_import_without_room
from fastapi.testclient import TestClient
from psycopg2.extras import Json, RealDictCursor

pytestmark = pytest.mark.requires_db

SIXTH_PROJECT = (
    "You have 5 projects, and your free plan allows 5. "
    "The sample project and API Library items are not counted. "
    "Delete a project you no longer need, or upgrade your plan, to add another."
)
SIXTH_LIBRARY_ITEM = (
    "You have 5 API Library items, and your free plan allows 5. "
    "Projects are not counted. "
    "Delete a library item you no longer need, or upgrade your plan, to add another."
)


def _connect() -> Any:
    """A committing connection to the test database, or a skip."""
    try:
        return psycopg2.connect(settings.effective_database_url, cursor_factory=RealDictCursor, connect_timeout=3)
    except psycopg2.OperationalError:
        pytest.skip("no database reachable")


def _database(conn: Any) -> Database:
    """A :class:`Database` on ``conn``."""
    database = Database()
    database.connection = conn
    return database


@pytest.fixture
def free() -> Iterator[SimpleNamespace]:
    """A person on the Free plan with one workspace; everything they add is removed afterwards."""
    conn = _connect()
    suffix = uuid.uuid4().hex[:10]
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO apiome.users (name, email, password) VALUES ('Plan test', %s, 'x') RETURNING id::text AS id",
            (f"plan-{suffix}@example.test",),
        )
        user = cur.fetchone()["id"]
        cur.execute(
            "INSERT INTO apiome.tenants (name, slug, enabled) VALUES ('Plan test', %s, true) RETURNING id::text AS id",
            (f"plan-{suffix}",),
        )
        tenant = cur.fetchone()["id"]
        cur.execute(
            "INSERT INTO apiome.tenant_users (tenant_id, user_id, status) VALUES (%s, %s, 'active')", (tenant, user)
        )
        cur.execute(
            "INSERT INTO apiome.user_entitlements (user_id, plan_code, license_id) "
            "SELECT %s, 'free', id FROM apiome.licenses WHERE name = 'Free' AND license_type = 'free' LIMIT 1",
            (user,),
        )
    conn.commit()
    ctx = SimpleNamespace(conn=conn, db=_database(conn), user=user, tenant=tenant, slug=f"plan-{suffix}")
    ctx.licenses, ctx.tenants = [], [tenant]
    try:
        yield ctx
    finally:
        conn.rollback()
        with conn.cursor() as cur:
            # Deleting a workspace takes its projects, versions and members with it.
            cur.execute("DELETE FROM apiome.projects WHERE tenant_id = ANY(%s::uuid[])", (ctx.tenants,))
            cur.execute("DELETE FROM apiome.tenants WHERE id = ANY(%s::uuid[])", (ctx.tenants,))
            cur.execute("DELETE FROM apiome.user_entitlements WHERE user_id = %s", (user,))
            cur.execute("DELETE FROM apiome.licenses WHERE id = ANY(%s::uuid[])", (ctx.licenses,))
            cur.execute("DELETE FROM apiome.users WHERE id = %s", (user,))
        conn.commit()
        conn.close()


def _add(ctx: SimpleNamespace, count: int, *, library: bool = False, prefix: str = "seed") -> List[str]:
    """Insert rows directly, past every check, as rows stored before the limits existed."""
    kind = "item" if library else "project"
    with ctx.conn.cursor() as cur:
        cur.execute(
            "INSERT INTO apiome.projects (tenant_id, creator_id, name, slug, publishable) "
            "SELECT %s, %s, %s || g, %s || g, %s FROM generate_series(1, %s) g RETURNING id::text AS id",
            (ctx.tenant, ctx.user, f"{prefix} {kind} ", f"{prefix}-{kind}-", not library, count),
        )
        ids = [row["id"] for row in cur.fetchall()]
    ctx.conn.commit()
    return ids


def _live(ctx: SimpleNamespace, *, library: bool) -> int:
    """How many live rows of one kind the workspace holds."""
    with ctx.conn.cursor() as cur:
        cur.execute(
            "SELECT count(*)::int AS n FROM apiome.projects "
            "WHERE tenant_id = %s AND deleted_at IS NULL AND publishable = %s",
            (ctx.tenant, not library),
        )
        n = cur.fetchone()["n"]
    ctx.conn.commit()
    return n


@pytest.mark.parametrize("library", [False, True])
def test_the_sixth_of_a_kind_is_refused_on_free(free: SimpleNamespace, library: bool) -> None:
    for n in range(5):
        free.db.create_project(free.tenant, free.user, f"P{n}", f"p-{n}", publishable=not library)
    with pytest.raises(PlanLimitReached) as refused:
        free.db.create_project(free.tenant, free.user, "P6", "p-6", publishable=not library)
    assert str(refused.value) == (SIXTH_LIBRARY_ITEM if library else SIXTH_PROJECT)
    assert _live(free, library=library) == 5


@pytest.fixture
def client(free: SimpleNamespace) -> Iterator[TestClient]:
    """The API, signed in as the Free person, on their database connection."""
    app.dependency_overrides[validate_authentication] = lambda: {
        "auth_method": "jwt",
        "tenant_id": free.tenant,
        "tenant_slug": free.slug,
        "user_id": free.user,
    }
    with patch.object(projects_routes, "db", free.db), patch.object(projects_routes, "enforce_permission"):
        yield TestClient(app)
    app.dependency_overrides.pop(validate_authentication, None)


def test_the_create_route_refuses_the_sixth_project(free: SimpleNamespace, client: TestClient) -> None:
    _add(free, 5)
    answer = client.post(f"/v1/projects/{free.slug}", json={"name": "Sixth", "slug": "sixth"})
    assert answer.status_code == 403, answer.text
    detail = answer.json()["detail"]
    assert detail["code"] == "PLAN_LIMIT_REACHED" and detail["message"] == SIXTH_PROJECT
    assert detail["remediation"] and detail["retriable"] is False
    assert _live(free, library=False) == 5


@pytest.mark.parametrize("library", [False, True])
def test_two_at_one_moment_cannot_both_take_the_last_place(free: SimpleNamespace, library: bool) -> None:
    _add(free, 4, library=library)
    gate = threading.Barrier(2)
    outcomes: Dict[int, str] = {}

    def add(n: int) -> None:
        conn = _connect()
        try:
            gate.wait(timeout=10)
            _database(conn).create_project(free.tenant, free.user, f"R{n}", f"r-{n}", publishable=not library)
            outcomes[n] = "added"
        except Exception as exc:  # noqa: BLE001 - the refusal is what is asserted
            outcomes[n] = str(exc)
        finally:
            conn.close()

    threads = [threading.Thread(target=add, args=(n,)) for n in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert sorted(outcomes.values()) == sorted(["added", SIXTH_LIBRARY_ITEM if library else SIXTH_PROJECT])
    assert _live(free, library=library) == 5


def _license(ctx: SimpleNamespace, seats: Optional[Dict[str, int]], *, enabled: bool = True) -> None:
    """Put the person on a plan of their own with these ``seats``."""
    with ctx.conn.cursor() as cur:
        cur.execute(
            "INSERT INTO apiome.licenses (name, license_type, seats, enabled) VALUES (%s, 'paid', %s, %s) RETURNING id",
            (f"{ctx.slug}-{uuid.uuid4().hex[:6]}", Json(seats) if seats is not None else None, enabled),
        )
        license_id = cur.fetchone()["id"]
        cur.execute("UPDATE apiome.user_entitlements SET license_id = %s WHERE user_id = %s", (license_id, ctx.user))
    ctx.conn.commit()
    ctx.licenses.append(license_id)


def _room(ctx: SimpleNamespace, *, library: bool, user: Any = ...) -> Dict[str, Any]:
    """What ``apiome.plan_item_room`` answers for the person (or for ``user``)."""
    with ctx.conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM apiome.plan_item_room(%s::uuid, %s::uuid, %s)",
            (ctx.tenant, ctx.user if user is ... else user, library),
        )
        row = dict(cur.fetchone())
    ctx.conn.commit()
    return row


# -------------------------------------------------------------------------------------------------
# What counts, and which plan applies
# -------------------------------------------------------------------------------------------------


def test_the_two_kinds_are_counted_on_their_own(free: SimpleNamespace) -> None:
    for n in range(5):
        free.db.create_project(free.tenant, free.user, f"L{n}", f"l-{n}", publishable=False)
    for n in range(5):
        free.db.create_project(free.tenant, free.user, f"P{n}", f"p-{n}")
    assert _live(free, library=True) == 5 and _live(free, library=False) == 5


def test_samples_and_deleted_rows_are_not_counted(free: SimpleNamespace) -> None:
    ids = _add(free, 6)
    with free.conn.cursor() as cur:
        cur.execute("UPDATE apiome.projects SET is_sample = true WHERE id = %s", (ids[0],))
        cur.execute("UPDATE apiome.projects SET deleted_at = now() WHERE id = %s", (ids[1],))
    free.conn.commit()
    assert _room(free, library=False) == {"plan_code": "free", "used": 4, "allowed": 5, "has_room": True}


def test_items_in_the_persons_other_workspaces_count_too(free: SimpleNamespace) -> None:
    _add(free, 4, library=True)
    with free.conn.cursor() as cur:
        cur.execute(
            "INSERT INTO apiome.tenants (name, slug, enabled) VALUES ('Other', %s, true) RETURNING id::text AS id",
            (f"{free.slug}-other",),
        )
        other = cur.fetchone()["id"]
        cur.execute(
            "INSERT INTO apiome.tenant_users (tenant_id, user_id, status) VALUES (%s, %s, 'active')", (other, free.user)
        )
        cur.execute(
            "INSERT INTO apiome.projects (tenant_id, creator_id, name, slug, publishable) "
            "VALUES (%s, %s, 'O', 'o', false)",
            (other, free.user),
        )
    free.conn.commit()
    free.tenants.append(other)
    assert _room(free, library=True)["has_room"] is False
    assert _room(free, library=False)["has_room"] is True


@pytest.mark.parametrize(
    ("seats", "library", "allowed"),
    [
        ({"max_projects": 10, "max_library_items": 3}, True, 3),
        ({"max_projects": 10, "max_library_items": 3}, False, 10),
        ({"max_projects": 7}, True, 7),  # a plan that names no library limit allows as many as projects
        ({"max_projects": -1, "max_library_items": 2}, False, -1),
        ({"max_projects": 2, "max_library_items": -1}, True, -1),
        ({"max_projects": 0, "max_library_items": 0}, True, 0),
        ({"max_tenants": 1}, True, 5),
    ],
)
def test_an_operator_sets_either_limit(
    free: SimpleNamespace, seats: Dict[str, int], library: bool, allowed: int
) -> None:
    _license(free, seats)
    row = _room(free, library=library)
    assert row["allowed"] == allowed and row["has_room"] is (allowed != 0)


def test_a_disabled_plan_and_an_unknown_person_get_the_free_limits(free: SimpleNamespace) -> None:
    _license(free, {"max_projects": 50, "max_library_items": 50}, enabled=False)
    assert _room(free, library=True)["allowed"] == 5
    assert _room(free, library=True, user=None)["allowed"] == 5


def test_every_stored_plan_names_its_library_limit(free: SimpleNamespace) -> None:
    with free.conn.cursor() as cur:
        cur.execute(
            "SELECT name FROM apiome.licenses WHERE seats ? 'max_projects' "
            "AND name IN ('Free', 'Paid', 'Sponsor') "
            "AND seats->'max_library_items' IS DISTINCT FROM seats->'max_projects'"
        )
        assert cur.fetchall() == []
    free.conn.commit()


# -------------------------------------------------------------------------------------------------
# Only adding is refused
# -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("library", [False, True])
def test_over_the_limit_keeps_everything_and_still_takes_versions(free: SimpleNamespace, library: bool) -> None:
    ids = _add(free, 7, library=library)
    with pytest.raises(PlanLimitReached, match="You have 7 "):
        free.db.create_project(free.tenant, free.user, "More", "more", publishable=not library)
    assert _live(free, library=library) == 7
    version = free.db.create_version(ids[0], free.user, "2.0.0")
    assert version and str(version["project_id"]) == ids[0]


@pytest.mark.parametrize("library", [False, True])
def test_restoring_needs_room_and_leaves_the_row_in_deleted(free: SimpleNamespace, library: bool) -> None:
    ids = _add(free, 6, library=library)
    with free.conn.cursor() as cur:
        cur.execute("UPDATE apiome.projects SET deleted_at = now() WHERE id = %s", (ids[0],))
    free.conn.commit()
    with pytest.raises(PlanLimitReached):
        free.db.restore_project(ids[0], free.tenant, free.user)
    assert _live(free, library=library) == 5
    with free.conn.cursor() as cur:
        cur.execute("UPDATE apiome.projects SET deleted_at = now() WHERE id = %s", (ids[1],))
    free.conn.commit()
    assert free.db.restore_project(ids[0], free.tenant, free.user) is True
    assert free.db.restore_project(ids[0], free.tenant, free.user) is False  # no longer deleted


# -------------------------------------------------------------------------------------------------
# Imports: refused before the work starts
# -------------------------------------------------------------------------------------------------


def _metadata(kind: str, slug: str, **extra: Any) -> Dict[str, Any]:
    """An import's start metadata."""
    return {"source_kind": kind, "project": {"name": slug, "slug": slug}, "version": {"version_id": "1.0.0"}, **extra}


def _look(ctx: SimpleNamespace, metadata: Dict[str, Any], **extra: Any) -> None:
    """Ask, as every import does before it is queued."""
    with patch("app.database.db", ctx.db):
        refuse_import_without_room(tenant_id=ctx.tenant, user_id=ctx.user, metadata=metadata, **extra)


def test_an_import_is_refused_by_the_kind_it_would_add(free: SimpleNamespace) -> None:
    _add(free, 5)
    with pytest.raises(PlanLimitReached, match="You have 5 projects"):
        _look(free, _metadata("openapi", "sixth"))
    _look(free, _metadata("graphql", "first"))  # five projects leave room for library items
    _look(free, _metadata("openapi", "from-a-gateway"), force_library=True)
    _add(free, 5, library=True)
    with pytest.raises(PlanLimitReached, match="You have 5 API Library items"):
        _look(free, _metadata("graphql", "sixth"))
    with pytest.raises(PlanLimitReached, match="You have 5 API Library items"):
        _look(free, _metadata("openapi", "from-a-gateway"), force_library=True)


def test_an_import_that_adds_nothing_is_never_refused(free: SimpleNamespace) -> None:
    project = _add(free, 5)[0]
    _add(free, 5, library=True)
    _look(free, _metadata("openapi", "seed-project-1"))  # a new version of what has this slug
    _look(free, _metadata("graphql", "seed-item-1"))
    _look(free, _metadata("openapi", "anything", existing_project_id=project))
    _look(free, _metadata("openapi", "tried-out", options={"dry_run": True}))
    _look(free, _metadata("json-schema", "types-only", options={"import_target": "types"}))


def test_a_batch_is_held_to_the_plan_as_a_whole(free: SimpleNamespace) -> None:
    _add(free, 3)
    pending: PendingAdditions = set()
    _look(free, _metadata("openapi", "one"), pending=pending)
    _look(free, _metadata("openapi", "two"), pending=pending)
    _look(free, _metadata("openapi", "two"), pending=pending)  # the same project's next version
    _look(free, _metadata("graphql", "other-kind"), pending=pending)
    with pytest.raises(PlanLimitReached):
        _look(free, _metadata("openapi", "three"), pending=pending)


@pytest.mark.parametrize(
    ("kind", "filename", "document", "library"),
    [
        ("openapi", "o.json", b'{"openapi": "3.1.0", "info": {"title": "O", "version": "1"}, "paths": {}}', False),
        ("graphql", "o.graphql", b"type Query { order: String }", True),
    ],
)
def test_the_import_route_refuses_the_sixth_and_queues_nothing(
    free: SimpleNamespace, client: TestClient, kind: str, filename: str, document: bytes, library: bool
) -> None:
    _add(free, 5, library=library)
    body = {
        "metadata": _metadata(kind, "sixth"),
        "filename": filename,
        "document_base64": base64.b64encode(document).decode(),
    }
    with patch("app.database.db", free.db), patch(
        "app.spec_import_routes._enforce_quality_gate", new=AsyncMock()
    ), patch("app.job_submit.submit_job") as submitted:
        answer = client.post(f"/v1/tenants/{free.slug}/imports", json=body)
    assert answer.status_code == 403, answer.text
    assert answer.json()["detail"]["message"] == (SIXTH_LIBRARY_ITEM if library else SIXTH_PROJECT)
    submitted.assert_not_called()


def _import_sdl(ctx: SimpleNamespace, slug: str) -> Any:
    """Import a GraphQL schema into the library through the worker's own pipeline."""
    payload = {
        "tenant_id": ctx.tenant,
        "user_id": ctx.user,
        "filename": f"{slug}.graphql",
        "document_base64": base64.b64encode(b"type Query { order: String }").decode(),
        "rest_job_id": f"plan-{slug}",
        "metadata": _metadata("graphql", slug),
    }
    with patch("app.database.db", ctx.db):
        return catalog_import_jobs.run_catalog_import("graphql", payload)


def test_a_library_import_takes_the_fifth_place_and_the_next_is_refused(free: SimpleNamespace) -> None:
    _add(free, 4, library=True)
    assert _import_sdl(free, "fifth").state == "completed"
    with pytest.raises(PlanLimitReached) as refused:
        _import_sdl(free, "sixth")
    assert str(refused.value) == SIXTH_LIBRARY_ITEM and _live(free, library=True) == 5


def test_the_worker_refuses_when_the_place_went_while_the_job_waited(free: SimpleNamespace) -> None:
    _add(free, 5, library=True)
    with patch("app.plan_limits.refuse_import_without_room"), pytest.raises(PlanLimitReached) as refused:
        _import_sdl(free, "late")
    assert str(refused.value) == SIXTH_LIBRARY_ITEM and _live(free, library=True) == 5
