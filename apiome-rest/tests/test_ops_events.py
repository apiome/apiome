"""The operations timeline and the backup history (OPS-1.5, #8176)."""

import json
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from app.backup_status import collect_backup_history
from app.ops_events import add_note, list_events, record_deploy, record_event, record_threshold_crossing

_NOW = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)


class FakeDb:
    """An in-memory stand-in for ``apiome.ops_event`` that honours the dedup key."""

    def __init__(self):
        self.rows = []

    def execute_query(self, query, params=None):
        if "INSERT INTO apiome.ops_event" in query:
            occurred_at, kind, service, summary, version, dedup_key = params
            if dedup_key is not None and any(r["dedup_key"] == dedup_key for r in self.rows):
                return []
            row = {
                "id": f"id-{len(self.rows)}",
                "occurred_at": occurred_at or _NOW,
                "kind": kind,
                "service": service,
                "summary": summary,
                "version": version,
                "dedup_key": dedup_key,
                "note": None,
                "noted_at": None,
            }
            self.rows.append(row)
            return [{"id": row["id"]}]
        if "SELECT id, version FROM apiome.ops_event" in query:
            deploys = [r for r in self.rows if r["kind"] == "deploy" and r["service"] == params[0]]
            return [deploys[-1]] if deploys else []
        if "UPDATE apiome.ops_event" in query:
            text, _, event_id = params
            for row in self.rows:
                if row["id"] == event_id:
                    row["note"] = text or None
                    row["noted_at"] = _NOW if text else None
                    return [row]
            return []
        return sorted(self.rows, key=lambda r: r["occurred_at"], reverse=True)


def test_five_replicas_of_one_version_write_one_event():
    db = FakeDb()
    results = [record_deploy(db, "rest-api", "1.2.3") for _ in range(5)]
    assert results == [True, False, False, False, False]
    assert len(db.rows) == 1
    assert db.rows[0]["kind"] == "deploy"
    assert db.rows[0]["version"] == "1.2.3"


def test_a_new_version_is_a_new_event():
    db = FakeDb()
    record_deploy(db, "rest-api", "1.2.3")
    record_deploy(db, "rest-api", "1.2.4")
    record_deploy(db, "rest-worker", "1.2.4")
    assert len(db.rows) == 3


def test_a_rollback_to_an_earlier_version_is_recorded():
    db = FakeDb()
    assert record_deploy(db, "rest-api", "1.2.3") is True
    assert record_deploy(db, "rest-api", "1.2.4") is True
    assert record_deploy(db, "rest-api", "1.2.3") is True
    assert record_deploy(db, "rest-api", "1.2.3") is False
    assert [r["version"] for r in db.rows] == ["1.2.3", "1.2.4", "1.2.3"]


def test_replicas_racing_on_one_transition_write_one_event():
    db = FakeDb()
    record_deploy(db, "rest-api", "1.2.3")
    # Both replicas read the same latest event before either writes.
    real = db.execute_query
    stale = real("SELECT id, version FROM apiome.ops_event", ("rest-api",))
    reads = iter([stale, stale])

    def racing(query, params=None):
        if "SELECT id, version FROM apiome.ops_event" in query:
            return next(reads)
        return real(query, params)

    db.execute_query = racing
    assert [record_deploy(db, "rest-api", "1.2.4") for _ in range(2)] == [True, False]
    assert len(db.rows) == 2


def test_record_deploy_never_raises():
    class Broken:
        def execute_query(self, *_):
            raise RuntimeError("database down")

    assert record_deploy(Broken(), "rest-api", "1.0.0") is False
    assert record_deploy(FakeDb(), "", "1.0.0") is False


def test_record_event_refuses_an_unknown_kind_and_an_empty_summary():
    with pytest.raises(ValueError):
        record_event(FakeDb(), kind="alert", service="x", summary="s")
    with pytest.raises(ValueError):
        record_event(FakeDb(), kind="change", service="x", summary="   ")


