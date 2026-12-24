"""The ``lint.revision`` job kind: whole-document lint runs in the worker (JOB-1.15, #7998).

Runs on the in-memory queue and document store ``tests/conftest.py`` gives every test. Tests of the
submit path turn ``lint_jobs._run_inline`` off and play the worker themselves.
"""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from unittest.mock import patch

import pytest
from app import lint_jobs
from app.auth import validate_authentication
from app.config import settings
from app.job_contract import JobState
from app.job_handlers import MODE_PROCESS, ON_LIMIT_FAIL, NonRetryableJobError, default_registry
from app.job_submit import JobDocumentMissingError, job_queue, submit_job
from app.lint_jobs import (
    LINT_CAPTURE,
    LINT_REVISION,
    lint_handlers,
    lint_report_from_job,
    lint_revision_outcome,
    lint_run_key,
    lint_run_status,
    lint_run_status_path,
    parse_result_ref,
    report_outcome,
    submit_lint_run,
    submit_revision_lint,
)
from app.main import app
from app.models import LintFindingOut, LintReportResponse
from fastapi.testclient import TestClient

TENANT = "t1"
PID = "00000000-0000-0000-0000-0000000000a1"
VID = "00000000-0000-0000-0000-0000000000b1"
OTHER_VID = "00000000-0000-0000-0000-0000000000b2"

HEAD_SPEC = {
    "openapi": "3.1.0",
    "info": {"title": "Payments", "version": "1.0.0"},
    "paths": {},
    "components": {"schemas": {}},
}

client = TestClient(app)


@pytest.fixture(autouse=True)
def _auth():
    app.dependency_overrides[validate_authentication] = lambda: {
        "tenant_id": TENANT,
        "user_id": "u1",
        "auth_method": "jwt",
    }
    yield
    app.dependency_overrides.pop(validate_authentication, None)


def _version_row(vid: str = VID, **extra):
    return {"id": vid, "project_id": PID, "version_id": "1.0.0", "metadata": None, **extra}


def _report(findings: int = 1) -> LintReportResponse:
    return LintReportResponse(
        project_id=PID,
        version_record_id=VID,
        version_id="1.0.0",
        score=80,
        grade="B",
        findings=[
            LintFindingOut(
                id=f"f{i}",
                path=f"$.paths./p{i}",
                category="documentation",
                rule="documentation.info-missing-description",
                severity="warning",
                message="x" * 200,
            )
            for i in range(findings)
        ],
        rule_hits={},
        severity_counts={"error": 0, "warning": findings, "info": 0},
        categories=[],
        report_fingerprint="fp-1",
    )


def _payload(**overrides):
    payload = {
        "tenant_slug": "acme",
        "tenant_id": TENANT,
        "project_id": PID,
        "version_record_id": VID,
        "base_revision_id": None,
        "catalog_item_id": None,
    }
    payload.update(overrides)
    return payload


def _finish(job_id: str, result=None, result_ref=None, *, error: str = ""):
    """Play the worker: claim the queued lint jobs and finish ``job_id`` as given."""
    queue = job_queue()
    for claimed in queue.claim("w-test", [LINT_REVISION], limit=100, per_tenant=100):
        if claimed.id != job_id:
            queue.release(claimed)
        elif error:
            queue.fail(claimed, error, retryable=False)
        else:
            queue.complete(claimed, result, result_ref)
    return queue.get(job_id)


# -------------------------------------------------------------------------------------------------
# The kind and its handler
# -------------------------------------------------------------------------------------------------


def test_the_kinds_run_in_a_child_process_with_the_configured_caps(monkeypatch):
    monkeypatch.setattr(settings, "lint_time_limit_seconds", 120.0)
    monkeypatch.setattr(settings, "lint_max_concurrent_workers", 3)
    handlers = {handler.name: handler for handler in lint_handlers()}
    assert {name: handler.handler for name, handler in handlers.items()} == {
        "lint.revision": "app.lint_jobs:run_lint_revision_job",
        "lint.capture": "app.lint_jobs:run_lint_capture_job",
    }
    for handler in handlers.values():
        assert handler.mode == MODE_PROCESS
        assert (handler.time_limit_seconds, handler.on_limit, handler.max_running) == (120.0, ON_LIMIT_FAIL, 3)
        assert handler.name in default_registry()
    assert LINT_REVISION.max_attempts > 1 and LINT_CAPTURE.max_attempts > 1  # safe to run twice


