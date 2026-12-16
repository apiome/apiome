"""A crashed file scan no longer blocks its branch (#7538; JOB-1.8 #7906), without a database.

Before the fix, a scan job left ``running`` by a worker that died was never moved again, and
``enqueue_repository_file_scan_job_if_idle`` skipped its (repository, branch) for good. Each tick of
the scan loop now starts by taking such jobs back (:func:`reclaim_lost_repository_file_scan_jobs`).
These tests pin the Python side: the settings handed to the DAO, the order (reclaim, then claim),
the repository status of a failed default-branch scan, and that a fault never stops the tick. The
SQL itself is tested against Postgres in ``test_repository_file_scan_lease_db.py``.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest

from app import repository_file_scan as scan
from app.config import settings


class _ReclaimDB:
    """A DAO stub recording the reclaim call and what followed it."""

    def __init__(
        self,
        rows: Optional[List[Dict[str, Any]]] = None,
        *,
        reclaim_error: Optional[Exception] = None,
        default_branch: str = "main",
    ) -> None:
        self.rows = rows or []
        self.reclaim_error = reclaim_error
        self.default_branch = default_branch
        self.calls: List[str] = []
        self.reclaim_kwargs: Dict[str, Any] = {}
        self.repo_updates: List[Dict[str, Any]] = []

    def reclaim_stale_repository_file_scan_jobs(self, **kwargs: Any) -> List[Dict[str, Any]]:
        self.calls.append("reclaim")
        self.reclaim_kwargs = kwargs
        if self.reclaim_error is not None:
            raise self.reclaim_error
        return self.rows

    def claim_next_repository_file_scan_job(self) -> Optional[Dict[str, Any]]:
        self.calls.append("claim")
        return None

    def get_tenant_repository(self, tenant_id: str, repository_id: str) -> Optional[Dict[str, Any]]:
        return {"id": repository_id, "tenant_id": tenant_id, "default_branch": self.default_branch}

    def update_tenant_repository_after_file_scan(self, **kwargs: Any) -> None:
        self.repo_updates.append(kwargs)


def _row(status: str, branch: str = "main") -> Dict[str, Any]:
    return {"id": "job-1", "tenant_id": "t1", "repository_id": "r1", "branch": branch, "status": status}


def test_every_tick_takes_lost_jobs_back_before_it_claims() -> None:
    db = _ReclaimDB()
    assert scan.process_next_repository_file_scan_job(db) == 0
    assert db.calls == ["reclaim", "claim"]


def test_the_lease_is_the_tenant_budget_settings_plus_the_margin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "repository_scan_budget_seconds", 120)
    monkeypatch.setattr(settings, "repository_scan_budget_min_seconds", 10)
    monkeypatch.setattr(settings, "repository_scan_budget_max_seconds", 900)
    monkeypatch.setattr(settings, "repository_file_scan_lease_margin_seconds", 45)
    db = _ReclaimDB()
    scan.reclaim_lost_repository_file_scan_jobs(db)
    assert db.reclaim_kwargs == {
        "default_budget_seconds": 120,
        "min_budget_seconds": 10,
        "max_budget_seconds": 900,
        "margin_seconds": 45,
        "limit": scan.RECLAIM_BATCH,
        "error": scan.LEASE_EXPIRED_ERROR,
    }


def test_the_margin_defaults_to_ten_minutes() -> None:
    assert type(settings).model_fields["repository_file_scan_lease_margin_seconds"].default == 600


def test_returns_how_many_jobs_were_taken_back() -> None:
    db = _ReclaimDB([_row("queued"), _row("queued", branch="feature")])
    assert scan.reclaim_lost_repository_file_scan_jobs(db) == 2


def test_a_requeued_job_leaves_the_repository_alone() -> None:
    db = _ReclaimDB([_row("queued")])
    scan.reclaim_lost_repository_file_scan_jobs(db)
    assert db.repo_updates == []


def test_a_failed_default_branch_job_marks_the_repository_errored() -> None:
    db = _ReclaimDB([_row("failed", branch="main")])
    scan.reclaim_lost_repository_file_scan_jobs(db)
    assert len(db.repo_updates) == 1
    assert db.repo_updates[0]["repository_id"] == "r1"
    assert db.repo_updates[0]["status"] == "error"


def test_a_failed_side_branch_job_spares_the_repository() -> None:
    db = _ReclaimDB([_row("failed", branch="feature/x")])
    scan.reclaim_lost_repository_file_scan_jobs(db)
    assert db.repo_updates == []


def test_a_fault_in_the_reclaim_is_logged_and_the_tick_still_claims() -> None:
    db = _ReclaimDB(reclaim_error=RuntimeError("connection reset"))
    assert scan.reclaim_lost_repository_file_scan_jobs(db) == 0
    assert scan.process_next_repository_file_scan_job(db) == 0
    assert db.calls[-1] == "claim"


def test_a_fault_marking_the_repository_does_not_stop_the_reclaim() -> None:
    class _Broken(_ReclaimDB):
        def update_tenant_repository_after_file_scan(self, **kwargs: Any) -> None:
            raise RuntimeError("boom")

    db = _Broken([_row("failed"), _row("failed")])
    assert scan.reclaim_lost_repository_file_scan_jobs(db) == 2
