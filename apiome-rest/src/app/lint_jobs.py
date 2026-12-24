"""The ``lint.revision`` and ``lint.capture`` job kinds: whole-document lints, run by the worker.

``lint.revision`` (JOB-1.15, #7998) produces a revision's lint report. ``lint.capture`` (QOT-1.1,
#7923) scores a version whose import just finished and records its quality snapshot; it is described
at :func:`submit_quality_capture`. The rest of this text is about ``lint.revision``.

Linting a revision — rebuilding its OpenAPI document, scoring it under the resolved style guide and
running the external validation pack — grows with the document, so it no longer runs in a request.
``GET /v1/versions/{tenant}/{project}/{revision}/lint`` and the catalog's ``GET …/catalog/{tenant}/
{item}/lint`` now

1. serve the report stored on the revision when it is current (a read: no lint);
2. otherwise submit one ``lint.revision`` job (:func:`submit_lint_run`) and answer by the job API
   (:func:`app.job_api.respond_after_wait`): ``200`` with the report when the run finished within the
   wait, else ``202`` with the run's ``job_id`` and ``status_path``.

``GET …/lint/runs/{job_id}`` reads a run (state, error and, once it succeeded, the report) and
``DELETE …/lint/runs/{job_id}`` cancels it; ``/v1/jobs/{id}`` works too.

**The payload** (version 1) — ids only::

    {"tenant_slug", "tenant_id", "project_id", "version_record_id", "base_revision_id",
     "catalog_item_id"}

**The result.** ``{"score", "grade", "report_fingerprint", "findings", "report"}`` when the report
fits in the row; a larger report goes to the document store and the job's ``result_ref`` names it
(``document:<tenant_id>/<sha256>``), with the same summary in ``result``.

**Running twice is harmless**, so the kind keeps several attempts: a base-less run persists its
report on the revision, and a second run finds it stored and current and returns it; persisting
overwrites the same row with the same values; evidence runs are de-duplicated by the evidence store;
a large report is stored content-addressed, so storing it twice writes one object.

**One job per content.** A lint route keys its submit on the revision, the base, their content
stamps and what is stored on them (:func:`lint_run_key`), so opening the report again while it is
being linted joins the same run instead of starting another. A keyed run that failed or was
cancelled is not reused: the next open starts a fresh one.

**A cancel ends the run for every waiter.** Everyone who opens the same report joins the same
keyed run, so ``DELETE …/lint/runs/{job_id}`` needs the same permission as cancelling a ``lint.*``
job through ``/v1/jobs`` (``projects:edit``); a waiter whose run was cancelled gets ``409`` and opens
the report again to start a fresh run.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Any, Awaitable, Callable, Dict, Mapping, Optional

from fastapi import HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from .config import settings
from .job_api import respond_after_wait
from .job_contract import MAX_RESULT_BYTES, TERMINAL_STATES, Job, JobKind, JobState
from .job_handlers import ON_LIMIT_FAIL, RESULT_REF_KEY, JobHandler, NonRetryableJobError, job_outcome
from .models import LintReportResponse

__all__ = [
    "INLINE_REPORT_BYTES",
    "LINT_CAPTURE",
    "LINT_REVISION",
    "LintRunAccepted",
    "LintRunStatus",
    "QualityCaptureAccepted",
    "lint_handlers",
    "lint_report_from_job",
    "lint_revision_outcome",
    "lint_run_key",
    "lint_run_status",
    "lint_run_status_path",
    "parse_result_ref",
    "read_or_submit_lint_report",
    "finish_quality_capture",
    "report_outcome",
    "run_lint_capture_job",
    "run_lint_revision_job",
    "submit_lint_run",
    "submit_quality_capture",
    "submit_revision_lint",
]

log = logging.getLogger(__name__)

#: A whole-document lint of one revision. Safe to run twice (see the module docstring).
LINT_REVISION = JobKind("lint.revision", max_attempts=3)

#: Score a version after an import and record its quality snapshot. Safe to run twice: an unchanged
#: score records no second snapshot.
LINT_CAPTURE = JobKind("lint.capture", max_attempts=3)

#: The largest report kept in the job row; a larger one goes to the document store. Leaves room
#: under :data:`app.job_contract.MAX_RESULT_BYTES` for the summary next to it.
INLINE_REPORT_BYTES = MAX_RESULT_BYTES - 4 * 1024

#: Prefix of a ``result_ref`` that names an object in the document store.
_DOCUMENT_REF_PREFIX = "document:"

# Test hook: run a submitted lint job on the request's loop instead of leaving it to a worker
# (``tests/conftest.py`` turns it on; there is no worker in a route test).
_run_inline = False


# -------------------------------------------------------------------------------------------------
# Models
# -------------------------------------------------------------------------------------------------


class LintRunAccepted(BaseModel):
    """A lint run that is still queued or running (the ``202`` body)."""

    job_id: str = Field(description="The lint run's id; the job resource is `/v1/jobs/{job_id}`.")
    state: JobState = Field(description="The run's state when the answer was made, usually `queued` or `running`.")
    status_path: str = Field(description="`GET` this path for the run's state and, once done, its report.")


class QualityCaptureAccepted(BaseModel):
    """A quality capture that is still queued or running (the ``202`` body)."""

    job_id: str = Field(description="The scoring job's id.")
    state: JobState = Field(description="The job's state when the answer was made.")
    status_path: str = Field(description="`GET` this path for the job's state.")
    version_record_id: str = Field(description="The version being scored.")


class LintRunStatus(BaseModel):
    """One lint run: its state and, once it succeeded, the report."""

    job_id: str = Field(description="The lint run's id.")
    state: JobState = Field(
        description="`queued`, `running`, `succeeded`, `failed` or `cancelled`; the last three are final."
    )
    done: bool = Field(description="True once the state is final: stop polling.")
    version_record_id: str = Field(description="The linted revision.")
    base_revision_id: Optional[str] = Field(None, description="The base revision compared against, if any.")
    error: Optional[str] = Field(None, description="Why the run failed, or why its report cannot be read.")
    report: Optional[LintReportResponse] = Field(None, description="The lint report, once the run succeeded.")


# -------------------------------------------------------------------------------------------------
# Worker side
# -------------------------------------------------------------------------------------------------


def _document_store_put(tenant_id: str, data: bytes) -> Dict[str, Any]:
    """Store a large report in the document store (:func:`app.job_submit.stash_job_document`)."""
    from .job_submit import stash_job_document

    return stash_job_document(tenant_id, data, "application/json")


def report_outcome(report: LintReportResponse, tenant_id: str) -> Dict[str, Any]:
    """The job's result for a finished report: inline when small, else by reference.

    Args:
        report: The lint report.
        tenant_id: The tenant whose document store keeps a large report.

    Returns:
        A summary (``score``, ``grade``, ``report_fingerprint``, ``findings`` — the finding count)
        plus either ``report`` (the report itself) or :data:`app.job_handlers.RESULT_REF_KEY`
        (``document:<tenant_id>/<sha256>``) when the report is over :data:`INLINE_REPORT_BYTES`.
    """
    summary: Dict[str, Any] = {
        "score": report.score,
        "grade": report.grade,
        "report_fingerprint": report.report_fingerprint,
        "findings": len(report.findings),
    }
    encoded = report.model_dump_json().encode("utf-8")
    if len(encoded) <= INLINE_REPORT_BYTES:
        return {**summary, "report": report.model_dump(mode="json")}
    ref = _document_store_put(tenant_id, encoded)
    return {**summary, RESULT_REF_KEY: f"{_DOCUMENT_REF_PREFIX}{ref['tenant_id']}/{ref['sha256']}"}


def _payload_text(payload: Mapping[str, Any], key: str, *, required: bool = True) -> Optional[str]:
    """A string field of the payload; a missing required one fails the job for good."""
    value = str(payload.get(key) or "").strip()
    if not value and required:
        raise NonRetryableJobError(f"lint payload has no {key}")
    return value or None


async def lint_revision_outcome(payload: Mapping[str, Any]) -> Dict[str, Any]:
    """Lint one revision and return the job's result (the handler body).

    Args:
        payload: The job's payload (see the module docstring).

    Returns:
        :func:`report_outcome` of the report.

    Raises:
        NonRetryableJobError: The payload is incomplete, or the revision, its base or the catalog
            item no longer exists (or moved to another project): another attempt cannot help.
    """
    from .database import db
    from .lint_report_engine import build_lint_report

    tenant_slug = _payload_text(payload, "tenant_slug")
    tenant_id = _payload_text(payload, "tenant_id")
    project_id = _payload_text(payload, "project_id")
    version_record_id = _payload_text(payload, "version_record_id")
    base_id = _payload_text(payload, "base_revision_id", required=False)
    item_id = _payload_text(payload, "catalog_item_id", required=False)

    version = db.get_version_by_id(version_record_id, tenant_id)
    if not version or str(version.get("project_id")) != str(project_id):
        raise NonRetryableJobError(f"revision {version_record_id} no longer exists in project {project_id}")
    base_version: Optional[Dict[str, Any]] = None
    if base_id:
        base_version = db.get_version_by_id(base_id, tenant_id)
        if not base_version or str(base_version.get("project_id")) != str(project_id):
            raise NonRetryableJobError(f"base revision {base_id} no longer exists in project {project_id}")
    catalog_item: Optional[Dict[str, Any]] = None
    if item_id:
        catalog_item = db.get_catalog_item_by_id(item_id, tenant_id)
        if not catalog_item:
            raise NonRetryableJobError(f"library item {item_id} no longer exists")

    report = await build_lint_report(
        dict(version),
        str(project_id),
        str(tenant_slug),
        str(tenant_id),
        base_version=dict(base_version) if base_version else None,
        resolved_base_id=base_id,
        catalog_item=dict(catalog_item) if catalog_item else None,
    )
    return report_outcome(report, str(tenant_id))


def run_lint_revision_job(payload: Mapping[str, Any], info: Mapping[str, Any]) -> Dict[str, Any]:
    """Run one ``lint.revision`` job to its end (a ``process`` handler).

    Args:
        payload: The job's payload.
        info: The job's identity (unused: the payload names the revision).

    Returns:
        The job's result (:func:`report_outcome`).
    """
    _ = info
    return asyncio.run(lint_revision_outcome(payload))


def run_lint_capture_job(payload: Mapping[str, Any], info: Mapping[str, Any]) -> Dict[str, Any]:
    """Run one ``lint.capture`` job to its end (a ``process`` handler).

    Args:
        payload: ``{"tenant_slug", "tenant_id", "version_record_id", "source", "actor_id"}``.
        info: The job's identity (unused: the payload names the version).

    Returns:
        ``{"stored": bool}``: whether the score was stored. The capture is best-effort, so a version
        that cannot be scored is an answer, not a failed job.

    Raises:
        NonRetryableJobError: The payload is incomplete.
    """
    from .version_quality_capture import capture_version_quality_score

    _ = info
    stored = capture_version_quality_score(
        str(_payload_text(payload, "tenant_slug")),
        str(_payload_text(payload, "tenant_id")),
        str(_payload_text(payload, "version_record_id")),
        source=str(_payload_text(payload, "source")),
        actor_id=_payload_text(payload, "actor_id", required=False),
    )
    return {"stored": bool(stored)}


def lint_handlers() -> list[JobHandler]:
    """The lint family's handlers, for :func:`app.job_handlers.default_registry`.

    Returns:
        ``lint.revision`` and ``lint.capture``, each in a child process, at most
        ``LINT_MAX_CONCURRENT_WORKERS`` of each at once per worker, stopped and failed at
        ``LINT_TIME_LIMIT_SECONDS`` (``0``: no limit).
    """
    limit = float(settings.lint_time_limit_seconds)
    return [
        JobHandler(
            kind,
            target,
            time_limit_seconds=limit if limit > 0 else None,
            on_limit=ON_LIMIT_FAIL,
            max_running=int(settings.lint_max_concurrent_workers),
        )
        for kind, target in (
            (LINT_REVISION, "app.lint_jobs:run_lint_revision_job"),
            (LINT_CAPTURE, "app.lint_jobs:run_lint_capture_job"),
        )
    ]


# -------------------------------------------------------------------------------------------------
# Request side: submit, read, cancel
# -------------------------------------------------------------------------------------------------


def lint_run_status_path(tenant_slug: str, project_id: str, version_record_id: str, job_id: str) -> str:
    """Where a lint run is read and cancelled.

    Returns:
        ``/v1/versions/{tenant_slug}/{project_id}/{version_record_id}/lint/runs/{job_id}``.
    """
    return f"/v1/versions/{tenant_slug}/{project_id}/{version_record_id}/lint/runs/{job_id}"


def lint_run_key(
    tenant_id: str,
    version: Mapping[str, Any],
    *,
    base_version: Optional[Mapping[str, Any]] = None,
    catalog_item_id: Optional[str] = None,
    stored_fingerprint: Optional[str] = None,
) -> str:
    """What identifies one lint run's work: the tenant, the revisions, their last change, the stored report.

    A revision's "last change" is its ``updated_at`` and its ``content_stamp`` (COA-5.2). The stamp
    moves on every edit of the rows the OpenAPI document is rebuilt from (classes, properties,
    paths, …), which do not touch ``versions.updated_at``. Without it a base comparison, which is
    never stored, would keep returning the earlier report for an edited revision.

    Args:
        tenant_id: The tenant the run is for (keys are unique per kind across tenants).
        version: The linted revision row (``content_stamp`` when :func:`submit_lint_run` read it).
        base_version: The base revision row, if any (likewise with ``content_stamp``).
        catalog_item_id: The catalog item, when the catalog route asked.
        stored_fingerprint: The fingerprint of the report stored on the revision, if any.

    Returns:
        A short, stable key (a SHA-256 of those parts).
    """
    parts = [
        str(tenant_id or ""),
        str(version.get("id") or ""),
        str(version.get("updated_at") or ""),
        _stamp_text(version),
        str((base_version or {}).get("id") or ""),
        str((base_version or {}).get("updated_at") or ""),
        _stamp_text(base_version),
        str(catalog_item_id or ""),
        str(stored_fingerprint or ""),
    ]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def _stamp_text(row: Optional[Mapping[str, Any]]) -> str:
    """A revision row's ``content_stamp`` as key text (``""`` when unknown)."""
    stamp = (row or {}).get("content_stamp")
    return "" if stamp is None else str(stamp)


