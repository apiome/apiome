"""
Async spec-import jobs: submit work to the job queue and run it in the worker (#3329; JOB-1.6, #7904).

Two halves, in two processes:

* **The API** (``schedule_spec_import*``, status, list, cancel, commit, rollback) stashes the
  document, enqueues one ``import.spec`` job (:mod:`app.spec_import_jobs`) and writes the first
  poll payload to ``apiome.async_job``. It runs no import and keeps no record of one in memory.
* **The worker** runs :func:`run_import_job` in a child process: the ``apiome-ui`` ``tsx``
  importer for OpenAPI, the in-process adapter pipeline for every other format. It mirrors each
  status change to ``apiome.async_job``, which is what every poll reads.

The import job id is the queue job's id. The tsx importer uses incremental import mode so the
open transaction is not held across HTTP requests; commit/rollback endpoints are idempotent or
return 409 when N/A.
"""

from __future__ import annotations

import asyncio
import base64
import functools
import json
import logging
import os
import shutil
import signal
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from fastapi import HTTPException

from . import job_submit
from .config import settings
from .db_timeouts import long_statements
from .document_store import DocumentStoreError, DocumentTooLarge
from .import_source import (
    ImportSource,
    available_import_sources,
    get_import_source,
    resolve_import_source_key,
)
from .import_source_pipeline import (
    ADAPTER_PHASE_EVENT_CODES,
    build_job_error,
    run_adapter_import_job,
)
from .intake_streaming import cleanup_intake_tempfile
from .outcome_metrics import IMPORT_FAILED, import_outcome
from .plan_limits import PendingAdditions, PlanLimitReached, refuse_import_without_room
from .removed_formats import RemovedFormatError, removed_format_for_import
from .job_contract import JobState, PayloadTooLargeError
from .keyset_pagination import encode_time_id_cursor
from .logging_config import bind_contextvars
from .models import (
    SpecImportCommitResponse,
    SpecImportEvent,
    SpecImportJobAccepted,
    SpecImportJobListItem,
    SpecImportJobListResponse,
    SpecImportJobStatus,
    SpecImportRollbackResponse,
    SpecImportStartJsonRequest,
    SpecImportStartMetadata,
)
from .spec_import_jobs import IMPORT_SPEC
from .quality_snapshots import SOURCE_IMPORT
from .version_quality_capture import capture_version_quality_score

logger = logging.getLogger(__name__)

#: States an import job never leaves by itself. ``pending-approval`` waits for a person.
_SETTLED_STATES = frozenset({"completed", "failed", "canceled", "rolled-back", "pending-approval"})

#: How often a running import looks for a cancel request made on another process, in seconds.
_CANCEL_POLL_SECONDS = 2.0

# Test hook: drive an accepted job as a task on the caller's loop instead of leaving it to a
# worker (``tests/conftest.py`` turns it on; there is no worker in a route test).
_run_inline = False

# Import milestone / benchmark-phase event codes surfaced at INFO so the phase timings are
# easy to follow in the REST logs as the import runs. Other (e.g. per-row DEBUG_*) events are
# logged at DEBUG. Warnings/errors are always logged regardless of code.
_IMPORT_PHASE_EVENT_CODES = frozenset(
    {
        "PHASE_TIMING",
        "BENCHMARK",
        "INCREMENTAL_MODE",
        "INIT",
        "PROJECT_CREATED",
        "EXISTING_PROJECT",
        "VERSION_CREATED",
        "CREATING_PROPERTIES",
        "PROPERTIES_READY",
        "IMPORTING_PATHS",
        "PATHS_IMPORTED",
        "PENDING_APPROVAL",
        "IMPORT_SKIPPED_NOOP",
        "DUPLICATE_VERSION_SKIPPED",
    }
    # The in-process ImportSource adapter pipeline (MFI-1.2) emits its own per-phase
    # codes; surface those at INFO too so an adapter import reads the same as a worker run.
    | ADAPTER_PHASE_EVENT_CODES
)

# Adapter keys whose imports still run on the ``apiome-ui`` ``tsx`` worker rather than
# the in-process :func:`run_adapter_import_job` pipeline. The OpenAPI/Swagger path persists a
# full catalog project/version and carries its own benchmark instrumentation, so it stays on
# the worker (and its existing tests are unchanged); every other registered source runs
# in-process. A source kind that resolves to no adapter also falls through to the worker.
_WORKER_BACKED_ADAPTER_KEYS = frozenset({"openapi"})


def _take_new_import_events(rec: "_JobRecord", status: SpecImportJobStatus) -> List[SpecImportEvent]:
    """Return import events not yet seen for this job (marking them seen). Cheap; call under lock."""
    fresh: List[SpecImportEvent] = []
    for ev in status.events or []:
        if ev.id in rec.logged_event_ids:
            continue
        rec.logged_event_ids.add(ev.id)
        fresh.append(ev)
    return fresh


def _log_import_events(events: List[SpecImportEvent], job_id: str) -> None:
    """Log streamed import events so benchmark phases are visible as the import runs.

    Phase/milestone and benchmark events go to INFO; warnings/errors to their level; the
    high-cardinality per-row DEBUG_* events go to DEBUG to keep the running log readable.

    ``PHASE_TIMING`` events additionally feed the IXH-6.6 stage metrics here — this is
    the one seam every fresh event passes exactly once (``_take_new_import_events``
    dedupes across streamed snapshots), so the worker path and the in-process adapter
    path converge on the same per-stage aggregates without double counting.
    """
    for ev in events:
        code = ev.code or ""
        line = f"spec import job={job_id} [{code}] {ev.message}"
        if ev.level == "error":
            logger.error(line)
        elif ev.level == "warn":
            logger.warning(line)
        elif code in _IMPORT_PHASE_EVENT_CODES:
            logger.info(line)
        else:
            logger.debug(line)
        if code == "PHASE_TIMING":
            _record_phase_timing_metric(ev)


def _record_phase_timing_metric(ev: SpecImportEvent) -> None:
    """Feed one ``PHASE_TIMING`` event into the stage metrics (best-effort)."""
    context = ev.context if isinstance(ev.context, dict) else None
    if not context:
        return
    try:
        duration_ms = float(context.get("ms"))
    except (TypeError, ValueError):
        return
    try:
        from .import_export_metrics import import_export_metrics

        import_export_metrics.record_stage(
            kind="import",
            stage=str(context.get("phase") or ""),
            duration_ms=duration_ms,
            outcome=str(context.get("outcome") or "completed"),
        )
    except Exception:  # noqa: BLE001 - metrics must never affect the job
        logger.debug("Failed to record import stage metric", exc_info=True)


# The capture helper lives in :mod:`app.version_quality_capture` (#5259) so revision-creating
# pushes/forks and the lint route share one implementation; the private name is kept as the
# import-engine seam (and patch target).
_capture_version_quality_score = capture_version_quality_score

_REPO_ROOT = Path(__file__).resolve().parents[3]
# Path segments relative to the ``apiome-ui`` package (yarn workspace cwd).
_WORKER_SCRIPT_UI_REL = Path("scripts") / "rest-spec-import-worker.ts"

# Override with JSON argv, e.g. ["yarn","workspace","apiome-ui","exec","tsx","scripts/rest-spec-import-worker.ts"]
_WORKER_ARGV_ENV_KEYS = ("SPEC_IMPORT_WORKER_ARGV", "APIOME_SPEC_IMPORT_WORKER_ARGV")

# asyncio subprocess StreamReader default limit is 64KiB; ``readline()`` raises
# ``ValueError: Separator is found, but chunk is longer than limit`` when one NDJSON
# line from the worker exceeds that. Large status payloads need a higher ceiling.
_DEFAULT_WORKER_STREAM_LIMIT = 256 * 1024 * 1024
_ENV_WORKER_STREAM_LIMIT_KEYS = (
    "SPEC_IMPORT_WORKER_STREAM_LIMIT",
    "APIOME_SPEC_IMPORT_WORKER_STREAM_LIMIT",
)

# Test hook: monkeypatch ``_worker_runner`` to an async callable(payload) -> dict (worker JSON).
_worker_runner: Optional[Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]]] = None


def _resolve_worker_subprocess_stream_limit() -> int:
    """Max bytes per line (excluding newline) for stdout/stderr StreamReaders."""
    for key in _ENV_WORKER_STREAM_LIMIT_KEYS:
        raw = (os.environ.get(key) or "").strip()
        if not raw:
            continue
        try:
            n = int(raw, 10)
        except ValueError:
            logger.warning("Ignoring invalid %s=%r (expected integer bytes)", key, raw)
            continue
        if n < 65536:
            logger.warning(
                "Ignoring %s=%s (below minimum 65536); using default stream limit",
                key,
                raw,
            )
            continue
        return n
    return _DEFAULT_WORKER_STREAM_LIMIT


def _parse_worker_argv_env(raw: str) -> List[str]:
    parsed = json.loads(raw)
    if not isinstance(parsed, list) or not parsed:
        raise ValueError("must be a non-empty JSON array")
    if not all(isinstance(x, str) and x for x in parsed):
        raise ValueError("must be a JSON array of non-empty strings")
    return list(parsed)


