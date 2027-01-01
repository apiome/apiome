"""Specification import as a queued job (JOB-1.6, #7904): submit, run, run twice, cancel.

The conftest runs accepted imports inline for the route tests. These tests turn that off and
play the worker themselves, so the two halves — the API that submits, the handler that runs —
are seen apart.
"""

from __future__ import annotations

import asyncio
import base64
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import job_submit
from app import spec_import_engine as sie
from app.auth import validate_authentication
from app.config import settings
from app.database import db
from app.job_contract import JobState
from app.job_handlers import MODE_PROCESS, ON_LIMIT_FAIL, default_registry
from app.main import app
from app.models import SpecImportJobStatus
from app.spec_import_jobs import IMPORT_SPEC, import_handlers, run_spec_import_job

client = TestClient(app)

_TENANT_ID = "550e8400-e29b-41d4-a716-446655440000"
_DOCUMENT = b"openapi: 3.1.0\ninfo: {title: Payments, version: 1.0.0}\npaths: {}\n"


@pytest.fixture(autouse=True)
def _auth_and_no_inline_run(monkeypatch):
    app.dependency_overrides[validate_authentication] = lambda tenant_slug: {
        "tenant_id": _TENANT_ID,
        "tenant_slug": tenant_slug,
        "user_id": "660e8400-e29b-41d4-a716-446655440001",
        "auth_method": "jwt",
    }
    monkeypatch.setattr(sie, "_run_inline", False)
    sie._jobs.clear()
    yield
    sie._jobs.clear()


def _body(source_kind: str = "openapi-3") -> dict:
    return {
        "metadata": {
            "source_kind": source_kind,
            "project": {"name": "Payments", "slug": "payments-api"},
            "version": {"version_id": "1.0.0"},
            "options": {},
        },
        "document_base64": base64.standard_b64encode(_DOCUMENT).decode("ascii"),
        "filename": "spec.yaml",
        "content_type": "application/yaml",
    }


def _start(source_kind: str = "openapi-3") -> str:
    response = client.post("/v1/tenants/acme/imports", json=_body(source_kind))
    assert response.status_code == 202, response.text
    return response.json()["job_id"]


