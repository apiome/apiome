"""A job's answer to its caller: kept in the row when small, in object storage when not (JOB-1.16, #7999).

An operation that moved onto the queue still owes its caller the answer the request used to give:
an HTTP status and a JSON body (a conversion preview, a round-trip verdict, or a ``404`` for an
item that no longer exists). The handler builds that answer and hands it to
:func:`store_job_result`; the request side reads it back with :func:`read_job_result` and turns it
into a response with :func:`job_outcome_response`.

**Where the answer lives.** The job row keeps results up to :data:`~app.job_contract.MAX_RESULT_BYTES`
(64 KiB). An answer over that goes to the install's document store (the same store
:func:`app.job_submit.stash_job_document` uses) and the row keeps:

* ``result`` — ``{"http_status", "size_bytes"}``, so a reader sees the outcome without the body;
* ``result_ref`` — ``document:<tenant_id>/<sha256>``, where the body is.

Objects are content-addressed, so a handler that runs twice stores the same object once. Nothing
here deletes one: the document store's clean-up collects it once nothing references it and its
grace period (``APIOME_DOCUMENT_GC_GRACE_HOURS``) is over; a later read then answers ``410``.

Every function that touches the store blocks: call it from a worker thread (``asyncio.to_thread``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional

from fastapi.responses import JSONResponse

from .job_contract import MAX_RESULT_BYTES, Job, JobState

__all__ = [
    "HTTP_STATUS_KEY",
    "JobAnswer",
    "RESULT_REF_KEY",
    "RESULT_REF_PREFIX",
    "job_outcome_response",
    "parse_result_ref",
    "read_job_result",
    "split_result_ref",
    "store_job_result",
]

#: Key of the HTTP status in a stored answer.
HTTP_STATUS_KEY = "http_status"
#: Key of the JSON body in an answer kept in the row.
_BODY_KEY = "body"
#: Key a handler's return value uses to hand the runner a ``result_ref`` (it never reaches the row).
RESULT_REF_KEY = "$result_ref"
#: Prefix of a ``result_ref`` that names an object in the document store.
RESULT_REF_PREFIX = "document:"
#: Media type of a stored answer.
_MEDIA_TYPE = "application/json"


@dataclass(frozen=True)
class JobAnswer:
    """What a finished job answers its caller.

    Attributes:
        http_status: The HTTP status the request would have answered.
        body: The JSON body.
    """

    http_status: int
    body: Any


def _encode(value: Any) -> bytes:
    """Compact JSON bytes of ``value``."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")


def store_job_result(tenant_id: str, body: Any, *, http_status: int = 200) -> Dict[str, Any]:
    """Build a handler's return value: the answer in the row, or in object storage when too large.

    Args:
        tenant_id: The tenant the job ran for (owns the stored object).
        body: The JSON-ready body (dump models with ``mode="json", by_alias=True`` so the stored
            body is the wire form).
        http_status: The HTTP status of the answer.

    Returns:
        ``{"http_status", "body"}`` when it fits in the row; otherwise ``{"http_status",
        "size_bytes", RESULT_REF_KEY: "document:<tenant>/<sha256>"}`` — the runner moves the
        reference to the job's ``result_ref`` (:func:`split_result_ref`).

    Raises:
        DocumentTooLarge: The store caps object size and the answer is over it.
        DocumentStoreError: The store failed.
    """
    status = int(http_status)
    inline = {HTTP_STATUS_KEY: status, _BODY_KEY: body}
    encoded = _encode(inline)
    if len(encoded) <= MAX_RESULT_BYTES:
        return inline
    from .job_submit import stash_job_document

    ref = stash_job_document(tenant_id, encoded, _MEDIA_TYPE)
    return {
        HTTP_STATUS_KEY: status,
        "size_bytes": int(ref["size_bytes"]),
        RESULT_REF_KEY: f"{RESULT_REF_PREFIX}{ref['tenant_id']}/{ref['sha256']}",
    }


def split_result_ref(value: Optional[Mapping[str, Any]]) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Separate a handler's result from the object-storage reference it carries, if any.

    Args:
        value: What the handler returned, as small JSON (or ``None``).

    Returns:
        ``(result, result_ref)``: the result without :data:`RESULT_REF_KEY`, and the reference
        (``None`` when the handler returned none).
    """
    if value is None:
        return None, None
    result = dict(value)
    ref = result.pop(RESULT_REF_KEY, None)
    return result, (str(ref) if ref else None)


def parse_result_ref(result_ref: str) -> Dict[str, str]:
    """The document reference inside a ``result_ref``.

    Args:
        result_ref: ``document:<tenant_id>/<sha256>``.

    Returns:
        ``{"tenant_id", "sha256"}`` (empty values when the reference is not one of ours, which
        :func:`app.job_submit.load_job_document` refuses).
    """
    text = str(result_ref or "")
    if not text.startswith(RESULT_REF_PREFIX):
        return {"tenant_id": "", "sha256": ""}
    tenant_id, _, sha256 = text[len(RESULT_REF_PREFIX):].partition("/")
    return {"tenant_id": tenant_id, "sha256": sha256}


def read_job_result(job: Job) -> JobAnswer:
    """The answer a succeeded job left for its caller.

    Args:
        job: A ``succeeded`` job.

    Returns:
        The stored answer. A job whose result is not an answer (a kind that keeps its own status,
        such as ``import.spec``) answers ``200`` with its small result as the body.

    Raises:
        JobDocumentMissingError: The answer was in object storage and is gone.
    """
    if job.result_ref:
        from .job_submit import load_job_document

        stored = json.loads(load_job_document(parse_result_ref(job.result_ref)).decode("utf-8"))
        return JobAnswer(int(stored.get(HTTP_STATUS_KEY, 200)), stored.get(_BODY_KEY))
    result = job.result or {}
    if HTTP_STATUS_KEY in result and _BODY_KEY in result:
        return JobAnswer(int(result[HTTP_STATUS_KEY]), result[_BODY_KEY])
    return JobAnswer(200, result)


def job_outcome_response(job: Job) -> Optional[JSONResponse]:
    """The response a finished job gives its caller.

    Args:
        job: The job as the queue has it.

    Returns:
        ``None`` while the job is unfinished. Otherwise: the stored answer for a ``succeeded`` job;
        ``410`` when that answer is no longer stored; ``409`` with the error for a ``failed`` job
        (crash, time limit, lost worker) and for a ``cancelled`` one.
    """
    from .job_submit import JobDocumentMissingError

    if job.state is JobState.SUCCEEDED:
        try:
            answer = read_job_result(job)
        except JobDocumentMissingError:
            return JSONResponse(
                {"detail": "The job's result is no longer stored; submit the work again."}, status_code=410
            )
        return JSONResponse(answer.body, status_code=answer.http_status)
    if job.state is JobState.FAILED:
        error = (job.last_error or "").strip()
        detail = f"The job failed: {error}" if error else "The job failed."
        return JSONResponse({"detail": detail, "job_id": job.id, "state": job.state.value}, status_code=409)
    if job.state is JobState.CANCELLED:
        return JSONResponse(
            {"detail": "The job was cancelled.", "job_id": job.id, "state": job.state.value}, status_code=409
        )
    return None
