"""Export as a queued job (JOB-1.14, #7997): submit, run, run twice, cancel, settle.

The conftest runs accepted exports inline for the route tests. These tests turn that off and play
the worker themselves, so the two halves — the API that submits, the handler that runs — are seen
apart, and nothing of a job stays in the API's memory (#7547).
"""

from __future__ import annotations

import asyncio
import dataclasses
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app import export_job_engine as eje
from app import job_submit
from app.auth import validate_authentication
from app.config import settings
from app.database import db
from app.export_delivery_profile_routes import ExportDeliveryAttemptModel
from app.export_job_engine import (
    ExportJobStartRequest,
    cancel_export_job,
    get_export_job_status,
    job_principal,
    resolve_export_download,
    run_export_job,
    schedule_export_job,
)
from app.export_jobs import (
    DELIVERY_GRACE_SECONDS,
    EXPORT_RUN,
    export_handlers,
    export_time_limit_seconds,
    run_export_job_process,
)
from app.job_contract import JobState
from app.job_handlers import MODE_PROCESS, ON_LIMIT_FAIL, default_registry, job_outcome
from app.job_routes import FEATURE_CANCEL
from app.main import app
from tests.test_export_job_routes import _source

client = TestClient(app)

TENANT_SLUG = "acme"
TENANT_ID = "550e8400-e29b-41d4-a716-446655440000"
USER_ID = "660e8400-e29b-41d4-a716-446655440001"
AUTH = {"tenant_id": TENANT_ID, "user_id": USER_ID, "auth_method": "jwt", "token": "secret-jwt",
        "user_email": "dev@example.com"}
PROFILE = "55555555-5555-4555-8555-555555555555"
DELIVER = "app.export_delivery_profile_routes.deliver_with_profile"
LOAD = "app.export_job_engine.load_export_source"


@pytest.fixture(autouse=True)
def _no_inline_run(monkeypatch):
    """The API half only: an accepted export waits in the queue for a (test-played) worker."""
    monkeypatch.setattr(eje, "_after_submit", eje._leave_to_worker)
    app.dependency_overrides[validate_authentication] = lambda tenant_slug: {**AUTH, "tenant_slug": tenant_slug}
    eje._jobs.clear()
    yield
    app.dependency_overrides.pop(validate_authentication, None)
    eje._jobs.clear()


def _request(**fields: Any) -> ExportJobStartRequest:
    return ExportJobStartRequest(artifact="artifact-1", target="openapi", **fields)


def _submit(**fields: Any) -> str:
    accepted = asyncio.run(schedule_export_job(TENANT_SLUG, TENANT_ID, _request(**fields), auth_data=AUTH))
    return accepted.job_id


def _run_as_worker(job_id: str) -> Dict[str, Any]:
    """What the worker's child does with the job: ``run_export_job_process(payload, info)``."""
    job = job_submit.get_job(job_id)
    info = {"job_id": job.id, "kind": job.kind, "tenant_id": job.tenant_id, "attempt": 1, "payload_version": 1}
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(run_export_job_process, dict(job.payload), info).result(timeout=60)


def _status(job_id: str) -> Dict[str, Any]:
    return asyncio.run(get_export_job_status(TENANT_SLUG, job_id)).model_dump(mode="json")


def _attempt(profile_id: str) -> ExportDeliveryAttemptModel:
    return ExportDeliveryAttemptModel(channel="object_storage", run_id="run-1", job_id="job", status="delivered",
                                      outcome="delivered", profile_id=profile_id, profile_name="lake",
                                      destination="data-lake/exports")


# -- submit ------------------------------------------------------------------------------------


def test_a_submit_enqueues_one_job_and_runs_nothing():
    """#7547: the API validates and enqueues; no source is loaded and no record is kept."""
    with patch(LOAD, side_effect=AssertionError("the API must not load the source")):
        job_id = _submit()

    job = job_submit.get_job(job_id)
    assert job is not None and job.kind == EXPORT_RUN.name and job.state == JobState.QUEUED
    assert job.tenant_id == TENANT_ID and job.max_attempts == 2
    assert eje._jobs == {}
    status = _status(job_id)
    assert status["state"] == "queued" and status["job_id"] == job_id
    row = db.get_async_job(job_id, TENANT_SLUG, "export")
    assert row["extra"] == {"artifact": "artifact-1", "target": "openapi", "dry_run": False}