def test_a_time_limit_of_zero_means_no_limit(monkeypatch):
    monkeypatch.setattr(settings, "lint_time_limit_seconds", 0.0)
    assert [handler.time_limit_seconds for handler in lint_handlers()] == [None, None]


def test_a_small_report_is_kept_in_the_row():
    outcome = report_outcome(_report(1), TENANT)
    assert outcome["score"] == 80 and outcome["grade"] == "B" and outcome["findings"] == 1
    assert "result_ref" not in outcome
    assert LintReportResponse.model_validate(outcome["report"]) == _report(1)


def test_a_large_report_goes_to_the_document_store_and_reads_back():
    report = _report(400)  # well over the row's limit
    assert len(report.model_dump_json()) > lint_jobs.INLINE_REPORT_BYTES
    outcome = report_outcome(report, TENANT)
    assert "report" not in outcome
    assert outcome["findings"] == 400
    ref = outcome["result_ref"]
    assert ref.startswith(f"document:{TENANT}/")
    # Content-addressed: storing the same report again names the same object (a retried run).
    assert report_outcome(report, TENANT)["result_ref"] == ref

    job = submit_job(LINT_REVISION, _payload(), tenant_id=TENANT)
    result = {k: v for k, v in outcome.items() if k != "result_ref"}
    done = _finish(job.id, result, ref)
    assert done.result_ref == ref
    assert lint_report_from_job(done) == report


def test_a_report_that_left_the_store_is_reported_not_raised():
    job = submit_job(LINT_REVISION, _payload(), tenant_id=TENANT)
    done = _finish(job.id, {"score": 1}, f"document:{TENANT}/{'0' * 64}")
    with pytest.raises(JobDocumentMissingError):
        lint_report_from_job(done)
    status = lint_run_status(done)
    assert status.state is JobState.SUCCEEDED and status.report is None
    assert "open the lint report again" in (status.error or "")


@pytest.mark.parametrize("ref", ["", "s3://x", "document:", "document:t1", "document:/abc"])
def test_parse_result_ref_refuses_what_is_not_a_document_reference(ref):
    with pytest.raises(ValueError):
        parse_result_ref(ref)


def test_parse_result_ref_reads_a_document_reference():
    assert parse_result_ref("document:t1/abc") == {"tenant_id": "t1", "sha256": "abc"}


def test_the_handler_lints_the_revision_and_returns_its_outcome():
    seen = {}

    async def fake_build(version, project_id, tenant_slug, tenant_id, **kwargs):
        seen.update(version=version, project_id=project_id, tenant_slug=tenant_slug, **kwargs)
        return _report(1)

    with patch("app.database.db.get_version_by_id", return_value=_version_row()), patch(
        "app.lint_report_engine.build_lint_report", side_effect=fake_build
    ):
        outcome = lint_jobs.run_lint_revision_job(_payload(), {"job_id": "j1"})
    assert outcome["report"]["score"] == 80
    assert seen["version"]["id"] == VID and seen["tenant_slug"] == "acme"
    assert seen["base_version"] is None and seen["resolved_base_id"] is None


def test_a_second_run_of_the_same_lint_gives_the_same_outcome():
    """Idempotent: no state the first run left behind makes the second one differ."""
    async def fake_build(*_args, **_kwargs):
        return _report(400)

    with patch("app.database.db.get_version_by_id", return_value=_version_row()), patch(
        "app.lint_report_engine.build_lint_report", side_effect=fake_build
    ):
        first = lint_jobs.run_lint_revision_job(_payload(), {"job_id": "j1"})
        second = lint_jobs.run_lint_revision_job(_payload(), {"job_id": "j1"})
    assert first == second


