"""Retention that runs (RDB-18, #7787): the scheduled purges against migration V502.

DB-free: the scheduled jobs and the migration are read side by side, so a purge the worker calls
always exists with the arguments the worker passes; and the statement that closes an export webhook
delivery is checked to drop the signed body and the URL token.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Tuple
from unittest.mock import MagicMock

import pytest

from app import scheduled_jobs
from app.database import Database
from app.scheduled_jobs import RETENTION_LANE, SCHEDULED_JOBS

_SCRIPTS = Path(__file__).resolve().parents[2] / "apiome-db/scripts"
_MIGRATION = _SCRIPTS / "V502__retention_purges_7787.sql"
#: Later scripts that add a scheduled purge in the V502 shape (V506: quality history, #7923).
_LATER_PURGES = (_SCRIPTS / "V506__quality_snapshots_7923.sql",)

#: Retention jobs that are more than one batched function: the job table's own, and deleted tenants,
#: which are purged step by step (V514, #7782). Both are tested in tests/test_scheduled_jobs.py.
_NOT_A_PURGE_FUNCTION = ("retention_jobs", "retention_deleted_tenants")

_RUN = "11111111-1111-4111-8111-111111111111"


def _code() -> str:
    """V502 and the later purge scripts without ``--`` comments, whitespace collapsed, lower-cased."""
    text = "\n".join(path.read_text(encoding="utf-8") for path in (_MIGRATION, *_LATER_PURGES))
    lines = [line.split("--")[0] for line in text.splitlines()]
    return re.sub(r"\s+", " ", "\n".join(lines)).lower()


def _signature(code: str, function: str) -> List[str]:
    """The parameter names of ``function`` as V502 creates it."""
    match = re.search(rf"create or replace function {function}\((.*?)\) returns", code)
    assert match, f"V502 does not create {function}"
    return [part.split()[0] for part in match.group(1).split(",") if part.strip()]


class _RecordingDb:
    """Records each statement a purge handler runs; every purge reports nothing deleted."""

    def __init__(self) -> None:
        self.calls: List[Tuple[str, Any]] = []

    def execute_query(self, query: str, params: Any = None):
        self.calls.append((" ".join(query.split()), params))
        return [{"purged": 0}]


def _purge_calls() -> Dict[str, Tuple[str, Any]]:
    """Schedule name → the one statement its handler runs, for every purge job."""
    calls: Dict[str, Tuple[str, Any]] = {}
    for job in SCHEDULED_JOBS:
        if job.lane_name != RETENTION_LANE or job.name in _NOT_A_PURGE_FUNCTION:
            continue
        db = _RecordingDb()
        job.handler(db)
        assert len(db.calls) == 1, job.name
        calls[job.name] = db.calls[0]
    return calls


def test_every_purge_the_worker_calls_is_a_batched_v500_function():
    code = _code()
    calls = _purge_calls()
    assert len(calls) == 17 + 1  # V502's seventeen and V506's purge_quality_snapshots (#7923)
    for name, (query, params) in calls.items():
        match = re.fullmatch(r"SELECT apiome\.([a-z_]+)\((%s(?:, %s)*)\) AS purged", query)
        assert match, f"{name}: {query}"
        function, places = match.group(1), match.group(2).split(", ")
        signature = _signature(code, function)
        assert len(places) == len(params), name
        # The worker passes the leading arguments; p_now keeps its default (the database clock).
        expected = ["p_retention_days", "p_batch"] if len(params) == 2 else ["p_batch"]
        assert signature[: len(params)] == expected, f"{name}: {function}({', '.join(signature)})"
        assert all(isinstance(value, int) and value >= 1 for value in params), name


def test_no_purge_job_is_left_calling_an_unbatched_function():
    code = _code()
    for name, (query, _params) in _purge_calls().items():
        function = re.search(r"apiome\.([a-z_]+)\(", query).group(1)
        start = code.index(f"create or replace function {function}(")
        body = code[start : code.index("$$ language", start)]
        assert "limit greatest(p_batch, 1)" in body, name


@pytest.mark.parametrize("days", [-1, 0, -3650])
def test_a_negative_retention_never_reaches_the_database_and_the_function_clamps_too(days, monkeypatch):
    # #7787: four functions put their cutoff in the future on a negative argument.
    code = _code()
    for job in SCHEDULED_JOBS:
        if job.lane_name != RETENTION_LANE or job.name in _NOT_A_PURGE_FUNCTION:
            continue
        for setting in (
            "verification_evidence_retention_days",
            "verification_target_audit_retention_days",
            "payload_analysis_retention_days",
            "conversion_evidence_snapshot_retention_days",
            "preservation_claim_retention_days",
            "provider_verification_report_retention_days",
            "verification_schedule_run_retention_days",
            "security_probe_report_retention_days",
            "export_run_retention_days",
            "portal_magic_link_retention_days",
            "portal_reader_session_retention_days",
            "email_verification_token_retention_days",
            "quality_snapshot_retention_days",
        ):
            monkeypatch.setattr(scheduled_jobs.settings, setting, days)
        db = _RecordingDb()
        job.handler(db)
        query, params = db.calls[0]
        if len(params) == 2:
            assert params[0] == 1, job.name
            function = re.search(r"apiome\.([a-z_]+)\(", query).group(1)
            start = code.index(f"create or replace function {function}(")
            assert "greatest(p_retention_days, 1)" in code[start : code.index("$$ language", start)], job.name


def test_the_retired_signup_tables_are_dropped_and_nothing_in_the_api_reads_them():
    code = _code()
    assert "drop table if exists apiome.signup;" in code
    assert "drop table if exists apiome.legacy_signup_invitation;" in code
    retired = re.compile(r"(FROM|JOIN|INTO|UPDATE)\s+apiome\.(signup|legacy_signup_invitation)\b", re.IGNORECASE)
    source = Path(__file__).resolve().parents[1] / "src/app"
    users = [path.name for path in source.rglob("*.py") if retired.search(path.read_text(encoding="utf-8"))]
    assert users == []


# ── Closing an export webhook delivery ──────────────────────────────────────────────────────


class _Cursor:
    """A cursor that records what it executes and returns one row."""

    def __init__(self, log: List[Tuple[str, Any]]) -> None:
        self._log = log

    def __enter__(self) -> "_Cursor":
        return self

    def __exit__(self, *_exc: Any) -> None:
        return None

    def execute(self, query: str, params: Any = None) -> None:
        self._log.append((" ".join(query.split()), params))

    def fetchone(self) -> Dict[str, Any]:
        return {"id": _RUN, "status": "delivered"}


def _record(status: str) -> Tuple[str, Any]:
    """Run ``record_export_webhook_delivery_attempt`` with ``status`` and return its statement."""
    log: List[Tuple[str, Any]] = []
    connection = MagicMock()
    connection.cursor.side_effect = lambda *a, **k: _Cursor(log)
    database = Database.__new__(Database)
    database.connect = MagicMock(return_value=connection)
    row = database.record_export_webhook_delivery_attempt(_RUN, attempt={"attempt": 1}, status=status)
    assert row == {"id": _RUN, "status": "delivered"}
    connection.commit.assert_called_once()
    assert len(log) == 1
    return log[0]


def test_closing_a_webhook_delivery_drops_its_body_and_url_token():
    query, params = _record("delivered")
    assert "payload = CASE WHEN %s IN ('delivered', 'failed') THEN NULL ELSE payload END" in query
    assert (
        "target_url = CASE WHEN %s IN ('delivered', 'failed') "
        "THEN apiome.export_webhook_scrubbed_url(target_url) ELSE target_url END"
    ) in query
    # One placeholder per value, in order: the status drives finished_at, the body and the URL.
    assert query.count("%s") == len(params) == 10
    assert params[0] == "delivered" and params[6:9] == ("delivered", "delivered", "delivered")
    assert params[9] == _RUN


@pytest.mark.parametrize("status", ["retrying", "failed"])
def test_the_status_alone_decides_whether_a_run_is_scrubbed(status):
    _query, params = _record(status)
    # A retrying run keeps its body (the CASE falls through); a failed one is closed like a delivered one.
    assert params[6:9] == (status, status, status)


def test_the_scrub_function_the_statement_calls_exists_in_v500():
    code = _code()
    assert "create or replace function export_webhook_scrubbed_url(p_url text) returns text" in code
    assert "alter table export_webhook_delivery_runs alter column payload drop not null;" in code
    # A claim reads only runs that can still be sent, so it never meets a cleared body.
    source = (Path(__file__).resolve().parents[1] / "src/app/database.py").read_text(encoding="utf-8")
    start = source.index("def claim_due_export_webhook_deliveries")
    claim = source[start : source.index("def list_export_webhook_delivery_runs")]
    assert "WHERE status = 'delivering'" in claim and "WHERE status IN ('pending', 'retrying')" in claim
