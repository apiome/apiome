"""The daily purge of deleted tenants against Postgres (RDB-13, #7782).

``apiome.purge_tenant`` itself is tested in ``apiome-db/test/purge-tenant.test.ts``, with a row in every
table. Here: the scheduled job finds the tenants that are due and carries each purge to its end.
These tests commit; what they create is what the purge deletes.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict

import pytest

from app import scheduled_jobs
from tests.test_content_stamp_db import env as stamp_env  # noqa: F401 - a seeded tenant/project/revision

pytestmark = pytest.mark.requires_db


def _one(ctx: Dict[str, Any], sql: str, params: tuple = ()) -> Dict[str, Any]:
    """Run one statement in its own committed transaction and return its first row (or ``{}``)."""
    with ctx["conn"].cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone() if cur.description else None
    ctx["conn"].commit()
    return dict(row) if row else {}


def _tenant(ctx: Dict[str, Any], deleted_days_ago: int) -> str:
    """A tenant with one project and one revision with a class, deleted that many days ago."""
    slug = f"purge-{uuid.uuid4().hex[:12]}"
    tenant = _one(ctx, "INSERT INTO apiome.tenants (name, slug) VALUES (%s, %s) RETURNING id::text AS id", (slug, slug))
    project = _one(
        ctx,
        "INSERT INTO apiome.projects (tenant_id, creator_id, name, slug) VALUES (%s, %s, 'P', 'p') "
        "RETURNING id::text AS id",
        (tenant["id"], ctx["user"]),
    )
    version = ctx["db"].create_version(project["id"], ctx["user"], "1.0.0")
    _one(ctx, "INSERT INTO apiome.classes (version_id, name, schema) VALUES (%s, 'Order', '{}')", (str(version["id"]),))
    _one(
        ctx,
        "UPDATE apiome.tenants SET deleted_at = now() - make_interval(days => %s) WHERE id = %s",
        (deleted_days_ago, tenant["id"]),
    )
    return tenant["id"]


def test_the_job_purges_tenants_past_the_waiting_period_only(stamp_env, monkeypatch) -> None:  # noqa: F811
    if not _one(stamp_env, "SELECT to_regclass('apiome.tenant_purges') AS t").get("t"):
        pytest.skip("V514 not applied")
    monkeypatch.setattr(scheduled_jobs.settings, "tenant_purge_grace_days", 30)
    due, waiting = _tenant(stamp_env, 31), _tenant(stamp_env, 29)

    def exists(tenant: str) -> bool:
        return bool(_one(stamp_env, "SELECT 1 AS x FROM apiome.tenants WHERE id = %s", (tenant,)))

    job = scheduled_jobs.scheduled_job("retention_deleted_tenants")
    try:
        assert job.handler(stamp_env["db"])["tenants_purged"] >= 1
        assert not exists(due) and exists(waiting)
        record = _one(
            stamp_env,
            "SELECT completed_at IS NOT NULL AS completed, rows_deleted FROM apiome.tenant_purges WHERE tenant_id = %s",
            (due,),
        )
        assert record["completed"] is True
        assert record["rows_deleted"]["apiome.classes"] == 1
    finally:
        monkeypatch.setattr(scheduled_jobs.settings, "tenant_purge_grace_days", 1)
        job.handler(stamp_env["db"])
    assert not exists(waiting)