def test_a_submit_whose_poll_row_cannot_be_written_is_refused_and_taken_back(monkeypatch):
    """Without its ``queued`` row a job could be neither polled nor cancelled until a worker ran it."""
    submitted = []
    real_submit = job_submit.submit_job

    def _submit_job(*args, **kwargs):
        job = real_submit(*args, **kwargs)
        submitted.append(job.id)
        return job

    monkeypatch.setattr(job_submit, "submit_job", _submit_job)
    monkeypatch.setattr(db, "create_async_job", lambda **_: (_ for _ in ()).throw(RuntimeError("db down")))

    with pytest.raises(eje.ExportError) as caught:
        _submit()

    assert caught.value.status_code == 503
    assert len(submitted) == 1
    assert job_submit.get_job(submitted[0]).state == JobState.CANCELLED


def test_the_payload_carries_the_request_and_the_submitter_but_no_credential():
    job = job_submit.get_job(_submit(delivery_profiles=[PROFILE]))
    payload = job.payload
    assert payload["tenant_slug"] == TENANT_SLUG and payload["tenant_id"] == TENANT_ID
    assert payload["request"]["delivery_profiles"] == [PROFILE]
    assert payload["principal"] == {"tenant_id": TENANT_ID, "user_id": USER_ID, "auth_method": "jwt",
                                    "user_email": "dev@example.com"}
    assert "secret-jwt" not in repr(payload)


def test_job_principal_keeps_identity_only():
    assert job_principal(None) is None
    assert job_principal({}) is None
    kept = job_principal({"user_id": 7, "api_key_name": "ci", "api_key": "k", "token": "t", "roles": ["x"]})
    assert kept == {"user_id": "7", "api_key_name": "ci"}


def test_a_large_request_goes_to_the_document_store_by_reference():
    """Inline overlays can be megabytes; the payload stays small and the handler reads it back."""
    overlay = {"overlay": "1.0.0", "info": {"title": "Big", "version": "1.0.0"},
               "actions": [{"target": "$.info", "update": {"description": "x" * 40_000}}]}
    job = job_submit.get_job(_submit(overlays=[{"name": "big.yaml", "document": overlay}]))
    assert job.payload["request"] is None
    assert job.payload["request_document"]["size_bytes"] > eje._INLINE_REQUEST_MAX_BYTES
    request = eje._payload_request(dict(job.payload))
    assert request.overlays[0].name == "big.yaml"


def test_an_unknown_target_is_refused_before_anything_is_queued():
    from app.export_service import ExportError

    with pytest.raises(ExportError) as caught:
        asyncio.run(schedule_export_job(TENANT_SLUG, TENANT_ID, ExportJobStartRequest(artifact="a", target="nope")))
    assert caught.value.status_code == 400
    assert job_submit.job_queue().list_jobs(TENANT_ID, limit=10) == []


# -- the worker --------------------------------------------------------------------------------


def test_the_worker_runs_the_job_and_returns_its_artifact_reference():
    job_id = _submit()
    with patch(LOAD, return_value=_source()):
        outcome = _run_as_worker(job_id)

    assert outcome == {"state": "completed", "result_ref": f"export-artifact:{TENANT_SLUG}/{job_id}"}
    assert eje._jobs == {}, "the run keeps nothing once it returns"
    status = _status(job_id)
    assert status["state"] == "completed" and status["result"]["download_path"].endswith("/download")
    assert resolve_export_download(TENANT_SLUG, job_id).content_sha256


def test_a_dry_run_has_no_result_ref():
    job_id = _submit(dry_run=True)
    with patch(LOAD, return_value=_source()):
        assert _run_as_worker(job_id) == {"state": "completed"}


def test_a_failed_export_is_a_finished_job_with_the_failure_in_the_poll_payload():
    from app.export_source import ExportSourceError

    job_id = _submit()
    with patch(LOAD, side_effect=ExportSourceError("gone", status_code=404)):
        assert _run_as_worker(job_id) == {"state": "failed"}
    assert _status(job_id)["error"]["code"] == "SOURCE_LOAD_FAILED"


def test_a_request_that_cannot_be_read_fails_with_a_reason():
    job_id = _submit()
    job = job_submit.get_job(job_id)
    payload = {**job.payload, "request": None, "request_document": {"tenant_id": TENANT_ID, "sha256": "0" * 64}}
    result = asyncio.run(run_export_job(job_id, payload))
    assert result == {"state": "failed"}
    assert _status(job_id)["error"]["code"] == "EXPORT_REQUEST_UNREADABLE"


# -- running twice -----------------------------------------------------------------------------


