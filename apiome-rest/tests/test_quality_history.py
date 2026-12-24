"""Quality history on the server (QOT-1.1, #7923).

Covers, DB-free:

* coverage of a scored OpenAPI run (rules applicable / ran / skipped / errored, object shares),
  and that an errored rule marks the snapshot incomplete without raising the score;
* the snapshot columns derived from a persisted report;
* every scoring path writes a snapshot with its own source (import, repository, edit, publish —
  conversion, canonical import and the publish pre-check are pinned in their own test files);
* ``Database.record_quality_snapshot`` / ``set_version_quality_score`` statements;
* the read routes (project timeline, workspace roll-up, as-of) and the import capture route.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import lint_jobs, quality_history_routes, version_quality_capture
from app.auth import validate_authentication
from app.custom_rule_dsl import parse_style_guide_yaml
from app.database import Database
from app.job_handlers import NonRetryableJobError
from app.job_submit import job_queue
from app.keyset_pagination import encode_key_cursor, encode_time_id_cursor
from app.main import app
from app.quality_snapshots import (
    SNAPSHOT_SOURCES,
    SOURCE_EDIT,
    SOURCE_IMPORT,
    SOURCE_PUBLISH,
    SOURCE_REPOSITORY,
    normalize_source,
    openapi_lint_coverage,
    snapshot_fields_from_report,
    snapshot_out,
)
from app.schema_lint import assemble_lint_result, lint_openapi_spec
from app.style_guide_engine import builtin_fallback_guide

TENANT = "11111111-1111-4111-8111-111111111111"
PROJECT = "22222222-2222-4222-8222-222222222222"
VERSION = "33333333-3333-4333-8333-333333333333"
ALICE = "44444444-4444-4444-8444-444444444444"
SNAP = "55555555-5555-4555-8555-555555555555"
GUIDE = "66666666-6666-4666-8666-666666666666"

SPEC: Dict[str, Any] = {
    "openapi": "3.1.0",
    "info": {"title": "Pets", "version": "1.0.0"},
    "paths": {
        "/pets": {
            "parameters": [{"name": "trace", "in": "header"}],
            "get": {"summary": "List pets", "parameters": [{"name": "limit", "in": "query"}]},
            "post": {"summary": "Add a pet"},
        }
    },
    "components": {
        "schemas": {"Pet": {"type": "object"}, "Owner": {"type": "object"}},
        "parameters": {"Page": {"name": "page", "in": "query"}},
    },
}


# ── Sources ──────────────────────────────────────────────────────────────────────────────────


def test_the_sources_are_the_ticket_s_six_and_the_backfill():
    assert SNAPSHOT_SOURCES == {"import", "edit", "publish", "scheduled", "ci", "repository", "backfill"}


@pytest.mark.parametrize(
    "given, expected",
    [("import", "import"), ("Repository", "repository"), (" ci ", "ci"), ("bogus", "edit"), (None, "edit")],
)
def test_an_unknown_source_is_recorded_as_an_edit(given, expected):
    assert normalize_source(given) == expected


# ── Coverage ─────────────────────────────────────────────────────────────────────────────────


def test_coverage_counts_rules_and_the_objects_they_examined():
    guide = builtin_fallback_guide()
    result = lint_openapi_spec(SPEC)
    coverage = openapi_lint_coverage(result, SPEC, guide)
    rules = coverage["rules"]
    assert rules["errored"] == 0
    assert rules["ran"] == rules["applicable"] > 0
    assert coverage["complete"] is True
    objects = coverage["objects"]
    assert objects["operations"] == {"total": 2, "examined": 2, "share": 1.0}
    assert objects["schemas"] == {"total": 2, "examined": 2, "share": 1.0}
    # Path-level, operation-level and shared parameters: no built-in rule reads them.
    assert objects["parameters"] == {"total": 3, "examined": 0, "share": 0.0}


def test_a_disabled_rule_is_skipped_and_an_object_kind_nobody_reads_is_not_examined():
    guide = builtin_fallback_guide()
    severities = {k: v for k, v in guide.rule_severities.items() if k != "documentation.operation-missing-summary"}
    narrowed = MagicMock(rule_severities=severities, custom_rules=guide.custom_rules, custom_rule_errors={})
    coverage = openapi_lint_coverage(lint_openapi_spec(SPEC), SPEC, narrowed)
    full = openapi_lint_coverage(lint_openapi_spec(SPEC), SPEC, guide)
    assert coverage["rules"]["skipped"] == full["rules"]["skipped"] + 1
    assert coverage["rules"]["applicable"] == full["rules"]["applicable"] - 1
    assert coverage["objects"]["operations"]["examined"] == 0


def test_an_errored_rule_lowers_coverage_and_marks_the_run_incomplete_never_the_score():
    clean = assemble_lint_result([])
    errored = assemble_lint_result([], rule_errors={"house.pagination": "regex timed out"})
    # The score and fingerprint do not move: the aborted rule found nothing.
    assert errored.score == clean.score
    assert errored.report_fingerprint == clean.report_fingerprint
    assert errored.report_dict()["rule_errors"] == {"house.pagination": "regex timed out"}
    assert "rule_errors" not in clean.report_dict()

    guide = builtin_fallback_guide()
    coverage = openapi_lint_coverage(errored, SPEC, guide)
    assert coverage["rules"]["errored"] == 1
    assert coverage["errored_rules"] == ["house.pagination"]
    assert coverage["complete"] is False


def test_a_custom_rule_counts_as_applicable_and_its_given_path_marks_what_it_examines():
    custom = parse_style_guide_yaml(
        "rules:\n"
        "  params-described:\n"
        "    description: Parameters are described.\n"
        "    given: $.paths[*][*].parameters[*]\n"
        "    then:\n"
        "      field: description\n"
        "      function: truthy\n"
    )
    guide = builtin_fallback_guide()
    with_custom = MagicMock(rule_severities=guide.rule_severities, custom_rules=custom, custom_rule_errors={})
    coverage = openapi_lint_coverage(lint_openapi_spec(SPEC), SPEC, with_custom)
    base = openapi_lint_coverage(lint_openapi_spec(SPEC), SPEC, guide)
    assert coverage["rules"]["applicable"] == base["rules"]["applicable"] + 1
    assert coverage["objects"]["parameters"]["examined"] == 3


def test_the_style_guide_carries_a_custom_rule_error_onto_the_result():
    guide = builtin_fallback_guide()
    evaluation = MagicMock(findings=(), rule_errors={"house.slow": "aborted"})
    custom = MagicMock(rules=[MagicMock()])
    patched = guide.__class__(**{**guide.__dict__, "custom_rules": custom})
    with patch("app.style_guide_engine.evaluate_custom_rules", return_value=evaluation):
        result = patched.apply(lint_openapi_spec(SPEC), document=SPEC)
    assert result.rule_errors == {"house.slow": "aborted"}


def test_the_persisted_report_carries_its_coverage():
    guide = builtin_fallback_guide()
    report = version_quality_capture.persistable_lint_report(lint_openapi_spec(SPEC), SPEC, guide=guide)
    assert report["coverage"]["complete"] is True
    assert report["coverage"]["objects"]["operations"]["total"] == 2


# ── Snapshot fields ──────────────────────────────────────────────────────────────────────────


def test_snapshot_fields_come_from_the_persisted_report():
    fields = snapshot_fields_from_report(
        {
            "categories": [{"name": "naming", "score": 90}, {"name": "bad"}, "junk"],
            "severity_counts": {"error": 1, "warning": 2.0, "info": "x"},
            "rule_hits": {"naming.property-name": 3},
            "source_fingerprint": "sha256:abc",
            "guide_id": GUIDE,
            "coverage": {"rules": {"errored": 0}, "complete": True},
        }
    )
    assert fields == {
        "axis_scores": {"naming": 90},
        "severity_counts": {"error": 1, "warning": 2},
        "rule_counts": {"naming.property-name": 3},
        "source_fingerprint": "sha256:abc",
        "style_guide_id": GUIDE,
        "coverage": {"rules": {"errored": 0}, "complete": True},
        "incomplete": False,
    }


def test_a_report_without_coverage_or_a_guide_id_records_none_and_errors_flag_incomplete():
    fields = snapshot_fields_from_report({"guide_id": "not-a-uuid", "rule_errors": {"r": "x"}})
    assert fields["coverage"] is None
    assert fields["style_guide_id"] is None
    assert fields["incomplete"] is True
    assert snapshot_fields_from_report(None)["axis_scores"] == {}


# ── Every scoring path writes a snapshot with its source ────────────────────────────────────


def _fake_db_for_capture() -> MagicMock:
    fake = MagicMock()
    fake.get_version_by_id.return_value = {"id": VERSION, "project_id": PROJECT}
    fake.set_version_quality_score.return_value = True
    return fake


@pytest.mark.parametrize("source", [SOURCE_IMPORT, SOURCE_REPOSITORY, SOURCE_EDIT])
def test_capture_version_quality_score_records_its_source_and_actor(source):
    fake = _fake_db_for_capture()
    with patch("app.database.db", fake), patch(
        "app.compatibility_engine.openapi_for_revision", return_value=SPEC
    ), patch("app.openapi_validation_evidence.capture_openapi_external_validation_evidence_sync"):
        stored = version_quality_capture.capture_version_quality_score(
            "acme", TENANT, VERSION, source=source, actor_id=ALICE
        )
    assert stored is True
    kwargs = fake.set_version_quality_score.call_args.kwargs
    assert kwargs["source"] == source
    assert kwargs["actor_id"] == ALICE
    assert "coverage" in kwargs["quality_report"]


def test_capture_defaults_to_an_import_and_reports_a_missing_version():
    fake = _fake_db_for_capture()
    with patch("app.database.db", fake), patch(
        "app.compatibility_engine.openapi_for_revision", return_value=SPEC
    ), patch("app.openapi_validation_evidence.capture_openapi_external_validation_evidence_sync"):
        version_quality_capture.capture_version_quality_score("acme", TENANT, VERSION)
    assert fake.set_version_quality_score.call_args.kwargs["source"] == SOURCE_IMPORT
    fake.get_version_by_id.return_value = None
    with patch("app.database.db", fake):
        assert version_quality_capture.capture_version_quality_score("acme", TENANT, VERSION) is False


@pytest.mark.parametrize("source", [SOURCE_EDIT, SOURCE_PUBLISH])
def test_persist_version_lint_report_forwards_its_source(source):
    fake = _fake_db_for_capture()
    with patch("app.database.db", fake):
        assert version_quality_capture.persist_version_lint_report(
            VERSION, TENANT, lint_openapi_spec(SPEC), SPEC, source=source, actor_id=ALICE
        )
    kwargs = fake.set_version_quality_score.call_args.kwargs
    assert (kwargs["source"], kwargs["actor_id"]) == (source, ALICE)


def test_persist_version_lint_report_is_an_edit_by_default():
    fake = _fake_db_for_capture()
    with patch("app.database.db", fake):
        version_quality_capture.persist_version_lint_report(VERSION, TENANT, lint_openapi_spec(SPEC), SPEC)
    assert fake.set_version_quality_score.call_args.kwargs["source"] == SOURCE_EDIT


def test_a_canonical_relint_on_open_is_an_edit():
    from app import lint_report_engine

    fake = _fake_db_for_capture()
    with patch.object(lint_report_engine, "db", fake):
        lint_report_engine._persist_canonical_report({"id": VERSION}, TENANT, {"score": 80, "grade": "B"})
    assert fake.set_version_quality_score.call_args.kwargs["source"] == SOURCE_EDIT


def test_a_finished_spec_import_captures_as_an_import_by_its_user():
    import inspect

    from app import spec_import_engine

    source = inspect.getsource(spec_import_engine)
    start = source.index("_capture_version_quality_score,\n")
    call = source[start : source.index(")", source.index("actor_id=", start))]
    assert "source=SOURCE_IMPORT" in call
    assert 'payload.get("user_id"' in call


# ── Database statements ──────────────────────────────────────────────────────────────────────


def _database(rows: Optional[List[Dict[str, Any]]] = None) -> Tuple[Database, List[Tuple[str, Any]]]:
    calls: List[Tuple[str, Any]] = []
    database = Database.__new__(Database)

    def execute_query(query: str, params: Any = None) -> List[Dict[str, Any]]:
        calls.append((query, params))
        return list(rows if rows is not None else [{"id": SNAP}])

    database.execute_query = execute_query  # type: ignore[method-assign]
    return database, calls


def test_record_quality_snapshot_writes_the_derived_columns_once_per_change():
    database, calls = _database()
    snap = database.record_quality_snapshot(
        tenant_id=TENANT,
        project_id=PROJECT,
        version_id=VERSION,
        score=140,
        grade="z",
        report_fingerprint="fp1",
        quality_report={"guide_id": GUIDE, "rule_errors": {"r": "x"}},
        source="Repository",
        actor_id=ALICE,
    )
    assert snap == SNAP
    query, params = calls[0]
    assert "INSERT INTO apiome.quality_snapshot" in query
    assert "WHERE NOT EXISTS" in query and "newest.source = %s" in query
    assert "apiome.style_guide_policy_versions" in query
    assert params[:7] == (TENANT, PROJECT, VERSION, "repository", ALICE, 100, "A")
    assert params[-3:] == (VERSION, "repository", "fp1")
    assert params[-4] is True  # incomplete: a rule errored


def test_record_quality_snapshot_refuses_ids_that_are_not_uuids():
    database, calls = _database()
    assert (
        database.record_quality_snapshot(
            tenant_id=TENANT, project_id="nope", version_id=VERSION, score=1, grade="F",
            report_fingerprint=None, quality_report=None, source="edit",
        )
        is None
    )
    assert calls == []


def test_storing_a_score_also_records_a_snapshot_and_a_failed_snapshot_never_breaks_it():
    database = Database.__new__(Database)
    database.execute_query = MagicMock(return_value=[{"id": VERSION, "project_id": PROJECT}])  # type: ignore[method-assign]
    database.record_quality_snapshot = MagicMock(side_effect=RuntimeError("down"))  # type: ignore[method-assign]
    assert database.set_version_quality_score(VERSION, TENANT, 80, "B", None, source="publish", actor_id=ALICE)
    kwargs = database.record_quality_snapshot.call_args.kwargs
    assert (kwargs["source"], kwargs["actor_id"], kwargs["project_id"]) == ("publish", ALICE, PROJECT)


def test_no_snapshot_when_the_version_was_not_updated():
    database = Database.__new__(Database)
    database.execute_query = MagicMock(return_value=[])  # type: ignore[method-assign]
    database.record_quality_snapshot = MagicMock()  # type: ignore[method-assign]
    assert not database.set_version_quality_score(VERSION, TENANT, 80, "B")
    database.record_quality_snapshot.assert_not_called()


def test_timeline_reads_are_tenant_scoped_keyset_pages():
    database, calls = _database(rows=[])
    when = datetime(2026, 12, 1, tzinfo=timezone.utc)
    database.list_project_quality_snapshots(TENANT, PROJECT, limit=51, cursor=(when, SNAP), since=when)
    query, params = calls[0]
    assert "s.project_id = %s::uuid AND s.tenant_id = %s::uuid" in query
    assert "ORDER BY s.taken_at DESC, s.id DESC" in query
    assert params[:3] == (PROJECT, TENANT, when) and params[-1] == 51
    database.list_tenant_quality_snapshots(TENANT, limit=999)
    assert calls[1][1][-1] == 201  # bounded
    assert database.list_tenant_quality_snapshots("nope", limit=5) == []


def test_as_of_reads_each_project_s_newest_snapshot_by_then():
    database, calls = _database(rows=[])
    when = datetime(2026, 12, 1, tzinfo=timezone.utc)
    database.list_quality_as_of(TENANT, when, limit=3, after_project_id=PROJECT)
    query, params = calls[0]
    assert "q.taken_at <= %s" in query and "p.id > %s::uuid" in query
    assert params == (when, TENANT, PROJECT, 3)


def test_history_reads_leave_out_soft_deleted_projects_and_versions():
    database, calls = _database(rows=[])
    when = datetime(2026, 12, 1, tzinfo=timezone.utc)
    database.list_project_quality_snapshots(TENANT, PROJECT, limit=5)
    database.list_tenant_quality_snapshots(TENANT, limit=5)
    database.get_latest_version_quality_snapshot(TENANT, VERSION)
    for query, _ in calls:
        assert "v.deleted_at IS NULL" in query
        assert "p.deleted_at IS NULL" in query
    database.list_quality_as_of(TENANT, when, limit=3)
    query = calls[-1][0]
    # A deleted version's snapshot is skipped inside the lateral, so the project keeps its
    # newest live one rather than vanishing from the as-of view.
    assert "qv.deleted_at IS NULL" in query and "p.deleted_at IS NULL" in query


# ── Routes ───────────────────────────────────────────────────────────────────────────────────

client = TestClient(app)


def _row(**overrides: Any) -> Dict[str, Any]:
    row = {
        "id": SNAP,
        "project_id": PROJECT,
        "version_id": VERSION,
        "version_label": "1.0.0",
        "taken_at": datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc),
        "source": "import",
        "actor_id": ALICE,
        "score": 82,
        "grade": "B",
        "axis_scores": {"naming": 90},
        "severity_counts": {"warning": 2},
        "rule_counts": {"naming.property-name": 2},
        "report_fingerprint": "fp",
        "style_guide_id": None,
        "style_guide_revision_id": None,
        "policy_version_id": None,
        "rules_versions_known": True,
        "coverage": {"rules": {"applicable": 10, "ran": 10, "skipped": 1, "errored": 0}, "complete": True},
        "incomplete": False,
    }
    row.update(overrides)
    return row


@pytest.fixture
def fake_db(monkeypatch):
    fake = MagicMock()
    monkeypatch.setattr(quality_history_routes, "db", fake)
    monkeypatch.setattr(quality_history_routes, "enforce_permission", lambda *a, **k: ALICE)
    monkeypatch.setattr(quality_history_routes, "resolve_project", lambda t, ref: {"id": PROJECT})
    monkeypatch.setattr(quality_history_routes, "resolve_version", lambda t, p, ref: {"id": VERSION})
    app.dependency_overrides[validate_authentication] = lambda: {
        "tenant_id": TENANT, "auth_method": "jwt", "user_id": ALICE,
    }
    yield fake
    app.dependency_overrides.pop(validate_authentication, None)


def test_two_users_read_the_same_project_history(fake_db):
    fake_db.list_project_quality_snapshots.return_value = [_row(), _row(id=PROJECT)]
    first = client.get("/v1/tenants/acme/projects/pets/quality/history?limit=1")
    app.dependency_overrides[validate_authentication] = lambda: {
        "tenant_id": TENANT, "auth_method": "jwt", "user_id": "77777777-7777-4777-8777-777777777777",
    }
    second = client.get("/v1/tenants/acme/projects/pets/quality/history?limit=1")
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    body = first.json()
    assert body["has_more"] is True and body["next_cursor"]
    item = body["items"][0]
    assert (item["score"], item["grade"], item["source"], item["version_label"]) == (82, "B", "import", "1.0.0")
    assert item["coverage"]["rules"]["applicable"] == 10
    assert fake_db.list_project_quality_snapshots.call_args.kwargs["limit"] == 2


def test_the_cursor_and_window_reach_the_read_and_bad_ones_are_refused(fake_db):
    fake_db.list_project_quality_snapshots.return_value = []
    cursor = encode_time_id_cursor("2026-12-20T12:00:00+00:00", SNAP)
    ok = client.get(
        "/v1/tenants/acme/projects/pets/quality/history",
        params={"cursor": cursor, "since": "2026-12-01", "until": "2026-12-31T00:00:00Z"},
    )
    assert ok.status_code == 200
    kwargs = fake_db.list_project_quality_snapshots.call_args.kwargs
    assert kwargs["cursor"][1] == SNAP
    assert kwargs["since"] == datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert client.get("/v1/tenants/acme/projects/pets/quality/history?cursor=%%%").status_code == 400
    assert client.get("/v1/tenants/acme/projects/pets/quality/history?since=yesterday").status_code == 400
    assert client.get("/v1/tenants/acme/projects/pets/quality/history?limit=500").status_code == 422


def test_an_unknown_project_is_a_404(fake_db, monkeypatch):
    from app.comments import CommentValidationError

    def missing(tenant_id, ref):
        raise CommentValidationError("comment-project-not-found", "no project")

    monkeypatch.setattr(quality_history_routes, "resolve_project", missing)
    assert client.get("/v1/tenants/acme/projects/nope/quality/history").status_code == 404


def test_a_caller_without_projects_view_is_refused(fake_db, monkeypatch):
    def deny(*args, **kwargs):
        raise HTTPException(status_code=403, detail="no")

    monkeypatch.setattr(quality_history_routes, "enforce_permission", deny)
    assert client.get("/v1/tenants/acme/quality/history").status_code == 403
    fake_db.list_tenant_quality_snapshots.assert_not_called()


def test_the_workspace_roll_up_and_as_of(fake_db):
    fake_db.list_tenant_quality_snapshots.return_value = [
        _row(source="backfill", rules_versions_known=False, coverage=None)
    ]
    roll_up = client.get("/v1/tenants/acme/quality/history").json()
    assert roll_up["has_more"] is False and roll_up["next_cursor"] is None
    assert roll_up["items"][0]["rules_versions_known"] is False
    assert roll_up["items"][0]["coverage"] is None

    fake_db.list_quality_as_of.return_value = [_row(), _row(project_id=SNAP)]
    page = client.get("/v1/tenants/acme/quality/as-of", params={"at": "2026-12-21", "limit": 1}).json()
    assert len(page["items"]) == 1 and page["has_more"] is True
    assert page["next_cursor"] == encode_key_cursor([PROJECT])
    client.get("/v1/tenants/acme/quality/as-of", params={"cursor": page["next_cursor"], "project": "pets"})
    kwargs = fake_db.list_quality_as_of.call_args.kwargs
    assert (kwargs["after_project_id"], kwargs["project_id"]) == (PROJECT, PROJECT)
    assert client.get("/v1/tenants/acme/quality/as-of?cursor=bad").status_code == 400


CAPTURE_URL = "/v1/tenants/acme/projects/pets/versions/1.0.0/quality/snapshots"


@pytest.mark.parametrize("source", ["import", "repository"])
def test_an_import_captures_its_score_on_the_server(fake_db, monkeypatch, source):
    capture = MagicMock(return_value=True)
    monkeypatch.setattr(version_quality_capture, "capture_version_quality_score", capture)
    fake_db.get_latest_version_quality_snapshot.return_value = _row(source=source)
    response = client.post(CAPTURE_URL, json={"source": source})
    assert response.status_code == 201
    assert response.json()["source"] == source
    args, kwargs = capture.call_args
    assert args == ("acme", TENANT, VERSION)
    assert kwargs == {"source": source, "actor_id": ALICE}


def test_the_capture_refuses_other_sources_and_reports_an_unscorable_version(fake_db, monkeypatch):
    monkeypatch.setattr(version_quality_capture, "capture_version_quality_score", MagicMock(return_value=False))
    assert client.post(CAPTURE_URL, json={"source": "ci"}).status_code == 422
    assert client.post(CAPTURE_URL, json={}).status_code == 422  # could not be scored


def test_the_capture_leaves_the_scoring_to_a_worker(fake_db, monkeypatch):
    """The request submits a ``lint.capture`` job and answers 202 while it is not finished."""
    capture = MagicMock(return_value=True)
    monkeypatch.setattr(version_quality_capture, "capture_version_quality_score", capture)
    monkeypatch.setattr(lint_jobs, "_run_inline", False)
    response = client.post(CAPTURE_URL, json={"source": "repository"})
    assert response.status_code == 202
    capture.assert_not_called()
    body = response.json()
    assert body["state"] == "queued" and body["version_record_id"] == VERSION
    assert response.headers["Location"] == body["status_path"] == f"/v1/jobs/{body['job_id']}"
    job = job_queue().get(body["job_id"])
    assert (job.kind, job.tenant_id) == ("lint.capture", TENANT)
    assert job.payload == {
        "tenant_slug": "acme", "tenant_id": TENANT, "version_record_id": VERSION,
        "source": "repository", "actor_id": ALICE,
    }


def test_a_scoring_job_that_fails_is_a_500(fake_db, monkeypatch):
    def boom(payload, info):
        raise RuntimeError("worker lost")

    monkeypatch.setattr(lint_jobs, "run_lint_capture_job", boom)
    assert client.post(CAPTURE_URL, json={}).status_code == 500


def test_a_capture_payload_without_a_version_is_not_retried():
    with pytest.raises(NonRetryableJobError):
        lint_jobs.run_lint_capture_job({"tenant_slug": "acme", "tenant_id": TENANT, "source": "import"}, {})


def test_snapshot_out_is_json_ready():
    out = snapshot_out(_row())
    assert out["taken_at"] == "2026-12-20T12:00:00+00:00"
    assert out["actor_id"] == ALICE and out["incomplete"] is False