@pytest.mark.parametrize(
    "payload, rows, message",
    [
        (_payload(version_record_id=""), {}, "no version_record_id"),
        (_payload(), {VID: None}, "no longer exists"),
        (_payload(), {VID: {**_version_row(), "project_id": "other"}}, "no longer exists"),
        (_payload(base_revision_id=OTHER_VID), {VID: _version_row(), OTHER_VID: None}, "base revision"),
    ],
)
def test_the_handler_fails_for_good_when_the_revision_is_gone(payload, rows, message):
    with patch("app.database.db.get_version_by_id", side_effect=lambda vid, _t: rows.get(vid)):
        with pytest.raises(NonRetryableJobError, match=message):
            asyncio.run(lint_revision_outcome(payload))


def test_the_handler_fails_for_good_when_the_catalog_item_is_gone():
    with patch("app.database.db.get_version_by_id", return_value=_version_row()), patch(
        "app.database.db.get_catalog_item_by_id", return_value=None
    ):
        with pytest.raises(NonRetryableJobError, match="library item"):
            asyncio.run(lint_revision_outcome(_payload(catalog_item_id=PID)))


def test_the_submit_side_never_runs_the_lint_itself():
    """Only the handler body names the engine; submit, status and the route helper never do."""
    tree = ast.parse((Path(lint_jobs.__file__)).read_text(encoding="utf-8"))
    callers = {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and any(isinstance(n, ast.alias) and n.name == "build_lint_report" for n in ast.walk(node))
    }
    assert callers == {"lint_revision_outcome"}


# -------------------------------------------------------------------------------------------------
# Submit
# -------------------------------------------------------------------------------------------------


def test_opening_the_same_report_again_joins_the_same_run():
    first = submit_lint_run(tenant_slug="acme", tenant_id=TENANT, project_id=PID, version=_version_row())
    again = submit_lint_run(tenant_slug="acme", tenant_id=TENANT, project_id=PID, version=_version_row())
    assert again.id == first.id
    assert first.payload["version_record_id"] == VID and first.payload["base_revision_id"] is None


def test_a_content_change_or_another_base_is_another_run():
    row = _version_row(updated_at="2026-12-01T00:00:00Z")
    base = submit_lint_run(tenant_slug="acme", tenant_id=TENANT, project_id=PID, version=row)
    edited = submit_lint_run(
        tenant_slug="acme", tenant_id=TENANT, project_id=PID, version={**row, "updated_at": "2026-12-02T00:00:00Z"}
    )
    rescored = submit_lint_run(
        tenant_slug="acme", tenant_id=TENANT, project_id=PID, version=row, stored_fingerprint="fp-new"
    )
    compared = submit_lint_run(
        tenant_slug="acme", tenant_id=TENANT, project_id=PID, version=row, base_version=_version_row(OTHER_VID)
    )
    assert len({base.id, edited.id, rescored.id, compared.id}) == 4
    assert compared.payload["base_revision_id"] == OTHER_VID


def test_an_edit_that_moves_only_the_content_stamp_is_another_run():
    # Rows the document is rebuilt from bump ``content_stamp`` (V427), not ``versions.updated_at``;
    # a base comparison is never stored, so only the stamp tells the edited content apart.
    row = _version_row(updated_at="2026-12-01T00:00:00Z", content_stamp=3)
    base = _version_row(OTHER_VID, updated_at="2026-12-01T00:00:00Z", content_stamp=7)
    compared = submit_lint_run(tenant_slug="acme", tenant_id=TENANT, project_id=PID, version=row, base_version=base)
    _finish(compared.id, report_outcome(_report(1), TENANT))
    head_edited = submit_lint_run(
        tenant_slug="acme", tenant_id=TENANT, project_id=PID, version={**row, "content_stamp": 4}, base_version=base
    )
    base_edited = submit_lint_run(
        tenant_slug="acme", tenant_id=TENANT, project_id=PID, version=row, base_version={**base, "content_stamp": 8}
    )
    assert len({compared.id, head_edited.id, base_edited.id}) == 3