def resolve_spec_import_worker_invocation() -> tuple[List[str], Path]:
    """Argv and working directory for the UI ``tsx`` worker subprocess.

    ``FileNotFoundError`` / errno 2 from asyncio subprocess almost always means the *executable*
    (first argv element) is missing from ``PATH`` — not the uploaded spec path.

    Resolution order:

    1. ``SPEC_IMPORT_WORKER_ARGV`` or ``APIOME_SPEC_IMPORT_WORKER_ARGV`` — JSON array;
       cwd is always the monorepo root (``_REPO_ROOT``).
    2. ``yarn workspace apiome-ui exec tsx …`` from repo root if ``yarn`` is on ``PATH``.
    3. ``corepack yarn workspace …`` from repo root if ``corepack`` is on ``PATH``.
    4. ``npm exec --workspace=apiome-ui -- tsx …`` from repo root if ``npm`` is on ``PATH``.
    5. ``apiome-ui/node_modules/.bin/tsx`` if present (after ``yarn install``).
    6. Global ``tsx`` on ``PATH``, cwd ``apiome-ui/``.
    7. ``npx --yes tsx …``, cwd ``apiome-ui/``.

    If nothing matches, raises ``RuntimeError`` with remediation hints (no silent fallback to a
    missing ``yarn`` binary).
    """
    repo = _REPO_ROOT
    ui_root = repo / "apiome-ui"
    worker_rel = _WORKER_SCRIPT_UI_REL

    for key in _WORKER_ARGV_ENV_KEYS:
        raw = (os.environ.get(key) or "").strip()
        if raw:
            return _parse_worker_argv_env(raw), repo

    tail_yarn = ["workspace", "apiome-ui", "exec", "tsx", str(worker_rel)]
    candidates_repo_cwd: Sequence[List[str]] = (
        ["yarn", *tail_yarn],
        ["corepack", "yarn", *tail_yarn],
        ["npm", "exec", "--workspace=apiome-ui", "--", "tsx", str(worker_rel)],
    )
    for argv in candidates_repo_cwd:
        if shutil.which(argv[0]):
            return list(argv), repo

    local_tsx = ui_root / "node_modules" / ".bin" / "tsx"
    if local_tsx.is_file():
        return [str(local_tsx), str(worker_rel)], ui_root

    tsx_global = shutil.which("tsx")
    if tsx_global:
        return [tsx_global, str(worker_rel)], ui_root

    npx = shutil.which("npx")
    if npx:
        return [npx, "--yes", "tsx", str(worker_rel)], ui_root

    wr = worker_rel.as_posix()
    raise RuntimeError(
        "Cannot run the specification import worker: no usable Node runner found. "
        "Checked PATH for yarn, corepack, npm, tsx, and npx, and looked for "
        f"{local_tsx} (run `yarn install` at the monorepo root if this file is missing). "
        "Install Node.js + Yarn or npm on the API host, install workspace dependencies, "
        "or set SPEC_IMPORT_WORKER_ARGV (or APIOME_SPEC_IMPORT_WORKER_ARGV) to a JSON argv "
        "array whose first element is an absolute path to an executable, e.g. "
        f'["/usr/bin/yarn","workspace","apiome-ui","exec","tsx","{wr}"].'
    )


def resolve_spec_import_worker_argv() -> List[str]:
    """Argv only (cwd is ``_REPO_ROOT`` for env overrides and yarn/npm; else see invocation)."""
    argv, _cwd = resolve_spec_import_worker_invocation()
    return argv


def _format_worker_spawn_errno2_message(argv: List[str], cwd: Path, exc: OSError) -> str:
    exe = argv[0] if argv else "(empty argv)"
    return (
        f"{exc}; failed to execute {exe!r} while spawning spec import worker (cwd={cwd}). "
        "Errno 2 means the program was not found on PATH or is not executable — "
        "not your uploaded spec path. Install Node tooling on the API host, run `yarn install` "
        "at the monorepo root so apiome-ui/node_modules/.bin/tsx exists, or set "
        "SPEC_IMPORT_WORKER_ARGV to a JSON argv array whose first token is an absolute path "
        '(example: ["/usr/bin/yarn","workspace","apiome-ui","exec","tsx",'
        f'"{_WORKER_SCRIPT_UI_REL.as_posix()}"].)'
    )


@dataclass
class _JobRecord:
    tenant_slug: str
    job_id: str
    state: str
    status: SpecImportJobStatus
    proc: Optional[asyncio.subprocess.Process] = None
    cancel_requested: bool = False
    commit_response: Optional[SpecImportCommitResponse] = None
    rollback_response: Optional[SpecImportRollbackResponse] = None
    # IDs of import events already written to the REST log (dedupe across streamed snapshots).
    logged_event_ids: set = field(default_factory=set)
    # IXH-6.6: correlation id of the request that started the job (the middleware-minted
    # request id), stamped onto every stored status so pollers and log lines agree.
    correlation_id: Optional[str] = None
    # IXH-6.6: whole-job wall clock + source size for the terminal job metrics.
    started_monotonic: float = 0.0
    bytes_in: Optional[int] = None


def _set_status(
    rec: _JobRecord, status: SpecImportJobStatus, *, state: Optional[str] = None
) -> None:
    """Store a status on the record, stamping the job's correlation id (IXH-6.6).

    Statuses are rebuilt wholesale by the in-process pipeline and by the tsx worker —
    neither of which knows the REST correlation id — so the engine stamps it at the one
    place every status passes before a poller or the shared-store mirror can see it.

    Args:
        rec: The in-memory job record (caller holds ``_jobs_lock``).
        status: The new poll payload.
        state: Optional state override (e.g. ``canceled`` while the status says else).
    """
    status.correlation_id = rec.correlation_id
    if status.error is not None and not status.error.correlation_id:
        status.error.correlation_id = rec.correlation_id
    rec.state = state or status.state
    rec.status = status


# The imports *this process is running right now* (JOB-1.6, #7904): one entry in the worker's
# child process for the life of the run, removed when it ends (:func:`run_import_job`). The API
# process never adds one, so nothing accumulates there (#7547); every poll reads the shared store.
_jobs: Dict[str, _JobRecord] = {}
_jobs_lock = asyncio.Lock()


def _kill_importer(proc: asyncio.subprocess.Process) -> None:
    """``SIGKILL`` the importer and everything it started. Safe from any thread.

    The importer is a launcher (``yarn``, ``npm``) with ``node`` under it, and it is ``node`` that
    writes to the database, so killing the launcher alone would leave the import running. The
    importer leads a process group of its own (:func:`_run_subprocess_worker`); the whole group
    is killed, also when its leader has already exited.

    Args:
        proc: The importer process, spawned with ``start_new_session=True``.
    """
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:  # the group is already gone
        pass


def kill_import_subprocesses() -> None:
    """Kill the ``tsx`` importer of every import this process is running. Safe from any thread.

    Called when the import must stop now: a cancel request made on another process, or the
    worker stopping this child (``SIGTERM``).
    """
    for rec in list(_jobs.values()):
        proc = rec.proc
        if proc is not None:
            _kill_importer(proc)

# Kind discriminator for the shared async-job store (apiome.async_job, migration V158).
_SHARED_JOB_KIND = "spec_import"

# Recorded in ``async_job.extra`` when commit/rollback needs an owner-held preview transaction
# that this REST deployment does not expose (and has no sticky owner routing for).
_OWNER_RESOURCE_CONSTRAINT = "held_preview_transaction"

_PREVIEW_OWNER_CONSTRAINT_DETAIL = (
    "Preview import commit/rollback requires an owner-held resource "
    f"(constraint: {_OWNER_RESOURCE_CONSTRAINT}); this REST deployment runs incremental "
    "imports without a held-open preview transaction and does not expose sticky owner routing."
)


def _build_shared_extra(rec: _JobRecord) -> Optional[Dict[str, Any]]:
    """Assemble the per-kind ``extra`` bag for the shared store (full bag, or None).

    Passing ``None`` preserves a previously mirrored bag via COALESCE. A non-empty dict
    replaces the bag, so every field that must survive (commit/rollback payloads, owner
    constraint) is included together whenever any of them is present.
    """
    extra: Dict[str, Any] = {}
    if rec.commit_response is not None:
        extra["commit_response"] = rec.commit_response.model_dump(mode="json")
    if rec.rollback_response is not None:
        extra["rollback_response"] = rec.rollback_response.model_dump(mode="json")
    if rec.state == "pending-approval" or rec.status.state == "pending-approval":
        extra["owner_resource_constraint"] = _OWNER_RESOURCE_CONSTRAINT
    return extra or None


def _raise_preview_owner_constraint() -> None:
    """Raise the documented 501 for preview commit/rollback (never a bare 404)."""
    raise HTTPException(status_code=501, detail=_PREVIEW_OWNER_CONSTRAINT_DETAIL)


async def _mirror_job(job_id: str) -> None:
    """Best-effort mirror of a job's current poll payload into the shared store.

    The shared store is what every poll reads: the record in ``_jobs`` lives only in the process
    running the import (the worker's child). That process mirrors every state change, so any
    API instance can serve ``GET/list`` from Postgres. A mirror failure never stops the run —
    a missed snapshot is replaced by the next — and :func:`_record_final_state` makes sure the
    last one is written.
    """
    async with _jobs_lock:
        rec = _jobs.get(job_id)
        if rec is None:
            return
        tenant_slug = rec.tenant_slug
        state = rec.state
        status_json = rec.status.model_dump(mode="json")
        extra = _build_shared_extra(rec)
    # The DB call is made inline (not via ``asyncio.to_thread``): ``_drive_job`` runs on the
    # request's loop, and a thread-pool await here would orphan the background task under a
    # harness that tears the loop down between requests, stalling the job before it finalizes.
    # The write is a single indexed upsert, so the brief loop pause is acceptable.
    try:
        from .database import db

        db.upsert_async_job(
            job_id=job_id,
            kind=_SHARED_JOB_KIND,
            tenant_slug=tenant_slug,
            state=state,
            status=status_json,
            extra=extra,
        )
    except Exception:  # noqa: BLE001 - mirroring is best-effort
        logger.warning("Failed to mirror import job %s to shared store", job_id, exc_info=True)


