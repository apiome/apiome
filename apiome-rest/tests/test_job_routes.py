"""The job resource and the submit-and-wait contract over HTTP (JOB-1.7, #7905).

Contract tests: a specification import that finishes within the wait answers ``200`` with its
status; one that finishes after the wait answers ``202`` with ``Location`` and ``Retry-After`` and
is then read through ``GET /v1/jobs/{id}``. The worker is played by a thread that claims the job
from the queue, runs the import's handler body and completes the job, as ``apiome-worker`` does.
"""

from __future__ import annotations

import asyncio
import base64
import threading
import time
from typing import Any, Dict, List, Optional

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import job_routes, job_submit
from app import spec_import_engine as sie
from app.auth import validate_authentication
from app.config import settings
from app.database import db
from app.job_contract import JobKind, JobState, NewJob, idempotency_key
from app.main import app
from app.spec_import_jobs import IMPORT_SPEC

client = TestClient(app)

_TENANT_ID = "550e8400-e29b-41d4-a716-446655440000"
_OTHER_TENANT_ID = "550e8400-e29b-41d4-a716-446655440077"
_DOCUMENT = b"openapi: 3.1.0\ninfo: {title: Payments, version: 1.0.0}\npaths: {}\n"
_ACME = {"Authorization": "Bearer acme"}
_EXPORT = JobKind("test.export", max_attempts=3)


def _auth_for(tenant_slug: str) -> Dict[str, Any]:
    """What authentication answers for a member of ``tenant_slug``."""
    return {
        "tenant_id": _TENANT_ID if tenant_slug == "acme" else _OTHER_TENANT_ID,
        "tenant_slug": tenant_slug,
        "user_id": "660e8400-e29b-41d4-a716-446655440001",
        "auth_method": "jwt",
    }


def _fake_validate(request, tenant_slug, authorization=None, x_api_key=None):
    """``Bearer acme`` is a member of acme only; no credentials is a 401."""
    if not authorization and not x_api_key:
        raise HTTPException(status_code=401, detail="Authentication required.")
    if authorization != "Bearer acme" or tenant_slug != "acme":
        raise HTTPException(status_code=403, detail="No access to this tenant.")
    return _auth_for(tenant_slug)


@pytest.fixture(autouse=True)
def _wiring(monkeypatch):
    app.dependency_overrides[validate_authentication] = _auth_for
    monkeypatch.setattr(job_routes, "validate_authentication", _fake_validate)
    monkeypatch.setattr(
        db,
        "get_tenant_slug_by_id",
        lambda tenant_id: {_TENANT_ID: "acme", _OTHER_TENANT_ID: "other"}.get(str(tenant_id)),
    )
    permissions: List[tuple] = []
    monkeypatch.setattr(
        job_routes, "enforce_permission", lambda _db, _auth, resource, action: permissions.append((resource, action))
    )
    monkeypatch.setattr(sie, "_run_inline", False)
    sie._jobs.clear()
    yield permissions
    app.dependency_overrides.pop(validate_authentication, None)
    sie._jobs.clear()


def _enqueue(kind: JobKind = _EXPORT, *, tenant: Optional[str] = _TENANT_ID, key: str = "k"):
    """Queue a job directly."""
    job, _ = job_submit.job_queue().enqueue(
        NewJob(kind=kind.name, idempotency_key=idempotency_key(kind.name, key), tenant_id=tenant), kind
    )
    return job


def _import_body() -> dict:
    return {
        "metadata": {
            "source_kind": "openapi-3",
            "project": {"name": "Payments", "slug": "payments-api"},
            "version": {"version_id": "1.0.0"},
            "options": {},
        },
        "document_base64": base64.standard_b64encode(_DOCUMENT).decode("ascii"),
        "filename": "spec.yaml",
        "content_type": "application/yaml",
    }


def _completing_worker():
    async def _worker(payload: dict) -> dict:
        job_id = payload["rest_job_id"]
        return {
            "ok": True,
            "job_id": job_id,
            "status": {
                "job_id": job_id,
                "state": "completed",
                "percent": 100,
                "events": [],
                "summary": {},
                "result": {
                    "project_id": "550e8400-e29b-41d4-a716-446655440099",
                    "project_slug": "payments-api",
                    "version_id": "1.0.0",
                    "version_record_id": "660e8400-e29b-41d4-a716-446655440088",
                },
            },
        }

    return _worker


def _run_one_import_job() -> bool:
    """Claim one queued import, run its handler body and complete it, as the worker does."""
    claimed = job_submit.job_queue().claim("test-worker", [IMPORT_SPEC], limit=1)
    if not claimed:
        return False
    (held,) = claimed
    outcome = asyncio.run(sie.run_import_job(held.id, dict(held.job.payload)))
    job_submit.job_queue().complete(held, outcome)
    return True


