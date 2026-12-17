"""The ``notify.follow_up`` job kind: notification, e-mail and publish follow-ups in the worker (JOB-1.20, #8003).

Before this, a publish, an unpublish, an agreement event and a repository webhook ran their
follow-up work — webhook fan-outs, participant e-mails, documents to warm, changelogs, regen and
auto-export queues — as FastAPI ``BackgroundTasks``: after the response, in the API process, so a
restart lost them. Now the route submits one ``notify.follow_up`` job per follow-up
(:func:`submit_follow_up`) and a worker runs it (:func:`run_follow_up_job`).

**The steps.** Each follow-up is a named *step* of :data:`STEPS`: the function that does it
(``"package.module:function"``, imported when the step runs), whether it takes the database handle,
whether running it a second time is harmless, and the step to submit once it is done (``then``).

**The payload** (version 1)::

    {"step", "event_id", "args"}

``args`` is the step function's keyword arguments, as plain JSON (dates as ISO text).
``event_id`` names the event the follow-up belongs to (one publish, one comment, …).

**Running twice.** The job key is ``"<step>:<event_id>"``, so an event submits each step once
however often it is submitted (a retried step that submits its ``then`` step again finds the job
already queued). A step function never raises, so a later attempt happens only when a worker died
or ran past the time limit mid-step:

* a *rerunnable* step (it recomputes and upserts: warm documents, overlay render, change report,
  changelog) runs again;
* any other step (a send or an enqueue: webhooks, e-mails, SDK regen, auto-export, contract runs)
  cannot tell whether the first attempt already delivered, so a later attempt skips it — at most
  one delivery, never two.

**Contract Agreements off.** While ``FEATURE_AGREEMENTS`` is off (SCP-6, #8041) an ``agreement.*``
step is not queued, and one queued before the switch went off ends ``cancelled`` with the reason
(:class:`app.job_handlers.JobCancelledError`), never retried.

**The result.** ``{"step", "value"}`` — what the step function returned, as JSON — plus
``"skipped": true`` when the step did not run. A result over the row limit goes to object storage
(``result_ref``), as for every kind (:func:`app.job_handlers.job_outcome`).
"""

from __future__ import annotations

import dataclasses
import importlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, List, Mapping, Optional

from .agreements_feature import OFF_REASON, follow_up_allowed
from .job_contract import BackoffPolicy, JobKind
from .job_handlers import JobCancelledError, JobContext, JobHandler, NonRetryableJobError

__all__ = [
    "DB_FIRST",
    "DB_KEYWORD",
    "FollowUpStep",
    "NOTIFY_FOLLOW_UP",
    "STEPS",
    "follow_up_handlers",
    "follow_up_key",
    "jsonable",
    "run_follow_up_job",
    "submit_follow_up",
    "submit_publish_follow_ups",
]

log = logging.getLogger(__name__)

#: One follow-up. Three attempts, 30 s apart at first: only a worker lost mid-step (or a step past
#: its time limit) is retried, and only a rerunnable step does anything on a later attempt.
NOTIFY_FOLLOW_UP = JobKind(
    "notify.follow_up",
    max_attempts=3,
    backoff=BackoffPolicy(base_seconds=30.0, factor=2.0, max_seconds=600.0),
)

#: Longest one attempt may take. A change report or changelog diffs two whole revisions.
TIME_LIMIT_SECONDS = 900.0

#: Most follow-ups one worker runs at once, so a burst of publishes cannot flood a mail server.
MAX_RUNNING = 4


#: A step function that takes the database handle as its first argument.
DB_FIRST = "first"
#: A step function that takes the database handle as ``db=``.
DB_KEYWORD = "keyword"


@dataclass(frozen=True)
class FollowUpStep:
    """One kind of follow-up.

    Attributes:
        function: ``"package.module:function"``: the code, called with the payload's ``args`` as
            keyword arguments. It never raises (each is a best-effort hook).
        db: How the function takes the database handle: ``""`` not at all, ``"first"`` as its first
            argument, ``"keyword"`` as ``db=``.
        rerunnable: Whether running it twice is harmless (it recomputes and upserts). A step that is
            not runs only on its first attempt.
        then: A step to submit for the same event once this one is done; ``""`` for none.
    """

    function: str
    db: str = ""
    rerunnable: bool = False
    then: str = ""


