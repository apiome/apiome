"""The job API contract: submit, wait briefly, then poll (JOB-1.7, #7905).

Every HTTP surface for background work follows the same three rules, and this module holds them so
each route applies them the same way:

* **Submit-and-wait.** A request that creates a job waits a short time for it to finish —
  ``APIOME_JOB_SUBMIT_WAIT_SECONDS`` (2 s by default), or the caller's ``Prefer: wait=N`` up to
  ``APIOME_JOB_SUBMIT_MAX_WAIT_SECONDS``. A job that finishes in time answers ``200`` with the
  operation's normal result; one that does not answers ``202 Accepted`` with a ``Location`` header
  naming the job resource and a ``Retry-After`` header (:func:`respond_after_wait`).
* **One job resource.** ``GET /v1/jobs/{id}`` returns a :class:`JobResource` — state, progress,
  attempts, result reference and error — for any job kind (:func:`job_resource`;
  the routes are in :mod:`app.job_routes`).
* **Polling guidance.** A status read of an unfinished job carries ``Retry-After``; every status
  read carries an ``ETag``, and an ``If-None-Match`` that still matches answers ``304 Not Modified``
  with no body (:func:`conditional_response`).

Clients poll apiome-rest, which reads the job row. Nothing outside the services reads the database,
and workers are never called directly.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
import time
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Union

from fastapi import Header, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .config import settings
from .job_contract import TERMINAL_STATES, Job, JobState

__all__ = [
    "JOB_LIST_PATH",
    "JobAccepted",
    "JobListResponse",
    "JobResource",
    "JobResourceLinks",
    "PREFER_WAIT_PATTERN",
    "conditional_response",
    "etag_for",
    "etag_matches",
    "job_location",
    "job_resource",
    "job_retry_after",
    "parse_prefer_wait",
    "prefer_header",
    "respond_after_wait",
    "status_read_responses",
    "submit_responses",
    "submit_wait_seconds",
    "wait_for_job",
]

#: The job collection; a job is ``{JOB_LIST_PATH}/{id}``.
JOB_LIST_PATH = "/v1/jobs"

#: ``wait=N`` inside a ``Prefer`` header (RFC 7240 §4.3): whole or fractional seconds.
PREFER_WAIT_PATTERN = re.compile(r"^\s*wait\s*=\s*\"?(\d+(?:\.\d+)?)\"?\s*$", re.IGNORECASE)

#: Pauses between reads of the job row while a request waits: quick at first, then every 0.5 s.
_WAIT_STEPS = (0.05, 0.1, 0.2, 0.3, 0.5)


# -------------------------------------------------------------------------------------------------
# The job resource
# -------------------------------------------------------------------------------------------------


class JobResourceLinks(BaseModel):
    """Where to read and cancel the job."""

    self: str = Field(description="`GET` this path for the job's state.")
    cancel: str = Field(description="`POST` this path (or `DELETE` the job) to cancel it.")


class JobResource(BaseModel):
    """One background job, whatever its kind (JOB-1.7, #7905)."""

    id: str = Field(description="The job id. A feature's own job id (an import's `job_id`) is the same id.")
    kind: str = Field(description="The job kind, such as `import.spec`.")
    state: JobState = Field(
        description="`queued`, `running`, `succeeded`, `failed` or `cancelled`; the last three are final."
    )
    done: bool = Field(description="True once the state is final: stop polling.")
    progress: Optional[int] = Field(
        None,
        ge=0,
        le=100,
        description=(
            "Percent complete when the kind reports it; null otherwise. The feature's own status "
            "endpoint carries its detailed progress."
        ),
    )
    attempts: int = Field(description="Attempts so far, the current one included while running.")
    max_attempts: int = Field(description="Attempts before the job fails for good.")
    cancel_requested: bool = Field(description="Someone asked the running job to stop.")
    result: Optional[Dict[str, Any]] = Field(None, description="Small JSON outcome, once succeeded.")
    result_ref: Optional[str] = Field(None, description="Reference to a larger outcome in object storage.")
    error: Optional[str] = Field(None, description="The error of the last failed attempt.")
    created_at: Optional[datetime] = Field(None, description="When the job was submitted.")
    finished_at: Optional[datetime] = Field(None, description="When the job reached a final state.")
    links: JobResourceLinks


class JobListResponse(BaseModel):
    """One page of the tenant's jobs, newest first."""

    jobs: List[JobResource]
    limit: int = Field(description="Page size applied to this response.")
    has_more: bool = Field(False, description="Whether another page exists.")
    next_cursor: Optional[str] = Field(
        None, description="Pass as `cursor` to read the next page; null on the last page."
    )


class JobAccepted(BaseModel):
    """The ``202`` body of an operation whose answer is the job's own (JOB-1.16, #7999)."""

    job_id: str = Field(description="The job id.")
    kind: str = Field(description="The job kind, such as `convert.preview`.")
    state: JobState = Field(description="The job's state when the request answered.")
    status_path: str = Field(description="`GET` it for the job's state (the job resource).")
    result_path: str = Field(
        description=(
            "`GET` it for the operation's answer: `202` while the job is unfinished, then the "
            "result the request would have returned (its status included)."
        )
    )

    @classmethod
    def for_job(cls, job: Job) -> "JobAccepted":
        """The accepted body of ``job``.

        Args:
            job: The job just submitted.

        Returns:
            Its id, kind and state, and the paths to read its state and its answer.
        """
        location = job_location(job.id)
        return cls(
            job_id=job.id,
            kind=job.kind,
            state=job.state,
            status_path=location,
            result_path=f"{location}/result",
        )


def job_location(job_id: str) -> str:
    """The job resource's path.

    Args:
        job_id: The job id.

    Returns:
        ``/v1/jobs/{job_id}``.
    """
    return f"{JOB_LIST_PATH}/{job_id}"


def job_resource(job: Job) -> JobResource:
    """The API view of a stored job. Never exposes the payload, lease holder or idempotency key.

    Args:
        job: The job as the queue has it.

    Returns:
        The job resource.
    """
    location = job_location(job.id)
    progress: Optional[int] = None
    if job.state is JobState.SUCCEEDED:
        progress = 100
    return JobResource(
        id=job.id,
        kind=job.kind,
        state=job.state,
        done=job.state in TERMINAL_STATES,
        progress=progress,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        cancel_requested=job.cancel_requested,
        result=job.result,
        result_ref=job.result_ref,
        error=job.last_error,
        created_at=job.created_at,
        finished_at=job.finished_at,
        links=JobResourceLinks(self=location, cancel=f"{location}/cancel"),
    )


def job_retry_after(job: Job, *, now: Optional[datetime] = None) -> Optional[int]:
    """How long a client should wait before it reads an unfinished job again.

    Args:
        job: The job.
        now: The current time (tests pin it).

    Returns:
        Seconds (``APIOME_JOB_POLL_RETRY_AFTER_SECONDS``, or the time until a retry is due when
        that is later, capped at 300 s), or ``None`` for a finished job.
    """
    if job.state in TERMINAL_STATES:
        return None
    seconds = int(settings.job_poll_retry_after_seconds)
    if job.state is JobState.QUEUED and job.retry_at is not None:
        moment = now or datetime.now(timezone.utc)
        due = job.retry_at if job.retry_at.tzinfo else job.retry_at.replace(tzinfo=timezone.utc)
        seconds = max(seconds, math.ceil((due - moment).total_seconds()))
    return min(max(1, seconds), 300)


# -------------------------------------------------------------------------------------------------
# Submit-and-wait
# -------------------------------------------------------------------------------------------------


def prefer_header() -> Any:
    """The ``Prefer`` request header a job-creating operation reads.

    Returns:
        A FastAPI ``Header`` default.
    """
    return Header(
        default=None,
        alias="Prefer",
        description=(
            "RFC 7240 preferences. `wait=N` waits up to N seconds (at most "
            "`APIOME_JOB_SUBMIT_MAX_WAIT_SECONDS`, 10 by default) for the job to finish; "
            "`respond-async` alone answers 202 at once. Without it the server waits "
            "`APIOME_JOB_SUBMIT_WAIT_SECONDS` (2 by default)."
        ),
    )


def parse_prefer_wait(prefer: Optional[str]) -> Optional[float]:
    """Read the caller's wait from a ``Prefer`` header.

    Args:
        prefer: The header's value (preferences separated by commas), or ``None``.

    Returns:
        The ``wait=N`` seconds; ``0`` for ``respond-async`` without a wait; ``None`` when the
        header asks for neither (or is malformed), so the server's default applies.
    """
    if not prefer:
        return None
    respond_async = False
    for item in str(prefer).split(","):
        token = item.split(";", 1)[0].strip()
        if not token:
            continue
        match = PREFER_WAIT_PATTERN.match(token)
        if match:
            return float(match.group(1))
        if token.lower() == "respond-async":
            respond_async = True
    return 0.0 if respond_async else None


def submit_wait_seconds(prefer: Optional[str]) -> float:
    """How long this submit waits for its job.

    Args:
        prefer: The request's ``Prefer`` header.

    Returns:
        The caller's wait, or the server's default, never more than
        ``APIOME_JOB_SUBMIT_MAX_WAIT_SECONDS`` nor below 0.
    """
    asked = parse_prefer_wait(prefer)
    seconds = float(settings.job_submit_wait_seconds) if asked is None else asked
    return max(0.0, min(seconds, float(settings.job_submit_max_wait_seconds)))


async def wait_for_job(
    job_id: str,
    seconds: float,
    *,
    get: Optional[Callable[[str], Optional[Job]]] = None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> Optional[Job]:
    """Read the job row until the job is finished or ``seconds`` have passed.

    Each read runs in a worker thread, never on the event loop.

    Args:
        job_id: The job.
        seconds: The longest wait; ``0`` reads once.
        get: Reads one job (defaults to :func:`app.job_submit.get_job`).
        sleep: Awaitable pause (tests pass a fake).
        monotonic: Clock (tests pass a fake).

    Returns:
        The job as last read — finished, or still queued or running when time ran out — or
        ``None`` when there is no such job.
    """
    if get is None:
        from .job_submit import get_job as get

    deadline = monotonic() + max(0.0, float(seconds))
    step = 0
    while True:
        job = await asyncio.to_thread(get, job_id)
        if job is None or job.state in TERMINAL_STATES:
            return job
        remaining = deadline - monotonic()
        if remaining <= 0:
            return job
        await sleep(min(_WAIT_STEPS[min(step, len(_WAIT_STEPS) - 1)], remaining))
        step += 1


def _json(model: BaseModel, by_alias: bool = False) -> Any:
    """A model as JSON-ready data; ``by_alias`` writes each field's serialization alias."""
    return model.model_dump(mode="json", by_alias=by_alias)


async def respond_after_wait(
    job_id: str,
    *,
    prefer: Optional[str],
    accepted: BaseModel,
    finished: Callable[[Job], Awaitable[Optional[Union[BaseModel, Response]]]],
    wait: Callable[..., Awaitable[Optional[Job]]] = wait_for_job,
    by_alias: bool = False,
) -> Response:
    """Answer a job-creating request: the result if the job finished in time, else ``202``.

    Args:
        job_id: The job the request created.
        prefer: The request's ``Prefer`` header.
        accepted: The ``202`` body (the operation's accepted shape, with its own status path).
        finished: Builds the operation's normal result from the finished job. It returns ``None``
            when the result is not readable yet, and the request answers ``202`` instead. It may
            return a whole ``Response`` (the job's own answer, with its own status, as
            :func:`app.job_results.job_outcome_response` builds it); the headers are added to it.
        wait: Waits for the job (tests pass a fake).
        by_alias: Write the bodies with their fields' serialization aliases (camelCase), for an
            operation whose models declare them.

    Returns:
        ``200`` with the result, or ``202`` with ``accepted``, ``Location: /v1/jobs/{id}`` and
        ``Retry-After``. Either carries ``Preference-Applied`` when the caller sent a wait.
    """
    seconds = submit_wait_seconds(prefer)
    headers: Dict[str, str] = {}
    if parse_prefer_wait(prefer) is not None:
        headers["Preference-Applied"] = f"wait={_format_seconds(seconds)}"
    job = await wait(job_id, seconds)
    if job is not None and job.state in TERMINAL_STATES:
        result = await finished(job)
        if isinstance(result, Response):
            result.headers.update(headers)
            return result
        if result is not None:
            return JSONResponse(_json(result, by_alias), status_code=200, headers=headers)
    headers["Location"] = job_location(job_id)
    headers["Retry-After"] = str(
        (job_retry_after(job) if job is not None else None) or int(settings.job_poll_retry_after_seconds)
    )
    return JSONResponse(_json(accepted, by_alias), status_code=202, headers=headers)


def _format_seconds(seconds: float) -> str:
    """``2`` for 2.0, ``2.5`` for 2.5."""
    return str(int(seconds)) if float(seconds).is_integer() else f"{seconds:g}"


# -------------------------------------------------------------------------------------------------
# Status reads
# -------------------------------------------------------------------------------------------------


def etag_for(body: BaseModel) -> str:
    """A weak entity tag for a status body: equal bodies, equal tags.

    Args:
        body: The body about to be sent.

    Returns:
        ``W/"<32 hex characters>"``.
    """
    digest = hashlib.sha256(body.model_dump_json().encode("utf-8")).hexdigest()[:32]
    return f'W/"{digest}"'


def etag_matches(if_none_match: Optional[str], etag: str) -> bool:
    """Whether an ``If-None-Match`` header names ``etag`` (weak comparison, RFC 9110 §13.1.2).

    Args:
        if_none_match: The request header, or ``None``.
        etag: The current entity tag.

    Returns:
        True for ``*`` or a listed tag equal to ``etag`` once ``W/`` is set aside.
    """
    if not if_none_match:
        return False
    current = etag[2:] if etag.startswith("W/") else etag
    for candidate in if_none_match.split(","):
        tag = candidate.strip()
        if tag == "*":
            return True
        if (tag[2:] if tag.startswith("W/") else tag) == current:
            return True
    return False


def conditional_response(
    request: Request, body: BaseModel, *, retry_after: Optional[int], by_alias: bool = False
) -> Response:
    """A status read with polling guidance.

    Args:
        request: The request (its ``If-None-Match`` header is read).
        body: The status body.
        retry_after: Seconds before the next poll for an unfinished job; ``None`` once finished.
        by_alias: Write the body with its fields' serialization aliases (as :func:`respond_after_wait`).

    Returns:
        ``304`` with no body when ``If-None-Match`` matches, else ``200`` with ``body``; both carry
        ``ETag``, ``Cache-Control: private, no-cache`` and, for an unfinished job, ``Retry-After``.
    """
    etag = etag_for(body)
    headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
    if retry_after is not None:
        headers["Retry-After"] = str(int(retry_after))
    if etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return JSONResponse(_json(body, by_alias), status_code=200, headers=headers)


# -------------------------------------------------------------------------------------------------
# OpenAPI
# -------------------------------------------------------------------------------------------------

_LOCATION_HEADER = {"description": "The job resource, `/v1/jobs/{id}`, to poll.", "schema": {"type": "string"}}
_RETRY_AFTER_HEADER = {
    "description": "Seconds to wait before polling again.",
    "schema": {"type": "integer"},
}
_PREFERENCE_APPLIED_HEADER = {
    "description": "`wait=N`: the wait the server applied, when the request sent `Prefer: wait`.",
    "schema": {"type": "string"},
}
_ETAG_HEADER = {
    "description": "Send it back in `If-None-Match` to get `304` while nothing changed.",
    "schema": {"type": "string"},
}


def submit_responses(result_model: type[BaseModel], accepted_model: type[BaseModel]) -> Dict[int | str, Dict[str, Any]]:
    """The ``200`` / ``202`` responses of a job-creating operation, for its route's ``responses``.

    Args:
        result_model: The operation's normal result (sent when the job finished in the wait).
        accepted_model: The body of a ``202``.

    Returns:
        A FastAPI ``responses`` mapping.
    """
    return {
        200: {
            "model": result_model,
            "description": (
                "The job finished within the wait (`Prefer: wait=N`, or the server's default): the "
                "operation's normal result."
            ),
            "headers": {"Preference-Applied": _PREFERENCE_APPLIED_HEADER},
        },
        202: {
            "model": accepted_model,
            "description": (
                "The job is still queued or running. Poll `Location` (the job resource) or the "
                "operation's own status path, waiting `Retry-After` seconds between reads."
            ),
            "headers": {
                "Location": _LOCATION_HEADER,
                "Retry-After": _RETRY_AFTER_HEADER,
                "Preference-Applied": _PREFERENCE_APPLIED_HEADER,
            },
        },
    }


def status_read_responses() -> Dict[int | str, Dict[str, Any]]:
    """The ``200`` headers and ``304`` of a job status read, for its route's ``responses``.

    Returns:
        A FastAPI ``responses`` mapping (the ``200`` body comes from the route's model).
    """
    return {
        200: {
            "headers": {
                "ETag": _ETAG_HEADER,
                "Retry-After": {
                    "description": "While the job is unfinished: seconds to wait before polling again.",
                    "schema": {"type": "integer"},
                },
            }
        },
        304: {"description": "Not modified: the `If-None-Match` tag still matches. No body."},
    }
