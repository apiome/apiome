"""The ``sdk.publish`` job kind (JOB-1.17, #8000).

The handler runs one publish in the worker and is idempotent on version and target: a retried or
reclaimed job never claims a second version and never uploads twice.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from unittest.mock import patch

import pytest

from app.job_handlers import MODE_THREAD, JobContext, NonRetryableJobError, default_registry
from app.sdk_publish_jobs import (
    ERROR_INTERRUPTED,
    SDK_PUBLISH,
    publish_handlers,
    publish_payload,
    publish_run_id,
    run_sdk_publish_job,
)
from app.sdk_publish_pipeline import (
    RUN_STATUS_DRY_RUN,
    RUN_STATUS_FAILED,
    RUN_STATUS_IN_PROGRESS,
    RUN_STATUS_PUBLISHED,
    PublishContext,
    PublishError,
    PublishOutcome,
)

_TENANT = "11111111-1111-4111-8111-111111111111"
_PROJECT = "22222222-2222-4222-8222-222222222222"
_USER = "33333333-3333-4333-8333-333333333333"
_REVISION = "44444444-4444-4444-8444-444444444444"
_JOB = "88888888-8888-4888-8888-888888888888"

_CONTEXT = PublishContext(
    tenant_id=_TENANT,
    tenant_slug="acme",
    project_id=_PROJECT,
    project_slug="widgets",
    version_record_id=_REVISION,
    version_line="1.4.2",
    actor_id=_USER,
)


class _Source:
    """A loaded export source."""

    api = object()
    version_record_id = _REVISION
    source_text = "{}"
    source_format = "openapi-3.1"


def _payload(**changes: Any) -> Dict[str, Any]:
    payload = publish_payload(
        _CONTEXT, ecosystem="npm", dry_run=False, actor_label="dev@acme.test", apiome_version="1.2.3"
    )
    payload.update(changes)
    return payload


def _context(payload: Optional[Dict[str, Any]] = None, attempt: int = 1) -> JobContext:
    return JobContext(
        job_id=_JOB,
        kind=SDK_PUBLISH.name,
        tenant_id=_TENANT,
        attempt=attempt,
        payload=payload if payload is not None else _payload(),
    )


def _outcome(**fields: Any) -> PublishOutcome:
    values: Dict[str, Any] = {
        "run_id": publish_run_id(_JOB),
        "status": RUN_STATUS_PUBLISHED,
        "dry_run": False,
        "ecosystem": "npm",
        "package_name": "@acme/widgets-sdk",
        "package_version": "1.4.3",
        "release_series": "1.4",
        "regen_counter": 3,
        "version_line": "1.4.2",
        "registry_url": "https://registry.npmjs.org",
        "credential_scope": "tenant",
    }
    values.update(fields)
    return PublishOutcome(**values)


def _row(status: str, **fields: Any) -> Dict[str, Any]:
    """A stored ``sdk_publish_runs`` row."""
    row: Dict[str, Any] = {
        "id": publish_run_id(_JOB),
        "project_id": _PROJECT,
        "status": status,
        "dry_run": False,
        "ecosystem": "npm",
        "package_name": "@acme/widgets-sdk",
        "package_version": "1.4.3",
        "release_series": "1.4",
        "regen_counter": 3,
        "version_line": "1.4.2",
        "registry_url": "https://registry.npmjs.org",
        "credential_scope": "tenant",
        "log": [{"at": "2026-12-12T00:00:00+00:00", "step": "claim", "level": "info", "message": "Claimed"}],
    }
    row.update(fields)
    return row


def _published_revision():
    return patch(
        "app.sdk_publish_jobs.db.get_version_core", return_value={"id": _REVISION, "published": True}
    )


# ── The kind ─────────────────────────────────────────────────────────────────────────────────


def test_the_kind_is_registered_on_a_thread_with_two_attempts():
    (handler,) = publish_handlers()
    assert handler.kind is SDK_PUBLISH
    assert handler.mode == MODE_THREAD
    assert SDK_PUBLISH.max_attempts == 2
    assert "sdk.publish" in default_registry()


def test_the_run_id_is_the_jobs_own():
    assert publish_run_id(_JOB) == publish_run_id(_JOB)
    assert publish_run_id(_JOB) != publish_run_id("99999999-9999-4999-8999-999999999999")


def test_the_payload_is_ids_and_options_only():
    payload = _payload()
    assert set(payload) == {
        "tenant_id",
        "tenant_slug",
        "project_id",
        "project_slug",
        "version_record_id",
        "version_line",
        "actor_id",
        "actor_label",
        "ecosystem",
        "dry_run",
        "apiome_version",
    }
    assert payload["dry_run"] is False


@pytest.mark.parametrize("missing", ["tenant_id", "project_id", "version_record_id", "ecosystem"])
def test_a_payload_without_its_ids_fails_for_good(missing):
    with pytest.raises(NonRetryableJobError):
        run_sdk_publish_job(_context(_payload(**{missing: None})))


# ── A first run ──────────────────────────────────────────────────────────────────────────────


def test_a_first_run_publishes_under_the_jobs_run_id_and_audits():
    with patch("app.sdk_publish_jobs.db.get_sdk_publish_run", return_value=None), patch(
        "app.export_source.load_export_source", return_value=_Source()
    ) as load, _published_revision(), patch(
        "app.sdk_publish_jobs.publish", return_value=_outcome()
    ) as run, patch("app.sdk_publish_jobs.db.write_access_audit") as audit:
        result = run_sdk_publish_job(_context())
    assert load.call_args.args == (_TENANT, _PROJECT, _REVISION)
    kwargs = run.call_args.kwargs
    assert kwargs["run_id"] == publish_run_id(_JOB)
    assert (kwargs["ecosystem"], kwargs["dry_run"], kwargs["apiome_version"]) == ("npm", False, "1.2.3")
    assert kwargs["context"] == _CONTEXT
    assert result["run"]["status"] == RUN_STATUS_PUBLISHED
    assert result["run"]["package_version"] == "1.4.3"
    assert "replayed" not in result and "interrupted" not in result
    detail = audit.call_args.kwargs
    assert (detail["action"], detail["actor_id"], detail["actor_label"]) == (
        "sdk.package_publish",
        _USER,
        "dev@acme.test",
    )
    assert detail["detail"]["versionRecordId"] == _REVISION


def test_an_audit_failure_never_fails_the_publish():
    with patch("app.sdk_publish_jobs.db.get_sdk_publish_run", return_value=None), patch(
        "app.export_source.load_export_source", return_value=_Source()
    ), _published_revision(), patch("app.sdk_publish_jobs.publish", return_value=_outcome()), patch(
        "app.sdk_publish_jobs.db.write_access_audit", side_effect=RuntimeError("audit down")
    ):
        assert run_sdk_publish_job(_context())["run"]["status"] == RUN_STATUS_PUBLISHED


def test_a_refusal_is_a_result_with_its_status_not_a_failed_job():
    refusal = PublishError("sdk-publish-version-unavailable", "taken", status_code=409, detail={"x": 1})
    with patch("app.sdk_publish_jobs.db.get_sdk_publish_run", return_value=None), patch(
        "app.export_source.load_export_source", return_value=_Source()
    ), _published_revision(), patch("app.sdk_publish_jobs.publish", side_effect=refusal), patch(
        "app.sdk_publish_jobs.db.write_access_audit"
    ) as audit:
        result = run_sdk_publish_job(_context())
    assert result == {
        "refusal": {"statusCode": 409, "code": "sdk-publish-version-unavailable", "message": "taken", "detail": {"x": 1}}
    }
    audit.assert_not_called()


def test_a_revision_unpublished_while_the_job_waited_is_refused():
    with patch("app.sdk_publish_jobs.db.get_sdk_publish_run", return_value=None), patch(
        "app.export_source.load_export_source", return_value=_Source()
    ), patch(
        "app.sdk_publish_jobs.db.get_version_core", return_value={"id": _REVISION, "published": False}
    ), patch("app.sdk_publish_jobs.publish") as run:
        result = run_sdk_publish_job(_context())
    assert result["refusal"]["code"] == "sdk-publish-not-published"
    assert result["refusal"]["statusCode"] == 400
    run.assert_not_called()


def test_a_source_that_no_longer_loads_is_refused_with_the_loaders_status():
    from app.export_source import ExportSourceError

    with patch("app.sdk_publish_jobs.db.get_sdk_publish_run", return_value=None), patch(
        "app.export_source.load_export_source", side_effect=ExportSourceError("gone", status_code=404)
    ), patch("app.sdk_publish_jobs.publish") as run:
        result = run_sdk_publish_job(_context())
    assert (result["refusal"]["code"], result["refusal"]["statusCode"]) == ("sdk-publish-source-unavailable", 404)
    run.assert_not_called()


def test_a_job_cancelled_before_it_started_does_nothing():
    context = _context()
    context.request_cancel()
    with patch("app.sdk_publish_jobs.db.get_sdk_publish_run", return_value=None), patch(
        "app.sdk_publish_jobs.publish"
    ) as run:
        assert run_sdk_publish_job(context) is None
    run.assert_not_called()


# ── Running twice ────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("status", [RUN_STATUS_PUBLISHED, RUN_STATUS_FAILED, RUN_STATUS_DRY_RUN])
def test_a_second_run_of_a_finished_publish_replays_it(status):
    with patch("app.sdk_publish_jobs.db.get_sdk_publish_run", return_value=_row(status)) as lookup, patch(
        "app.sdk_publish_jobs.publish"
    ) as run, patch("app.sdk_publish_jobs.db.finish_sdk_publish_run") as finish, patch(
        "app.sdk_publish_jobs.db.write_access_audit"
    ) as audit:
        result = run_sdk_publish_job(_context(attempt=2))
    assert lookup.call_args.args == (publish_run_id(_JOB), _TENANT)
    assert result["replayed"] is True
    assert result["run"]["status"] == status
    run.assert_not_called()
    finish.assert_not_called()
    audit.assert_not_called()


def test_a_second_run_of_an_interrupted_publish_fails_it_and_never_uploads_again():
    """A worker lost after the claim may have uploaded: the run fails, visibly, instead."""
    closed: List[Dict[str, Any]] = []

    def finish(run_id, tenant_id, **kwargs):
        closed.append({"run_id": run_id, "tenant_id": tenant_id, **kwargs})
        return _row(kwargs["status"], log=kwargs["log"], error_code=kwargs["error_code"])

    with patch(
        "app.sdk_publish_jobs.db.get_sdk_publish_run", return_value=_row(RUN_STATUS_IN_PROGRESS)
    ), patch("app.sdk_publish_jobs.publish") as run, patch(
        "app.sdk_publish_jobs.db.finish_sdk_publish_run", side_effect=finish
    ):
        result = run_sdk_publish_job(_context(attempt=2))
    run.assert_not_called()
    (close,) = closed
    assert (close["run_id"], close["tenant_id"], close["status"], close["error_code"]) == (
        publish_run_id(_JOB),
        _TENANT,
        RUN_STATUS_FAILED,
        ERROR_INTERRUPTED,
    )
    assert close["log"][0]["message"] == "Claimed"
    assert close["log"][-1]["step"] == "worker" and close["log"][-1]["level"] == "error"
    assert result["interrupted"] is True
    assert result["run"]["status"] == RUN_STATUS_FAILED
    assert result["run"]["error_code"] == ERROR_INTERRUPTED


def test_a_second_run_that_loses_the_race_to_a_still_running_first_attempt_replays_its_outcome():
    """A thread handler runs on after a time limit: if it closes the run first, its outcome stands."""
    rows = iter([_row(RUN_STATUS_IN_PROGRESS), _row(RUN_STATUS_PUBLISHED)])
    with patch(
        "app.sdk_publish_jobs.db.get_sdk_publish_run", side_effect=lambda *_: next(rows)
    ), patch("app.sdk_publish_jobs.publish") as run, patch(
        "app.sdk_publish_jobs.db.finish_sdk_publish_run", return_value=None
    ) as finish:
        result = run_sdk_publish_job(_context(attempt=2))
    run.assert_not_called()
    finish.assert_called_once()
    assert result["replayed"] is True
    assert "interrupted" not in result
    assert result["run"]["status"] == RUN_STATUS_PUBLISHED
