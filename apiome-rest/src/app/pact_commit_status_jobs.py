"""The ``pact.commit_status`` job kind: send one pact commit status from the worker (JOB-1.18, #8001).

Before this, a pact publish or a verification result sent its commit statuses to GitHub / GitLab
inside the request (#7573): N changed pacts meant N outbound calls, each up to the adapter's
timeout, before the CI job got its answer. Now the request only *records* each status
(:mod:`app.pact_commit_status_store`) and submits one ``pact.commit_status`` job per ``queued``
row (:func:`submit_status_send`); a worker runs :func:`run_commit_status_job`, which sends it.

**The payload** (version 1) — ids only::

    {"tenant_id", "status_id", "updated_at", "actor_id"}

``updated_at`` is the row's version token when the job was submitted.

**Running twice.** The job key is the status id and its ``updated_at``, so a status recorded once is
one job however often it is submitted. The handler sends only a row that is still ``queued`` *and*
still carries the token it was submitted with:

* a row already ``dispatched``, ``failed`` or ``suppressed`` (an earlier attempt finished) is not
  sent again;
* a row a newer verdict moved (a new ``updated_at``) is left to the newer verdict's own job.

The one window left is a worker that dies after the provider accepted the status and before the row
was written: the next attempt posts the same state to the same context again, which the provider
stores as one status (a commit status is keyed by its context and overwritten, never appended).

**Retries.** A provider that is unavailable or rate-limiting (a refusal the adapter marks
``retryable``) leaves the row ``queued`` and the attempt fails, so the queue retries it with
back-off (:data:`PACT_COMMIT_STATUS`). The last attempt records the refusal as ``failed``, and the
retry route can queue it again later. Any other refusal is recorded at once.

**The result.** ``{"statusId", "outcome", "httpStatus"}``, plus ``"skipped": true`` when there was
nothing to send.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Mapping, Optional

from .job_contract import BackoffPolicy, JobKind
from .job_handlers import JobContext, JobHandler, NonRetryableJobError

__all__ = [
    "CODE_SEND_ERROR",
    "PACT_COMMIT_STATUS",
    "SEND_ERROR_MESSAGE",
    "commit_status_handlers",
    "run_commit_status_job",
    "status_send_key",
    "submit_status_send",
]

log = logging.getLogger(__name__)

#: One commit-status send. Five attempts, 30 s apart at first and doubling (about eight minutes in
#: all), so a provider's bad minute is ridden out before the status is recorded ``failed``.
PACT_COMMIT_STATUS = JobKind(
    "pact.commit_status",
    max_attempts=5,
    backoff=BackoffPolicy(base_seconds=30.0, factor=2.0, max_seconds=900.0),
)

#: Longest one attempt may take: the adapter's own request timeout is 10 s, plus the token lookup.
TIME_LIMIT_SECONDS = 60.0

#: Most sends one worker runs at once, so a burst of publishes cannot flood a git provider.
MAX_RUNNING = 4

#: The reason recorded when the last attempt still could not send (something unexpected failed).
CODE_SEND_ERROR = "pact-status-send-error"

#: What such a row says.
SEND_ERROR_MESSAGE = (
    "The worker could not send this status after several attempts. Retry it once the repository and "
    "its stored credential are reachable."
)

#: The payload keys a handler cannot run without.
_REQUIRED = ("tenant_id", "status_id", "updated_at")

# Test hook: run a submitted send at once, in the submitting process, as the last attempt (so a
# refusal is recorded at once). ``tests/conftest.py`` turns it on; a route test has no worker.
_run_inline = False


def status_send_key(row: Mapping[str, Any]) -> str:
    """The idempotency key of a row's send: its id and its version token.

    Args:
        row: The status row.

    Returns:
        ``"<status id>@<updated_at>"``: one job per recorded verdict.
    """
    from .pact_commit_status_store import _iso

    return f"{row['id']}@{_iso(row.get('updated_at'))}"


def submit_status_send(row: Mapping[str, Any], *, actor_id: Optional[str] = None, db: Any = None) -> Any:
    """Submit the ``pact.commit_status`` job that sends one ``queued`` row.

    Args:
        row: The status row, as the store reads it (``id``, ``tenant_id``, ``updated_at``).
        actor_id: The acting user, when a person asked for the send (a retry); their linked account
            may authorize it.
        db: The caller's database handle; used only by the test hook that plays the worker.

    Returns:
        The job (the one already queued for this verdict, when there is one).

    Raises:
        Exception: The queue could not take the job (the caller logs it; the row stays ``queued``).
    """
    from .job_submit import submit_job
    from .pact_commit_status_store import _iso

    job = submit_job(
        PACT_COMMIT_STATUS,
        {
            "tenant_id": str(row["tenant_id"]),
            "status_id": str(row["id"]),
            "updated_at": _iso(row.get("updated_at")),
            "actor_id": actor_id,
        },
        tenant_id=str(row["tenant_id"]),
        key=status_send_key(row),
    )
    if _run_inline:
        _play_worker(db)
    return job


def _play_worker(db: Any = None) -> None:
    """Test hook: claim the queued sends and run each as its last attempt, as a worker would."""
    from .job_contract import truncate_error
    from .job_submit import job_queue

    queue = job_queue()
    for claimed in queue.claim("inline-commit-status", [PACT_COMMIT_STATUS], limit=100, per_tenant=100):
        context = JobContext(
            job_id=claimed.id,
            kind=PACT_COMMIT_STATUS.name,
            tenant_id=claimed.job.tenant_id,
            attempt=PACT_COMMIT_STATUS.max_attempts,
            payload=dict(claimed.job.payload or {}),
            db=db,
        )
        try:
            result = run_commit_status_job(context)
        except Exception as exc:  # noqa: BLE001 - recorded as the job's failure, as the runner does
            queue.fail(claimed, truncate_error(exc), retryable=False)
            continue
        queue.complete(claimed, result)


def _outcome(row: Mapping[str, Any], **flags: bool) -> Dict[str, Any]:
    """The job result for a row."""
    return {
        "statusId": str(row.get("id")),
        "outcome": row.get("outcome"),
        "httpStatus": row.get("http_status"),
        **{name: True for name, value in flags.items() if value},
    }


def run_commit_status_job(context: JobContext) -> Optional[Dict[str, Any]]:
    """Send one recorded commit status (a ``thread`` handler).

    Args:
        context: The job; ``context.payload`` is the payload in the module docstring.

    Returns:
        The job result (see the module docstring), or ``None`` when the job was cancelled before it
        sent anything.

    Raises:
        NonRetryableJobError: The payload is missing a field it cannot run without.
        RuntimeError: The send did not happen and another attempt may succeed (the queue retries).
    """
    from .database import db as default_db
    from .pact_commit_status import OUTCOME_FAILED, OUTCOME_QUEUED
    from .pact_commit_status_store import (
        StatusSendDeferredError,
        _finish,
        _iso,
        read_status_row,
        send_status,
    )

    payload = context.payload or {}
    missing = [name for name in _REQUIRED if not payload.get(name)]
    if missing:
        raise NonRetryableJobError(f"pact.commit_status payload is missing {', '.join(missing)}")
    db = context.db or default_db
    row = read_status_row(db, str(payload["tenant_id"]), str(payload["status_id"]))
    if row is None:
        return {"statusId": str(payload["status_id"]), "outcome": None, "skipped": True}
    if row.get("outcome") != OUTCOME_QUEUED or _iso(row.get("updated_at")) != payload["updated_at"]:
        # Sent (or refused) by an earlier attempt, or moved by a newer verdict with its own job.
        return _outcome(row, skipped=True)
    if context.cancel_requested:
        return None
    last = context.attempt >= PACT_COMMIT_STATUS.max_attempts
    try:
        sent = send_status(db, row, actor_id=payload.get("actor_id"), defer_retryable=not last)
    except StatusSendDeferredError as deferred:
        raise RuntimeError(f"provider refused for now ({deferred.error.code}); retrying") from deferred
    if sent.get("outcome") == OUTCOME_QUEUED:
        if not last:
            raise RuntimeError("the status could not be sent; retrying")
        log.warning("pact.commit_status: status %s still not sent after the last attempt", row.get("id"))
        sent = _finish(db, row, outcome=OUTCOME_FAILED, reason_code=CODE_SEND_ERROR, message=SEND_ERROR_MESSAGE)
    return _outcome(sent)


def commit_status_handlers() -> List[JobHandler]:
    """The commit-status family's handlers, for :func:`app.job_handlers.default_registry`.

    Returns:
        ``pact.commit_status`` on a worker thread (it waits on one HTTP call), at most
        :data:`MAX_RUNNING` per worker, each attempt bounded by :data:`TIME_LIMIT_SECONDS`.
    """
    return [
        JobHandler(
            PACT_COMMIT_STATUS,
            run_commit_status_job,
            time_limit_seconds=TIME_LIMIT_SECONDS,
            max_running=MAX_RUNNING,
        )
    ]