def _worker_thread(delay: float = 0.0) -> threading.Thread:
    """A worker that starts after ``delay`` seconds and runs the first import it finds."""

    def _run() -> None:
        time.sleep(delay)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if _run_one_import_job():
                return
            time.sleep(0.01)

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    return thread


# -- contract: submit-and-wait --------------------------------------------------------------------


def test_an_import_that_finishes_within_the_wait_answers_200_with_its_status(monkeypatch):
    monkeypatch.setattr(sie, "_worker_runner", _completing_worker())
    worker = _worker_thread()

    response = client.post("/v1/tenants/acme/imports", json=_import_body(), headers={"Prefer": "wait=5"})
    worker.join(timeout=10)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "completed"
    assert body["result"]["project_slug"] == "payments-api"
    assert response.headers["Preference-Applied"] == "wait=5"
    assert "Location" not in response.headers
    assert job_submit.get_job(body["job_id"]).state is JobState.SUCCEEDED


def test_an_import_that_finishes_after_the_wait_answers_202_then_polls_to_done(monkeypatch):
    monkeypatch.setattr(sie, "_worker_runner", _completing_worker())

    response = client.post("/v1/tenants/acme/imports", json=_import_body(), headers={"Prefer": "wait=0.2"})

    assert response.status_code == 202, response.text
    job_id = response.json()["job_id"]
    assert response.json()["status_path"] == f"/v1/tenants/acme/imports/{job_id}"
    assert response.headers["Location"] == f"/v1/jobs/{job_id}"
    assert int(response.headers["Retry-After"]) >= 1

    queued = client.get(response.headers["Location"], headers=_ACME)
    assert queued.status_code == 200
    assert queued.json()["state"] == "queued" and queued.json()["done"] is False
    assert "Retry-After" in queued.headers

    assert _run_one_import_job()

    done = client.get(f"/v1/jobs/{job_id}", headers=_ACME)
    assert done.status_code == 200
    assert done.json()["state"] == "succeeded" and done.json()["done"] is True
    assert "Retry-After" not in done.headers
    status = client.get(f"/v1/tenants/acme/imports/{job_id}")
    assert status.status_code == 200 and status.json()["state"] == "completed"
    assert "Retry-After" not in status.headers


def test_respond_async_answers_202_at_once(monkeypatch):
    monkeypatch.setattr(settings, "job_submit_wait_seconds", 30.0)
    started = time.monotonic()
    response = client.post("/v1/tenants/acme/imports", json=_import_body(), headers={"Prefer": "respond-async"})
    assert response.status_code == 202
    assert time.monotonic() - started < 5
    assert response.headers["Preference-Applied"] == "wait=0"


def test_the_multipart_import_follows_the_same_contract(monkeypatch):
    monkeypatch.setattr(sie, "_worker_runner", _completing_worker())
    worker = _worker_thread()
    response = client.post(
        "/v1/tenants/acme/imports/upload",
        files={"file": ("spec.yaml", _DOCUMENT, "application/yaml")},
        data={"metadata": '{"source_kind": "openapi-3", "project": {"name": "Payments", "slug": "payments-api"}, '
              '"version": {"version_id": "1.0.0"}, "options": {}}'},
        headers={"Prefer": "wait=5"},
    )
    worker.join(timeout=10)
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "completed"


def test_the_import_status_read_is_conditional():
    response = client.post("/v1/tenants/acme/imports", json=_import_body(), headers={"Prefer": "wait=0"})
    job_id = response.json()["job_id"]

    first = client.get(f"/v1/tenants/acme/imports/{job_id}")
    assert first.status_code == 200 and first.headers["Retry-After"]
    again = client.get(f"/v1/tenants/acme/imports/{job_id}", headers={"If-None-Match": first.headers["ETag"]})
    assert again.status_code == 304 and again.content == b""


def test_openapi_documents_200_and_202_on_the_job_creating_imports():
    app.openapi_schema = None
    try:
        paths = app.openapi()["paths"]
    finally:
        app.openapi_schema = None
    for path in ("/v1/tenants/{tenant_slug}/imports", "/v1/tenants/{tenant_slug}/imports/upload"):
        operation = paths[path]["post"]
        assert {"200", "202"} <= set(operation["responses"]), path
        assert "Location" in operation["responses"]["202"]["headers"]
        assert any(p["name"] == "Prefer" and p["in"] == "header" for p in operation["parameters"]), path
    job = paths["/v1/jobs/{job_id}"]
    assert {"get", "delete"} <= set(job)
    assert "304" in job["get"]["responses"]
    assert "post" in paths["/v1/jobs/{job_id}/cancel"]
    assert "get" in paths["/v1/tenants/{tenant_slug}/jobs"]


# -- the job resource -----------------------------------------------------------------------------


