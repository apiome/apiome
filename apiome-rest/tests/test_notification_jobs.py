"""The ``notify.follow_up`` job kind (JOB-1.20, #8003).

Notification and e-mail sends and the publish follow-ups run in the worker: a route submits one job
per step and the handler runs the step's function. These tests drive the handler directly, and the
submit path against the in-memory queue the test suite installs.
"""

from __future__ import annotations

import importlib
from datetime import date, datetime, timezone
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest

from app import job_submit, notification_jobs
from app.job_handlers import JobContext, NonRetryableJobError, default_registry
from app.notification_jobs import (
    NOTIFY_FOLLOW_UP,
    STEPS,
    follow_up_key,
    jsonable,
    run_follow_up_job,
    submit_follow_up,
    submit_publish_follow_ups,
)

_TENANT = "6f1c2a52-0000-4000-8000-000000000001"


def _context(payload: Dict[str, Any], *, attempt: int = 1, db: Any = None) -> JobContext:
    return JobContext(
        job_id="job-1", kind=NOTIFY_FOLLOW_UP.name, tenant_id=_TENANT, attempt=attempt, payload=payload, db=db
    )


@pytest.fixture
def worker_off(monkeypatch):
    """The real submit path: jobs stay queued for a worker."""
    monkeypatch.setattr(notification_jobs, "_run_inline", False)


def _queued() -> List[Any]:
    """Every job claimable from the test queue (claims them)."""
    return job_submit.job_queue().claim("test", [NOTIFY_FOLLOW_UP], limit=100, per_tenant=100)


# ------------------------------------------------------------------------------------- the steps


@pytest.mark.parametrize("name", sorted(STEPS))
def test_every_step_names_a_function_that_exists(name):
    module_name, _, function_name = STEPS[name].function.partition(":")
    assert callable(getattr(importlib.import_module(module_name), function_name))


def test_every_then_step_exists():
    assert all(step.then in STEPS for step in STEPS.values() if step.then)


def test_only_recomputing_steps_are_rerunnable():
    """Sends and enqueues run at most once; only the recompute-and-upsert steps run again."""
    assert {name for name, step in STEPS.items() if step.rerunnable} == {
        "publish.warm_documents",
        "publish.overlay_render",
        "publish.change_report",
        "publish.changelog",
    }


def test_the_kind_is_registered_on_a_thread_with_limits():
    handler = default_registry().get("notify.follow_up")
    assert handler is not None and handler.mode == "thread"
    assert handler.time_limit_seconds and handler.max_running


# ---------------------------------------------------------------------------------- the payload


def test_jsonable_turns_dates_into_iso_text():
    value = {"day": date(2026, 12, 31), "at": datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc), "paths": ("a",)}
    assert jsonable(value) == {"day": "2026-12-31", "at": "2026-01-02T03:04:00+00:00", "paths": ["a"]}


def test_a_submit_is_keyed_by_step_and_event(worker_off):
    job = submit_follow_up("agreement.recall_email", tenant_id=_TENANT, args={"notice": {"id": "n1"}}, event_id="e1")
    again = submit_follow_up("agreement.recall_email", tenant_id=_TENANT, args={"notice": {"id": "n1"}}, event_id="e1")
    assert job.id == again.id
    assert job.payload == {"step": "agreement.recall_email", "event_id": "e1", "args": {"notice": {"id": "n1"}}}
    assert follow_up_key("agreement.recall_email", "e1") == "agreement.recall_email:e1"


def test_an_unknown_step_is_a_programming_error(worker_off):
    with pytest.raises(KeyError):
        submit_follow_up("nope", tenant_id=_TENANT, args={})