def test_a_second_run_of_a_completed_job_emits_and_delivers_nothing_again():
    job_id = _submit(delivery_profiles=[PROFILE])
    deliver = AsyncMock(return_value=_attempt(PROFILE))
    with patch(LOAD, return_value=_source()), patch(DELIVER, new=deliver):
        first = _run_as_worker(job_id)
    assert first["state"] == "completed" and deliver.await_count == 1

    with patch(LOAD, side_effect=AssertionError("a finished export is not run again")), patch(DELIVER, new=deliver):
        again = _run_as_worker(job_id)
    assert again == {"state": "completed", "result_ref": first["result_ref"], "replayed": True}
    assert deliver.await_count == 1, "a delivery is never repeated"
    codes = [event["code"] for event in _status(job_id)["events"]]
    assert codes.count("EXPORT_DELIVERED") == 1


def test_a_replay_makes_the_deliveries_an_earlier_run_never_reached():
    """The worker died after the job completed, before its delivery: the next run delivers once."""
    job_id = _submit(delivery_profiles=[PROFILE])
    with patch(LOAD, return_value=_source()), patch.object(eje, "_deliver_completed_job", new=AsyncMock()):
        assert _run_as_worker(job_id)["state"] == "completed"
    deliver = AsyncMock(return_value=_attempt(PROFILE))
    with patch(DELIVER, new=deliver):
        assert _run_as_worker(job_id)["replayed"] is True
    assert deliver.await_count == 1


def test_a_profile_with_a_recorded_attempt_is_not_delivered_again(monkeypatch):
    """An attempt row with no job event (the worker stopped in between) still counts as delivered."""
    monkeypatch.setattr(db, "list_export_delivery_attempts",
                        lambda tenant_id, **kw: [{"delivery_profile_id": PROFILE}], raising=False)
    job_id = _submit(delivery_profiles=[PROFILE])
    deliver = AsyncMock(return_value=_attempt(PROFILE))
    with patch(LOAD, return_value=_source()), patch(DELIVER, new=deliver):
        assert _run_as_worker(job_id)["state"] == "completed"
    deliver.assert_not_awaited()


def test_a_run_cut_short_is_run_again_from_the_start():
    """A row left ``running`` by a stopped worker: the next attempt exports again, once."""
    job_id = _submit()
    status = _status(job_id)
    db.upsert_async_job(job_id=job_id, kind="export", tenant_slug=TENANT_SLUG, state="running",
                        status={**status, "state": "running", "percent": 30})
    with patch(LOAD, return_value=_source()):
        outcome = _run_as_worker(job_id)
    assert outcome["state"] == "completed" and "replayed" not in outcome
    assert _status(job_id)["state"] == "completed"


def test_a_second_run_of_a_failed_or_canceled_job_does_nothing():
    job_id = _submit()
    asyncio.run(cancel_export_job(TENANT_SLUG, job_id))
    with patch(LOAD, side_effect=AssertionError("a canceled export is not run")):
        assert _run_as_worker(job_id) == {"state": "canceled", "replayed": True}


# -- cancel and settle -------------------------------------------------------------------------


def test_cancelling_a_queued_export_ends_it_at_once():
    job_id = _submit()
    assert client.delete(f"/v1/export/{TENANT_SLUG}/jobs/{job_id}").status_code == 204
    assert job_submit.get_job(job_id).state == JobState.CANCELLED
    assert _status(job_id)["state"] == "canceled"


def test_cancelling_a_running_export_asks_the_worker_to_stop():
    job_id = _submit()
    (claimed,) = job_submit.job_queue().claim("worker-1", [EXPORT_RUN], limit=1)
    assert claimed.id == job_id
    assert client.delete(f"/v1/export/{TENANT_SLUG}/jobs/{job_id}").status_code == 204
    job = job_submit.get_job(job_id)
    assert job.state == JobState.RUNNING and job.cancel_requested
    assert db.async_job_cancel_requested(job_id)


def test_cancelling_another_tenants_export_is_a_404():
    job_id = _submit()
    assert client.delete(f"/v1/export/globex/jobs/{job_id}").status_code == 404


def test_the_job_resource_cancels_an_export_through_the_export():
    assert "export.run" in FEATURE_CANCEL


def test_a_job_the_queue_failed_is_reported_failed_with_the_queues_error():
    """A child stopped at its time limit writes nothing; the poll takes the outcome from the queue."""
    job_id = _submit()
    queue = job_submit.job_queue()
    (claimed,) = queue.claim("worker-1", [EXPORT_RUN], limit=1)
    queue.fail(claimed, "time limit of 2400 s exceeded", retryable=False)

    final = _status(job_id)
    assert final["state"] == "failed"
    assert final["error"]["code"] == "EXPORT_WORKER_FAILED"
    assert "time limit of 2400 s exceeded" in final["error"]["context"]["detail"]
    assert db.get_async_job(job_id, TENANT_SLUG, "export")["state"] == "failed"


