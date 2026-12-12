"""Conversion and round-trip run in the worker (JOB-1.16, #7999).

The routes submit a ``convert.*`` job and answer from it; the worker runs the handler; the answer
is read back through ``GET /v1/jobs/{id}/result``. Here the inline hook is off, so a submit leaves
the job queued, and the test plays the worker: it claims the job, runs the kind's handler and
completes the job with what the handler returned — as ``apiome-worker`` does.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import conversion_jobs, job_routes, job_submit
from app.auth import validate_authentication
from app.config import settings
from app.conversion_jobs import (
    CONVERT_COMMIT,
    CONVERT_PREVIEW,
    CONVERT_ROUNDTRIP,
    conversion_handlers,
    run_convert_commit_job,
    run_convert_preview_job,
    run_convert_roundtrip_job,
)
from app.database import db
from app.export_source import ExportSourceError
from app.job_contract import MAX_RESULT_BYTES, Job, JobState
from app.job_handlers import MODE_PROCESS, NonRetryableJobError, job_result, resolve_handler
from app.job_results import (
    RESULT_REF_KEY,
    job_outcome_response,
    parse_result_ref,
    read_job_result,
    split_result_ref,
    store_job_result,
)
from app.main import app
from app.permissions import Action, Resource

client = TestClient(app)

_TENANT_ID = "550e8400-e29b-41d4-a716-446655440000"
_USER_ID = "660e8400-e29b-41d4-a716-446655440001"
_ACME = {"Authorization": "Bearer acme"}

_GRAPHQL_SDL = "type Query { ping: String }"
_CATALOG_ITEM = {
    "id": "cat-1",
    "tenant_id": _TENANT_ID,
    "name": "Ping API",
    "slug": "ping-api",
    "publishable": False,
    "source_format": "graphql",
    "protocol": None,
    "tool_versions": {"graphql-lib": "1.2"},
    "format_metadata": {"sourceContent": _GRAPHQL_SDL, "sourceLabel": "schema.graphql"},
}


def _auth_for(tenant_slug: str) -> Dict[str, Any]:
    return {"tenant_id": _TENANT_ID, "tenant_slug": tenant_slug, "user_id": _USER_ID, "auth_method": "jwt"}


def _fake_validate(request, tenant_slug, authorization=None, x_api_key=None):
    """``Bearer acme`` is a member of acme only."""
    if not authorization and not x_api_key:
        raise HTTPException(status_code=401, detail="Authentication required.")
    if authorization != "Bearer acme" or tenant_slug != "acme":
        raise HTTPException(status_code=403, detail="No access to this tenant.")
    return _auth_for(tenant_slug)


@pytest.fixture(autouse=True)
def _wiring(monkeypatch):
    """Real submit path (no inline run), a fake catalog and job-route auth."""
    app.dependency_overrides[validate_authentication] = _auth_for
    monkeypatch.setattr(conversion_jobs, "_run_inline", False)
    monkeypatch.setattr(job_routes, "validate_authentication", _fake_validate)
    monkeypatch.setattr(db, "get_tenant_slug_by_id", lambda tenant_id: "acme" if tenant_id == _TENANT_ID else None)
    permissions: List[tuple] = []
    monkeypatch.setattr(
        job_routes, "enforce_permission", lambda _db, _auth, resource, action: permissions.append((resource, action))
    )
    monkeypatch.setattr(
        db, "get_catalog_item_by_id", lambda item_id, tenant_id: _CATALOG_ITEM if item_id == "cat-1" else None
    )
    monkeypatch.setattr(db, "get_latest_revision_id_for_project", lambda item_id, tenant_id: "rev-1")
    monkeypatch.setattr(
        conversion_jobs, "load_analysis_for_item", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no store"))
    )
    yield permissions
    app.dependency_overrides.pop(validate_authentication, None)


def _play_worker(kind) -> Job:
    """Claim the oldest job of ``kind``, run its handler as the worker would, complete it."""
    queue = job_submit.job_queue()
    (claimed,) = queue.claim("worker-1", [kind], limit=1)
    handler = next(h for h in conversion_handlers() if h.name == kind.name)
    info = {"job_id": claimed.id, "kind": kind.name, "tenant_id": claimed.job.tenant_id, "attempt": claimed.attempt}
    value = resolve_handler(handler.handler)(dict(claimed.job.payload), info)
    result, ref = split_result_ref(job_result(value))
    return queue.complete(claimed, result, ref)


def _job(**changes: Any) -> Job:
    """A finished job for the result tests."""
    base = dict(
        id="job-1",
        kind=CONVERT_PREVIEW.name,
        state=JobState.SUCCEEDED,
        tenant_id=_TENANT_ID,
        priority=100,
        idempotency_key="k",
        payload={},
        payload_version=1,
        attempts=1,
        max_attempts=2,
        created_at=datetime.now(timezone.utc),
    )
    base.update(changes)
    return Job(**base)


# -------------------------------------------------------------------------------------------------
# The answer: in the row, or in object storage
# -------------------------------------------------------------------------------------------------


def test_a_small_answer_stays_in_the_row():
    value = store_job_result(_TENANT_ID, {"ok": True}, http_status=201)
    assert value == {"http_status": 201, "body": {"ok": True}}
    result, ref = split_result_ref(value)
    assert ref is None
    assert read_job_result(_job(result=result)).body == {"ok": True}


def test_a_large_answer_goes_to_object_storage_and_comes_back():
    body = {"openapi": "x" * (MAX_RESULT_BYTES + 10)}
    value = store_job_result(_TENANT_ID, body)
    result, ref = split_result_ref(value)

    assert RESULT_REF_KEY not in result and "body" not in result
    assert result["http_status"] == 200 and result["size_bytes"] > MAX_RESULT_BYTES
    assert ref.startswith("document:") and parse_result_ref(ref)["tenant_id"] == _TENANT_ID
    answer = read_job_result(_job(result=result, result_ref=ref))
    assert (answer.http_status, answer.body) == (200, body)


def test_the_same_answer_twice_is_one_object():
    """A retried run stores the same content-addressed object: nothing is duplicated."""
    body = {"openapi": "y" * (MAX_RESULT_BYTES + 1)}
    first = store_job_result(_TENANT_ID, body)
    second = store_job_result(_TENANT_ID, body)
    assert first[RESULT_REF_KEY] == second[RESULT_REF_KEY]


def test_a_result_that_is_not_an_answer_is_returned_as_it_is():
    answer = read_job_result(_job(kind="import.spec", result={"state": "completed"}))
    assert (answer.http_status, answer.body) == (200, {"state": "completed"})


def test_a_reference_of_another_kind_is_refused():
    assert parse_result_ref("s3://bucket/key") == {"tenant_id": "", "sha256": ""}


@pytest.mark.parametrize(
    ("changes", "status", "phrase"),
    [
        ({"state": JobState.FAILED, "last_error": "time limit of 900 s exceeded"}, 409, "time limit"),
        ({"state": JobState.CANCELLED}, 409, "cancelled"),
        ({"result": {"http_status": 200}, "result_ref": "document:" + _TENANT_ID + "/" + "0" * 64}, 410, "no longer"),
    ],
)
def test_a_job_without_an_answer_says_why(changes, status, phrase):
    response = job_outcome_response(_job(**changes))
    assert response.status_code == status
    assert phrase in json.loads(response.body)["detail"]


def test_an_unfinished_job_has_no_outcome_yet():
    assert job_outcome_response(_job(state=JobState.RUNNING)) is None


# -------------------------------------------------------------------------------------------------
# Handlers and how the worker runs them
# -------------------------------------------------------------------------------------------------


def test_every_kind_runs_in_a_child_process_under_the_time_limit(monkeypatch):
    monkeypatch.setattr(settings, "conversion_time_limit_seconds", 120.0)
    monkeypatch.setattr(settings, "conversion_max_concurrent_workers", 3)
    handlers = {h.name: h for h in conversion_handlers()}

    assert set(handlers) == {CONVERT_PREVIEW.name, CONVERT_COMMIT.name, CONVERT_ROUNDTRIP.name}
    for handler in handlers.values():
        assert handler.mode == MODE_PROCESS
        assert handler.time_limit_seconds == 120.0
        assert handler.on_limit == "fail"
        assert callable(resolve_handler(handler.handler))
    assert handlers[CONVERT_PREVIEW.name].max_running == 3
    assert handlers[CONVERT_ROUNDTRIP.name].max_running == 3
    # A commit waits on an import job: one per worker leaves a slot for it.
    assert handlers[CONVERT_COMMIT.name].max_running == 1


def test_no_time_limit_when_set_to_zero(monkeypatch):
    monkeypatch.setattr(settings, "conversion_time_limit_seconds", 0.0)
    assert all(h.time_limit_seconds is None for h in conversion_handlers())


def test_a_commit_runs_once():
    assert CONVERT_COMMIT.max_attempts == 1
    assert CONVERT_PREVIEW.max_attempts == CONVERT_ROUNDTRIP.max_attempts == 2


def test_a_commit_refuses_an_attempt_past_the_first():
    payload = {"tenant_slug": "acme", "tenant_id": _TENANT_ID, "user_id": _USER_ID, "item_id": "cat-1"}
    with patch("app.conversion_jobs.run_conversion") as run:
        with pytest.raises(NonRetryableJobError, match="interrupted"):
            run_convert_commit_job(payload, {"attempt": 2})
    run.assert_not_called()


def test_an_item_deleted_after_submit_answers_404():
    payload = {"tenant_slug": "acme", "tenant_id": _TENANT_ID, "item_id": "gone"}
    for handler in (run_convert_preview_job, run_convert_commit_job):
        value = handler(payload, {"attempt": 1})
        assert value == {"http_status": 404, "body": {"detail": "Catalog item not found: gone"}}


def test_a_preview_answers_with_the_dry_run_body():
    defaults = {"title": "T", "version": None, "servers": []}
    value = run_convert_preview_job(
        {"tenant_slug": "acme", "tenant_id": _TENANT_ID, "item_id": "cat-1", "defaults": defaults},
        {"attempt": 1},
    )
    result, ref = split_result_ref(value)
    answer = read_job_result(_job(result=result, result_ref=ref))
    assert answer.http_status == 200
    assert answer.body["sourceFormat"] == "graphql"
    assert answer.body["openapi"]["openapi"].startswith("3.1")


def test_a_round_trip_of_an_unknown_artifact_answers_404():
    with patch(
        "app.export_source.load_export_source",
        side_effect=ExportSourceError("Artifact 'nope' has no versions.", status_code=404),
    ):
        value = run_convert_roundtrip_job(
            {"tenant_id": _TENANT_ID, "request": {"artifact": "nope", "target": "openapi"}}, {"attempt": 1}
        )
    assert value["http_status"] == 404


# -------------------------------------------------------------------------------------------------
# The routes: submit / status / cancel
# -------------------------------------------------------------------------------------------------


def test_a_dry_run_is_submitted_and_answered_from_its_result():
    response = client.post("/v1/catalog/acme/cat-1/convert?dryRun=true", headers={"Prefer": "respond-async"})

    assert response.status_code == 202, response.text
    accepted = response.json()
    assert accepted["kind"] == "convert.preview" and accepted["state"] == "queued"
    assert response.headers["location"] == f"/v1/jobs/{accepted['job_id']}"
    assert accepted["result_path"] == f"/v1/jobs/{accepted['job_id']}/result"
    job = job_submit.get_job(accepted["job_id"])
    assert job.payload == {
        "tenant_slug": "acme",
        "tenant_id": _TENANT_ID,
        "user_id": _USER_ID,
        "item_id": "cat-1",
        "defaults": None,
    }

    pending = client.get(accepted["result_path"], headers=_ACME)
    assert pending.status_code == 202 and pending.headers["retry-after"]
    assert pending.json()["state"] == "queued"

    _play_worker(CONVERT_PREVIEW)

    final = client.get(accepted["result_path"], headers=_ACME)
    assert final.status_code == 200
    assert final.json()["target"] == "openapi" and final.json()["sourceFormat"] == "graphql"


def test_a_commit_is_its_own_kind_and_needs_projects_create(monkeypatch):
    checked: List[tuple] = []
    monkeypatch.setattr(
        "app.catalog_routes.enforce_permission",
        lambda _db, _auth, resource, action, **_k: checked.append((resource, action)),
    )
    response = client.post("/v1/catalog/acme/cat-1/convert?dryRun=false", headers={"Prefer": "respond-async"})

    assert response.status_code == 202
    assert response.json()["kind"] == "convert.commit"
    assert checked == [(Resource.PROJECTS, Action.CREATE)]


def test_the_request_checks_target_and_item_before_submitting():
    assert client.post("/v1/catalog/acme/cat-1/convert", json={"target": "asyncapi"}).status_code == 400
    assert client.post("/v1/catalog/acme/nope/convert").status_code == 404
    assert job_submit.job_queue().list_jobs(_TENANT_ID, limit=10) == []


def test_a_round_trip_is_submitted_and_its_refusal_keeps_its_status():
    response = client.post(
        "/v1/export/acme/roundtrip",
        json={"artifact": "nope", "target": "openapi"},
        headers={"Prefer": "respond-async"},
    )
    assert response.status_code == 202
    accepted = response.json()
    assert accepted["kind"] == "convert.roundtrip"

    with patch(
        "app.export_source.load_export_source",
        side_effect=ExportSourceError("Artifact 'nope' has no versions.", status_code=404),
    ):
        _play_worker(CONVERT_ROUNDTRIP)

    final = client.get(accepted["result_path"], headers=_ACME)
    assert final.status_code == 404
    assert "no versions" in json.dumps(final.json())


def test_cancelling_a_queued_conversion_needs_projects_create(_wiring):
    accepted = client.post("/v1/catalog/acme/cat-1/convert", headers={"Prefer": "respond-async"}).json()

    cancelled = client.post(f"/v1/jobs/{accepted['job_id']}/cancel", headers=_ACME)

    assert cancelled.status_code == 200 and cancelled.json()["state"] == "cancelled"
    assert _wiring == [(Resource.PROJECTS, Action.CREATE)]
    result = client.get(accepted["result_path"], headers=_ACME)
    assert result.status_code == 409 and result.json()["state"] == "cancelled"


def test_reading_a_preview_result_needs_only_tenant_access(_wiring):
    accepted = client.post("/v1/catalog/acme/cat-1/convert", headers={"Prefer": "respond-async"}).json()

    assert client.get(accepted["result_path"], headers=_ACME).status_code == 202
    assert _wiring == []


def test_reading_a_commit_result_needs_projects_create(_wiring, monkeypatch):
    monkeypatch.setattr("app.catalog_routes.enforce_permission", lambda *_a, **_k: None)
    accepted = client.post("/v1/catalog/acme/cat-1/convert?dryRun=false", headers={"Prefer": "respond-async"}).json()

    assert client.get(accepted["result_path"], headers=_ACME).status_code == 202
    assert _wiring == [(Resource.PROJECTS, Action.CREATE)]


def test_a_commit_result_is_refused_without_projects_create(monkeypatch):
    monkeypatch.setattr("app.catalog_routes.enforce_permission", lambda *_a, **_k: None)
    accepted = client.post("/v1/catalog/acme/cat-1/convert?dryRun=false", headers={"Prefer": "respond-async"}).json()

    def _refuse(_db, _auth, resource, action):
        raise HTTPException(status_code=403, detail="Missing permission projects:create")

    monkeypatch.setattr(job_routes, "enforce_permission", _refuse)
    assert client.get(accepted["result_path"], headers=_ACME).status_code == 403


def test_another_tenant_cannot_read_the_result():
    accepted = client.post("/v1/catalog/acme/cat-1/convert", headers={"Prefer": "respond-async"}).json()
    response = client.get(accepted["result_path"], headers={"Authorization": "Bearer other"})
    assert response.status_code == 404
