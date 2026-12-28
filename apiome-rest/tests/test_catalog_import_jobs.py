"""The ``import.catalog`` job kind: the synchronous catalog imports run by the worker (JOB-1.13, #7996).

``tests/conftest.py`` gives every test an in-memory queue and document store and turns on
``catalog_import_jobs._run_inline``, which claims the submitted job and runs the handler in the
calling thread. Tests here that play the worker themselves turn it off.
"""

from __future__ import annotations

import asyncio
import base64
from typing import Any, Dict, List

import pytest

from app import catalog_import_jobs as cij
from app import job_submit
from app.import_source_pipeline import ImportRunArtifacts, build_job_error, run_adapter_import_job
from app.job_contract import MAX_RESULT_BYTES, JobState
from app.job_handlers import MODE_PROCESS, ON_LIMIT_FAIL, NonRetryableJobError, default_registry
from app.models import SpecImportJobResult, SpecImportJobStatus
from app.plan_limits import PlanLimitReached

_TENANT = "550e8400-e29b-41d4-a716-446655440000"
_SDL = b"type Query { order(id: ID!): Order }\ntype Order { id: ID! total: Float }\n"


def _payload(document: bytes = b"openapi: 3.1.0\n", **extra: Any) -> Dict[str, Any]:
    """A pipeline payload as the callers build it."""
    return {
        "tenant_id": _TENANT,
        "user_id": "user-1",
        "filename": "orders.yaml",
        "document_base64": base64.standard_b64encode(document).decode("ascii"),
        "rest_job_id": "reupload-item-1",
        "metadata": {"source_kind": "openapi", "version": {"version_id": "2"}, "existing_project_id": "item-1"},
        **extra,
    }


class _Pipeline:
    """Stands in for ``run_adapter_import_job``: records each call and answers a completed import."""

    def __init__(self, status: SpecImportJobStatus | None = None) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.status = status

    async def __call__(self, adapter: Any, payload: Dict[str, Any], **kwargs: Any) -> SpecImportJobStatus:
        self.calls.append({"adapter": adapter.key, "payload": payload, "kwargs": kwargs})
        if self.status is not None:
            return self.status
        return SpecImportJobStatus(
            job_id=payload["rest_job_id"],
            state="completed",
            percent=100,
            result=SpecImportJobResult(project_id="item-1", version_id="2", version_record_id="rev-2"),
        )


@pytest.fixture
def pipeline(monkeypatch) -> _Pipeline:
    recorder = _Pipeline()
    monkeypatch.setattr("app.import_source_pipeline.run_adapter_import_job", recorder)
    return recorder


def _only_job():
    """The one ``import.catalog`` job in the test's queue."""
    jobs = [job for job in job_submit.job_queue()._jobs.values() if job.kind == "import.catalog"]
    assert len(jobs) == 1
    return jobs[0]


# -------------------------------------------------------------------------------------------------
# The kind and its handler
# -------------------------------------------------------------------------------------------------


def test_the_kind_runs_once_in_a_child_process_with_its_limits(monkeypatch):
    monkeypatch.setattr(cij.settings, "catalog_import_time_limit_seconds", 120.0)
    monkeypatch.setattr(cij.settings, "catalog_import_max_concurrent_workers", 3)
    (handler,) = cij.catalog_import_handlers()
    assert handler.name == "import.catalog" and cij.IMPORT_CATALOG.max_attempts == 1
    assert handler.mode == MODE_PROCESS and handler.handler == "app.catalog_import_jobs:run_catalog_import_job"
    assert handler.time_limit_seconds == 120.0 and handler.on_limit == ON_LIMIT_FAIL
    assert handler.max_running == 3
    monkeypatch.setattr(cij.settings, "catalog_import_time_limit_seconds", 0.0)
    assert cij.catalog_import_handlers()[0].time_limit_seconds is None
    assert "import.catalog" in default_registry()


