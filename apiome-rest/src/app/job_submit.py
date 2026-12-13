"""The request side of a job: submit, look up, cancel, and hand over a large input (JOB-1.6, #7904).

A route that starts engine work does not run it. It calls :func:`submit_job`, which adds one job
to the shared queue (:mod:`app.job_contract`), and answers with the job's id; a worker
(:mod:`app.job_runner`) runs the kind's handler. The route stays *submit / status / cancel*:

* :func:`submit_job` — enqueue a job of a kind;
* :func:`get_job` — the job as the queue has it (to tell a job the worker lost from one still running);
* :func:`cancel_job` — cancel a queued job at once, or ask a running one to stop.

A job's payload is small JSON (64 KiB). A document the work reads goes to object storage first
(:func:`stash_job_document`, the install's document store) and the payload carries the reference;
the handler reads it back with :func:`load_job_document`. A result over the row's limit goes the
same way (:func:`stash_job_result`): the job keeps ``result_ref`` and a reader calls
:func:`load_job_result` (JOB-1.17, #8000). Objects are content-addressed and may be
shared, so nothing here deletes one: the document store's clean-up collects an object nothing
references once its grace period is over (``APIOME_DOCUMENT_GC_GRACE_HOURS``).

Every function blocks on the database or the store: call them from a worker thread
(``asyncio.to_thread``), never from the event loop.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from typing import Any, BinaryIO, Dict, Mapping, Optional, Union

from .job_contract import Job, JobKind, JobQueue, NewJob, idempotency_key

__all__ = [
    "JOB_RESULT_MEDIA_TYPE",
    "JobDocumentMissingError",
    "cancel_job",
    "get_job",
    "job_queue",
    "load_job_document",
    "load_job_result",
    "set_job_queue",
    "stash_job_document",
    "stash_job_result",
    "submit_job",
    "wait_for_job_blocking",
]

#: Media type of a result stored in object storage.
JOB_RESULT_MEDIA_TYPE = "application/json"

_queue: Optional[JobQueue] = None
_queue_lock = threading.Lock()


class JobDocumentMissingError(Exception):
    """A job's stashed document is no longer in the document store (collected, or never written)."""


def job_queue() -> JobQueue:
    """The queue this process submits to: PostgreSQL on the shared database handle.

    Returns:
        The queue set with :func:`set_job_queue`, else a :class:`~app.job_queue_pg.PostgresJobQueue`
        built on first use.
    """
    global _queue
    if _queue is None:
        with _queue_lock:
            if _queue is None:
                from .job_queue_pg import PostgresJobQueue

                _queue = PostgresJobQueue()
    return _queue


def set_job_queue(queue: Optional[JobQueue]) -> None:
    """Replace the queue (tests pass an :class:`~app.job_queue_memory.InMemoryJobQueue`).

    Args:
        queue: The queue to submit to; ``None`` goes back to the PostgreSQL one.
    """
    global _queue
    with _queue_lock:
        _queue = queue


def submit_job(
    kind: JobKind,
    payload: Mapping[str, Any],
    *,
    tenant_id: Optional[str],
    key: Optional[str] = None,
    priority: Optional[int] = None,
) -> Job:
    """Add one job of ``kind`` to the queue.

    Args:
        kind: The job kind.
        payload: Small JSON: ids, options and references (at most 64 KiB).
        tenant_id: The tenant the work is for (a UUID), so the worker shares capacity fairly;
            ``None`` only for installation-wide work.
        key: What makes the work unique. Two submits with one key are one job. Left out, every
            submit is its own job (a person asked for the work to be done now).
        priority: Lower runs first; ``None`` takes the kind's default.

    Returns:
        The job — the one already queued under ``key`` when there is one.

    Raises:
        PayloadTooLargeError: The payload is over 64 KiB.
        ValueError: ``tenant_id`` is not a UUID.
    """
    job, _created = job_queue().enqueue(
        NewJob(
            kind=kind.name,
            idempotency_key=idempotency_key(kind.name, key if key is not None else uuid.uuid4().hex),
            payload=dict(payload),
            tenant_id=tenant_id,
            priority=priority,
        ),
        kind,
    )
    return job


def get_job(job_id: str) -> Optional[Job]:
    """The job as the queue has it.

    Args:
        job_id: The job id :func:`submit_job` returned.

    Returns:
        The job, or ``None`` when there is none (never queued, or pruned after it finished).
    """
    return job_queue().get(job_id)