def test_get_job_answers_the_resource_with_an_etag_and_304_while_unchanged():
    job = _enqueue()
    first = client.get(f"/v1/jobs/{job.id}", headers=_ACME)
    assert first.status_code == 200
    assert first.json()["id"] == job.id and first.json()["kind"] == "test.export"
    assert first.headers["Cache-Control"] == "private, no-cache"

    unchanged = client.get(f"/v1/jobs/{job.id}", headers={**_ACME, "If-None-Match": first.headers["ETag"]})
    assert unchanged.status_code == 304

    (held,) = job_submit.job_queue().claim("w", [_EXPORT], limit=1)
    changed = client.get(f"/v1/jobs/{job.id}", headers={**_ACME, "If-None-Match": first.headers["ETag"]})
    assert changed.status_code == 200 and changed.json()["state"] == "running"
    assert changed.json()["attempts"] == 1
    assert held.id == job.id


def test_a_job_needs_credentials():
    job = _enqueue()
    assert client.get(f"/v1/jobs/{job.id}").status_code == 401


@pytest.mark.parametrize("tenant", [_OTHER_TENANT_ID, None])
def test_another_tenants_job_and_installation_work_do_not_exist(tenant):
    job = _enqueue(tenant=tenant, key=f"t-{tenant}")
    assert client.get(f"/v1/jobs/{job.id}", headers=_ACME).status_code == 404
    assert client.post(f"/v1/jobs/{job.id}/cancel", headers=_ACME).status_code == 404
    assert job_submit.get_job(job.id).state is JobState.QUEUED


def test_an_unknown_job_is_a_404():
    assert client.get("/v1/jobs/00000000-0000-0000-0000-000000000000", headers=_ACME).status_code == 404
    assert client.get("/v1/jobs/not-a-uuid", headers=_ACME).status_code == 404


def test_cancel_and_delete_cancel_a_queued_job(_wiring):
    first = _enqueue(key="a")
    second = _enqueue(key="b")

    cancelled = client.post(f"/v1/jobs/{first.id}/cancel", headers=_ACME)
    deleted = client.delete(f"/v1/jobs/{second.id}", headers=_ACME)

    assert cancelled.status_code == 200 and cancelled.json()["state"] == "cancelled"
    assert deleted.status_code == 200 and deleted.json()["done"] is True
    assert set(_wiring) == {("projects", "edit")}


def test_cancelling_a_running_job_asks_it_to_stop():
    job = _enqueue()
    job_submit.job_queue().claim("w", [_EXPORT], limit=1)
    response = client.post(f"/v1/jobs/{job.id}/cancel", headers=_ACME)
    assert response.status_code == 200
    assert response.json()["state"] == "running" and response.json()["cancel_requested"] is True


def test_cancelling_an_import_goes_through_the_import_and_settles_its_status(_wiring):
    response = client.post("/v1/tenants/acme/imports", json=_import_body(), headers={"Prefer": "wait=0"})
    job_id = response.json()["job_id"]

    cancelled = client.post(f"/v1/jobs/{job_id}/cancel", headers=_ACME)

    assert cancelled.status_code == 200 and cancelled.json()["state"] == "cancelled"
    assert client.get(f"/v1/tenants/acme/imports/{job_id}").json()["state"] == "canceled"
    assert _wiring == [("imports", "delete")]


# -- the list -------------------------------------------------------------------------------------


def test_the_tenant_list_pages_and_filters():
    ids = {_enqueue(key=f"k{i}").id for i in range(3)}
    _enqueue(tenant=_OTHER_TENANT_ID, key="theirs")
    job_submit.job_queue().claim("w", [_EXPORT], limit=1)

    page = client.get("/v1/tenants/acme/jobs", params={"limit": 2})
    assert page.status_code == 200
    body = page.json()
    assert len(body["jobs"]) == 2 and body["has_more"] is True and body["limit"] == 2
    rest = client.get("/v1/tenants/acme/jobs", params={"limit": 2, "cursor": body["next_cursor"]}).json()
    assert rest["has_more"] is False and rest["next_cursor"] is None
    assert {j["id"] for j in body["jobs"] + rest["jobs"]} == ids

    running = client.get("/v1/tenants/acme/jobs", params={"state": "running"}).json()["jobs"]
    assert [j["state"] for j in running] == ["running"]
    both = client.get("/v1/tenants/acme/jobs", params={"state": "queued,running"}).json()["jobs"]
    assert len(both) == 3
    assert client.get("/v1/tenants/acme/jobs", params={"kind": "import.spec"}).json()["jobs"] == []


def test_the_list_refuses_an_unknown_state_and_a_bad_cursor():
    assert client.get("/v1/tenants/acme/jobs", params={"state": "done"}).status_code == 422
    assert client.get("/v1/tenants/acme/jobs", params={"cursor": "nope"}).status_code == 400


def test_an_sdk_publish_is_cancelled_by_whoever_may_publish():
    """JOB-1.17 (#8000): the ``sdk`` family's cancel needs ``versions:publish``."""
    from app.job_routes import CANCEL_PERMISSIONS
    from app.permissions import Action, Resource

    assert CANCEL_PERMISSIONS["sdk"] == (Resource.VERSIONS, Action.PUBLISH)