def test_the_handler_reads_the_document_back_and_runs_the_pipeline(pipeline):
    document = job_submit.stash_job_document(_TENANT, b"openapi: 3.1.0\n")
    pipeline_payload = {key: value for key, value in _payload().items() if key != "document_base64"}

    result = cij.run_catalog_import_job(
        {"adapter_key": "openapi", "document": document, "pipeline": pipeline_payload, "artifacts": False},
        {"job_id": "job-1"},
    )

    (call,) = pipeline.calls
    assert call["adapter"] == "openapi" and call["kwargs"] == {}
    assert base64.standard_b64decode(call["payload"]["document_base64"]) == b"openapi: 3.1.0\n"
    assert call["payload"]["metadata"] == pipeline_payload["metadata"]
    assert result["status"]["state"] == "completed"
    assert result["status"]["result"]["version_record_id"] == "rev-2"


def test_the_handler_refuses_for_good_an_unknown_importer_or_a_lost_document():
    with pytest.raises(NonRetryableJobError, match="no importer"):
        cij.run_catalog_import_job({"adapter_key": "no-such-format", "document": {}}, {"job_id": "j"})
    with pytest.raises(NonRetryableJobError, match="no document reference"):
        cij.run_catalog_import_job({"adapter_key": "openapi", "document": {}}, {"job_id": "j"})


def test_a_result_over_the_row_limit_goes_to_object_storage(monkeypatch):
    big = SpecImportJobStatus(
        job_id="j",
        state="completed",
        percent=100,
        summary={"notes": "x" * (MAX_RESULT_BYTES + 1)},
        result=SpecImportJobResult(project_id="item-1", version_record_id="rev-2"),
    )
    monkeypatch.setattr("app.import_source_pipeline.run_adapter_import_job", _Pipeline(big))

    final = cij.run_catalog_import("openapi", _payload())

    job = _only_job()
    assert job.state is JobState.SUCCEEDED
    assert job.result == {"state": "completed"}
    assert job.result_ref and job.result_ref.startswith(_TENANT + "/")
    # The caller reads the full status back from the store.
    assert final.state == "completed" and final.result.version_record_id == "rev-2"
    assert final.summary == {"notes": "x" * (MAX_RESULT_BYTES + 1)}


def test_a_small_result_stays_in_the_row(pipeline):
    cij.run_catalog_import("openapi", _payload())
    job = _only_job()
    assert job.result_ref is None and job.result["status"]["state"] == "completed"


# -------------------------------------------------------------------------------------------------
# The caller side
# -------------------------------------------------------------------------------------------------


def test_a_catalog_import_is_a_job_for_the_tenant_with_its_document_in_object_storage(pipeline):
    final = cij.run_catalog_import("openapi", _payload())

    assert final.state == "completed" and final.result.version_record_id == "rev-2"
    job = _only_job()
    assert job.tenant_id == _TENANT
    assert job.payload["adapter_key"] == "openapi" and job.payload["artifacts"] is False
    # The payload carries the document by reference only.
    assert "document_base64" not in job.payload["pipeline"]
    assert job.payload["pipeline"]["rest_job_id"] == "reupload-item-1"
    assert job_submit.load_job_document(job.payload["document"]) == b"openapi: 3.1.0\n"


def test_a_document_of_no_tenant_is_filed_under_the_platform(pipeline):
    payload = _payload()
    del payload["tenant_id"]
    cij.run_catalog_import("openapi", payload)
    job = _only_job()
    assert job.tenant_id is None and job.payload["document"]["tenant_id"] == cij.PLATFORM_DOCUMENT_OWNER


def test_a_failed_import_comes_back_as_the_pipelines_own_status(monkeypatch):
    failed = SpecImportJobStatus(job_id="j", state="failed", error=build_job_error("INPUT_MALFORMED", "bad yaml"))
    monkeypatch.setattr("app.import_source_pipeline.run_adapter_import_job", _Pipeline(failed))

    final = cij.run_catalog_import("openapi", _payload())

    assert final.state == "failed" and final.error.code == "INPUT_MALFORMED"
    assert _only_job().state is JobState.SUCCEEDED  # the job did its work: the document is bad


