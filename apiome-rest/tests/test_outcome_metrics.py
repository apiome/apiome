"""Which client sent a request, and how imports and webhook deliveries ended (OPS-1.12, #8185)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from app import outcome_metrics
from app.outcome_metrics import CLIENTS, OTHER, ClosedCounter, client_label, count_webhook_delivery, import_outcome

_JWT = "Bearer eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl"
_KEY = "sk_devseed"
_RUN = "00000000-0000-4000-8000-0000000000aa"


@pytest.fixture(autouse=True)
def _fresh_counts():
    """Each test starts, and leaves, every counter at zero."""
    counters = (outcome_metrics.imports, outcome_metrics.webhook_deliveries, outcome_metrics.job_leases_expired)
    for counter in counters:
        counter.reset()
    yield
    for counter in counters:
        counter.reset()


def _scope(path: str = "/v1/projects/acme-corp", **headers: str) -> Dict[str, Any]:
    """An ASGI scope; header names are given with ``_`` for ``-``."""
    return {
        "type": "http",
        "path": path,
        "headers": [(name.replace("_", "-").encode(), value.encode()) for name, value in headers.items()],
    }


@pytest.mark.parametrize(
    "headers, client",
    [
        ({"authorization": _JWT}, "web"),
        ({"authorization": _JWT, "user_agent": "node"}, "web"),
        ({"x_api_key": _KEY}, "api_key"),
        ({"authorization": f"Bearer {_KEY}"}, "api_key"),
        ({"authorization": f"bearer {_KEY}"}, "api_key"),
        ({"authorization": "Basic dXNlcjpza19kZXZzZWVk"}, "api_key"),
        ({"x_api_key": _KEY, "user_agent": "apiome-cli/0.207.0"}, "cli"),
        ({"authorization": _JWT, "user_agent": "apiome-cli/0.207.0"}, "cli"),
        ({"x_api_key": _KEY, "user_agent": "apiome-cli/0.207.0 (ci)"}, "ci"),
        ({}, "other"),
        ({"user_agent": "curl/8.0"}, "other"),
        ({"authorization": "Bearer"}, "other"),
        ({"authorization": "Digest abc"}, "other"),
        # Only the command line's own name counts, where it puts it.
        ({"x_api_key": _KEY, "user_agent": "evil apiome-cli/1 (ci)"}, "api_key"),
    ],
)
def test_a_request_is_told_by_what_it_carries(headers, client):
    assert client_label(_scope(**headers)) == client
    assert client in CLIENTS


def test_a_call_between_the_services_is_no_client():
    assert client_label(_scope("/v1/internal/metrics", authorization=_JWT)) == OTHER


def test_a_scope_without_path_or_headers_is_other():
    assert client_label({}) == OTHER


def test_a_closed_counter_keeps_its_set_and_folds_the_rest():
    counter = ClosedCounter(("a", "b"))
    assert counter.counts() == {"a": 0, "b": 0, OTHER: 0}
    counter.add("a", 2)
    counter.add("nobody knows this one")
    counter.add(None)
    counter.add("b", 0)
    assert counter.counts() == {"a": 2, "b": 0, OTHER: 2}


def _status(state: str, warnings: Optional[List[str]] = None, levels: Optional[List[str]] = None) -> Any:
    return SimpleNamespace(
        state=state, warnings=warnings or [], events=[SimpleNamespace(level=level) for level in levels or []]
    )


@pytest.mark.parametrize(
    "status, outcome",
    [
        (_status("completed", levels=["info"]), "imported"),
        (_status("pending-approval"), "imported"),
        (_status("completed", warnings=["No servers."]), "imported_with_warnings"),
        (_status("completed", levels=["info", "warn"]), "imported_with_warnings"),
        (_status("failed", warnings=["No servers."]), "failed"),
        (_status("canceled"), None),
    ],
)
def test_how_an_import_ended(status, outcome):
    assert import_outcome(status) == outcome


@pytest.mark.parametrize(
    "status, outcome",
    [
        ("delivered", "delivered"),
        ("retrying", "retried"),
        ("dead_letter", "gave_up"),
        ("failed", "gave_up"),
        ("made-up", OTHER),
    ],
)
def test_a_deliverys_status_is_its_outcome(status, outcome):
    count_webhook_delivery(status)
    assert {name for name, count in outcome_metrics.webhook_deliveries.counts().items() if count} == {outcome}


# ── Where they are counted ──────────────────────────────────────────────────────────────────────


class _Cursor:
    """A cursor that answers every query with the same rows."""

    def __init__(self, rows: List[Dict[str, Any]]) -> None:
        self._rows = rows

    def __enter__(self) -> "_Cursor":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def execute(self, *_args: object) -> None:
        return None

    def fetchone(self) -> Optional[Dict[str, Any]]:
        return self._rows[0] if self._rows else None


class _Connection:
    """A connection whose commit can fail."""

    def __init__(self, rows: List[Dict[str, Any]], broken: bool = False) -> None:
        self._rows = rows
        self._broken = broken

    def cursor(self, *_args: object, **_kwargs: object) -> _Cursor:
        return _Cursor(self._rows)

    def commit(self) -> None:
        if self._broken:
            raise RuntimeError("commit failed")

    def rollback(self) -> None:
        return None


def _database(monkeypatch, rows: List[Dict[str, Any]], broken: bool = False) -> Any:
    from app.database import Database

    database = Database.__new__(Database)
    connection = _Connection(rows, broken)
    monkeypatch.setattr(Database, "connect", lambda self: connection)
    return database


def test_deliveries_taken_back_are_retried_or_given_up(monkeypatch):
    database = _database(monkeypatch, [{"n": 5, "gave_up": 2}])
    assert database.reclaim_stale_push_webhook_deliveries(lease_seconds=60, max_attempts=4, limit=10, error="lost") == 5
    assert outcome_metrics.webhook_deliveries.counts() == {"delivered": 0, "retried": 3, "gave_up": 2, OTHER: 0}


def test_a_delivery_that_was_not_saved_is_not_counted(monkeypatch):
    database = _database(monkeypatch, [{"n": 5, "gave_up": 2}], broken=True)
    with pytest.raises(RuntimeError):
        database.reclaim_stale_push_webhook_deliveries(lease_seconds=60, max_attempts=4, limit=10, error="lost")
    assert set(outcome_metrics.webhook_deliveries.counts().values()) == {0}


@pytest.mark.parametrize("rows, counted", [([{"id": _RUN}], 1), ([], 0)])
def test_an_export_delivery_is_counted_when_its_run_is_there(monkeypatch, rows, counted):
    database = _database(monkeypatch, rows)
    database.record_export_webhook_delivery_attempt(_RUN, attempt={"ok": True}, status="delivered")
    assert outcome_metrics.webhook_deliveries.counts()["delivered"] == counted


def test_jobs_taken_back_are_counted_by_kind(monkeypatch):
    from app.job_queue_pg import PostgresJobQueue

    queue = PostgresJobQueue.__new__(PostgresJobQueue)
    rows = [{"kind": "export.run"}, {"kind": "export.run"}, {"kind": "catalog.scan"}]
    monkeypatch.setattr(PostgresJobQueue, "_run", lambda self, *a, **k: rows)
    assert queue.recover_expired_leases(limit=10) == 3
    assert outcome_metrics.job_leases_expired.counts() == {"export.run": 2, "catalog.scan": 1}


def test_a_delivery_that_ended_is_counted(monkeypatch):
    database = _database(monkeypatch, [])
    for status in ("delivered", "retrying", "dead_letter"):
        database.finalize_push_webhook_delivery_attempt(
            "event-1", attempt_number=1, http_status=200, response_body_preview=None, error_message=None,
            latency_ms=5, new_status=status, new_attempt_count=1, next_retry_at=None, last_error=None,
        )
    assert outcome_metrics.webhook_deliveries.counts() == {"delivered": 1, "retried": 1, "gave_up": 1, OTHER: 0}


def test_an_import_that_ended_is_counted(monkeypatch):
    from app import spec_import_engine

    record = SimpleNamespace(status=_status("completed", warnings=["No servers."]), started_monotonic=None)
    monkeypatch.setitem(spec_import_engine._jobs, "job-1", record)
    spec_import_engine._record_terminal_import_metrics("job-1", {"metadata": {"source_kind": "openapi"}})
    assert outcome_metrics.imports.counts()["imported_with_warnings"] == 1