#: Times the final poll payload is written before the job's attempt is failed instead.
_FINAL_WRITE_ATTEMPTS = 3
#: Pause between those tries, in seconds.
_FINAL_WRITE_RETRY_SECONDS = 1.0


def _record_final_state(rec: _JobRecord) -> None:
    """Write a finished import's poll payload to the shared store, trying again on a fault.

    The snapshots along the way are best-effort; this one is not. The record in ``_jobs`` is
    dropped when the run ends, so a final payload that was never stored would leave the import
    ``running`` for every poller.

    Args:
        rec: The finished run's record.

    Raises:
        Exception: The store refused :data:`_FINAL_WRITE_ATTEMPTS` writes. The job's attempt
            fails with this error, which is what a poll then reports.
    """
    from .database import db

    for attempt in range(1, _FINAL_WRITE_ATTEMPTS + 1):
        try:
            db.upsert_async_job(
                job_id=rec.job_id,
                kind=_SHARED_JOB_KIND,
                tenant_slug=rec.tenant_slug,
                state=rec.state,
                status=rec.status.model_dump(mode="json"),
                extra=_build_shared_extra(rec),
            )
            return
        except Exception:
            if attempt == _FINAL_WRITE_ATTEMPTS:
                raise
            time.sleep(_FINAL_WRITE_RETRY_SECONDS)


async def _fetch_shared_job(tenant_slug: str, job_id: str) -> Optional[Dict[str, Any]]:
    """Read a job's shared-store row, or None if it's absent or the store is unreachable.

    Used only on the non-owner read path (round-robin): a store outage degrades to a 404 for
    instances that don't hold the job locally, never to a 500.
    """
    from .database import db

    try:
        return await asyncio.to_thread(db.get_async_job, job_id, tenant_slug, _SHARED_JOB_KIND)
    except Exception:  # noqa: BLE001 - shared store is best-effort
        logger.warning("Failed to read import job %s from shared store", job_id, exc_info=True)
        return None


async def _sync_cancel_flag(job_id: str) -> None:
    """Honor a cross-instance cancel: pull the shared cancel flag into the in-memory record.

    A ``DELETE …/imports/{job_id}`` may land on an instance that does not drive the job; it
    sets ``cancel_requested`` in the shared store. The driving instance calls this at stage
    boundaries so the flag it already checks (``rec.cancel_requested``) reflects that request.
    A requested cancel also kills the running importer, which would otherwise go on writing.
    """
    try:
        from .database import db

        # Inline DB read (not ``to_thread``) — this runs inside the background ``_drive_job``
        # pipeline; see the note in ``_mirror_job`` on why a thread-pool await must be avoided.
        requested = db.async_job_cancel_requested(job_id)
    except Exception:  # noqa: BLE001 - cancel propagation is best-effort
        return
    if requested:
        async with _jobs_lock:
            rec = _jobs.get(job_id)
            if rec is not None:
                rec.cancel_requested = True
                kill_import_subprocesses()


def _default_result_status(
    job_id: str,
    message: str,
    code: str = "WORKER_ERROR",
    correlation_id: Optional[str] = None,
) -> SpecImportJobStatus:
    return SpecImportJobStatus(
        job_id=job_id,
        state="failed",
        percent=0,
        events=[
            {
                "id": "rest-1",
                "ts": 0,
                "level": "error",
                "code": code,
                "message": message,
                "context": None,
            }
        ],
        # IXH-1.3: every terminal failure carries a stable taxonomy code +
        # remediation, keyed off the engine's legacy event code. The request
        # correlation id (IXH-6.6) rides along when known; job id otherwise.
        error=build_job_error(code, message, correlation_id=correlation_id or job_id),
    )


def _maybe_build_commit_response(
    job_id: str, status: SpecImportJobStatus
) -> Optional[SpecImportCommitResponse]:
    if status.state != "completed":
        return None
    r = status.result
    if r is None:
        return None
    if not r.project_id or not r.project_slug or not r.version_id or not r.version_record_id:
        return None
    return SpecImportCommitResponse(
        job_id=job_id,
        state="completed",
        project_id=r.project_id,
        project_slug=r.project_slug,
        version_id=r.version_id,
        version_record_id=r.version_record_id,
    )


async def _apply_streaming_spec_import_status(job_id: str, status_raw: Dict[str, Any]) -> None:
    """Merge a worker-emitted partial status snapshot into the in-memory job record."""
    try:
        status = SpecImportJobStatus.model_validate(status_raw)
    except Exception as e:  # noqa: BLE001
        logger.debug("Ignoring invalid partial import status job=%s: %s", job_id, e)
        return
    if status.job_id != job_id:
        logger.debug("Partial import status job_id mismatch (expected %s)", job_id)
        return
    await _sync_cancel_flag(job_id)
    async with _jobs_lock:
        rec = _jobs.get(job_id)
        if rec is None or rec.cancel_requested:
            return
        _set_status(rec, status)
        fresh_events = _take_new_import_events(rec, status)
    # Log outside the lock (logging handlers can block); surfaces benchmark phases live.
    _log_import_events(fresh_events, job_id)
    await _mirror_job(job_id)


async def _discard_output(stream: asyncio.StreamReader) -> None:
    """Read ``stream`` to its end and drop what it holds.

    ``Process.wait`` returns only once every pipe has closed, and a pipe nobody reads never does.

    Args:
        stream: The stdout of an importer that has been killed.
    """
    while await stream.read(65536):
        pass