def test_the_key_reads_the_content_stamp_when_the_row_has_none():
    row = _version_row(updated_at="2026-12-01T00:00:00Z")
    with patch("app.database.db.get_version_content_stamp", return_value=1):
        first = submit_lint_run(tenant_slug="acme", tenant_id=TENANT, project_id=PID, version=row)
    with patch("app.database.db.get_version_content_stamp", return_value=2):
        edited = submit_lint_run(tenant_slug="acme", tenant_id=TENANT, project_id=PID, version=row)
    with patch("app.database.db.get_version_content_stamp", side_effect=RuntimeError("db down")):
        unreadable = submit_lint_run(tenant_slug="acme", tenant_id=TENANT, project_id=PID, version=row)
    assert first.id != edited.id
    assert unreadable.state is JobState.QUEUED


def test_a_failed_run_is_not_reused():
    first = submit_lint_run(tenant_slug="acme", tenant_id=TENANT, project_id=PID, version=_version_row())
    _finish(first.id, error="boom")
    again = submit_lint_run(tenant_slug="acme", tenant_id=TENANT, project_id=PID, version=_version_row())
    assert again.id != first.id and again.state is JobState.QUEUED


def test_the_key_is_stable_and_short():
    assert lint_run_key(TENANT, _version_row()) == lint_run_key(TENANT, _version_row())
    assert lint_run_key(TENANT, _version_row()) != lint_run_key("t2", _version_row())
    assert len(lint_run_key(TENANT, _version_row())) == 64


def test_submitting_a_written_revision_never_raises():
    assert submit_revision_lint("acme", TENANT, _version_row()) is not None
    with patch("app.lint_jobs.submit_lint_run", side_effect=RuntimeError("queue down")):
        assert submit_revision_lint("acme", TENANT, _version_row()) is None


# -------------------------------------------------------------------------------------------------
# Routes: submit / status / cancel
# -------------------------------------------------------------------------------------------------


def _lint_lookups():
    """The request-side lookups of the per-version lint route."""
    return (
        patch("app.lint_routes.db.get_project_core", return_value={"id": PID}),
        patch("app.lint_routes.db.get_version_by_id", side_effect=lambda vid, _t: _version_row(vid)),
        patch("app.lint_routes.db.get_version_quality_score", return_value={}),
    )


def test_a_run_that_is_not_done_in_time_answers_202_and_is_polled(monkeypatch):
    monkeypatch.setattr(lint_jobs, "_run_inline", False)
    a, b, c = _lint_lookups()
    with a, b, c:
        r = client.get(f"/v1/versions/acme/{PID}/{VID}/lint")
    assert r.status_code == 202, r.text
    body = r.json()
    job_id = body["job_id"]
    assert body["state"] == "queued"
    assert body["status_path"] == lint_run_status_path("acme", PID, VID, job_id)
    assert r.headers["Location"] == f"/v1/jobs/{job_id}"
    assert int(r.headers["Retry-After"]) >= 1

    status = client.get(body["status_path"])
    assert status.status_code == 200
    assert status.json()["state"] == "queued" and status.json()["done"] is False
    assert "Retry-After" in status.headers
    etag = status.headers["ETag"]
    assert client.get(body["status_path"], headers={"If-None-Match": etag}).status_code == 304

    outcome = report_outcome(_report(1), TENANT)
    _finish(job_id, outcome)
    done = client.get(body["status_path"]).json()
    assert done["state"] == "succeeded" and done["done"] is True
    assert done["report"]["score"] == 80
    assert done["report"]["versionRecordId"] == VID  # the report keeps its wire names


def test_a_run_done_within_the_wait_answers_200_with_the_report():
    a, b, c = _lint_lookups()
    with a, b, c, patch("app.lint_report_engine.openapi_for_revision", return_value=HEAD_SPEC), patch(
        "app.database.db.get_version_by_id", return_value=_version_row()
    ):
        r = client.get(f"/v1/versions/acme/{PID}/{VID}/lint")
    assert r.status_code == 200, r.text
    assert r.json()["versionRecordId"] == VID and isinstance(r.json()["score"], int)


