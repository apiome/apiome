"""Pact commit statuses sent from the worker — JOB-1.18 (#8001), #7573.

A publish or a verification result only *records* its commit statuses and submits one
``pact.commit_status`` job per sendable row; the worker sends it
(:func:`app.pact_commit_status_jobs.run_commit_status_job`). Pinned here:

* the regression of #7573 — recording statuses makes no outbound call, however many rows;
* one job per recorded verdict (the key is the row's id and version token);
* the handler is idempotent: a row already sent, refused or moved by a newer verdict is not sent;
* a provider that is down is retried with back-off, and the last attempt records ``failed``;
* the retry route queues instead of sending.

No database: the store's reads and writes are replaced by a dict of rows.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping

import pytest

from app import job_submit
from app import pact_commit_status_jobs as jobs
from app import pact_commit_status_store as store
from app.job_handlers import JobContext, NonRetryableJobError, default_registry
from app.job_queue_memory import InMemoryJobQueue
from app.provider_status_adapter import StatusPublishError

TENANT = "11111111-1111-4111-8111-111111111111"
STATUS = "22222222-2222-4222-8222-222222222222"
STAMP = datetime(2026, 12, 13, 9, 30, tzinfo=timezone.utc)
SHA = "4f2a9c1e0b7d3a6f5c8e9d0b1a2c3d4e5f6a7b8c"


def _row(**overrides: Any) -> Dict[str, Any]:
    """A recorded status row, as the store reads it."""
    row: Dict[str, Any] = {
        "id": STATUS,
        "tenant_id": TENANT,
        "outcome": "queued",
        "repository_id": "33333333-3333-4333-8333-333333333333",
        "git_provider": "github",
        "repo_full_name": "acme/web",
        "commit_sha": SHA,
        "context": "apiome-pact/web/billing",
        "state": "pass",
        "description": "Pact verified by Billing API",
        "target_url": "https://broker.example.com/r/1",
        "updated_at": STAMP,
        "pacticipant_slug": "web",
        "version_number": SHA,
        "consumer_slug": "web",
        "provider_slug": "billing",
        "side": "consumer",
        "attempts": 0,
    }
    row.update(overrides)
    return row


class _Adapter:
    """A git provider: records each publish, or raises the error it was given."""

    def __init__(self, error: Exception = None) -> None:
        self.error = error
        self.published: List[Any] = []

    def publish(self, request: Any) -> Any:
        self.published.append(request)
        if self.error is not None:
            raise self.error
        return type("Published", (), {"status_code": 201})()


@pytest.fixture
def queue() -> InMemoryJobQueue:
    """A fresh queue, with the worker left to the test (no inline sends)."""
    memory = InMemoryJobQueue()
    job_submit.set_job_queue(memory)
    jobs._run_inline = False
    yield memory
    job_submit.set_job_queue(None)


@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch) -> Dict[str, Dict[str, Any]]:
    """The status table, as a dict; reads and the send's write-back go through it."""
    table: Dict[str, Dict[str, Any]] = {STATUS: _row()}

    def read(_db: Any, tenant_id: str, status_id: str) -> Any:
        row = table.get(status_id)
        return dict(row) if row and row["tenant_id"] == tenant_id else None

    def finish(_db: Any, row: Mapping[str, Any], **changes: Any) -> Dict[str, Any]:
        current = table[row["id"]]
        if current["updated_at"] != row["updated_at"]:
            return dict(current)
        current.update(
            outcome=changes["outcome"],
            reason_code=changes.get("reason_code"),
            message=changes.get("message"),
            http_status=changes.get("http_status"),
            attempts=current["attempts"] + (1 if changes.get("attempted") else 0),
        )
        return dict(current)

    monkeypatch.setattr(store, "read_status_row", read)
    monkeypatch.setattr(store, "_finish", finish)
    monkeypatch.setattr("app.provider_check_store._repository_token", lambda *_a, **_k: "tok")
    return table