def test_a_queue_failure_never_fails_the_caller(worker_off, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise RuntimeError("queue down")

    monkeypatch.setattr(job_submit, "submit_job", refuse)
    assert submit_follow_up("agreement.recall_email", tenant_id=_TENANT, args={}) is None


def test_a_publish_submits_every_follow_up_but_the_webhooks(worker_off):
    jobs = submit_publish_follow_ups(
        tenant_slug="acme",
        tenant_id=_TENANT,
        project_id="p1",
        version_record_id="v1",
        version_line="2.0.0",
        actor_id="u1",
    )
    steps = [job.payload["step"] for job in jobs]
    assert steps == [
        "publish.warm_documents",
        "publish.overlay_render",
        "publish.change_report",
        "publish.changelog",
        "publish.sdk_regen",
        "publish.auto_export",
        "publish.contract_auto_publish",
        "publish.contract_runs",
    ]
    assert len({job.payload["event_id"] for job in jobs}) == 1
    regen = next(job for job in jobs if job.payload["step"] == "publish.sdk_regen")
    assert regen.payload["args"] == {
        "tenant_id": _TENANT,
        "project_id": "p1",
        "published_revision_id": "v1",
        "version_line": "2.0.0",
        "actor_id": "u1",
    }


# ---------------------------------------------------------------------------------- the handler


def test_the_handler_calls_the_step_with_its_arguments_and_the_db():
    db = object()
    with patch("app.agreement_recall_email.email_recall_notice", return_value=2) as send:
        result = run_follow_up_job(
            _context({"step": "agreement.recall_email", "event_id": "e1", "args": {"notice": {"id": "n1"}}}, db=db)
        )
    send.assert_called_once_with(db, notice={"id": "n1"})
    assert result == {"step": "agreement.recall_email", "value": 2}


def test_a_keyword_db_step_gets_db_by_name():
    db = object()
    with patch("app.export_auto_worker.enqueue_auto_export_on_publish", return_value=1) as enqueue:
        run_follow_up_job(
            _context({"step": "publish.auto_export", "event_id": "e1", "args": {"tenant_id": "t"}}, db=db)
        )
    enqueue.assert_called_once_with(db=db, tenant_id="t")


def test_a_send_is_never_repeated_on_a_later_attempt():
    """A lost worker may have delivered already: the next attempt skips the send."""
    with patch("app.agreement_recall_email.email_recall_notice") as send:
        result = run_follow_up_job(
            _context({"step": "agreement.recall_email", "event_id": "e1", "args": {"notice": {}}}, attempt=2)
        )
    send.assert_not_called()
    assert result == {"step": "agreement.recall_email", "value": None, "skipped": True}


def test_a_rerunnable_step_runs_again_on_a_later_attempt():
    with patch("app.rendered_documents.warm_rendered_documents", return_value=2) as warm:
        result = run_follow_up_job(
            _context(
                {"step": "publish.warm_documents", "event_id": "e1", "args": {"tenant_id": "t", "version_id": "v"}},
                attempt=3,
            )
        )
    warm.assert_called_once_with(tenant_id="t", version_id="v")
    assert result == {"step": "publish.warm_documents", "value": 2}


def test_the_changelog_submits_the_webhooks_once_it_is_done(worker_off):
    args = {"tenant_id": _TENANT, "project_id": "p1", "tenant_slug": "acme", "published_revision_id": "v1",
            "actor_id": "u1"}
    with patch("app.publication_changelog.generate_version_changelog_on_publish") as changelog:
        run_follow_up_job(_context({"step": "publish.changelog", "event_id": "e9", "args": args}))
        # A retried changelog submits the same webhook job, not a second one.
        run_follow_up_job(_context({"step": "publish.changelog", "event_id": "e9", "args": args}, attempt=2))
    assert changelog.call_count == 2
    queued = _queued()
    assert [claimed.job.payload["step"] for claimed in queued] == ["publish.webhooks"]
    assert queued[0].job.payload == {
        "step": "publish.webhooks",
        "event_id": "e9",
        "args": {"tenant_id": _TENANT, "project_id": "p1", "published_revision_id": "v1", "actor_id": "u1"},
    }


def test_a_follow_on_that_cannot_be_queued_fails_the_step_for_a_retry(worker_off, monkeypatch):
    """The webhooks must not be lost: the changelog fails (retryable) so the runner runs it again."""

    def refuse(*_args, **_kwargs):
        raise RuntimeError("queue down")

    monkeypatch.setattr(job_submit, "submit_job", refuse)
    args = {"tenant_id": _TENANT, "project_id": "p1", "tenant_slug": "acme", "published_revision_id": "v1",
            "actor_id": "u1"}
    with patch("app.publication_changelog.generate_version_changelog_on_publish"):
        with pytest.raises(RuntimeError, match="could not queue publish.webhooks after publish.changelog"):
            run_follow_up_job(_context({"step": "publish.changelog", "event_id": "e9", "args": args}))


def test_the_inline_hook_runs_the_webhooks_after_the_changelog():
    order: List[str] = []
    with patch(
        "app.publication_changelog.generate_version_changelog_on_publish",
        side_effect=lambda **_: order.append("changelog"),
    ), patch(
        "app.publish_notifications.notify_version_published_on_publish",
        side_effect=lambda **_: order.append("webhooks"),
    ):
        submit_follow_up(
            "publish.changelog",
            tenant_id=_TENANT,
            args={"tenant_id": _TENANT, "project_id": "p1", "tenant_slug": "acme", "published_revision_id": "v1",
                  "actor_id": None},
        )
    assert order == ["changelog", "webhooks"]


@pytest.mark.parametrize(
    "payload, message",
    [
        ({"event_id": "e1"}, "missing step"),
        ({"step": "agreement.recall_email"}, "missing event_id"),
        ({"step": "nope", "event_id": "e1"}, "unknown step"),
        ({"step": "agreement.recall_email", "event_id": "e1", "args": ["x"]}, "args must be an object"),
    ],
)
def test_a_bad_payload_fails_for_good(payload, message):
    with pytest.raises(NonRetryableJobError, match=message):
        run_follow_up_job(_context(payload))


def test_a_cancelled_job_runs_nothing():
    context = _context({"step": "agreement.recall_email", "event_id": "e1", "args": {"notice": {}}})
    context.request_cancel()
    with patch("app.agreement_recall_email.email_recall_notice") as send:
        assert run_follow_up_job(context) is None
    send.assert_not_called()


def test_a_large_value_is_left_to_the_runner_to_store():
    """The result is the step's value; one over the row limit goes to object storage (result_ref)."""
    from app.job_handlers import job_outcome

    ids = [f"event-{i:06d}-{'x' * 40}" for i in range(2000)]
    with patch("app.version_unpublish.notify_version_unpublished", return_value=ids):
        result = run_follow_up_job(
            _context({"step": "unpublish.webhooks", "event_id": "e1", "args": {"tenant_id": _TENANT, "payload": {}}},
                     db=MagicMock())
        )
    stored: Dict[str, Any] = {}
    kept, ref = job_outcome(result, _TENANT, stash=lambda tenant, value: stored.setdefault("ref", f"{tenant}/sha"))
    assert kept is None and ref == f"{_TENANT}/sha"


# ------------------------------------------------------------------------------- recall e-mail day


def test_the_recall_email_reads_a_deadline_sent_as_iso_text():
    from app.agreement_recall_email import _day

    assert _day("2026-12-31T23:30:00+00:00") == "2026-12-31"
    assert _day("2026-12-31T23:30:00") == "2026-12-31"
    assert _day(datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)) == "2026-12-31"
    assert _day("soon") == "soon"