def test_a_run_that_failed_within_the_wait_answers_500():
    a, b, c = _lint_lookups()
    with a, b, c, patch(
        "app.lint_report_engine.openapi_for_revision", side_effect=RuntimeError("cannot rebuild")
    ), patch("app.database.db.get_version_by_id", return_value=_version_row()):
        r = client.get(f"/v1/versions/acme/{PID}/{VID}/lint")
    assert r.status_code == 500
    assert "cannot rebuild" in r.json()["detail"]


def test_a_stored_current_report_is_served_without_a_run(monkeypatch):
    monkeypatch.setattr(lint_jobs, "_run_inline", False)
    a, b, _c = _lint_lookups()
    with a, b, patch("app.lint_report_engine.stored_lint_report", return_value=_report(1)), patch(
        "app.lint_jobs.submit_lint_run"
    ) as m_submit:
        r = client.get(f"/v1/versions/acme/{PID}/{VID}/lint")
    assert r.status_code == 200 and r.json()["score"] == 80
    m_submit.assert_not_called()


def test_cancel_stops_a_queued_run(monkeypatch):
    monkeypatch.setattr(lint_jobs, "_run_inline", False)
    job = submit_lint_run(tenant_slug="acme", tenant_id=TENANT, project_id=PID, version=_version_row())
    r = client.delete(lint_run_status_path("acme", PID, VID, job.id))
    assert r.status_code == 200
    assert r.json()["state"] == "cancelled" and r.json()["done"] is True
    assert job_queue().get(job.id).state is JobState.CANCELLED


def test_cancel_needs_the_lint_job_cancel_permission(monkeypatch):
    # A run is shared by everyone who opened the same report, so a cancel needs what cancelling a
    # ``lint.*`` job through ``/v1/jobs`` needs (``projects:edit``), not only tenant access.
    from app.permissions import Action, Resource
    from fastapi import HTTPException

    monkeypatch.setattr(lint_jobs, "_run_inline", False)
    job = submit_lint_run(tenant_slug="acme", tenant_id=TENANT, project_id=PID, version=_version_row())
    checked = []

    def _deny(_db, _auth, resource, action):
        checked.append((resource, action))
        raise HTTPException(status_code=403, detail="Forbidden")

    with patch("app.lint_routes.enforce_permission", side_effect=_deny):
        r = client.delete(lint_run_status_path("acme", PID, VID, job.id))
    assert r.status_code == 403
    assert checked == [(Resource.PROJECTS, Action.EDIT)]
    assert job_queue().get(job.id).state is JobState.QUEUED


@pytest.mark.parametrize("verb", ["get", "delete"])
def test_a_run_of_another_revision_tenant_or_kind_is_not_found(verb):
    run = submit_lint_run(tenant_slug="acme", tenant_id=TENANT, project_id=PID, version=_version_row())
    foreign = submit_lint_run(tenant_slug="other", tenant_id="t2", project_id=PID, version=_version_row())
    other_kind = submit_job(lint_jobs.JobKind("test.other"), {"version_record_id": VID}, tenant_id=TENANT)
    call = getattr(client, verb)
    assert call(lint_run_status_path("acme", PID, OTHER_VID, run.id)).status_code == 404
    assert call(lint_run_status_path("acme", PID, VID, foreign.id)).status_code == 404
    assert call(lint_run_status_path("acme", PID, VID, other_kind.id)).status_code == 404
    assert call(lint_run_status_path("acme", PID, VID, "no-such-job")).status_code == 404


def test_the_lint_route_documents_200_and_202():
    spec = app.openapi()
    responses = spec["paths"]["/v1/versions/{tenant_slug}/{project_id}/{version_record_id}/lint"]["get"]["responses"]
    assert {"200", "202"} <= set(responses)
    run = spec["paths"]["/v1/versions/{tenant_slug}/{project_id}/{version_record_id}/lint/runs/{job_id}"]
    assert {"get", "delete"} <= set(run)