def test_a_failed_job_comes_back_as_a_failed_import():
    final = cij.run_catalog_import("no-such-format", _payload())

    assert final.state == "failed" and final.error.code == "INTERNAL_WORKER_FAULT"
    assert "no importer is registered" in final.error.message
    assert final.job_id == "reupload-item-1"
    assert _only_job().state is JobState.FAILED


def test_bad_base64_is_refused_before_anything_is_queued():
    payload = _payload()
    payload["document_base64"] = "not base64!"
    final = cij.run_catalog_import("openapi", payload)
    assert final.state == "failed" and "not valid base64" in final.error.message
    assert not job_submit.job_queue()._jobs


def test_an_import_with_no_worker_is_cancelled_when_the_wait_runs_out(monkeypatch):
    monkeypatch.setattr(cij, "_run_inline", False)

    final = cij.run_catalog_import("openapi", _payload(), wait_seconds=0)

    assert final.state == "failed" and "did not finish within 0 s" in final.error.message
    assert _only_job().state is JobState.CANCELLED  # it will not run later, unseen


def test_the_caller_waits_for_the_worker(monkeypatch, pipeline):
    """A worker that finishes the job while the caller waits hands its result back."""
    monkeypatch.setattr(cij, "_run_inline", False)
    import threading

    def worker() -> None:
        while not job_submit.job_queue()._jobs:
            threading.Event().wait(0.01)
        cij._play_worker(_only_job())

    thread = threading.Thread(target=worker)
    thread.start()
    final = cij.run_catalog_import("openapi", _payload(), wait_seconds=10)
    thread.join(5)

    assert final.state == "completed" and final.result.version_record_id == "rev-2"


def test_a_cancelled_job_comes_back_canceled(monkeypatch):
    monkeypatch.setattr(cij, "_run_inline", False)
    original_wait = cij._wait

    def cancel_then_wait(job_id: str, seconds: float):
        job_submit.cancel_job(job_id)
        return original_wait(job_id, seconds)

    monkeypatch.setattr(cij, "_wait", cancel_then_wait)
    final = cij.run_catalog_import("openapi", _payload(), wait_seconds=1)
    assert final.state == "canceled" and "cancelled" in final.error.message


def test_a_job_that_finished_just_as_the_wait_ran_out_keeps_its_result(monkeypatch, pipeline):
    """The worker completes the job between the caller's last read and its cancel."""
    monkeypatch.setattr(cij, "_run_inline", False)

    def finish_after_last_read(job_id: str, seconds: float):
        last_read = job_submit.get_job(job_id)
        cij._play_worker(last_read)
        return last_read  # still ``queued`` as the caller last saw it

    monkeypatch.setattr(cij, "_wait", finish_after_last_read)
    final = cij.run_catalog_import("openapi", _payload(), wait_seconds=0)

    assert final.state == "completed" and final.result.version_record_id == "rev-2"
    assert _only_job().state is JobState.SUCCEEDED


def _claim_for_a_worker():
    """Claim the submitted job as a worker would, leaving it ``running``."""
    (claimed,) = job_submit.job_queue().claim("worker-1", [cij.IMPORT_CATALOG], limit=1)
    return claimed


def test_a_running_job_is_stopped_and_the_caller_hears_it_may_have_written(monkeypatch):
    monkeypatch.setattr(cij, "_run_inline", False)
    waits: List[float] = []
    claims: List[Any] = []

    def worker_holds_it(job_id: str, seconds: float):
        waits.append(seconds)
        if not claims:
            claims.append(_claim_for_a_worker())
        elif job_submit.get_job(job_id).cancel_requested:
            job_submit.job_queue().cancelled(claims[0])  # the runner kills the child at its heartbeat
        return job_submit.get_job(job_id)

    monkeypatch.setattr(cij, "_wait", worker_holds_it)
    final = cij.run_catalog_import("openapi", _payload(), wait_seconds=0)

    assert final.state == "failed" and "was stopped" in final.error.message
    assert "may have written part of its work" in final.error.message
    assert waits == [0.0, cij._cancel_settle_seconds()]
    assert _only_job().state is JobState.CANCELLED