#: Every follow-up, by step name.
STEPS: Dict[str, FollowUpStep] = {
    # A publish (``POST …/{version}/publish``).
    "publish.warm_documents": FollowUpStep("app.rendered_documents:warm_rendered_documents", rerunnable=True),
    "publish.overlay_render": FollowUpStep("app.version_overlay_store:render_chain_on_publish", rerunnable=True),
    "publish.change_report": FollowUpStep(
        "app.publication_change_report:generate_change_report_on_publish", rerunnable=True
    ),
    # The webhook payload (CTG-3.3, #4477) reads the changelog row, so the webhooks wait for it.
    "publish.changelog": FollowUpStep(
        "app.publication_changelog:generate_version_changelog_on_publish", rerunnable=True, then="publish.webhooks"
    ),
    "publish.webhooks": FollowUpStep("app.publish_notifications:notify_version_published_on_publish"),
    "publish.sdk_regen": FollowUpStep("app.sdk_regen_subscriptions:enqueue_regen_on_publish"),
    "publish.auto_export": FollowUpStep("app.export_auto_worker:enqueue_auto_export_on_publish", db=DB_KEYWORD),
    "publish.contract_auto_publish": FollowUpStep("app.provider_contract_auto_publish:run_on_project_version"),
    "publish.contract_runs": FollowUpStep("app.contract_automation:run_on_publish"),
    # An unpublish.
    "unpublish.webhooks": FollowUpStep("app.version_unpublish:notify_version_unpublished", db=DB_FIRST),
    # Agreement e-mails.
    "agreement.negotiation_email": FollowUpStep("app.agreement_negotiation_email:email_negotiation", db=DB_FIRST),
    "agreement.renewal_email": FollowUpStep("app.agreement_renewal_email:email_auto_renewal", db=DB_FIRST),
    "agreement.usage_alert_email": FollowUpStep("app.agreement_usage_email:email_usage_alert", db=DB_FIRST),
    "agreement.recall_email": FollowUpStep("app.agreement_recall_email:email_recall_notice", db=DB_FIRST),
    # A repository push webhook.
    "repository.contract_auto_publish": FollowUpStep("app.provider_contract_auto_publish:run_on_push"),
    "repository.instant_refresh": FollowUpStep("app.repository_webhook_refresh:run_instant_refresh"),
}

#: The payload keys a handler cannot run without.
_REQUIRED = ("step", "event_id")

# Test hook: run a submitted follow-up at once, in the submitting process, as a worker would.
# ``tests/conftest.py`` turns it on; a route test has no worker.
_run_inline = False
# Whether the test hook is already draining the queue (a step's ``then`` submits from inside it).
_playing = False


def jsonable(value: Any) -> Any:
    """``value`` as plain JSON: dates and datetimes as ISO text, tuples as lists, the rest as text.

    Args:
        value: A step's arguments or return value.

    Returns:
        A JSON-encodable copy.
    """
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        value = dataclasses.asdict(value)
    return json.loads(json.dumps(value, default=lambda v: v.isoformat() if isinstance(v, date) else str(v)))


def follow_up_key(step: str, event_id: str) -> str:
    """The idempotency key of one step of one event.

    Args:
        step: The step name.
        event_id: The event.

    Returns:
        ``"<step>:<event_id>"``.
    """
    return f"{step}:{event_id}"