def test_threshold_crossing_is_a_mark_recorded_once_per_minute():
    db = FakeDb()
    kwargs = dict(service="rest-api", metric="p95 latency", limit=2.0, value=2.5, crossed_at=_NOW)
    assert record_threshold_crossing(db, **kwargs) is True
    assert record_threshold_crossing(db, **kwargs) is False
    assert db.rows[0]["kind"] == "threshold"


def test_list_events_presents_json_and_refuses_an_unknown_kind():
    db = FakeDb()
    record_deploy(db, "rest-api", "1.2.3")
    events = list_events(db)
    assert events[0]["occurred_at"] == _NOW.isoformat()
    with pytest.raises(ValueError):
        list_events(db, kind="nope")


def test_add_note_sets_clears_and_reports_a_missing_event():
    db = FakeDb()
    record_deploy(db, "rest-api", "1.2.3")
    event_id = db.rows[0]["id"]
    assert add_note(db, event_id, "  rolled out after the fix  ")["note"] == "rolled out after the fix"
    assert add_note(db, event_id, "")["note"] is None
    assert add_note(db, "missing", "x") is None
    with pytest.raises(ValueError):
        add_note(db, event_id, "x" * 2001)


def test_the_note_route_needs_an_admin_session():
    from app.auth_provider_config_routes import require_super_admin

    with pytest.raises(HTTPException) as err:
        require_super_admin(admin_session=None, x_admin_session=None)
    assert err.value.status_code == 401


def _manifest(directory, backup_id, created_at, *, kind="full", size=1000, duration=None):
    payload = {
        "manifestVersion": 1,
        "id": backup_id,
        "kind": kind,
        "createdAt": created_at,
        "artifact": f"{backup_id}.dump",
        "sizeBytes": size,
        "sha256": "x",
        "encrypted": True,
        "tableCounts": {},
    }
    if duration is not None:
        payload["durationSeconds"] = duration
    (directory / f"{backup_id}.manifest.json").write_text(json.dumps(payload), encoding="utf-8")


def test_a_night_without_a_backup_is_missed(tmp_path):
    _manifest(tmp_path, "a", "2026-12-26T02:00:00Z", duration=90)
    _manifest(tmp_path, "b", "2026-12-27T02:00:00Z")
    # 28 is missing
    _manifest(tmp_path, "c", "2026-12-29T02:00:00Z")
    _manifest(tmp_path, "d", "2026-12-30T02:00:00Z", kind="tenant")  # not a full backup
    result = collect_backup_history(str(tmp_path), days=7, now=_NOW)
    assert result["status"] == "ok"
    assert result["missed_nights"] == ["2026-12-28", "2026-12-30"]
    assert [b["id"] for b in result["backups"]] == ["d", "c", "b", "a"]
    assert result["backups"][-1]["duration_seconds"] == 90
    assert result["backups"][-1]["size_bytes"] == 1000
    assert result["backups"][0]["duration_seconds"] is None


def test_today_and_the_time_before_the_first_backup_are_not_missed(tmp_path):
    _manifest(tmp_path, "a", "2026-12-30T02:00:00Z")
    result = collect_backup_history(str(tmp_path), days=30, now=_NOW)
    assert result["missed_nights"] == []


def test_last_practised_restore_is_the_newest_drill_record(tmp_path):
    _manifest(tmp_path, "a", "2026-12-30T02:00:00Z")
    for name, at, outcome in (("a", "2026-12-20T10:00:00Z", "pass"), ("b", "2026-12-29T10:00:00Z", "fail")):
        record = {"backupId": name, "practisedAt": at, "result": outcome}
        (tmp_path / f"{name}.drill.json").write_text(json.dumps(record), encoding="utf-8")
    result = collect_backup_history(str(tmp_path), now=_NOW)
    assert result["last_restore_drill"] == {
        "backup_id": "b",
        "practised_at": "2026-12-29T10:00:00+00:00",
        "result": "fail",
    }


def test_history_without_a_directory(tmp_path):
    assert collect_backup_history(None, now=_NOW)["status"] == "unconfigured"
    assert collect_backup_history(str(tmp_path / "gone"), now=_NOW)["status"] == "unavailable"
    assert collect_backup_history(str(tmp_path), now=_NOW)["last_restore_drill"] is None
