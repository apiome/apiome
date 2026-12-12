"""The ``sdk.publish`` job kind: an SDK package publish, run by the worker (JOB-1.17, #8000).

``POST /v1/projects/{tenant}/{project}/sdk-publish`` no longer builds or uploads in the request. It
runs the cheap refusals (:func:`app.sdk_publish_pipeline.preflight`), submits one ``sdk.publish``
job and waits briefly for it (the job API, :mod:`app.job_api`); a worker runs
:func:`run_sdk_publish_job`, which loads the revision's canonical model, builds the archive and —
unless it is a dry run — uploads it.

**The payload** (version 1) — ids and options only::

    {"tenant_id", "tenant_slug", "project_id", "project_slug", "version_record_id",
     "version_line", "actor_id", "actor_label", "ecosystem", "dry_run", "apiome_version"}

**Running twice.** The publish run's id is derived from the job id (:func:`publish_run_id`), and
the run row is the record of what happened, so a publish is idempotent on version and target:

* a second run of a job whose run already ended (the worker died after the work was done, before
  the outcome was recorded) does nothing and returns the recorded run;
* a second run of a job whose run is still ``in_progress`` (the worker was stopped after it claimed
  a version) does not upload again: the package may already be on the registry. The run is marked
  ``failed`` with ``sdk-publish-interrupted`` and a message that says to check the registry.

Each job claims at most one version number, whatever happens to the worker.

**The result.** ``{"run": <the run, as the publish route returns it>}`` (plus ``"replayed"`` or
``"interrupted"`` on a second run), or ``{"refusal": {"statusCode", "code", "message", "detail"}}``
when the publish was refused before anything was built. A refusal is a job that *succeeded* in
finding out the answer: the route turns it back into the same HTTP error the request used to
answer. A run with a long log or file list is over the row's limit, and the runner keeps it in
object storage (``result_ref``).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List, Mapping, Optional

from .database import db
from .job_contract import JobKind
from .job_handlers import JobContext, JobHandler, NonRetryableJobError
from .sdk_publish_pipeline import (
    RUN_STATUS_FAILED,
    RUN_STATUS_IN_PROGRESS,
    PublishContext,
    PublishError,
    PublishOutcome,
    publish,
    run_row_to_outcome,
)
from .sdk_run_log import RunLog

__all__ = [
    "AUDIT_PUBLISH",
    "ERROR_INTERRUPTED",
    "INTERRUPTED_MESSAGE",
    "SDK_PUBLISH",
    "outcome_result",
    "publish_handlers",
    "publish_payload",
    "publish_run_id",
    "refusal_result",
    "run_sdk_publish_job",
]

log = logging.getLogger(__name__)

#: An SDK package publish. Two attempts: the second only ever finishes what the first left (see
#: *Running twice* above); it never uploads a second time.
SDK_PUBLISH = JobKind("sdk.publish", max_attempts=2)

#: The audit action a publish writes (as before the move).
AUDIT_PUBLISH = "sdk.package_publish"

#: The error code of a run whose worker stopped after it claimed a version.
ERROR_INTERRUPTED = "sdk-publish-interrupted"

#: What such a run says.
INTERRUPTED_MESSAGE = (
    "The worker running this publish stopped after it claimed the version and before it recorded "
    "an outcome. The package may already be on the registry, so the upload was not repeated: "
    "check the registry, then publish again if nothing was uploaded."
)

#: Namespace of the run ids derived from job ids. Fixed: changing it would break the replay of a
#: job queued before the change.
_RUN_ID_NAMESPACE = uuid.UUID("5d1f1a9e-4c1b-4f63-9a51-1d1f0f3e8000")

#: The payload keys a handler cannot run without.
_REQUIRED = ("tenant_id", "project_id", "version_record_id", "ecosystem")


def publish_run_id(job_id: str) -> str:
    """The id of the publish run an ``sdk.publish`` job writes.

    Args:
        job_id: The job's id.

    Returns:
        A UUID derived from ``job_id``: the same job always writes (and finds) the same run.
    """
    return str(uuid.uuid5(_RUN_ID_NAMESPACE, str(job_id)))


def publish_payload(
    context: PublishContext,
    *,
    ecosystem: str,
    dry_run: bool,
    actor_label: Optional[str] = None,
    apiome_version: Optional[str] = None,
) -> Dict[str, Any]:
    """The job payload for one publish request.

    Args:
        context: Which revision, in which project and tenant, and who asked.
        ecosystem: The ecosystem key (already normalised by the pre-flight).
        dry_run: Whether to stop before the upload.
        actor_label: The requester's e-mail or name, for the audit row.
        apiome_version: The running API version, recorded as provenance.

    Returns:
        The payload (see the module docstring).
    """
    return {
        "tenant_id": context.tenant_id,
        "tenant_slug": context.tenant_slug,
        "project_id": context.project_id,
        "project_slug": context.project_slug,
        "version_record_id": context.version_record_id,
        "version_line": context.version_line,
        "actor_id": context.actor_id,
        "actor_label": actor_label,
        "ecosystem": ecosystem,
        "dry_run": bool(dry_run),
        "apiome_version": apiome_version,
    }


def _run_dict(outcome: PublishOutcome) -> Dict[str, Any]:
    """A run as the publish route returns it (``SdkPublishRunModel``), as plain JSON."""
    from .sdk_publish_routes import run_model

    return run_model(outcome).model_dump(mode="json")


def outcome_result(outcome: PublishOutcome, **flags: bool) -> Dict[str, Any]:
    """The job result for a run.

    Args:
        outcome: The run.
        **flags: ``replayed`` or ``interrupted``, when set.

    Returns:
        ``{"run": {...}}`` and the flags that are true.
    """
    return {"run": _run_dict(outcome), **{name: True for name, value in flags.items() if value}}


def refusal_result(
    status_code: int, code: str, message: str, detail: Optional[Mapping[str, Any]] = None
) -> Dict[str, Any]:
    """The job result for a publish refused before anything was built.

    Args:
        status_code: The HTTP status the request would have answered.
        code: The refusal's code.
        message: What to tell the caller.
        detail: Extra fields of the refusal.

    Returns:
        ``{"refusal": {"statusCode", "code", "message", "detail"}}``.
    """
    return {
        "refusal": {
            "statusCode": int(status_code),
            "code": str(code),
            "message": str(message),
            "detail": dict(detail or {}),
        }
    }


def _replay(row: Mapping[str, Any], tenant_id: str) -> Dict[str, Any]:
    """Answer a second run of a job whose run already exists, without publishing again.

    Args:
        row: The run the earlier attempt wrote.
        tenant_id: The run's tenant.

    Returns:
        The run, ``replayed`` when it had ended, or ``interrupted`` when it was still in progress
        and has now been marked failed.

    The earlier attempt may not be dead: a ``thread`` handler runs on after its time limit or a
    lost lease. Closing a run only succeeds while it is ``in_progress``
    (:meth:`~app.database.Database.finish_sdk_publish_run`), so whichever attempt records an
    outcome first wins. If the earlier attempt won the race, its run is replayed as it ended; if
    this one won, the earlier attempt's late outcome is not written over the interrupted one.
    """
    if row.get("status") != RUN_STATUS_IN_PROGRESS:
        return outcome_result(run_row_to_outcome(dict(row)), replayed=True)
    entries = RunLog(entries=list(row.get("log") or []))
    entries.add("worker", INTERRUPTED_MESSAGE, level="error")
    closed = db.finish_sdk_publish_run(
        str(row["id"]),
        tenant_id,
        status=RUN_STATUS_FAILED,
        log=entries.entries,
        error_code=ERROR_INTERRUPTED,
        error_message=INTERRUPTED_MESSAGE,
    )
    if closed is None:
        # The earlier attempt closed the run first: report what it recorded.
        ended = db.get_sdk_publish_run(str(row["id"]), tenant_id)
        if ended and ended.get("status") != RUN_STATUS_IN_PROGRESS:
            return outcome_result(run_row_to_outcome(dict(ended)), replayed=True)
    log.warning("sdk.publish: run %s was interrupted after its claim; marked failed, not repeated", row.get("id"))
    return outcome_result(run_row_to_outcome(dict(closed or row)), interrupted=True)


def _load_source(context: PublishContext) -> Any:
    """Load the revision's canonical model, refusing one that is gone or no longer published.

    Args:
        context: The publish.

    Returns:
        The :class:`~app.export_source.ExportSource`.

    Raises:
        PublishError: ``sdk-publish-source-unavailable`` (the loader's status) or
            ``sdk-publish-not-published`` (400) — the revision changed while the job waited.
    """
    from .export_source import ExportSourceError, load_export_source

    try:
        source = load_export_source(context.tenant_id, context.project_id, context.version_record_id)
    except ExportSourceError as exc:
        raise PublishError("sdk-publish-source-unavailable", str(exc), status_code=exc.status_code) from exc
    revision = db.get_version_core(source.version_record_id, context.tenant_id)
    if not revision or not revision.get("published"):
        raise PublishError(
            "sdk-publish-not-published",
            "Only a published revision can be released as a package. Publish the version first, "
            "then publish its SDK.",
            status_code=400,
        )
    return source


def _audit(payload: Mapping[str, Any], outcome: PublishOutcome) -> None:
    """Write the publish's audit row (best-effort, as the route did before the move).

    Args:
        payload: The job payload (tenant, project, revision, actor).
        outcome: The run.
    """
    try:
        db.write_access_audit(
            tenant_id=str(payload["tenant_id"]),
            action=AUDIT_PUBLISH,
            actor_id=payload.get("actor_id"),
            actor_label=payload.get("actor_label"),
            target=str(payload["project_id"]),
            source="api",
            detail={
                "runId": outcome.run_id,
                "status": outcome.status,
                "dryRun": outcome.dry_run,
                "ecosystem": outcome.ecosystem,
                "packageName": outcome.package_name,
                "packageVersion": outcome.package_version,
                "releaseSeries": outcome.release_series,
                "regenCounter": outcome.regen_counter,
                "versionRecordId": payload.get("version_record_id"),
                "artifactSha256": outcome.artifact_sha256,
                "registryUrl": outcome.registry_url,
            },
        )
    except Exception:  # noqa: BLE001 - auditing never fails the governed action
        log.warning("sdk.publish: could not audit run %s", outcome.run_id, exc_info=True)


def run_sdk_publish_job(context: JobContext) -> Optional[Dict[str, Any]]:
    """Run one SDK package publish (or dry run) to its end (a ``thread`` handler).

    Args:
        context: The job; ``context.payload`` is the payload in the module docstring.

    Returns:
        The job result (see the module docstring), or ``None`` when the job was cancelled before
        it started (the runner records it ``cancelled``).

    Raises:
        NonRetryableJobError: The payload is missing a field it cannot run without.
    """
    payload = context.payload or {}
    missing = [name for name in _REQUIRED if not payload.get(name)]
    if missing:
        raise NonRetryableJobError(f"sdk.publish payload is missing {', '.join(missing)}")
    tenant_id = str(payload["tenant_id"])
    run_id = publish_run_id(context.job_id)

    existing = db.get_sdk_publish_run(run_id, tenant_id)
    if existing:
        return _replay(existing, tenant_id)
    if context.cancel_requested:
        return None

    publish_context = PublishContext(
        tenant_id=tenant_id,
        tenant_slug=str(payload.get("tenant_slug") or ""),
        project_id=str(payload["project_id"]),
        project_slug=str(payload.get("project_slug") or ""),
        version_record_id=str(payload["version_record_id"]),
        version_line=payload.get("version_line"),
        actor_id=payload.get("actor_id"),
    )
    try:
        source = _load_source(publish_context)
        outcome = publish(
            source.api,
            context=publish_context,
            ecosystem=str(payload["ecosystem"]),
            dry_run=bool(payload.get("dry_run", True)),
            source_text=source.source_text,
            source_format=source.source_format,
            apiome_version=payload.get("apiome_version"),
            run_id=run_id,
        )
    except PublishError as exc:
        return refusal_result(exc.status_code, exc.code, exc.message, exc.detail)
    _audit(payload, outcome)
    return outcome_result(outcome)


def publish_handlers() -> List[JobHandler]:
    """The SDK publish family's handlers, for :func:`app.job_handlers.default_registry`.

    Returns:
        ``sdk.publish`` on a worker thread. A thread cannot be stopped part-way, which is what a
        publish wants: a cancel is honoured until the job starts, and a started publish runs to an
        outcome the run row records (never an upload cut off half-way).
    """
    return [JobHandler(SDK_PUBLISH, run_sdk_publish_job)]