def submit_follow_up(
    step: str,
    *,
    tenant_id: str,
    args: Mapping[str, Any],
    event_id: Optional[str] = None,
    db: Any = None,
) -> Any:
    """Submit the ``notify.follow_up`` job of one step. Never raises.

    The work it stands for already happened (a publish committed, a comment was added), so a
    follow-up that cannot be queued is logged and the caller carries on, as a failed
    ``BackgroundTasks`` hook did.

    Args:
        step: A name of :data:`STEPS`.
        tenant_id: The tenant the follow-up is for.
        args: The step function's keyword arguments (made plain JSON here).
        event_id: The event the step belongs to; a new one when left out.
        db: The caller's database handle; used only by the test hook that plays the worker.

    Returns:
        The job, or ``None`` when it could not be queued, or when it is an agreement step and
        Contract Agreements are off (``FEATURE_AGREEMENTS``, SCP-6 #8041).

    Raises:
        KeyError: ``step`` is not a step (a programming error, so it is not swallowed).
    """
    from .job_submit import submit_job

    STEPS[step]  # noqa: B018 - an unknown step is a bug in the caller
    if not follow_up_allowed(step):
        # Contract Agreements are off on this server (SCP-6, #8041): their e-mails are not queued.
        log.info("notify.follow_up: %s not queued: Contract Agreements are off", step)
        return None
    event = event_id or uuid.uuid4().hex
    try:
        job = submit_job(
            NOTIFY_FOLLOW_UP,
            {"step": step, "event_id": event, "args": jsonable(dict(args))},
            tenant_id=str(tenant_id),
            key=follow_up_key(step, event),
        )
    except Exception:  # noqa: BLE001 - the event it follows has already happened
        log.exception("notify.follow_up: could not queue %s for tenant %s", step, tenant_id)
        return None
    if _run_inline and not _playing:
        _play_worker(db)
    return job


def submit_publish_follow_ups(
    *,
    tenant_slug: str,
    tenant_id: str,
    project_id: str,
    version_record_id: str,
    version_line: Optional[str],
    actor_id: Optional[str],
    change_report_baseline_mode: str = "auto",
    change_report_baseline_revision_id: Optional[str] = None,
    db: Any = None,
) -> List[Any]:
    """Submit every follow-up of one publish, in the order the publish used to run them.

    The webhooks are not submitted here: the changelog step submits them when it is done.

    Args:
        tenant_slug: The tenant's slug (the change report and changelog name it).
        tenant_id: The tenant.
        project_id: The published project.
        version_record_id: The published revision.
        version_line: Its version label (recorded on an SDK regen run).
        actor_id: Who published.
        change_report_baseline_mode: The change report's baseline mode.
        change_report_baseline_revision_id: Its manual baseline, when the mode is manual.
        db: The caller's database handle (the test hook only).

    Returns:
        The jobs submitted (``None`` for one that could not be queued).
    """
    event = uuid.uuid4().hex
    common = {"tenant_id": tenant_id, "project_id": project_id}
    steps: List[tuple] = [
        ("publish.warm_documents", {"tenant_id": tenant_id, "version_id": version_record_id}),
        ("publish.overlay_render", {**common, "version_record_id": version_record_id, "actor_id": actor_id}),
        (
            "publish.change_report",
            {
                **common,
                "tenant_slug": tenant_slug,
                "published_revision_id": version_record_id,
                "actor_id": actor_id,
                "change_report_baseline_mode": change_report_baseline_mode,
                "change_report_baseline_revision_id": change_report_baseline_revision_id,
            },
        ),
        (
            "publish.changelog",
            {**common, "tenant_slug": tenant_slug, "published_revision_id": version_record_id, "actor_id": actor_id},
        ),
        (
            "publish.sdk_regen",
            {
                **common,
                "published_revision_id": version_record_id,
                "version_line": version_line,
                "actor_id": actor_id,
            },
        ),
        ("publish.auto_export", {**common, "version_record_id": version_record_id, "actor_id": actor_id}),
        ("publish.contract_auto_publish", {**common, "version_record_id": version_record_id, "actor_id": actor_id}),
        ("publish.contract_runs", {**common, "version_record_id": version_record_id}),
    ]
    return [submit_follow_up(step, tenant_id=tenant_id, args=args, event_id=event, db=db) for step, args in steps]


def _then_args(step: str, args: Mapping[str, Any]) -> Dict[str, Any]:
    """The arguments of the step a finished step submits: the ones its function takes."""
    if step == "publish.webhooks":
        keep = ("tenant_id", "project_id", "published_revision_id", "actor_id")
        return {name: args.get(name) for name in keep}
    return dict(args)