@pytest.fixture
def adapter(monkeypatch: pytest.MonkeyPatch) -> _Adapter:
    """The git provider every send reaches."""
    provider = _Adapter()
    monkeypatch.setattr(store, "commit_status_adapter_for", lambda *_a, **_k: provider)
    return provider


def _context(attempt: int = 1, **payload: Any) -> JobContext:
    """A job context for the row in ``rows``."""
    body = {"tenant_id": TENANT, "status_id": STATUS, "updated_at": STAMP.isoformat(), "actor_id": None}
    body.update(payload)
    return JobContext(job_id="j1", kind="pact.commit_status", tenant_id=TENANT, attempt=attempt, payload=body)


# --- The request records, the worker sends (#7573) -----------------------------------------------


def test_posting_statuses_sends_nothing_and_queues_one_job_per_row(
    monkeypatch: pytest.MonkeyPatch, queue: InMemoryJobQueue, adapter: _Adapter
) -> None:
    recorded = [_row(id=f"{index:08d}-2222-4222-8222-222222222222") for index in range(3)]
    recorded.append(_row(id="99999999-2222-4222-8222-222222222222", outcome="suppressed"))
    monkeypatch.setattr(store, "_record_all", lambda *_a, **_k: recorded)
    result: Any = type("R", (), {"kind": "native"})()

    records = store.post_verification_statuses(object(), TENANT, "https://b", result)

    assert adapter.published == []  # nothing left the process in the request
    assert [record.outcome for record in records] == ["queued", "queued", "queued", "suppressed"]
    claimed = queue.claim("w", [jobs.PACT_COMMIT_STATUS], limit=10, per_tenant=10)
    assert sorted(job.job.payload["status_id"] for job in claimed) == sorted(row["id"] for row in recorded[:3])
    assert all(job.job.tenant_id == TENANT for job in claimed)


def test_a_verdict_is_one_job_however_often_it_is_submitted(queue: InMemoryJobQueue) -> None:
    first = jobs.submit_status_send(_row())
    again = jobs.submit_status_send(_row())
    newer = jobs.submit_status_send(_row(updated_at=datetime(2026, 12, 13, 9, 31, tzinfo=timezone.utc)))
    assert first.id == again.id
    assert newer.id != first.id


def test_a_queue_that_is_down_never_fails_the_publish(
    monkeypatch: pytest.MonkeyPatch, adapter: _Adapter
) -> None:
    monkeypatch.setattr(store, "_record_all", lambda *_a, **_k: [_row()])

    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("queue table gone")

    monkeypatch.setattr(jobs, "submit_status_send", broken)
    records = store.post_verification_statuses(object(), TENANT, "https://b", object())
    assert [record.outcome for record in records] == ["queued"]
    assert adapter.published == []


# --- The handler ---------------------------------------------------------------------------------


def test_the_worker_sends_a_queued_row(rows: Dict[str, Dict[str, Any]], adapter: _Adapter) -> None:
    result = jobs.run_commit_status_job(_context())
    assert result == {"statusId": STATUS, "outcome": "dispatched", "httpStatus": 201}
    assert len(adapter.published) == 1
    assert rows[STATUS]["attempts"] == 1


def test_a_second_run_does_not_send_again(rows: Dict[str, Dict[str, Any]], adapter: _Adapter) -> None:
    jobs.run_commit_status_job(_context())
    again = jobs.run_commit_status_job(_context(attempt=2))
    assert again == {"statusId": STATUS, "outcome": "dispatched", "httpStatus": 201, "skipped": True}
    assert len(adapter.published) == 1


def test_a_row_a_newer_verdict_moved_is_left_to_its_own_job(
    rows: Dict[str, Dict[str, Any]], adapter: _Adapter
) -> None:
    rows[STATUS]["updated_at"] = datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc)
    result = jobs.run_commit_status_job(_context())
    assert result["skipped"] is True
    assert adapter.published == []