def _poll(job_id: str) -> dict:
    response = client.get(f"/v1/tenants/acme/imports/{job_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _completing_worker(calls: list):
    async def _worker(payload: dict) -> dict:
        calls.append(payload)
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


def _run_as_worker(job_id: str) -> dict:
    """Run the queued job's handler body, as the worker's child process would."""
    job = job_submit.get_job(job_id)
    return asyncio.run(sie.run_import_job(job.id, dict(job.payload)))


# -- the API submits ---------------------------------------------------------------------------


def test_a_start_request_enqueues_one_job_and_runs_nothing(monkeypatch):
    """#7567 / #7548: accepting an import starts no importer and no pipeline in the API."""
    calls: list = []
    monkeypatch.setattr(sie, "_worker_runner", _completing_worker(calls))

    job_id = _start()

    job = job_submit.get_job(job_id)
    assert job is not None and job.kind == IMPORT_SPEC.name and job.state == JobState.QUEUED
    assert job.tenant_id == _TENANT_ID and job.max_attempts == 1
    assert calls == []
    assert _poll(job_id)["state"] == "queued"


def test_the_job_payload_carries_a_reference_not_the_document():
    job = job_submit.get_job(_start())
    payload = job.payload
    assert "document_base64" not in payload and "document_path" not in payload
    assert payload["document"]["size_bytes"] == len(_DOCUMENT)
    assert payload["bytes_in"] == len(_DOCUMENT)
    assert payload["metadata"]["project"]["slug"] == "payments-api"
    assert job_submit.load_job_document(payload["document"]) == _DOCUMENT


def test_the_api_keeps_no_import_record_in_memory(monkeypatch):
    """#7547: neither a queued job nor a finished one leaves a record in the process."""
    monkeypatch.setattr(sie, "_worker_runner", _completing_worker([]))
    job_id = _start()
    assert sie._jobs == {}

    assert _run_as_worker(job_id) == {"state": "completed", "outcome": "imported"}

    assert sie._jobs == {}
    assert _poll(job_id)["state"] == "completed"


def test_a_non_openapi_start_runs_no_pipeline_in_the_request(monkeypatch):
    """#7567: the in-process adapter pipeline is not called while the request is answered."""

    async def _must_not_run(*_args, **_kwargs):  # pragma: no cover - the assertion is that it is not called
        raise AssertionError("the import pipeline ran in the API process")

    monkeypatch.setattr(sie, "run_adapter_import_job", _must_not_run)

    job_id = _start("json-schema")

    assert job_submit.get_job(job_id).state == JobState.QUEUED


def test_a_bulk_of_imports_queues_instead_of_starting_workers(monkeypatch):
    """#7548: many accepted imports are many queued jobs; none starts an importer."""
    calls: list = []
    monkeypatch.setattr(sie, "_worker_runner", _completing_worker(calls))

    job_ids = {_start() for _ in range(8)}

    assert len(job_ids) == 8 and calls == []
    assert all(job_submit.get_job(job_id).state == JobState.QUEUED for job_id in job_ids)


def test_an_upload_is_stored_and_its_tempfile_removed(tmp_path):
    from app.models import SpecImportStartMetadata

    path = tmp_path / "upload.yaml"
    path.write_bytes(_DOCUMENT)
    metadata = SpecImportStartMetadata.model_validate(_body()["metadata"])

    accepted = asyncio.run(
        sie.schedule_spec_import_from_path(
            "acme", _TENANT_ID, "user-1", metadata, document_path=str(path), filename="upload.yaml", content_type=None
        )
    )

    assert not path.exists()
    payload = job_submit.get_job(accepted.job_id).payload
    assert job_submit.load_job_document(payload["document"]) == _DOCUMENT
    assert payload["bytes_in"] == len(_DOCUMENT)


def test_metadata_too_large_to_queue_is_a_413():
    body = _body()
    body["metadata"]["project"]["description"] = "x" * (70 * 1024)
    response = client.post("/v1/tenants/acme/imports", json=body)
    # Either the model's own length limit (422) or the queue's payload limit (413) refuses it;
    # what matters is that nothing was queued.
    assert response.status_code in (413, 422), response.text


def test_a_document_the_store_refuses_as_too_large_is_a_413(monkeypatch):
    from app.document_store import DocumentTooLarge

    def _refuse(*_args, **_kwargs):
        raise DocumentTooLarge(1024)

    monkeypatch.setattr(job_submit, "stash_job_document", _refuse)

    response = client.post("/v1/tenants/acme/imports", json=_body())

    assert response.status_code == 413, response.text
    assert "1024 bytes" in response.json()["detail"]


def test_a_document_store_failure_is_a_503(monkeypatch):
    from app.document_store import DocumentStoreError

    def _down(*_args, **_kwargs):
        raise DocumentStoreError("The storage directory could not be read (OSError).")

    monkeypatch.setattr(job_submit, "stash_job_document", _down)

    response = client.post("/v1/tenants/acme/imports", json=_body())

    assert response.status_code == 503, response.text
    assert "storage directory" not in response.text


# -- the handler runs --------------------------------------------------------------------------


def test_a_hard_stop_removes_the_document_tempfile(monkeypatch):
    """SIGTERM ends the child with ``os._exit``, which skips the ``finally`` that removes it."""
    import os
    import signal

    from app import spec_import_jobs

    path = sie._write_document_tempfile(_DOCUMENT, "spec.yaml")
    assert os.path.exists(path) and path in sie._document_tempfiles
    handlers: dict = {}
    exits: list = []
    monkeypatch.setattr(signal, "signal", lambda signum, handler: handlers.update({signum: handler}))
    monkeypatch.setattr(os, "_exit", exits.append)
    monkeypatch.setattr(sie, "kill_import_subprocesses", lambda: None)

    spec_import_jobs._stop_on_sigterm()
    handlers[signal.SIGTERM](signal.SIGTERM, None)

    assert not os.path.exists(path)
    assert sie._document_tempfiles == set()
    assert exits == [spec_import_jobs._EXIT_TERMINATED]


def test_the_handler_gives_the_importer_the_document_and_removes_it(monkeypatch):
    seen: dict = {}

    async def _worker(payload: dict) -> dict:
        with open(payload["document_path"], "rb") as handle:
            seen["document"] = handle.read()
        seen["path"] = payload["document_path"]
        return await _completing_worker([])(payload)

    monkeypatch.setattr(sie, "_worker_runner", _worker)
    job_id = _start()

    assert _run_as_worker(job_id) == {"state": "completed", "outcome": "imported"}

    assert seen["document"] == _DOCUMENT
    assert seen["path"].endswith(".yaml")
    import os

    assert not os.path.exists(seen["path"])
    assert seen["path"] not in sie._document_tempfiles
    final = _poll(job_id)
    assert final["result"]["project_slug"] == "payments-api"
    assert client.post(f"/v1/tenants/acme/imports/{job_id}/commit").status_code == 200


def test_a_failed_import_is_a_finished_job_with_the_failure_in_the_poll_payload(monkeypatch):
    async def _worker(_payload: dict) -> dict:
        return {"ok": False, "error": "document does not parse"}

    monkeypatch.setattr(sie, "_worker_runner", _worker)
    job_id = _start()

    assert _run_as_worker(job_id) == {"state": "failed", "outcome": "failed"}

    final = _poll(job_id)
    assert final["state"] == "failed"
    assert "document does not parse" in final["events"][0]["message"]


def test_a_second_run_of_a_finished_import_does_nothing(monkeypatch):
    calls: list = []
    monkeypatch.setattr(sie, "_worker_runner", _completing_worker(calls))
    job_id = _start()
    _run_as_worker(job_id)

    assert _run_as_worker(job_id) == {"state": "completed", "outcome": "imported", "replayed": True}

    assert len(calls) == 1


def test_a_run_cut_short_is_failed_not_repeated(monkeypatch):
    calls: list = []
    monkeypatch.setattr(sie, "_worker_runner", _completing_worker(calls))
    job_id = _start()
    # What a worker stopped mid-import leaves behind: the row says the import had started.
    db.upsert_async_job(
        job_id=job_id,
        kind="spec_import",
        tenant_slug="acme",
        state="running",
        status=SpecImportJobStatus(job_id=job_id, state="running", percent=40).model_dump(mode="json"),
    )

    assert _run_as_worker(job_id) == {"state": "failed", "outcome": "failed", "interrupted": True}

    assert calls == []
    final = _poll(job_id)
    assert final["state"] == "failed"
    assert "interrupted" in final["events"][0]["message"]
    assert final["error"]["correlation_id"]


def test_a_job_whose_document_is_gone_fails_with_a_reason(monkeypatch):
    calls: list = []
    monkeypatch.setattr(sie, "_worker_runner", _completing_worker(calls))
    job_id = _start()
    job_submit._document_store().objects.clear()

    assert _run_as_worker(job_id) == {"state": "failed", "outcome": "failed"}

    assert calls == []
    assert "no longer in the document store" in _poll(job_id)["events"][0]["message"]


def _flaky_store(monkeypatch, failures: int) -> list:
    """Make the shared store refuse the next ``failures`` writes of a *final* payload."""
    real = db.upsert_async_job
    refused: list = []

    def _upsert(**kwargs):
        if kwargs["state"] == "completed" and len(refused) < failures:
            refused.append(kwargs["job_id"])
            raise RuntimeError("database away")
        return real(**kwargs)

    monkeypatch.setattr(db, "upsert_async_job", _upsert)
    monkeypatch.setattr(sie, "_FINAL_WRITE_RETRY_SECONDS", 0)
    return refused


def test_the_final_payload_is_written_again_after_a_store_fault(monkeypatch):
    """The record is dropped when the run ends, so its last payload must reach the store."""
    monkeypatch.setattr(sie, "_worker_runner", _completing_worker([]))
    job_id = _start()
    # The best-effort mirror loses the final snapshot, and so does the first retry.
    refused = _flaky_store(monkeypatch, failures=2)

    assert _run_as_worker(job_id) == {"state": "completed", "outcome": "imported"}

    assert len(refused) == 2
    final = _poll(job_id)
    assert final["state"] == "completed"
    assert client.post(f"/v1/tenants/acme/imports/{job_id}/commit").status_code == 200


def test_a_final_payload_that_cannot_be_written_fails_the_job(monkeypatch):
    monkeypatch.setattr(sie, "_worker_runner", _completing_worker([]))
    job_id = _start()
    _flaky_store(monkeypatch, failures=99)

    with pytest.raises(RuntimeError, match="database away"):
        _run_as_worker(job_id)

    assert sie._jobs == {}


def test_an_empty_document_is_reported_as_missing_input(monkeypatch):
    seen: dict = {}

    async def _worker(payload: dict) -> dict:
        seen.update(payload)
        return {"ok": False, "error": "Import payload carries neither document_path nor document_base64."}

    monkeypatch.setattr(sie, "_worker_runner", _worker)
    from app.models import SpecImportStartJsonRequest

    body = SpecImportStartJsonRequest.model_validate({**_body(), "document_base64": ""})
    accepted = asyncio.run(sie.schedule_spec_import("acme", _TENANT_ID, "user-1", body))

    assert _run_as_worker(accepted.job_id) == {"state": "failed", "outcome": "failed"}
    assert "document_path" not in seen


def test_the_process_handler_runs_the_job_by_its_queue_id(monkeypatch):
    """``run_spec_import_job(payload, info)`` is what the worker's child process calls."""
    calls: list = []
    monkeypatch.setattr(sie, "_worker_runner", _completing_worker(calls))
    job_id = _start()
    job = job_submit.get_job(job_id)
    info = {"job_id": job.id, "kind": job.kind, "tenant_id": job.tenant_id, "attempt": 1, "payload_version": 1}

    # Off the main thread, as in a test process: there the handler installs no signal handler.
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(run_spec_import_job, dict(job.payload), info).result(timeout=30)

    assert result == {"state": "completed", "outcome": "imported"}
    assert calls[0]["rest_job_id"] == job_id
    assert _poll(job_id)["state"] == "completed"


def test_the_import_kind_is_registered_with_its_caps():
    handler = default_registry().get("import.spec")
    assert handler is not None and handler.mode == MODE_PROCESS
    assert handler.handler == "app.spec_import_jobs:run_spec_import_job"
    assert handler.max_running == settings.spec_import_max_concurrent_workers
    assert handler.time_limit_seconds == settings.spec_import_time_limit_seconds
    assert handler.on_limit == ON_LIMIT_FAIL
    assert handler.kind.max_attempts == 1


def test_a_time_limit_of_zero_means_none(monkeypatch):
    monkeypatch.setattr(settings, "spec_import_time_limit_seconds", 0)
    monkeypatch.setattr(settings, "spec_import_max_concurrent_workers", 3)
    (handler,) = import_handlers()
    assert handler.time_limit_seconds is None and handler.max_running == 3


# -- cancel ------------------------------------------------------------------------------------


def test_cancelling_a_queued_import_ends_it_at_once(monkeypatch):
    calls: list = []
    monkeypatch.setattr(sie, "_worker_runner", _completing_worker(calls))
    job_id = _start()

    assert client.delete(f"/v1/tenants/acme/imports/{job_id}").status_code == 204

    assert job_submit.get_job(job_id).state == JobState.CANCELLED
    assert _poll(job_id)["state"] == "canceled"
    # A worker that somehow still ran it would find it settled.
    assert _run_as_worker(job_id) == {"state": "canceled", "outcome": None, "replayed": True}
    assert calls == []


def test_cancelling_a_running_import_asks_the_worker_to_stop():
    job_id = _start()
    (claimed,) = job_submit.job_queue().claim("worker-1", [IMPORT_SPEC], limit=1)
    assert claimed.id == job_id

    assert client.delete(f"/v1/tenants/acme/imports/{job_id}").status_code == 204

    job = job_submit.get_job(job_id)
    assert job.state == JobState.RUNNING and job.cancel_requested
    assert db.async_job_cancel_requested(job_id)


def test_cancelling_another_tenants_import_is_a_404():
    job_id = _start()
    assert client.delete(f"/v1/tenants/other/imports/{job_id}").status_code == 404
    assert job_submit.get_job(job_id).state == JobState.QUEUED


def test_a_cancel_made_while_queued_is_honoured_when_the_job_starts(monkeypatch):
    """The queue's own cancel can fail (store away); the flag on the row still stops the run."""
    calls: list = []
    monkeypatch.setattr(sie, "_worker_runner", _completing_worker(calls))
    job_id = _start()
    db.request_async_job_cancel(job_id, "acme", "spec_import")

    assert _run_as_worker(job_id) == {"state": "canceled", "outcome": None}

    assert calls == []
    assert _poll(job_id)["state"] == "canceled"


def test_the_cancel_watcher_marks_the_run_and_kills_its_importer(monkeypatch):
    monkeypatch.setattr(sie, "_CANCEL_POLL_SECONDS", 0.01)
    job_id = _start()
    # A stand-in importer, leading its own process group as the real one does.
    importer = subprocess.Popen(["sleep", "30"], start_new_session=True)  # noqa: S603, S607
    try:
        sie._jobs[job_id] = sie._JobRecord(
            tenant_slug="acme",
            job_id=job_id,
            state="running",
            status=SpecImportJobStatus(job_id=job_id, state="running", percent=10),
            proc=SimpleNamespace(pid=importer.pid, returncode=None),
        )
        stop = threading.Event()
        watcher = threading.Thread(target=sie._watch_cancel_requests, args=(job_id, stop), daemon=True)
        watcher.start()
        assert not sie._jobs[job_id].cancel_requested

        db.request_async_job_cancel(job_id, "acme", "spec_import")
        watcher.join(timeout=10)

        assert not watcher.is_alive()
        assert sie._jobs[job_id].cancel_requested
        assert importer.wait(timeout=10) != 0
    finally:
        importer.kill()


def test_the_cancel_watcher_stops_when_the_import_ends(monkeypatch):
    monkeypatch.setattr(sie, "_CANCEL_POLL_SECONDS", 0.01)
    stop = threading.Event()
    watcher = threading.Thread(target=sie._watch_cancel_requests, args=("no-such-job", stop), daemon=True)
    watcher.start()
    stop.set()
    watcher.join(timeout=10)
    assert not watcher.is_alive()


# -- a job the worker lost -----------------------------------------------------------------------


def test_a_job_the_queue_failed_is_reported_failed_with_the_queues_error():
    """A child killed at its time limit writes nothing; the poll takes the outcome from the queue."""
    job_id = _start()
    queue = job_submit.job_queue()
    (claimed,) = queue.claim("worker-1", [IMPORT_SPEC], limit=1)
    assert _poll(job_id)["state"] == "queued"
    queue.fail(claimed, "time limit of 1800 s exceeded", retryable=False)

    final = _poll(job_id)

    assert final["state"] == "failed"
    assert "time limit of 1800 s exceeded" in final["events"][0]["message"]
    # Settled once: the row itself now says so.
    assert db.get_async_job(job_id, "acme", "spec_import")["state"] == "failed"


def test_a_job_the_queue_cancelled_is_reported_canceled():
    job_id = _start()
    queue = job_submit.job_queue()
    (claimed,) = queue.claim("worker-1", [IMPORT_SPEC], limit=1)
    queue.request_cancel(job_id)
    queue.cancelled(claimed)

    assert _poll(job_id)["state"] == "canceled"


def test_a_running_job_is_left_alone():
    job_id = _start()
    job_submit.job_queue().claim("worker-1", [IMPORT_SPEC], limit=1)
    assert _poll(job_id)["state"] == "queued"


def test_a_poll_survives_a_queue_that_cannot_be_read(monkeypatch):
    job_id = _start()

    def _down(_job_id):
        raise RuntimeError("database away")

    monkeypatch.setattr(job_submit, "get_job", _down)
    assert _poll(job_id)["state"] == "queued"


def test_a_final_payload_written_meanwhile_wins_over_the_queues_state(monkeypatch):
    """The worker writes its payload before the queue records the outcome: never overwrite it."""
    calls: list = []
    monkeypatch.setattr(sie, "_worker_runner", _completing_worker(calls))
    job_id = _start()
    queue = job_submit.job_queue()
    (claimed,) = queue.claim("worker-1", [IMPORT_SPEC], limit=1)
    stale = SpecImportJobStatus(job_id=job_id, state="running", percent=50)
    asyncio.run(sie.run_import_job(job_id, dict(claimed.job.payload)))
    queue.fail(claimed, "recorded late", retryable=False)

    settled = asyncio.run(sie._settle_lost_job("acme", job_id, stale))

    assert settled.state == "completed"