def _play_worker(db: Any = None) -> None:
    """Test hook: claim the queued follow-ups and run each, as a worker would, until none is left."""
    global _playing
    from .job_contract import truncate_error
    from .job_submit import job_queue

    queue = job_queue()
    _playing = True
    try:
        while True:
            claimed_jobs = queue.claim("inline-follow-up", [NOTIFY_FOLLOW_UP], limit=100, per_tenant=100)
            if not claimed_jobs:
                return
            for claimed in claimed_jobs:
                context = JobContext(
                    job_id=claimed.id,
                    kind=NOTIFY_FOLLOW_UP.name,
                    tenant_id=claimed.job.tenant_id,
                    attempt=1,
                    payload=dict(claimed.job.payload or {}),
                    db=db,
                )
                try:
                    result = run_follow_up_job(context)
                except JobCancelledError as exc:
                    queue.cancelled(claimed, str(exc))
                    continue
                except Exception as exc:  # noqa: BLE001 - recorded as the job's failure, as the runner does
                    queue.fail(claimed, truncate_error(exc), retryable=False)
                    continue
                queue.complete(claimed, result)
    finally:
        _playing = False


def _resolve(step: FollowUpStep) -> Any:
    """Import a step's function (looked up when the step runs, so a test can patch it).

    Raises:
        NonRetryableJobError: The name does not resolve to a function.
    """
    module_name, _, function_name = step.function.partition(":")
    function = getattr(importlib.import_module(module_name), function_name, None)
    if not callable(function):
        raise NonRetryableJobError(f"notify.follow_up: {step.function} is not a function")
    return function


def run_follow_up_job(context: JobContext) -> Optional[Dict[str, Any]]:
    """Run one follow-up (a ``thread`` handler).

    Args:
        context: The job; ``context.payload`` is the payload in the module docstring.

    Returns:
        The job result (see the module docstring), or ``None`` when the job was cancelled before
        it ran.

    Raises:
        NonRetryableJobError: The payload is missing a field, names an unknown step, or its
            arguments are not an object.
        JobCancelledError: An agreement step while Contract Agreements are off: the job ends
            ``cancelled`` with the reason.
        RuntimeError: The step's ``then`` step could not be queued (retryable: the runner runs the
            step again).
    """
    from .database import db as default_db

    payload = context.payload or {}
    missing = [name for name in _REQUIRED if not payload.get(name)]
    if missing:
        raise NonRetryableJobError(f"notify.follow_up payload is missing {', '.join(missing)}")
    name = str(payload["step"])
    step = STEPS.get(name)
    if step is None:
        raise NonRetryableJobError(f"notify.follow_up: unknown step {name!r}")
    if not follow_up_allowed(name):
        # Queued before Contract Agreements were turned off (SCP-6, #8041): cancelled, not retried.
        raise JobCancelledError(f"notify.follow_up: {name} not sent: {OFF_REASON}")
    args = payload.get("args") or {}
    if not isinstance(args, Mapping):
        raise NonRetryableJobError("notify.follow_up: args must be an object")
    if context.attempt > 1 and not step.rerunnable:
        # An earlier attempt started this send and was lost; it may have delivered. Never twice.
        log.warning(
            "notify.follow_up: %s of event %s skipped on attempt %d", name, payload["event_id"], context.attempt
        )
        return {"step": name, "value": None, "skipped": True}
    if context.cancel_requested:
        return None
    function = _resolve(step)
    db = context.db or default_db
    if step.db == DB_FIRST:
        value = function(db, **args)
    elif step.db == DB_KEYWORD:
        value = function(db=db, **args)
    else:
        value = function(**args)
    if step.then:
        follow_on = submit_follow_up(
            step.then,
            tenant_id=str(context.tenant_id or args.get("tenant_id") or ""),
            args=_then_args(step.then, args),
            event_id=str(payload["event_id"]),
            db=context.db,
        )
        if follow_on is None:
            # A step with a ``then`` is rerunnable, so the runner may retry it; the job key keeps
            # the resubmit from queueing the follow-on twice.
            raise RuntimeError(f"notify.follow_up: could not queue {step.then} after {name}")
    return {"step": name, "value": jsonable(value)}


def follow_up_handlers() -> List[JobHandler]:
    """The follow-up family's handlers, for :func:`app.job_handlers.default_registry`.

    Returns:
        ``notify.follow_up`` on a worker thread (each step mostly waits on the database, a mail
        server or a git provider), at most :data:`MAX_RUNNING` per worker, each attempt bounded by
        :data:`TIME_LIMIT_SECONDS`.
    """
    return [
        JobHandler(
            NOTIFY_FOLLOW_UP,
            run_follow_up_job,
            time_limit_seconds=TIME_LIMIT_SECONDS,
            max_running=MAX_RUNNING,
        )
    ]