def test_a_running_job_that_does_not_stop_is_reported_as_still_running(monkeypatch):
    monkeypatch.setattr(cij, "_run_inline", False)
    claims: List[Any] = []

    def worker_holds_it(job_id: str, seconds: float):
        if not claims:
            claims.append(_claim_for_a_worker())
        return job_submit.get_job(job_id)

    monkeypatch.setattr(cij, "_wait", worker_holds_it)
    final = cij.run_catalog_import("openapi", _payload(), wait_seconds=0)

    job = _only_job()
    assert final.state == "failed" and "still running" in final.error.message
    assert f"check job {job.id}" in final.error.message
    assert job.state is JobState.RUNNING and job.cancel_requested


def test_the_cancel_settle_time_covers_a_heartbeat_and_the_kill_grace(monkeypatch):
    monkeypatch.setattr(cij.settings, "job_child_kill_grace_seconds", 7.0)
    assert cij._cancel_settle_seconds() == cij.IMPORT_CATALOG.lease_seconds / 3.0 + 7.0 + 5.0


def test_a_dry_run_hands_back_the_same_model_and_fingerprint_as_the_pipeline():
    """The refresh dry run's artifacts survive the trip through the job result."""
    payload = {
        "filename": "schema.graphql",
        "document_base64": base64.standard_b64encode(_SDL).decode("ascii"),
        "rest_job_id": "refresh-dry-run-graphql",
        "metadata": {"source_kind": "graphql", "options": {"dry_run": True}},
    }
    from app.import_source import get_import_source

    direct = ImportRunArtifacts()
    asyncio.run(run_adapter_import_job(get_import_source("graphql"), dict(payload), artifacts=direct))

    artifacts = ImportRunArtifacts()
    final = cij.run_catalog_import("graphql", payload, artifacts=artifacts)

    assert final.state == "completed"
    assert artifacts.adapter_key == "graphql"
    assert artifacts.fingerprint == direct.fingerprint
    assert artifacts.model == direct.model
    assert _only_job().payload["artifacts"] is True


# -------------------------------------------------------------------------------------------------
# The plan's limit (#8118)
# -------------------------------------------------------------------------------------------------


def test_an_import_the_plan_has_no_room_for_starts_no_job(pipeline, monkeypatch):
    seen: List[Dict[str, Any]] = []

    def _full(**kwargs: Any) -> None:
        seen.append(kwargs)
        raise PlanLimitReached("You have 5 API Library items, and your free plan allows 5.")

    monkeypatch.setattr("app.plan_limits.refuse_import_without_room", _full)
    with pytest.raises(PlanLimitReached, match="API Library items"):
        cij.run_catalog_import("openapi", _payload(connector_source={"connector_id": "c-1"}))
    assert pipeline.calls == []
    assert not [job for job in job_submit.job_queue()._jobs.values() if job.kind == "import.catalog"]
    # A gateway's OpenAPI document becomes a library item, not a project.
    assert seen[0]["force_library"] is True and seen[0]["user_id"] == "user-1"


def test_a_last_place_taken_while_the_job_waited_is_the_same_refusal(monkeypatch):
    message = "You have 5 API Library items, and your free plan allows 5."
    failed = SpecImportJobStatus(
        job_id="j", state="failed", percent=90, error=build_job_error("PLAN_LIMIT_REACHED", message)
    )
    monkeypatch.setattr("app.import_source_pipeline.run_adapter_import_job", _Pipeline(failed))
    with pytest.raises(PlanLimitReached, match="your free plan allows 5"):
        cij.run_catalog_import("openapi", _payload())