def test_a_job_the_queue_cancelled_is_reported_canceled():
    job_id = _submit()
    queue = job_submit.job_queue()
    (claimed,) = queue.claim("worker-1", [EXPORT_RUN], limit=1)
    queue.request_cancel(job_id)
    queue.cancelled(claimed)
    assert _status(job_id)["state"] == "canceled"


def test_a_running_job_is_left_alone():
    job_id = _submit()
    job_submit.job_queue().claim("worker-1", [EXPORT_RUN], limit=1)
    assert _status(job_id)["state"] == "queued"


# -- the handler -------------------------------------------------------------------------------


def test_the_export_kind_is_registered_with_its_caps():
    handler = default_registry().get("export.run")
    assert handler is not None and handler.mode == MODE_PROCESS
    assert handler.handler == "app.export_jobs:run_export_job_process"
    assert handler.max_running == settings.export_max_concurrent_workers
    assert handler.time_limit_seconds == settings.export_job_timeout_seconds + DELIVERY_GRACE_SECONDS
    assert handler.on_limit == ON_LIMIT_FAIL


def test_an_export_timeout_of_zero_means_no_worker_limit(monkeypatch):
    monkeypatch.setattr(settings, "export_job_timeout_seconds", 0)
    monkeypatch.setattr(settings, "export_max_concurrent_workers", 3)
    assert export_time_limit_seconds() is None
    (handler,) = export_handlers()
    assert handler.time_limit_seconds is None and handler.max_running == 3


def test_job_outcome_moves_the_result_ref_out_of_the_result():
    assert job_outcome({"state": "completed", "result_ref": "export-artifact:acme/j"}, "acme") == (
        {"state": "completed"},
        "export-artifact:acme/j",
    )
    assert job_outcome({"state": "failed"}, "acme") == ({"state": "failed"}, None)
    assert job_outcome({"result_ref": ""}, "acme") == ({"result_ref": ""}, None)
    assert job_outcome(3, "acme") == ({"count": 3}, None)


# -- the route (JOB-1.7 contract) --------------------------------------------------------------


def test_a_submit_answers_202_with_the_job_resource_location():
    response = client.post(f"/v1/export/{TENANT_SLUG}/jobs", json={"artifact": "artifact-1", "target": "openapi"},
                           headers={"Prefer": "respond-async"})
    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    assert response.json()["status_path"] == f"/v1/export/{TENANT_SLUG}/jobs/{job_id}"
    assert response.headers["location"] == f"/v1/jobs/{job_id}"
    assert int(response.headers["retry-after"]) >= 1


def test_a_submit_that_finishes_in_the_wait_answers_200_with_the_status():
    """The worker finishes inside the wait: the submit answers with the job's status, as a GET would."""
    from app import job_api

    async def finished_wait(job_id: str, _seconds: float):
        job = job_submit.get_job(job_id)
        with patch(LOAD, return_value=_source()):
            await run_export_job(job_id, dict(job.payload))
        return dataclasses.replace(job, state=JobState.SUCCEEDED)

    async def respond(job_id: str, **kwargs: Any):
        return await job_api.respond_after_wait(job_id, wait=finished_wait, **kwargs)

    with patch("app.export_job_routes.respond_after_wait", new=respond):
        response = client.post(f"/v1/export/{TENANT_SLUG}/jobs",
                               json={"artifact": "artifact-1", "target": "openapi"},
                               headers={"Prefer": "wait=5"})
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "completed"
    assert response.headers["preference-applied"] == "wait=5"


def test_a_status_read_carries_an_etag_and_retry_after_and_answers_304():
    job_id = _submit()
    first = client.get(f"/v1/export/{TENANT_SLUG}/jobs/{job_id}")
    assert first.status_code == 200
    assert first.headers["etag"].startswith('W/"')
    assert int(first.headers["retry-after"]) >= 1
    again = client.get(f"/v1/export/{TENANT_SLUG}/jobs/{job_id}", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304 and again.content == b""


def test_a_finished_job_status_carries_no_retry_after():
    job_id = _submit()
    with patch(LOAD, return_value=_source()):
        _run_as_worker(job_id)
    response = client.get(f"/v1/export/{TENANT_SLUG}/jobs/{job_id}")
    assert response.json()["state"] == "completed"
    assert "retry-after" not in response.headers