def _with_content_stamp(row: Optional[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    """The row with its current ``content_stamp``, read when the row does not carry one.

    Best-effort: an unreadable stamp leaves the row as it is (the key then falls back to
    ``updated_at`` and the stored fingerprint).
    """
    if row is None or row.get("content_stamp") is not None:
        return row
    from .database import db

    try:
        stamp = db.get_version_content_stamp(str(row["id"]))
    except Exception:  # noqa: BLE001 - a missing stamp only makes the key coarser
        log.debug("could not read the content stamp of revision %s", row.get("id"), exc_info=True)
        return row
    return row if stamp is None else {**row, "content_stamp": stamp}


def submit_lint_run(
    *,
    tenant_slug: str,
    tenant_id: str,
    project_id: str,
    version: Mapping[str, Any],
    base_version: Optional[Mapping[str, Any]] = None,
    catalog_item_id: Optional[str] = None,
    stored_fingerprint: Optional[str] = None,
) -> Job:
    """Submit (or join) the lint run of a revision. Blocks on the queue: call from a thread.

    Args:
        tenant_slug: The tenant slug.
        tenant_id: The tenant id.
        project_id: The owning project (a catalog item's id is a project id).
        version: The resolved revision row.
        base_version: The resolved base revision row, if any.
        catalog_item_id: The catalog item, when the catalog route asked.
        stored_fingerprint: The fingerprint of the report stored on the revision, if any.

    Returns:
        The run's job: the one already queued, running or succeeded for the same work, or a new
        one. A keyed run that failed or was cancelled is replaced by a fresh, unkeyed one.
    """
    from .job_submit import submit_job

    payload = {
        "tenant_slug": tenant_slug,
        "tenant_id": tenant_id,
        "project_id": project_id,
        "version_record_id": str(version["id"]),
        "base_revision_id": str(base_version["id"]) if base_version else None,
        "catalog_item_id": catalog_item_id,
    }
    key = lint_run_key(
        tenant_id,
        _with_content_stamp(version) or version,
        base_version=_with_content_stamp(base_version),
        catalog_item_id=catalog_item_id,
        stored_fingerprint=stored_fingerprint,
    )
    job = submit_job(LINT_REVISION, payload, tenant_id=tenant_id, key=key)
    if job.state in (JobState.FAILED, JobState.CANCELLED):
        job = submit_job(LINT_REVISION, payload, tenant_id=tenant_id)
    return job


def submit_revision_lint(tenant_slug: str, tenant_id: str, version: Mapping[str, Any]) -> Optional[str]:
    """Best-effort: have a worker lint a revision that was just written (push, fork; #5259).

    The worker stores the report on the revision, so the versions list and the next lint read come
    from the record. Never raises: a revision is written whether or not its lint is queued, and a
    later lint read submits the run again.

    Args:
        tenant_slug: The tenant slug.
        tenant_id: The tenant id.
        version: The new revision row (``id``, ``project_id``).

    Returns:
        The lint run's job id, or ``None`` when it could not be submitted.
    """
    try:
        return submit_lint_run(
            tenant_slug=tenant_slug,
            tenant_id=tenant_id,
            project_id=str(version["project_id"]),
            version=version,
        ).id
    except Exception:  # noqa: BLE001 - the write succeeded; the score is captured on the next read
        log.warning("could not submit the lint run of revision %s", version.get("id"), exc_info=True)
        return None


def parse_result_ref(result_ref: str) -> Dict[str, str]:
    """The document-store reference a ``document:<tenant_id>/<sha256>`` ``result_ref`` names.

    Args:
        result_ref: The job's ``result_ref``.

    Returns:
        ``{"tenant_id", "sha256"}`` for :func:`app.job_submit.load_job_document`.

    Raises:
        ValueError: ``result_ref`` is not of that form.
    """
    text = str(result_ref or "")
    if not text.startswith(_DOCUMENT_REF_PREFIX):
        raise ValueError(f"not a document reference: {text!r}")
    tenant_id, _, sha256 = text[len(_DOCUMENT_REF_PREFIX):].partition("/")
    if not tenant_id or not sha256:
        raise ValueError(f"not a document reference: {text!r}")
    return {"tenant_id": tenant_id, "sha256": sha256}


def lint_report_from_job(job: Job) -> Optional[LintReportResponse]:
    """The report a succeeded lint run produced. Blocks on the store: call from a thread.

    Args:
        job: The lint run's job.

    Returns:
        The report, or ``None`` when the job has not succeeded.

    Raises:
        JobDocumentMissingError: The report was stored by reference and is no longer there.
        ValueError: The job's result holds no report and no usable reference.
    """
    from .job_submit import load_job_document

    if job.state is not JobState.SUCCEEDED:
        return None
    result = job.result or {}
    if isinstance(result.get("report"), dict):
        return LintReportResponse.model_validate(result["report"])
    if job.result_ref:
        data = load_job_document(parse_result_ref(job.result_ref))
        return LintReportResponse.model_validate(json.loads(data.decode("utf-8")))
    raise ValueError("the lint run recorded no report")


def lint_run_status(job: Job) -> LintRunStatus:
    """A lint run's status body. Blocks on the store: call from a thread.

    Args:
        job: The lint run's job.

    Returns:
        The status; a succeeded run carries its report, or an ``error`` when the report cannot be
        read any more (run the lint again).
    """
    from .job_submit import JobDocumentMissingError

    report: Optional[LintReportResponse] = None
    error = job.last_error if job.state is JobState.FAILED else None
    if job.state is JobState.SUCCEEDED:
        try:
            report = lint_report_from_job(job)
        except (JobDocumentMissingError, ValueError) as exc:
            error = f"The report of this run cannot be read ({exc}); open the lint report again."
    payload = job.payload or {}
    return LintRunStatus(
        job_id=job.id,
        state=job.state,
        done=job.state in TERMINAL_STATES,
        version_record_id=str(payload.get("version_record_id") or ""),
        base_revision_id=payload.get("base_revision_id") or None,
        error=error,
        report=report,
    )


async def _run_inline_now() -> None:
    """Test hook: claim the queued lint jobs and run them here, as a worker would."""
    from .job_contract import truncate_error
    from .job_submit import job_queue

    queue = job_queue()
    claimed_jobs = await asyncio.to_thread(
        queue.claim, "inline", [LINT_REVISION, LINT_CAPTURE], limit=100, per_tenant=100
    )
    for claimed in claimed_jobs:
        run = run_lint_capture_job if claimed.job.kind == LINT_CAPTURE.name else run_lint_revision_job
        try:
            value = await asyncio.to_thread(run, claimed.job.payload, {"job_id": claimed.id})
        except Exception as exc:  # noqa: BLE001 - recorded as the job's failure, as the runner does
            await asyncio.to_thread(queue.fail, claimed, truncate_error(exc), retryable=False)
            continue
        result, result_ref = job_outcome(value, claimed.job.tenant_id)
        await asyncio.to_thread(queue.complete, claimed, result, result_ref)


async def _finished_report(job: Job) -> Optional[LintReportResponse]:
    """The ``200`` body of a lint route whose run finished within the wait.

    Raises:
        HTTPException: ``500`` when the run failed, ``409`` when it was cancelled.
    """
    from .job_submit import JobDocumentMissingError

    if job.state is JobState.FAILED:
        raise HTTPException(status_code=500, detail=f"Lint run {job.id} failed: {job.last_error or 'unknown error'}")
    if job.state is JobState.CANCELLED:
        raise HTTPException(status_code=409, detail=f"Lint run {job.id} was cancelled")
    try:
        return await asyncio.to_thread(lint_report_from_job, job)
    except (JobDocumentMissingError, ValueError):
        log.warning("lint run %s succeeded but its report cannot be read", job.id, exc_info=True)
        return None


async def read_or_submit_lint_report(
    *,
    tenant_slug: str,
    tenant_id: str,
    project_id: str,
    version: Dict[str, Any],
    prefer: Optional[str],
    base_version: Optional[Dict[str, Any]] = None,
    catalog_item_id: Optional[str] = None,
) -> Any:
    """Answer a lint route: the stored report, or a lint run by the job API.

    Args:
        tenant_slug: The tenant slug.
        tenant_id: The tenant id.
        project_id: The owning project (a catalog item's id is a project id).
        version: The resolved, authorized revision row.
        prefer: The request's ``Prefer`` header.
        base_version: The resolved base revision row, if any (never served from the record).
        catalog_item_id: The catalog item, when the catalog route asked.

    Returns:
        The stored :class:`LintReportResponse` when it is current; else the job API's answer:
        ``200`` with the report when the run finished within the wait, or ``202`` with a
        :class:`LintRunAccepted`.

    Raises:
        HTTPException: ``500`` when the run failed within the wait, ``409`` when it was cancelled.
    """
    from .database import db
    from .lint_report_engine import stored_lint_report

    captured: Dict[str, Any] = {}
    if base_version is None:
        try:
            captured = await asyncio.to_thread(db.get_version_quality_score, version["id"], tenant_id) or {}
        except Exception:  # noqa: BLE001 - an unreadable record only means a lint run
            captured = {}
        stored = await asyncio.to_thread(
            stored_lint_report, version, project_id, tenant_slug, tenant_id, captured=captured
        )
        if stored is not None:
            return stored
    stored_fingerprint = captured.get("quality_report_fingerprint") if isinstance(captured, dict) else None
    job = await asyncio.to_thread(
        lambda: submit_lint_run(
            tenant_slug=tenant_slug,
            tenant_id=tenant_id,
            project_id=project_id,
            version=version,
            base_version=base_version,
            catalog_item_id=catalog_item_id,
            stored_fingerprint=stored_fingerprint,
        )
    )
    if _run_inline and job.state is JobState.QUEUED:
        await _run_inline_now()
    accepted = LintRunAccepted(
        job_id=job.id,
        state=job.state,
        status_path=lint_run_status_path(tenant_slug, project_id, str(version["id"]), job.id),
    )
    response: JSONResponse = await respond_after_wait(
        job.id, prefer=prefer, accepted=accepted, finished=_finished_report, by_alias=True
    )
    return response


# -------------------------------------------------------------------------------------------------
# Quality capture after an import (QOT-1.1, #7923)
# -------------------------------------------------------------------------------------------------


def submit_quality_capture(
    *, tenant_slug: str, tenant_id: str, version_record_id: str, source: str, actor_id: Optional[str]
) -> Job:
    """Submit the scoring of a just-imported version. Blocks on the queue: call from a thread.

    Not keyed: a repeat for an unchanged version is harmless, and a style guide may have changed
    since the last one, which a key on the version would miss.

    Args:
        tenant_slug: The tenant slug (used to rebuild the version's document).
        tenant_id: The tenant id.
        version_record_id: The ``versions.id`` to score.
        source: The snapshot's source, ``import`` or ``repository``.
        actor_id: The user who imported it, when known.

    Returns:
        The queued job.
    """
    from .job_submit import submit_job

    payload = {
        "tenant_slug": tenant_slug,
        "tenant_id": tenant_id,
        "version_record_id": version_record_id,
        "source": source,
        "actor_id": actor_id,
    }
    return submit_job(LINT_CAPTURE, payload, tenant_id=tenant_id)


async def finish_quality_capture(
    job: Job,
    *,
    prefer: Optional[str],
    version_record_id: str,
    recorded: Callable[[], Awaitable[Optional[BaseModel]]],
) -> Response:
    """Answer the capture route from its job.

    Args:
        job: The submitted job.
        prefer: The request's ``Prefer`` header.
        version_record_id: The version being scored.
        recorded: Reads the version's newest snapshot; ``None`` when it has none.

    Returns:
        ``201`` with the snapshot when the job finished within the wait, else ``202``.

    Raises:
        HTTPException: ``422`` when the version could not be scored, ``409`` when the job was
            cancelled, ``500`` when it failed.
    """
    if _run_inline:
        await _run_inline_now()

    async def finished(done: Job) -> Optional[Response]:
        if done.state is JobState.CANCELLED:
            raise HTTPException(status_code=409, detail=f"Scoring job {done.id} was cancelled")
        if done.state is JobState.FAILED:
            raise HTTPException(status_code=500, detail=f"Scoring job {done.id} failed")
        snapshot = await recorded() if (done.result or {}).get("stored") else None
        if snapshot is None:
            raise HTTPException(status_code=422, detail="This version could not be scored.")
        return JSONResponse(snapshot.model_dump(mode="json"), status_code=201)

    accepted = QualityCaptureAccepted(
        job_id=job.id,
        state=job.state,
        status_path=f"/v1/jobs/{job.id}",
        version_record_id=version_record_id,
    )
    return await respond_after_wait(job.id, prefer=prefer, accepted=accepted, finished=finished)