async def _run_subprocess_worker(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Run the ``tsx`` importer for one job, applying the status lines it streams.

    The importer is always reaped. When its output is not read to the end (a line that is not
    JSON, a line over the stream limit, any other error) it is killed and drained first. Its
    running time is bounded from outside, by the ``import.spec`` job's time limit
    (``SPEC_IMPORT_TIME_LIMIT_SECONDS``).

    Args:
        payload: The job payload, sent to the importer on stdin; ``rest_job_id`` names the job.

    Returns:
        The importer's result object, or ``{"ok": False, "error": ...}`` when it gave none.

    Raises:
        FileNotFoundError: The importer's executable does not exist.
        ValueError: A line of its output is over the stream limit.
    """
    env = {**os.environ}
    db_url = os.environ.get("DATABASE_URL") or settings.effective_database_url
    env["DATABASE_URL"] = db_url

    argv, worker_cwd = resolve_spec_import_worker_invocation()
    logger.info("spec import worker spawn argv=%s cwd=%s", argv, worker_cwd)
    job_id = str(payload.get("rest_job_id", ""))
    data = json.dumps(payload).encode("utf-8")
    stderr_chunks: List[bytes] = []

    stream_limit = _resolve_worker_subprocess_stream_limit()
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(worker_cwd),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            limit=stream_limit,
            # A process group of its own, so a kill reaches what the launcher started.
            start_new_session=True,
        )
    except OSError as exc:
        errno = getattr(exc, "errno", None)
        if isinstance(exc, FileNotFoundError) or errno == 2:
            raise FileNotFoundError(_format_worker_spawn_errno2_message(argv, worker_cwd, exc)) from exc
        raise

    async with _jobs_lock:
        rec = _jobs.get(job_id)
        if rec is not None:
            rec.proc = proc
            # The cancel watcher kills once, and may have done so before there was a process.
            if rec.cancel_requested:
                _kill_importer(proc)

    last: Dict[str, Any] = {}
    parse_error: Optional[str] = None

    async def drain_stderr() -> None:
        assert proc.stderr is not None
        while True:
            chunk = await proc.stderr.read(65536)
            if not chunk:
                break
            stderr_chunks.append(chunk)

    stderr_task = asyncio.create_task(drain_stderr())
    read_to_end = False

    try:
        assert proc.stdin is not None
        proc.stdin.write(data)
        await proc.stdin.drain()
        proc.stdin.close()

        assert proc.stdout is not None
        while True:
            line_b = await proc.stdout.readline()
            if not line_b:
                read_to_end = True
                break
            line = line_b.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                parsed_line: Dict[str, Any] = json.loads(line)
            except json.JSONDecodeError:
                parse_error = line[:200]
                break

            if parsed_line.get("partial"):
                status_raw = parsed_line.get("status")
                if isinstance(status_raw, dict):
                    await _apply_streaming_spec_import_status(job_id, status_raw)
                continue

            last = parsed_line
    finally:
        if not read_to_end:
            _kill_importer(proc)
            assert proc.stdout is not None
            await _discard_output(proc.stdout)
        await proc.wait()
        await stderr_task
        async with _jobs_lock:
            r2 = _jobs.get(job_id)
            if r2 is not None:
                r2.proc = None

    stderr_text = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
    if stderr_text:
        logger.warning("spec import worker stderr job=%s: %s", job_id, stderr_text[:4000])

    if parse_error is not None:
        return {
            "ok": False,
            "error": f"Worker stdout is not JSON (exit {proc.returncode}): {parse_error}",
        }

    if not last:
        return {"ok": False, "error": "Worker produced no stdout"}

    if proc.returncode != 0 and not last.get("ok"):
        return last

    if proc.returncode != 0:
        return {"ok": False, "error": last.get("error") or f"Worker exited {proc.returncode}"}

    return last


async def _invoke_worker(payload: Dict[str, Any]) -> Dict[str, Any]:
    if _worker_runner is not None:
        return await _worker_runner(payload)
    return await _run_subprocess_worker(payload)


def _resolve_inprocess_adapter(payload: Dict[str, Any]) -> Optional[ImportSource]:
    """Return the in-process :class:`ImportSource` for this job, or ``None`` for the worker.

    Resolves the request's ``metadata.source_kind`` against the import-source registry
    (MFI-1.1). A source kind that resolves to a registered adapter *other than* a
    worker-backed one (:data:`_WORKER_BACKED_ADAPTER_KEYS`) runs through the generalized
    in-process pipeline; OpenAPI/Swagger and any unrecognized source kind return ``None``
    so the job continues on the ``tsx`` worker exactly as before.
    """
    metadata = payload.get("metadata") or {}
    source_kind = metadata.get("source_kind")
    if not isinstance(source_kind, str) or not source_kind:
        return None
    resolved_kind = resolve_import_source_key(source_kind)
    try:
        adapter = get_import_source(resolved_kind)
    except Exception:  # noqa: BLE001 - a registry/import failure must not break the job
        logger.warning(
            "Import-source registry lookup failed for source_kind=%r (resolved=%r)",
            source_kind,
            resolved_kind,
            exc_info=True,
        )
        return None
    if adapter is None or adapter.key in _WORKER_BACKED_ADAPTER_KEYS:
        return None
    return adapter


def _requires_inprocess_adapter(source_kind: str) -> bool:
    """True when ``source_kind`` names a registered adapter that must not use the tsx worker."""
    resolved = resolve_import_source_key(source_kind)
    return resolved in available_import_sources() and resolved not in _WORKER_BACKED_ADAPTER_KEYS


async def _run_inprocess_adapter_job(
    job_id: str, adapter: ImportSource, payload: Dict[str, Any]
) -> None:
    """Drive a job through the in-process adapter pipeline and publish its snapshots.

    Each intermediate snapshot updates the polled job record (and logs fresh events);
    a cancel request between phases stops the run. The terminal status is recorded the
    same way the worker path records its final status, so the poll/commit/rollback
    contract is identical regardless of which path ran the import.
    """

    async def _publish(status: SpecImportJobStatus) -> None:
        async with _jobs_lock:
            rec = _jobs.get(job_id)
            if rec is None or rec.cancel_requested:
                return
            _set_status(rec, status)
            fresh = _take_new_import_events(rec, status)
        _log_import_events(fresh, job_id)
        await _mirror_job(job_id)

    def _is_canceled() -> bool:
        rec = _jobs.get(job_id)
        return rec is not None and rec.cancel_requested

    try:
        final = await run_adapter_import_job(
            adapter, payload, on_snapshot=_publish, is_canceled=_is_canceled
        )
    except Exception as e:  # noqa: BLE001 - convert any unexpected adapter fault to a failed job
        logger.exception("in-process import adapter crashed job=%s", job_id)
        async with _jobs_lock:
            rec = _jobs.get(job_id)
            if rec is None:
                return
            _set_status(
                rec,
                _default_result_status(
                    job_id, str(e), code="ADAPTER_EXCEPTION",
                    correlation_id=rec.correlation_id,
                ),
            )
        return

    async with _jobs_lock:
        rec = _jobs.get(job_id)
        if rec is None:
            return
        if rec.cancel_requested and final.state != "canceled":
            _set_status(
                rec, SpecImportJobStatus(job_id=job_id, state="canceled", percent=0)
            )
            fresh = []
        else:
            _set_status(rec, final)
            rec.commit_response = _maybe_build_commit_response(job_id, final)
            fresh = _take_new_import_events(rec, final)
    _log_import_events(fresh, job_id)
    # Mirror the terminal state too, not only the snapshots: the jobs list and every non-owning
    # reader serve the shared store, which otherwise kept the last snapshot (``running`` at the
    # pipeline's 90% lint step) for a job that had finished.
    await _mirror_job(job_id)


async def _drive_job(job_id: str, payload: Dict[str, Any]) -> None:
    """Drive a job to a terminal state, record its IXH-6.6 job metrics, drop its upload tempfile.

    The wrapper (not the pipeline) owns the whole-job wall clock and the terminal
    metrics because it is the one seam every path exits through — worker faults,
    in-process failures, engine faults, and cancels alike. For the same reason it deletes the
    ``document_path`` tempfile a streamed upload wrote (IXH-6.5): the in-process pipeline removes
    its own, but the worker path never did, so every worker upload left its document behind.
    Nothing reads the document after the job ends (a commit replays the stored result).
    """
    rec = _jobs.get(job_id)
    if rec is not None:
        # Deterministic log correlation: the create_task context snapshot already
        # carries the request contextvars, but an explicit bind survives refactors.
        bind_contextvars(request_id=rec.correlation_id, import_job_id=job_id)
        rec.started_monotonic = time.monotonic()
    try:
        # Imports write whole specs: their statements run under the long ceiling, not the 30 s
        # request one (DBP-1.2, #7185); the context follows the pipeline's to_thread calls.
        with long_statements():
            await _drive_job_inner(job_id, payload)
    finally:
        _record_terminal_import_metrics(job_id, payload)
        cleanup_intake_tempfile(payload.get("document_path"))
        _document_tempfiles.discard(payload.get("document_path"))


def _failed_import_stage(status: SpecImportJobStatus) -> Optional[str]:
    """The stage a failed import stopped in.

    The in-process pipeline times the stage that failed (a ``PHASE_TIMING`` event with the outcome
    ``failed``). The worker path times only the stages it finished, and a job refused before the
    first stage times none: those are told by their error code, where it says enough.

    Args:
        status: The job's terminal status.

    Returns:
        A stage of the import pipeline, or ``None`` when nothing says which.
    """
    for event in reversed(status.events or []):
        context = event.context if isinstance(event.context, dict) else {}
        if event.code == "PHASE_TIMING" and context.get("outcome") == "failed":
            return str(context.get("phase") or "") or None
    if status.error is None:
        return None
    code, category = status.error.code, status.error.category
    if category == "transport":
        return "intake"
    if category == "format" or code.startswith("INPUT_"):
        return "parse"
    return {"QUALITY_POLICY_BLOCKED": "lint", "INTERNAL_PERSIST_FAULT": "persist"}.get(code)


def _record_terminal_import_metrics(job_id: str, payload: Dict[str, Any]) -> None:
    """Record the terminal job total (and failure counter) for one import (best-effort)."""
    try:
        rec = _jobs.get(job_id)
        if rec is None:
            return
        status = rec.status
        state = status.state
        if state in ("completed", "pending-approval"):
            outcome = "completed"
        elif state == "canceled":
            outcome = "canceled"
        else:
            outcome = "failed"
        raw_kind = str(((payload.get("metadata") or {}).get("source_kind")) or "")
        adapter = resolve_import_source_key(raw_kind) or raw_kind
        duration_ms: Optional[float] = None
        if rec.started_monotonic:
            duration_ms = (time.monotonic() - rec.started_monotonic) * 1000.0

        from .import_export_metrics import import_export_metrics

        import_export_metrics.record_job(
            kind="import",
            adapter_or_target=adapter,
            format_key=adapter,
            outcome=outcome,
            duration_ms=duration_ms,
            bytes_in=rec.bytes_in,
        )
        if outcome == "failed" and status.error is not None:
            import_export_metrics.record_failure(
                kind="import",
                code=status.error.code,
                adapter_or_target=adapter,
                format_key=adapter,
                stage=_failed_import_stage(status),
            )
    except Exception:  # noqa: BLE001 - metrics must never affect the job
        logger.debug("Failed to record terminal import metrics", exc_info=True)


async def _drive_job_inner(job_id: str, payload: Dict[str, Any]) -> None:
    async with _jobs_lock:
        rec = _jobs.get(job_id)
        if rec is None:
            return
        if rec.cancel_requested:
            _set_status(
                rec, SpecImportJobStatus(job_id=job_id, state="canceled", percent=0)
            )
            canceled = True
        else:
            _set_status(
                rec, SpecImportJobStatus(job_id=job_id, state="running", percent=0)
            )
            canceled = False
    await _mirror_job(job_id)
    if canceled:
        return

    # SCP-3 (#8015): a job naming a removed format (queued before the removal, or by a caller
    # that bypassed the submit check) fails by name rather than reaching a parser.
    removed = removed_format_for_import(
        (payload.get("metadata") or {}).get("source_kind"), payload.get("filename")
    )
    if removed is not None:
        error = RemovedFormatError(removed)
        async with _jobs_lock:
            rec = _jobs.get(job_id)
            if rec is None:
                return
            _set_status(
                rec,
                _default_result_status(
                    job_id, error.message, code=error.code, correlation_id=rec.correlation_id
                ),
            )
        await _mirror_job(job_id)
        return

    # MFI-1.2: a source kind that resolves to a non-worker import-source adapter runs the
    # generalized in-process pipeline; OpenAPI/Swagger (and unknown kinds) stay on the worker.
    adapter = _resolve_inprocess_adapter(payload)
    if adapter is not None:
        await _run_inprocess_adapter_job(job_id, adapter, payload)
        return

    raw_kind = (payload.get("metadata") or {}).get("source_kind")
    if isinstance(raw_kind, str) and raw_kind.strip() and _requires_inprocess_adapter(raw_kind):
        message = (
            f"Import source {raw_kind!r} could not run in this runtime. "
            "Restart the REST service after installing dev toolchains "
            "(apiome-rest/scripts/install_dev_toolchain.sh)."
        )
        logger.error("in-process adapter required but unavailable job=%s source_kind=%r", job_id, raw_kind)
        async with _jobs_lock:
            rec = _jobs.get(job_id)
            if rec is None:
                return
            _set_status(
                rec,
                _default_result_status(
                    job_id, message, code="ADAPTER_UNAVAILABLE",
                    correlation_id=rec.correlation_id,
                ),
            )
        await _mirror_job(job_id)
        return

    try:
        raw = await _invoke_worker(payload)
    except Exception as e:  # noqa: BLE001
        logger.exception("spec import worker crashed job=%s", job_id)
        async with _jobs_lock:
            rec = _jobs.get(job_id)
            if rec is None:
                return
            _set_status(
                rec,
                _default_result_status(
                    job_id, str(e), code="WORKER_EXCEPTION",
                    correlation_id=rec.correlation_id,
                ),
            )
        await _mirror_job(job_id)
        return

    async with _jobs_lock:
        rec = _jobs.get(job_id)
        if rec is None:
            return
        canceled = rec.cancel_requested
        if canceled:
            _set_status(
                rec, SpecImportJobStatus(job_id=job_id, state="canceled", percent=0)
            )
    if canceled:
        await _mirror_job(job_id)
        return

    if not raw.get("ok"):
        msg = str(raw.get("error") or "Import worker failed")
        async with _jobs_lock:
            rec = _jobs.get(job_id)
            if rec is None:
                return
            _set_status(
                rec,
                _default_result_status(
                    job_id, msg, code="WORKER_FAILED", correlation_id=rec.correlation_id
                ),
            )
        await _mirror_job(job_id)
        return

    status_raw = raw.get("status")
    if not isinstance(status_raw, dict):
        async with _jobs_lock:
            rec = _jobs.get(job_id)
            if rec is None:
                return
            _set_status(
                rec,
                _default_result_status(
                    job_id,
                    "Worker returned ok but no status object",
                    code="BAD_WORKER_PAYLOAD",
                    correlation_id=rec.correlation_id,
                ),
            )
        await _mirror_job(job_id)
        return

    try:
        status = SpecImportJobStatus.model_validate(status_raw)
    except Exception as e:  # noqa: BLE001
        logger.warning("Invalid worker status for job=%s: %s", job_id, e)
        async with _jobs_lock:
            rec = _jobs.get(job_id)
            if rec is None:
                return
            _set_status(
                rec,
                _default_result_status(
                    job_id,
                    f"Invalid job status from worker: {e}",
                    code="INVALID_STATUS",
                    correlation_id=rec.correlation_id,
                ),
            )
        await _mirror_job(job_id)
        return

    async with _jobs_lock:
        rec = _jobs.get(job_id)
        if rec is None:
            return
        _set_status(rec, status)
        rec.commit_response = _maybe_build_commit_response(job_id, status)
        tenant_slug = rec.tenant_slug
        # Final snapshot carries any events not seen in streamed partials (notably the
        # end-of-run BENCHMARK summary); log them so the timing breakdown lands in the logs.
        fresh_events = _take_new_import_events(rec, status)
    _log_import_events(fresh_events, job_id)
    await _mirror_job(job_id)

    # Capture the quality/lint score onto the newly imported revision so the projects list can show
    # it (#3609 follow-up). Done outside the lock, off the event loop (DB-bound), and best-effort.
    result = status.result
    version_record_id = getattr(result, "version_record_id", None) if result else None
    if status.state == "completed" and version_record_id:
        tenant_id = str(payload.get("tenant_id") or "")
        if tenant_id:
            # QOT-1.1 (#7923): the score also lands in the quality history, as an import by the
            # user who started the job.
            await asyncio.to_thread(
                functools.partial(
                    _capture_version_quality_score,
                    tenant_slug,
                    tenant_id,
                    version_record_id,
                    source=SOURCE_IMPORT,
                    actor_id=str(payload.get("user_id") or "") or None,
                )
            )
    project_id = getattr(result, "project_id", None) if result else None
    if status.state == "completed" and project_id and payload.get("tenant_id"):
        await asyncio.to_thread(
            _record_worker_declared_dependencies, str(payload["tenant_id"]), str(project_id), payload
        )
    # DCW-2.4 (private-suite#2365): keep what the import looked like, so the studio can say what is
    # still as imported and quote the original. Best-effort, off the event loop, like the hooks above.
    if status.state == "completed" and version_record_id and payload.get("tenant_id"):
        await asyncio.to_thread(
            _record_worker_import_snapshot,
            str(payload["tenant_id"]),
            tenant_slug,
            str(version_record_id),
            payload,
        )


def _record_worker_import_snapshot(
    tenant_id: str, tenant_slug: str, version_record_id: str, payload: Dict[str, Any]
) -> Optional[Any]:
    """Keep the document a decomposed import read (DCW-2.4, #2365; COA-5.3, #7079), never raising.

    OpenAPI, Swagger and Arazzo imports are decomposed into classes, paths and workflows by the
    apiome-ui importer and keep no ``sourceContent``. This keeps, once per revision, the submitted
    text — scrubbed under the tenant's intake policy exactly as catalog intake scrubs it:

    * as the revision's ``original`` object in the document store (every one of those formats);
    * for OpenAPI and Swagger, also as an import snapshot: its file name, the digest of the
      uploaded bytes and the canonical document generated for the revision now that the import
      has committed. The snapshot keeps the text too while ``APIOME_DOCUMENT_STORE=db``; with
      another backend it keeps a pointer only, unless the store write failed.

    A document of any other kind, or one that cannot be read, parsed or regenerated, records
    nothing.

    Args:
        tenant_id: The importing tenant.
        tenant_slug: Its slug, for regenerating the canonical document.
        version_record_id: The revision the import wrote.
        payload: The job payload (``document_base64`` or ``document_path``, ``filename``,
            ``user_id``).

    Returns:
        The :class:`~app.original_documents.StoredOriginal` this call recorded, or ``None`` when
        it recorded no original (also when the revision already had one).
    """
    import hashlib

    import yaml

    from .compatibility_engine import openapi_for_revision
    from .database import db
    from .import_source_pipeline import _decode_document_bytes
    from .intake_scrub_policy import load_tenant_scrub_policy, resolve_scrub_mode
    from .intake_secret_scrub import scrub_document_text
    from .original_documents import legacy_source_columns_kept, store_original

    try:
        raw = _decode_document_bytes(payload)
        text = raw.decode("utf-8", errors="replace")
        parsed = yaml.safe_load(text)
        if not isinstance(parsed, dict):
            return None
        is_openapi = bool({"openapi", "swagger"} & set(parsed))
        if not is_openapi and "arazzo" not in parsed:
            return None
        version_row = db.get_version_by_id(version_record_id, tenant_id)
        if not version_row:
            return None
        format_key = "openapi" if is_openapi else "arazzo"
        resolution = resolve_scrub_mode(load_tenant_scrub_policy(tenant_id), format_key=format_key)
        outcome = scrub_document_text(text, entropy_detection=resolution.entropy_detection)
        source_format = "json" if text.lstrip().startswith("{") else "yaml"
        stored_text = outcome.text if resolution.enforced else text
        if not is_openapi:
            return store_original(
                tenant_id,
                version_record_id,
                stored_text,
                media_type=f"application/{source_format}",
                keep_existing=True,
            )
        canonical = openapi_for_revision(version_row, tenant_slug, tenant_id)
        report = outcome.report()
        report.update(resolution.as_report_fields())
        metadata = payload.get("metadata") or {}
        stored = store_original(
            tenant_id,
            version_record_id,
            stored_text,
            media_type=f"application/{source_format}",
            keep_existing=True,
        )
        keep_text = stored is None or legacy_source_columns_kept()
        db.record_import_snapshot(
            tenant_id=tenant_id,
            version_id=version_record_id,
            source_file=str(payload.get("filename") or metadata.get("filename") or "") or None,
            source_format=source_format,
            source_digest="sha256:" + hashlib.sha256(raw).hexdigest(),
            source_text=stored_text if keep_text else None,
            canonical_document=canonical,
            scrub_report=report,
            created_by=str(payload.get("user_id") or "") or None,
        )
        return stored
    except Exception as exc:  # noqa: BLE001 - provenance must not fail a finished import
        logger.info(
            "import snapshot skipped version_record_id=%s: %s", version_record_id, f"{type(exc).__name__}"[:100]
        )
        return None


def _record_worker_declared_dependencies(tenant_id: str, project_id: str, payload: Dict[str, Any]) -> None:
    """Store a worker-imported document's ``x-apiome-depends-on`` (CDG-3.2, #5967), never raising.

    OpenAPI and Swagger are persisted by the apiome-ui worker, so the in-process pipeline's hook
    never sees them; this reads the submitted document (``document_base64`` or ``document_path``),
    parses it as YAML (a superset of JSON) and records its root declarations on the project the
    worker wrote. A document that can't be read or parsed records nothing.

    Args:
        tenant_id: The importing tenant.
        project_id: The project or catalog item the worker wrote.
        payload: The job payload.
    """
    import yaml

    from .database import db
    from .declared_dependency_store import record_spec_dependencies
    from .import_source_pipeline import _decode_document_bytes

    try:
        document = yaml.safe_load(_decode_document_bytes(payload).decode("utf-8", errors="replace"))
        project = db.get_project_core(project_id, tenant_id) or {}
    except Exception as exc:  # noqa: BLE001 - declarations must not fail a finished import
        logger.info("declared dependencies skipped project_id=%s: %s", project_id, f"{type(exc).__name__}"[:100])
        return
    if not isinstance(document, dict) or not project:
        return
    record_spec_dependencies(
        tenant_id, "project" if project.get("publishable") else "catalog_item", project_id, document
    )


def _current_correlation_id(job_id: str) -> str:
    """The request id the observability middleware bound, else the job id.

    Read from the structlog contextvars (IXH-6.6) so no route signature changes:
    ``schedule_*`` always runs inside the submitting request's context. The job-id
    fallback keeps non-HTTP callers (tests, tools) correlated by *something*.
    """
    try:
        from structlog.contextvars import get_contextvars

        value = get_contextvars().get("request_id")
        if isinstance(value, str) and value:
            return value
    except Exception:  # noqa: BLE001 - correlation must never fail scheduling
        pass
    return job_id


async def _resolve_project_target(
    metadata: SpecImportStartMetadata, *, tenant_id: str
) -> SpecImportStartMetadata:
    """Authorize this request's existing-project target before a job exists (BLK-1.1).

    The seam every scheduling entry point shares, so the REST routes, the bulk submit path and
    the internal convert/refresh callers all get the same two-branch resolution: a request that
    supplies ``project.project_id`` is checked against the acting tenant and appended to that
    project, and a request that supplies only ``name``/``slug`` is passed through untouched.

    Running it here — before the job record is created — is what makes a refusal write nothing.

    Args:
        metadata: The start request's metadata.
        tenant_id: The acting tenant.

    Returns:
        The metadata to schedule, normalized onto ``existing_project_id`` when a target was
        supplied; the same object otherwise.

    Raises:
        HTTPException: 404 for a target this tenant cannot see, 409 for a non-publishable
            target or a version id it already holds, each carrying its taxonomy code.
    """
    # Short-circuit the create-a-project shape here, not just inside the resolver: the common
    # request then costs neither a thread hop nor an import of the DB stack.
    if not metadata.project.project_id:
        return metadata
    from .import_project_target import ImportProjectTargetError, resolve_import_project_target

    try:
        return await asyncio.to_thread(
            resolve_import_project_target, metadata, tenant_id=tenant_id
        )
    except ImportProjectTargetError as exc:
        raise exc.as_http_exception() from exc


def _stash_and_enqueue(
    tenant_id: str, payload: Dict[str, Any], document: Any, content_type: Optional[str]
) -> str:
    """Put the document in object storage and enqueue the import (blocking).

    Args:
        tenant_id: The importing tenant.
        payload: The job payload, without its document reference.
        document: The document's bytes, or a binary stream of them.
        content_type: The document's media type, when known.

    Returns:
        The queue job's id, which is the import job id.
    """
    payload["document"] = job_submit.stash_job_document(tenant_id, document, content_type)
    return job_submit.submit_job(IMPORT_SPEC, payload, tenant_id=tenant_id).id


def refuse_removed_format_import(metadata: SpecImportStartMetadata, filename: Optional[str]) -> None:
    """Refuse, before anything is stored, an import of a format Apiome removed (SCP-3, #8015).

    Args:
        metadata: The start request's metadata (its ``source_kind`` is checked).
        filename: The uploaded file's name, checked when no ``source_kind`` is given.

    Raises:
        HTTPException: 422 with a ``FORMAT_REMOVED`` detail naming the format.
    """
    removed = removed_format_for_import(metadata.source_kind, filename)
    if removed is not None:
        raise HTTPException(status_code=422, detail=RemovedFormatError(removed).as_detail())


async def _submit_import(
    tenant_slug: str,
    tenant_id: str,
    user_id: str,
    metadata: SpecImportStartMetadata,
    *,
    document: Any,
    bytes_in: Optional[int],
    filename: Optional[str],
    content_type: Optional[str],
    pending: Optional[PendingAdditions] = None,
) -> SpecImportJobAccepted:
    """Hand one import to the job queue and write its first poll payload.

    The order matters: the document is stored, then the job is enqueued, then the ``queued`` row
    is written *only if the job has none yet* — a worker may already be running the job, and its
    row is the newer one.

    Args:
        tenant_slug: Slug of the importing tenant (scopes the status path).
        tenant_id: Id of the importing tenant.
        user_id: The acting user.
        metadata: The start request's metadata, its project target already resolved.
        document: The document's bytes, or an open binary stream of them.
        bytes_in: The document's size, for the job metrics.
        filename: Upload filename, when known.
        content_type: Upload content type, when known.
        pending: What earlier items of the same batch will add (:mod:`app.plan_limits`).

    Returns:
        The accepted job's id and the path to poll it on.

    Raises:
        HTTPException: 413 when the request's metadata is too large to queue or the document is
            larger than the document store accepts; 503 when the document store fails; 422 when
            the request names a removed format (``FORMAT_REMOVED``); 403 when the plan has no room
            for the project or library item it would add (``PLAN_LIMIT_REACHED``).
    """
    refuse_removed_format_import(metadata, filename)
    metadata_json = json.loads(metadata.model_dump_json())
    try:
        await asyncio.to_thread(
            refuse_import_without_room,
            tenant_id=tenant_id,
            user_id=user_id,
            metadata=metadata_json,
            filename=filename,
            pending=pending,
        )
    except PlanLimitReached as exc:
        raise exc.as_http_exception() from exc
    payload: Dict[str, Any] = {
        "tenant_slug": tenant_slug,
        "tenant_id": tenant_id,
        "user_id": user_id,
        "metadata": metadata_json,
        "filename": filename,
        "content_type": content_type,
        "correlation_id": _current_correlation_id(""),
        "bytes_in": bytes_in,
    }
    try:
        job_id = await asyncio.to_thread(_stash_and_enqueue, tenant_id, payload, document, content_type)
    except PayloadTooLargeError as exc:
        raise HTTPException(
            status_code=413, detail=f"The import request's metadata is too large to queue: {exc}"
        ) from exc
    except DocumentTooLarge as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except DocumentStoreError as exc:
        logger.warning("Could not store the document of an import for tenant %s", tenant_slug, exc_info=True)
        raise HTTPException(
            status_code=503, detail="The import's document could not be stored; try again shortly."
        ) from exc
    correlation_id = payload["correlation_id"] or job_id
    initial = SpecImportJobStatus(job_id=job_id, state="queued", percent=0, correlation_id=correlation_id)
    # Written before the 202 so the very first poll — on any instance — finds the job.
    try:
        from .database import db

        await asyncio.to_thread(
            lambda: db.create_async_job(
                job_id=job_id,
                kind=_SHARED_JOB_KIND,
                tenant_slug=tenant_slug,
                state="queued",
                status=initial.model_dump(mode="json"),
            )
        )
    except Exception:  # noqa: BLE001 - the worker writes the row when it starts the job
        logger.warning("Failed to write the queued row of import job %s", job_id, exc_info=True)
    if _run_inline:
        asyncio.create_task(run_import_job(job_id, payload))
    return SpecImportJobAccepted(
        job_id=job_id,
        status_path=f"/v1/tenants/{tenant_slug}/imports/{job_id}",
    )


async def schedule_spec_import(
    tenant_slug: str,
    tenant_id: str,
    user_id: str,
    body: SpecImportStartJsonRequest,
    *,
    pending: Optional[PendingAdditions] = None,
) -> SpecImportJobAccepted:
    """Accept a JSON+base64 import and queue it for a worker.

    Args:
        tenant_slug: Slug of the importing tenant (scopes the status path).
        tenant_id: Id of the importing tenant; the project target is authorized against it.
        user_id: The acting user, recorded as the creator of what the import writes.
        body: The validated start request.
        pending: What earlier items of the same batch will add, so that a batch is held to the
            plan although none of its items is written yet (#8118).

    Returns:
        The accepted job's id and the path to poll it on.

    Raises:
        HTTPException: The request names an existing project it may not append to (BLK-1.1);
            403 when the plan has no room for what it would add (``PLAN_LIMIT_REACHED``);
            422 when ``document_base64`` is not base64.
    """
    metadata = await _resolve_project_target(body.metadata, tenant_id=tenant_id)
    try:
        document = base64.standard_b64decode(body.document_base64 or "")
    except ValueError as exc:  # binascii.Error is a ValueError
        raise HTTPException(status_code=422, detail=f"document_base64 is not valid base64: {exc}") from exc
    return await _submit_import(
        tenant_slug,
        tenant_id,
        user_id,
        metadata,
        document=document,
        bytes_in=len(document),
        filename=body.filename,
        content_type=body.content_type,
        pending=pending,
    )


async def schedule_spec_import_from_path(
    tenant_slug: str,
    tenant_id: str,
    user_id: str,
    metadata: SpecImportStartMetadata,
    *,
    document_path: str,
    filename: Optional[str],
    content_type: Optional[str],
) -> SpecImportJobAccepted:
    """Queue an import whose document already lives on a bounded tempfile.

    The file is streamed into object storage and removed once the job is accepted: the worker is
    another process, often another host, and cannot read this one's temporary files. When this
    raises, the file is left for the caller to remove.

    Args:
        tenant_slug: Slug of the importing tenant.
        tenant_id: Id of the importing tenant.
        user_id: The acting user.
        metadata: The start request's metadata.
        document_path: The uploaded document's tempfile.
        filename: Upload filename, when known.
        content_type: Upload content type, when known.

    Returns:
        The accepted job's id and the path to poll it on.
    """
    metadata = await _resolve_project_target(metadata, tenant_id=tenant_id)
    try:
        bytes_in: Optional[int] = os.path.getsize(document_path)
    except OSError:
        bytes_in = None
    with open(document_path, "rb") as stream:
        accepted = await _submit_import(
            tenant_slug,
            tenant_id,
            user_id,
            metadata,
            document=stream,
            bytes_in=bytes_in,
            filename=filename,
            content_type=content_type,
        )
    cleanup_intake_tempfile(document_path)
    return accepted


def _watch_cancel_requests(job_id: str, stop: threading.Event) -> None:
    """Worker side: pick up a cancel request made on another process (runs on its own thread).

    ``DELETE …/imports/{job_id}`` sets ``cancel_requested`` on the job's shared row. This polls
    it every :data:`_CANCEL_POLL_SECONDS`; once set it marks the running record — the pipeline
    stops at its next stage boundary and the job ends ``canceled`` — and kills the ``tsx``
    importer, which has no stage boundary to stop at.

    Args:
        job_id: The import job.
        stop: Set when the import has ended.
    """
    from .database import db

    while not stop.wait(_CANCEL_POLL_SECONDS):
        try:
            requested = db.async_job_cancel_requested(job_id)
        except Exception:  # noqa: BLE001 - try again at the next poll
            continue
        if requested:
            rec = _jobs.get(job_id)
            if rec is not None:
                rec.cancel_requested = True
            kill_import_subprocesses()
            return


def _write_document_tempfile(raw: bytes, filename: Optional[str]) -> str:
    """Write a job's document where the importer reads it and return the path."""
    suffix = Path(filename or "").suffix or ".upload"
    fd, path = tempfile.mkstemp(prefix="apiome-intake-", suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
    except Exception:
        cleanup_intake_tempfile(path)
        raise
    _document_tempfiles.add(path)
    return path


#: Document tempfiles of the imports this process is running; removed on a hard stop (SIGTERM).
_document_tempfiles: set = set()


def remove_document_tempfiles() -> None:
    """Delete every document tempfile this process wrote (the SIGTERM path skips ``finally``)."""
    for path in list(_document_tempfiles):
        cleanup_intake_tempfile(path)
        _document_tempfiles.discard(path)


def _write_final_status(job_id: str, tenant_slug: str, status: SpecImportJobStatus) -> None:
    """Record a final status for a job no run is driving (blocking, best-effort).

    Args:
        job_id: The import job.
        tenant_slug: Its tenant.
        status: The final poll payload.
    """
    try:
        from .database import db

        db.upsert_async_job(
            job_id=job_id,
            kind=_SHARED_JOB_KIND,
            tenant_slug=tenant_slug,
            state=status.state,
            status=status.model_dump(mode="json"),
            extra=None,
        )
    except Exception:  # noqa: BLE001 - the queue's own state still tells the caller
        logger.warning("Failed to record the final state of import job %s", job_id, exc_info=True)


async def _settle_without_running(
    job_id: str, tenant_slug: str, status: SpecImportJobStatus
) -> None:
    """:func:`_write_final_status` off the event loop, for the API's request handlers."""
    await asyncio.to_thread(_write_final_status, job_id, tenant_slug, status)


async def run_import_job(
    job_id: str, payload: Dict[str, Any], *, watch_cancel: bool = False
) -> Dict[str, Any]:
    """Run one queued import to its end. The body of the ``import.spec`` job handler.

    Safe to run twice (see :mod:`app.spec_import_jobs`): an import that already ended is not run
    again, and one an earlier run left half-done is failed rather than repeated.

    Args:
        job_id: The import job id (the queue job's id).
        payload: The job payload: tenant, user, metadata and the document reference.
        watch_cancel: Poll the shared store for a cancel request while the import runs (the
            worker's child process does; an inline test run cancels through the record).

    Returns:
        ``{"state": ..., "outcome": ...}`` (:func:`app.outcome_metrics.import_outcome`), with
        ``replayed`` or ``interrupted`` set when nothing was run.

    Raises:
        Exception: The shared store could not be read to see whether the import already ran
            (nothing was imported), or the final poll payload could not be written. Either way
            the job's attempt fails, and a poll reports the import ``failed`` with that error.
    """
    from .database import db

    tenant_slug = str(payload.get("tenant_slug") or "")
    correlation_id = str(payload.get("correlation_id") or "") or job_id
    # Blocking calls, on purpose: this coroutine is the only work of its process (the worker's
    # child), and a thread hop here would outlive a loop that ends with the request (tests).
    row = db.get_async_job(job_id, tenant_slug, _SHARED_JOB_KIND)
    earlier = str(row["state"]) if row else ""
    if earlier in _SETTLED_STATES:
        # Handed back after it ended and before the queue recorded that, so it is not counted yet.
        ended = import_outcome(SpecImportJobStatus.model_validate(row["status"]))
        return {"state": earlier, "outcome": ended, "replayed": True}
    if earlier and earlier != "queued":
        message = (
            "The import was interrupted when its worker stopped, and it is not repeated: it may "
            "have written part of its result. Check the project, then start the import again."
        )
        _write_final_status(
            job_id,
            tenant_slug,
            _default_result_status(job_id, message, code="WORKER_EXCEPTION", correlation_id=correlation_id),
        )
        return {"state": "failed", "outcome": IMPORT_FAILED, "interrupted": True}

    payload = {**payload, "rest_job_id": job_id, "correlation_id": correlation_id}
    try:
        raw = job_submit.load_job_document(payload.get("document") or {})
        if raw:
            # An empty document gets no file: the importers then report it as missing input
            # (INPUT_EMPTY), as they did when the payload carried an empty ``document_base64``.
            payload["document_path"] = _write_document_tempfile(raw, payload.get("filename"))
        del raw
    except Exception as exc:  # noqa: BLE001 - no document, no import
        logger.warning("import job %s has no readable document: %s", job_id, exc)
        _write_final_status(
            job_id,
            tenant_slug,
            _default_result_status(job_id, str(exc), code="WORKER_EXCEPTION", correlation_id=correlation_id),
        )
        return {"state": "failed", "outcome": IMPORT_FAILED}

    async with _jobs_lock:
        _jobs[job_id] = _JobRecord(
            tenant_slug=tenant_slug,
            job_id=job_id,
            state="queued",
            status=SpecImportJobStatus(
                job_id=job_id, state="queued", percent=0, correlation_id=correlation_id
            ),
            correlation_id=correlation_id,
            bytes_in=payload.get("bytes_in"),
            # A cancel that arrived while the job was queued.
            cancel_requested=bool(row and row.get("cancel_requested")),
        )
    stop = threading.Event()
    if watch_cancel:
        threading.Thread(
            target=_watch_cancel_requests, args=(job_id, stop), name="import-cancel-watch", daemon=True
        ).start()
    try:
        await _drive_job(job_id, payload)
        rec = _jobs.get(job_id)
        if rec is None:
            return {"state": "failed", "outcome": IMPORT_FAILED}
        _record_final_state(rec)
        return {"state": rec.status.state, "outcome": import_outcome(rec.status)}
    finally:
        stop.set()
        async with _jobs_lock:
            _jobs.pop(job_id, None)


async def _settle_lost_job(
    tenant_slug: str, job_id: str, status: SpecImportJobStatus
) -> SpecImportJobStatus:
    """Give an unfinished poll payload its final state when the queue says the job is over.

    A worker normally writes the final payload itself. It cannot when it was killed (cancel, time
    limit, a crash) or when the job was cancelled before any worker took it. The queue knows:
    a ``cancelled`` job becomes ``canceled`` here and a ``failed`` one ``failed`` with the queue's
    error. A store that cannot be reached leaves the payload as it is.

    Args:
        tenant_slug: The job's tenant.
        job_id: The import job.
        status: The unfinished payload just read.

    Returns:
        The payload to answer with.
    """
    try:
        job = await asyncio.to_thread(job_submit.get_job, job_id)
    except Exception:  # noqa: BLE001 - the queue is not needed to answer a poll
        logger.debug("Could not read queue job %s", job_id, exc_info=True)
        return status
    if job is None or job.state in (JobState.QUEUED, JobState.RUNNING):
        return status
    # The worker writes its final payload before the queue records the outcome, so a second read
    # now is never older than the queue's state.
    row = await _fetch_shared_job(tenant_slug, job_id)
    if row is None:
        return status
    latest = SpecImportJobStatus.model_validate(row["status"])
    if latest.state in _SETTLED_STATES:
        return latest
    if job.state == JobState.CANCELLED:
        final = SpecImportJobStatus(
            job_id=job_id, state="canceled", percent=0, correlation_id=latest.correlation_id
        )
    else:
        message = job.last_error or "The import's worker ended without recording a result."
        final = _default_result_status(
            job_id, message, code="WORKER_FAILED", correlation_id=latest.correlation_id
        )
        final.correlation_id = latest.correlation_id
    await _settle_without_running(job_id, tenant_slug, final)
    return final


async def get_spec_import_status(tenant_slug: str, job_id: str) -> SpecImportJobStatus:
    """The job's poll payload.

    Args:
        tenant_slug: The job's tenant.
        job_id: The import job.

    Returns:
        The latest payload a worker mirrored to the shared store (or this process's own record
        while it runs the job).

    Raises:
        HTTPException: 404 when the tenant has no such job.
    """
    rec = _jobs.get(job_id)
    if rec is not None and rec.tenant_slug == tenant_slug:
        return rec.status
    row = await _fetch_shared_job(tenant_slug, job_id)
    if row is not None:
        status = SpecImportJobStatus.model_validate(row["status"])
        if status.state not in _SETTLED_STATES:
            status = await _settle_lost_job(tenant_slug, job_id, status)
        return status
    raise HTTPException(status_code=404, detail="Import job not found")


async def list_spec_import_jobs(
    tenant_slug: str,
    *,
    limit: int = 50,
    offset: int = 0,
    state: Optional[str] = None,
    created_after: Optional[datetime] = None,
    created_before: Optional[datetime] = None,
    cursor: Optional[Tuple[Any, str]] = None,
    include_total: bool = False,
) -> SpecImportJobListResponse:
    """List a tenant's import jobs from the shared store, newest first (IXH-6.3).

    Falls back to this process's in-memory jobs if the shared store is unreachable.

    Args:
        tenant_slug: The tenant whose jobs to list.
        limit: Page size, clamped to ``[1, 200]``.
        offset: Jobs to skip (deprecated; ignored when ``cursor`` is given).
        state: Optional exact state filter.
        created_after: Inclusive lower bound on ``created_at``.
        created_before: Inclusive upper bound on ``created_at``.
        cursor: ``(created_at, job_id)`` of the last job already seen (#7196).
        include_total: Also count the matching jobs (capped); off by default.

    Returns:
        The page, whether another follows, and the total when asked for.
    """
    from .database import db

    page_limit = max(1, min(int(limit), 200))
    page_offset = 0 if cursor else max(0, int(offset))

    def _created_at(st: SpecImportJobStatus) -> datetime:
        created_ms = int(getattr(st, "created_at_ms", None) or getattr(st, "updated_at_ms", None) or 0)
        return datetime.fromtimestamp(created_ms / 1000.0, tz=timezone.utc)

    def _from_status(st: SpecImportJobStatus) -> SpecImportJobListItem:
        return SpecImportJobListItem(
            job_id=st.job_id,
            state=st.state,
            percent=st.percent,
            status_path=f"/v1/tenants/{tenant_slug}/imports/{st.job_id}",
            progress=st.progress,
            result=st.result,
        )

    def _state_matches(job_state: str) -> bool:
        return state is None or not str(state).strip() or job_state == str(state).strip()

    # Prefer the shared store so the list spans every instance's jobs for the tenant; fall back
    # to this process's in-memory jobs if the store is unreachable.
    try:
        page = await asyncio.to_thread(
            lambda: db.list_async_jobs(
                tenant_slug,
                _SHARED_JOB_KIND,
                limit=page_limit,
                offset=page_offset,
                state=state,
                created_after=created_after,
                created_before=created_before,
                cursor=cursor,
                include_total=include_total,
            )
        )
    except Exception:  # noqa: BLE001 - shared store is best-effort; degrade to local view
        logger.warning("Falling back to in-memory import job list for %s", tenant_slug, exc_info=True)
        async with _jobs_lock:
            local = [
                r.status
                for r in _jobs.values()
                if r.tenant_slug == tenant_slug and _state_matches(r.status.state)
            ]
        local.sort(
            key=lambda st: (
                int(getattr(st, "created_at_ms", None) or getattr(st, "updated_at_ms", None) or 0),
                st.job_id,
            ),
            reverse=True,
        )
        total = len(local)
        if cursor is not None:
            after = (cursor[0], str(cursor[1]))
            local = [st for st in local if (_created_at(st), st.job_id) < after]
        window = local[page_offset : page_offset + page_limit + 1]
        slice_rows = window[:page_limit]
        more = len(window) > page_limit
        return SpecImportJobListResponse(
            jobs=[_from_status(st) for st in slice_rows],
            total=total if include_total else None,
            limit=page_limit,
            offset=page_offset,
            has_more=more,
            next_cursor=(
                encode_time_id_cursor(_created_at(slice_rows[-1]), slice_rows[-1].job_id) if more else None
            ),
        )
    items = [
        _from_status(SpecImportJobStatus.model_validate(row["status"]))
        for row in page["jobs"]
    ]
    rows = page["jobs"]
    more = bool(page.get("has_more")) and bool(rows)
    counted = page.get("total")
    return SpecImportJobListResponse(
        jobs=items,
        total=int(counted) if include_total and counted is not None else None,
        limit=int(page["limit"]),
        offset=int(page["offset"]),
        has_more=more,
        next_cursor=encode_time_id_cursor(rows[-1]["created_at"], rows[-1]["job_id"]) if more else None,
    )


async def cancel_spec_import_job(tenant_slug: str, job_id: str) -> None:
    """Cancel an import: at once when it is still queued, at its next safe point when it runs.

    Sets the cancel flag on the job's shared row (the worker running it polls that flag, stops,
    and records ``canceled``) and asks the queue to cancel the job. A job no worker has taken yet
    is cancelled in the queue right away, and its poll payload is settled here.

    Args:
        tenant_slug: The job's tenant.
        job_id: The import job.

    Raises:
        HTTPException: 404 when the tenant has no such job.
    """
    from .database import db

    # Whether it matched a row tells us if the job exists for this tenant.
    try:
        matched = await asyncio.to_thread(
            db.request_async_job_cancel, job_id, tenant_slug, _SHARED_JOB_KIND
        )
    except Exception:  # noqa: BLE001 - shared store is best-effort
        logger.warning("Failed to set shared cancel flag for import job %s", job_id, exc_info=True)
        matched = False
    # If this instance owns the live job, honor the cancel immediately (kill the worker proc).
    async with _jobs_lock:
        rec = _jobs.get(job_id)
        owned = rec is not None and rec.tenant_slug == tenant_slug
        proc = None
        if owned:
            if rec.state in ("completed", "failed", "canceled", "rolled-back"):
                return
            rec.cancel_requested = True
            proc = rec.proc
    if not matched and not owned:
        raise HTTPException(status_code=404, detail="Import job not found")
    if proc is not None and proc.returncode is None:
        proc.kill()
    if owned:
        return
    # The job belongs to a worker, or to no one yet. The tenant check above already passed.
    try:
        job = await asyncio.to_thread(job_submit.cancel_job, job_id)
    except Exception:  # noqa: BLE001 - the flag above still stops a running import
        logger.warning("Failed to cancel queue job %s", job_id, exc_info=True)
        return
    if job is not None and job.state == JobState.CANCELLED:
        row = await _fetch_shared_job(tenant_slug, job_id)
        if row is not None and str(row["state"]) not in _SETTLED_STATES:
            await _settle_without_running(
                job_id,
                tenant_slug,
                SpecImportJobStatus(
                    job_id=job_id,
                    state="canceled",
                    percent=0,
                    correlation_id=(row.get("status") or {}).get("correlation_id"),
                ),
            )


async def commit_spec_import_job(tenant_slug: str, job_id: str) -> SpecImportCommitResponse:
    """Return a prior commit payload (idempotent) from the owner or the shared store.

    Incremental imports finalize without a separate commit; when a ``commit_response`` was
    mirrored at completion, any instance can replay it. Preview (``pending-approval``) still
    needs an owner-held transaction — that constraint is named in the 501 detail.
    """
    rec = _jobs.get(job_id)
    if rec is not None and rec.tenant_slug == tenant_slug:
        if rec.commit_response is not None:
            return rec.commit_response
        state = rec.status.state
        if state == "pending-approval":
            _raise_preview_owner_constraint()
        raise HTTPException(
            status_code=409,
            detail=f"No commit available for import job in state {state}",
        )

    row = await _fetch_shared_job(tenant_slug, job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Import job not found")
    extra = row.get("extra") or {}
    commit_raw = extra.get("commit_response")
    if commit_raw:
        return SpecImportCommitResponse.model_validate(commit_raw)
    state = row["state"]
    if state == "pending-approval" or extra.get("owner_resource_constraint"):
        _raise_preview_owner_constraint()
    raise HTTPException(
        status_code=409,
        detail=f"No commit available for import job in state {state}",
    )


async def rollback_spec_import_job(tenant_slug: str, job_id: str) -> SpecImportRollbackResponse:
    """Return a prior rollback payload (idempotent) from the owner or the shared store.

    Owner fast path uses the in-memory record. Non-owning instances read
    ``extra.rollback_response`` / ``rolled-back`` state from the shared store so round-robin
    never 404s a job that exists. Preview rollback that would need a held-open transaction
    returns a constraint-named 501 instead of a bare 404.
    """
    rec = _jobs.get(job_id)
    if rec is not None and rec.tenant_slug == tenant_slug:
        if rec.rollback_response is not None:
            return rec.rollback_response
        if rec.status.state == "rolled-back":
            response = SpecImportRollbackResponse(job_id=job_id, state="rolled-back")
            async with _jobs_lock:
                owned = _jobs.get(job_id)
                if owned is not None and owned.tenant_slug == tenant_slug:
                    owned.rollback_response = response
            await _mirror_job(job_id)
            return response
        if rec.status.state == "pending-approval":
            _raise_preview_owner_constraint()
        raise HTTPException(
            status_code=409,
            detail=f"Cannot rollback import job in state {rec.status.state}",
        )

    row = await _fetch_shared_job(tenant_slug, job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Import job not found")
    extra = row.get("extra") or {}
    rollback_raw = extra.get("rollback_response")
    if rollback_raw:
        return SpecImportRollbackResponse.model_validate(rollback_raw)
    state = row["state"]
    if state == "rolled-back":
        return SpecImportRollbackResponse(job_id=job_id, state="rolled-back")
    if state == "pending-approval" or extra.get("owner_resource_constraint"):
        _raise_preview_owner_constraint()
    raise HTTPException(
        status_code=409,
        detail=f"Cannot rollback import job in state {state}",
    )