#: Pauses between reads of the job row while a blocking caller waits: quick at first, then 0.5 s.
_WAIT_STEPS = (0.05, 0.1, 0.2, 0.3, 0.5)


def wait_for_job_blocking(job_id: str, seconds: float) -> Optional[Job]:
    """Read the job until it is finished or ``seconds`` have passed (for a synchronous route).

    Args:
        job_id: The job.
        seconds: Longest wait; ``0`` reads the job once.

    Returns:
        The job as last read, or ``None`` when there is no such job.
    """
    from .job_contract import TERMINAL_STATES

    deadline = time.monotonic() + max(0.0, float(seconds))
    step = 0
    while True:
        job = get_job(job_id)
        if job is None or job.state in TERMINAL_STATES:
            return job
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return job
        time.sleep(min(_WAIT_STEPS[min(step, len(_WAIT_STEPS) - 1)], remaining))
        step += 1


def cancel_job(job_id: str) -> Optional[Job]:
    """Cancel a queued job at once, or ask a running one to stop.

    Args:
        job_id: The job.

    Returns:
        The job after the change (``cancelled`` when it was still queued; ``running`` with
        ``cancel_requested`` when a worker has it; unchanged when it had finished), or ``None``
        when there is no such job.
    """
    return job_queue().request_cancel(job_id)


def _document_store() -> Any:
    """The store job documents go to: the install's own (never a tenant's bucket)."""
    from .document_store import get_platform_document_store

    return get_platform_document_store()


def stash_job_document(
    tenant_id: str, data: Union[bytes, BinaryIO], media_type: Optional[str] = None
) -> Dict[str, Any]:
    """Put a document a job will read into object storage.

    Args:
        tenant_id: The owning tenant.
        data: The bytes, or a binary stream read to its end.
        media_type: The document's media type, when known.

    Returns:
        The reference to keep in the job's payload: ``{"tenant_id", "sha256", "size_bytes"}``.

    Raises:
        DocumentTooLarge: The store caps object size and this document is over it.
        DocumentStoreError: The store failed.
    """
    from .document_store import DEFAULT_MEDIA_TYPE

    ref = _document_store().put(tenant_id, data, media_type or DEFAULT_MEDIA_TYPE)
    return {"tenant_id": ref.tenant_id, "sha256": ref.sha256, "size_bytes": int(ref.size_bytes)}


def load_job_document(reference: Mapping[str, Any]) -> bytes:
    """Read back a document :func:`stash_job_document` stored.

    Args:
        reference: The reference from the job's payload.

    Returns:
        The document's bytes.

    Raises:
        JobDocumentMissingError: The reference is not one, or the object is gone.
    """
    from .document_store import DocumentNotFound

    tenant_id = str((reference or {}).get("tenant_id") or "")
    sha256 = str((reference or {}).get("sha256") or "")
    if not tenant_id or not sha256:
        raise JobDocumentMissingError("the job has no document reference")
    try:
        return _document_store().get(tenant_id, sha256)
    except (DocumentNotFound, ValueError) as exc:
        raise JobDocumentMissingError(
            "the job's document is no longer in the document store; submit the work again"
        ) from exc


def stash_job_result(tenant_id: str, result: Mapping[str, Any]) -> str:
    """Put a job result that is too large for the job row into object storage.

    Args:
        tenant_id: The tenant the job is for (a stored object always has an owner).
        result: The result: JSON-encodable.

    Returns:
        The reference the job keeps as ``result_ref``: ``"<tenant_id>/<sha256>"``.

    Raises:
        TypeError: The result is not JSON-encodable.
        DocumentTooLarge: The store caps object size and the result is over it.
        DocumentStoreError: The store failed.
    """
    raw = json.dumps(dict(result), separators=(",", ":"), default=str).encode("utf-8")
    reference = stash_job_document(tenant_id, raw, JOB_RESULT_MEDIA_TYPE)
    return f"{reference['tenant_id']}/{reference['sha256']}"


def load_job_result(result_ref: str) -> Dict[str, Any]:
    """Read back a result :func:`stash_job_result` stored.

    Args:
        result_ref: The job's ``result_ref``.

    Returns:
        The result.

    Raises:
        JobDocumentMissingError: The reference is malformed, or the object is gone.
    """
    tenant_id, _, sha256 = str(result_ref or "").partition("/")
    raw = load_job_document({"tenant_id": tenant_id, "sha256": sha256})
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise JobDocumentMissingError("the job's stored result is not readable") from exc
    if not isinstance(value, dict):
        raise JobDocumentMissingError("the job's stored result is not readable")
    return value
