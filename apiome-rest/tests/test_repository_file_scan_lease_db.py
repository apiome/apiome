"""Lost repository file-scan jobs are taken back, against a live Postgres (#7538; JOB-1.8 #7906).

Before the fix a scan job claimed as ``running`` by a worker that then died stayed there forever,
and every push webhook for that (repository, branch) enqueued nothing. What only the real schema
proves (apiome-db V091, V221, V500):

* the regression itself: a stuck job blocks ``enqueue_repository_file_scan_job_if_idle``, and after
  the reclaim the same call enqueues a scan again;
* a job past its tenant's budget plus the margin goes back to ``queued`` when its branch has a
  resume cursor (the lost pass counted on the cursor), and to ``failed`` otherwise;
* the tenant's own budget decides the lease, and a job within it is left alone;
* jobs in any other state are left alone.

Runs inside one always-rolled-back transaction (the ``tx`` fixture of ``test_usage_index_db``).
Skipped when no database is reachable.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, Tuple

import pytest

from app.database import Database
from app.repository_file_scan import LEASE_EXPIRED_ERROR
from tests import test_usage_index_db as index_db

tx = index_db.tx

pytestmark = pytest.mark.requires_db

#: Budget settings handed to the reclaim: default 300 s, margin 600 s, so the lease is 900 s.
_DEFAULT = 300
_MARGIN = 600
_LEASE = _DEFAULT + _MARGIN


def _reclaim(db: Database) -> list:
    return db.reclaim_stale_repository_file_scan_jobs(
        default_budget_seconds=_DEFAULT,
        min_budget_seconds=5,
        max_budget_seconds=3600,
        margin_seconds=_MARGIN,
        limit=100,
        error=LEASE_EXPIRED_ERROR,
    )


def _repository(cursor: Any, tenant: str) -> str:
    suffix = uuid.uuid4().hex[:10]
    url = f"https://github.com/acme/scan-{suffix}.git"
    cursor.execute(
        "INSERT INTO apiome.tenant_repositories (tenant_id, source, provider, clone_url, clone_url_normalized)"
        " VALUES (%s, 'public_url', 'github', %s, %s) RETURNING id::text AS id",
        (tenant, url, url),
    )
    return cursor.fetchone()["id"]


def _job(
    cursor: Any, tenant: str, repository: str, *, status: str, started_seconds_ago: int, branch: str = "main"
) -> str:
    cursor.execute(
        """
        INSERT INTO apiome.tenant_repository_file_scan_jobs (tenant_id, repository_id, branch, status, started_at)
        VALUES (%s::uuid, %s::uuid, %s, %s, CURRENT_TIMESTAMP - make_interval(secs => %s))
        RETURNING id::text AS id
        """,
        (tenant, repository, branch, status, started_seconds_ago),
    )
    return cursor.fetchone()["id"]


def _cursor_row(cursor: Any, repository: str, branch: str = "main", attempts: int = 0) -> None:
    cursor.execute(
        """
        INSERT INTO apiome.tenant_repository_scan_cursors
          (repository_id, branch, cursor_json, entries_indexed, importable_indexed, attempt_count)
        VALUES (%s::uuid, %s, %s::jsonb, 10, 1, %s)
        """,
        (repository, branch, json.dumps({"v": 1}), attempts),
    )


def _job_row(cursor: Any, job_id: str) -> Dict[str, Any]:
    cursor.execute(
        "SELECT status, started_at, requeued_at, finished_at, error_message "
        "FROM apiome.tenant_repository_file_scan_jobs WHERE id = %s::uuid",
        (job_id,),
    )
    return dict(cursor.fetchone())


@pytest.fixture
def seeded(tx: Tuple[Database, Any]) -> Dict[str, Any]:
    db, cursor = tx
    # Other tests' running jobs must not be counted.
    cursor.execute(
        "UPDATE apiome.tenant_repository_file_scan_jobs SET status = 'succeeded' WHERE status = 'running'"
    )
    tenant = index_db._tenant(cursor)["tenant"]
    return {"db": db, "cursor": cursor, "tenant": tenant, "repository": _repository(cursor, tenant)}


def test_a_crashed_scan_no_longer_blocks_webhook_scans_of_its_branch(seeded: Dict[str, Any]) -> None:
    db, cursor, tenant, repo = seeded["db"], seeded["cursor"], seeded["tenant"], seeded["repository"]
    _job(cursor, tenant, repo, status="running", started_seconds_ago=_LEASE + 60)
    # The bug: the stuck job swallows every push webhook for the branch.
    assert db.enqueue_repository_file_scan_job_if_idle(tenant, repo, "main") is None

    assert len(_reclaim(db)) == 1
    assert db.enqueue_repository_file_scan_job_if_idle(tenant, repo, "main") is not None


def test_a_lost_job_with_a_cursor_is_requeued_and_the_pass_counted(seeded: Dict[str, Any]) -> None:
    db, cursor, tenant, repo = seeded["db"], seeded["cursor"], seeded["tenant"], seeded["repository"]
    job = _job(cursor, tenant, repo, status="running", started_seconds_ago=_LEASE + 60)
    _cursor_row(cursor, repo, attempts=2)

    rows = _reclaim(db)
    assert [(str(r["id"]), r["status"]) for r in rows] == [(job, "queued")]
    row = _job_row(cursor, job)
    assert row["status"] == "queued"
    assert row["started_at"] is None
    assert row["requeued_at"] is not None
    assert row["finished_at"] is None
    assert row["error_message"] == LEASE_EXPIRED_ERROR
    cursor.execute(
        "SELECT attempt_count, last_error FROM apiome.tenant_repository_scan_cursors "
        "WHERE repository_id = %s::uuid AND branch = 'main'",
        (repo,),
    )
    stored = cursor.fetchone()
    assert stored["attempt_count"] == 3
    assert stored["last_error"] == LEASE_EXPIRED_ERROR
    # The claim takes it again.
    claimed = db.claim_next_repository_file_scan_job()
    assert claimed is not None


def test_a_lost_job_without_a_cursor_is_failed(seeded: Dict[str, Any]) -> None:
    db, cursor, tenant, repo = seeded["db"], seeded["cursor"], seeded["tenant"], seeded["repository"]
    job = _job(cursor, tenant, repo, status="running", started_seconds_ago=_LEASE + 60)

    rows = _reclaim(db)
    assert [(str(r["id"]), r["status"]) for r in rows] == [(job, "failed")]
    row = _job_row(cursor, job)
    assert row["status"] == "failed"
    assert row["finished_at"] is not None
    assert row["error_message"] == LEASE_EXPIRED_ERROR


def test_a_job_within_its_lease_is_left_alone(seeded: Dict[str, Any]) -> None:
    db, cursor, tenant, repo = seeded["db"], seeded["cursor"], seeded["tenant"], seeded["repository"]
    job = _job(cursor, tenant, repo, status="running", started_seconds_ago=_LEASE - 60)
    assert _reclaim(db) == []
    assert _job_row(cursor, job)["status"] == "running"


def test_the_tenant_budget_sets_the_lease(seeded: Dict[str, Any]) -> None:
    db, cursor, tenant, repo = seeded["db"], seeded["cursor"], seeded["tenant"], seeded["repository"]
    cursor.execute("UPDATE apiome.tenants SET repository_scan_budget_seconds = 1800 WHERE id = %s::uuid", (tenant,))
    # Past the default lease (900 s), within this tenant's (1800 + 600 s).
    job = _job(cursor, tenant, repo, status="running", started_seconds_ago=_LEASE + 60)
    assert _reclaim(db) == []
    assert _job_row(cursor, job)["status"] == "running"


def test_jobs_in_other_states_are_left_alone(seeded: Dict[str, Any]) -> None:
    db, cursor, tenant, repo = seeded["db"], seeded["cursor"], seeded["tenant"], seeded["repository"]
    ids = {
        status: _job(cursor, tenant, repo, status=status, started_seconds_ago=_LEASE * 10, branch=status)
        for status in ("queued", "succeeded", "failed")
    }
    assert _reclaim(db) == []
    for status, job in ids.items():
        assert _job_row(cursor, job)["status"] == status