def test_a_deleted_row_is_skipped(rows: Dict[str, Dict[str, Any]], adapter: _Adapter) -> None:
    rows.clear()
    assert jobs.run_commit_status_job(_context())["skipped"] is True
    assert adapter.published == []


def test_a_provider_that_is_down_is_retried(rows: Dict[str, Dict[str, Any]], adapter: _Adapter) -> None:
    adapter.error = StatusPublishError("provider-unavailable", "GitHub answered 503", http_status=503, retryable=True)
    with pytest.raises(RuntimeError, match="retrying"):
        jobs.run_commit_status_job(_context(attempt=1))
    assert rows[STATUS]["outcome"] == "queued"  # the next attempt still finds it to send


def test_the_last_attempt_records_the_refusal(rows: Dict[str, Dict[str, Any]], adapter: _Adapter) -> None:
    adapter.error = StatusPublishError("provider-unavailable", "GitHub answered 503", http_status=503, retryable=True)
    result = jobs.run_commit_status_job(_context(attempt=jobs.PACT_COMMIT_STATUS.max_attempts))
    assert result["outcome"] == "failed"
    assert rows[STATUS]["reason_code"] == "provider-unavailable"
    assert rows[STATUS]["http_status"] == 503


def test_a_refusal_a_retry_cannot_fix_is_recorded_at_once(
    rows: Dict[str, Dict[str, Any]], adapter: _Adapter
) -> None:
    adapter.error = StatusPublishError("provider-forbidden", "Resource not accessible", http_status=403)
    result = jobs.run_commit_status_job(_context(attempt=1))
    assert result["outcome"] == "failed"
    assert len(adapter.published) == 1


def test_an_unexpected_failure_is_retried_then_recorded(
    monkeypatch: pytest.MonkeyPatch, rows: Dict[str, Dict[str, Any]], adapter: _Adapter
) -> None:
    def vault_down(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("vault down")

    monkeypatch.setattr("app.provider_check_store._repository_token", vault_down)
    with pytest.raises(RuntimeError, match="retrying"):
        jobs.run_commit_status_job(_context(attempt=1))
    assert rows[STATUS]["outcome"] == "queued"
    result = jobs.run_commit_status_job(_context(attempt=jobs.PACT_COMMIT_STATUS.max_attempts))
    assert result["outcome"] == "failed"
    assert rows[STATUS]["reason_code"] == jobs.CODE_SEND_ERROR


def test_a_cancelled_job_sends_nothing(rows: Dict[str, Dict[str, Any]], adapter: _Adapter) -> None:
    context = _context()
    context.request_cancel()
    assert jobs.run_commit_status_job(context) is None
    assert adapter.published == []


@pytest.mark.parametrize("missing", ["tenant_id", "status_id", "updated_at"])
def test_a_payload_without_its_ids_fails_for_good(missing: str) -> None:
    with pytest.raises(NonRetryableJobError):
        jobs.run_commit_status_job(_context(**{missing: None}))


def test_the_worker_runs_the_kind_on_a_bounded_thread() -> None:
    handler = default_registry().get("pact.commit_status")
    assert handler is not None
    assert handler.mode == "thread"
    assert handler.max_running == jobs.MAX_RUNNING
    assert handler.time_limit_seconds == jobs.TIME_LIMIT_SECONDS
    assert handler.kind.max_attempts > 1


# --- Retry ---------------------------------------------------------------------------------------


def test_a_retry_queues_the_send_instead_of_making_it(
    monkeypatch: pytest.MonkeyPatch, queue: InMemoryJobQueue, adapter: _Adapter
) -> None:
    class _Db:
        def _guarded_tx(self, _work: Any) -> Any:
            return {"row": _row()}

    record = store.retry_commit_status(_Db(), TENANT, STATUS, actor_id="u1")
    assert record.outcome == "queued"
    assert adapter.published == []
    claimed = queue.claim("w", [jobs.PACT_COMMIT_STATUS], limit=10, per_tenant=10)
    assert [job.job.payload["actor_id"] for job in claimed] == ["u1"]
