"""One way to wait for a background job — JOB-1.7 (#7905).

Every job-creating command shares this behaviour:

* ``--wait`` (the default) polls until the job finishes; ``--no-wait`` sends
  ``Prefer: respond-async`` (:func:`submit_headers`), prints the accepted job and exits ``0``.
* A job-creating request may already answer ``200`` with the finished result: the server waits a
  moment before it answers ``202`` (submit-and-wait). Nothing is polled then.
* Polling follows the server's guidance (:func:`poll_status`): it waits ``Retry-After`` seconds
  between reads when the server sends it (never less than ``--poll-interval``), sends the last
  ``ETag`` back in ``If-None-Match``, and treats ``304 Not Modified`` as "unchanged".
* Exit codes, with ``--wait``: ``0`` when the job succeeded; the command's failure code when it
  failed or was cancelled (``1`` unless the command maps the failure more finely, as imports do
  through the error taxonomy); ``1`` when the wait timed out, with a line that names the job and
  ``apiome jobs show <id> --wait`` to keep waiting.

``apiome jobs show|list|cancel`` (:mod:`apiome_cli.commands.jobs`) read the shared job resource,
``GET /v1/jobs/{id}``.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
import typer

from apiome_cli.client import api_paths
from apiome_cli.client.errors import exit_on_api_error
from apiome_cli.client.http import RestClient
from apiome_cli.exit_codes import EXIT_ERROR
from apiome_cli.progress import import_progress

__all__ = [
    "DEFAULT_JOB_POLL_INTERVAL",
    "DEFAULT_JOB_TIMEOUT",
    "JOB_TERMINAL_STATES",
    "NO_WAIT_PREFER",
    "PollOutcome",
    "format_job_timeout",
    "poll_status",
    "retry_after_seconds",
    "submit_headers",
    "wait_for_job",
    "wait_for_job_result",
]

#: Seconds between polls when the server sends no ``Retry-After``.
DEFAULT_JOB_POLL_INTERVAL = 1.0

#: Seconds ``apiome jobs show --wait`` waits by default.
DEFAULT_JOB_TIMEOUT = 900.0

#: The states of the job resource after which nothing changes.
JOB_TERMINAL_STATES = frozenset({"succeeded", "failed", "cancelled"})

#: The ``Prefer`` value a ``--no-wait`` submit sends: answer ``202`` at once.
NO_WAIT_PREFER = "respond-async"

#: The longest ``Retry-After`` the CLI honours, so a confused server cannot stall a pipeline.
_MAX_RETRY_AFTER = 60.0


def submit_headers(wait: bool) -> dict[str, str]:
    """The extra request headers of a job-creating request.

    Args:
        wait: ``--wait`` / ``--no-wait``.

    Returns:
        ``{}`` with ``--wait`` (the server may answer ``200`` when the job finishes quickly);
        ``{"Prefer": "respond-async"}`` with ``--no-wait``.
    """
    return {} if wait else {"Prefer": NO_WAIT_PREFER}


def retry_after_seconds(response: httpx.Response) -> float | None:
    """The response's ``Retry-After`` in seconds.

    Args:
        response: A status read or ``202``.

    Returns:
        The seconds (at most 60), or ``None`` when the header is absent or not a number (an
        HTTP-date is not honoured: the job API always sends seconds).
    """
    raw = response.headers.get("retry-after")
    if raw is None:
        return None
    try:
        seconds = float(str(raw).strip())
    except ValueError:
        return None
    if seconds < 0:
        return None
    return min(seconds, _MAX_RETRY_AFTER)


@dataclass
class PollOutcome:
    """How a :func:`poll_status` loop ended.

    Attributes:
        payload: The last status the server sent, or ``None`` when none was read.
        done: ``True`` when ``is_done`` accepted ``payload``; ``False`` when the wait timed out.
        polls: How many reads the server answered (a ``304`` counts).
    """

    payload: dict[str, Any] | None
    done: bool
    polls: int


def poll_status(
    client: RestClient,
    path: str,
    *,
    is_done: Callable[[dict[str, Any]], bool],
    timeout: float,
    poll_interval: float = DEFAULT_JOB_POLL_INTERVAL,
    on_update: Callable[[dict[str, Any], float], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> PollOutcome:
    """Read a status path until ``is_done`` says so or ``timeout`` passes.

    Args:
        client: The REST client.
        path: The status path (``/v1/jobs/{id}``, or a feature's own status path).
        is_done: Whether a status is final. It may also raise ``typer.Exit`` to stop with an error
            (for example on a status without a state).
        timeout: The longest wait, in seconds.
        poll_interval: The shortest pause between reads, in seconds.
        on_update: Called with each status and the seconds elapsed (a progress line).
        sleep: Pause (tests pass a fake).
        monotonic: Clock (tests pass a fake).

    Returns:
        The outcome.

    Raises:
        typer.Exit: An HTTP error (4xx → 2, 5xx → 1), a body that is not a JSON object, or
            whatever ``is_done`` raises.
    """
    started = monotonic()
    deadline = started + timeout
    payload: dict[str, Any] | None = None
    etag: str | None = None
    polls = 0
    while monotonic() < deadline:
        headers = {"If-None-Match": etag} if etag and payload is not None else None
        response = client.get_raw(path, headers=headers)
        if response.status_code != 304:
            exit_on_api_error(response)
            body = response.json()
            if not isinstance(body, dict):
                typer.echo("The job status response was not a JSON object.", err=True)
                raise typer.Exit(EXIT_ERROR)
            payload = body
            etag = response.headers.get("etag") or None
        polls += 1
        if payload is not None:
            if on_update is not None:
                on_update(payload, monotonic() - started)
            if is_done(payload):
                return PollOutcome(payload=payload, done=True, polls=polls)
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        pause = max(poll_interval, retry_after_seconds(response) or 0.0)
        sleep(min(pause, remaining))
    return PollOutcome(payload=payload, done=False, polls=polls)


def format_job_timeout(timeout: float, job_id: str, last_state: str | None) -> str:
    """The error line of a job that did not finish within the wait.

    Args:
        timeout: The wait, in seconds.
        job_id: The job.
        last_state: The last state read, or ``None``.

    Returns:
        For example ``Job 3f2a… is still running after 900 seconds. Keep waiting with: apiome jobs
        show 3f2a… --wait``. A job still ``queued`` adds a sentence naming the missing worker
        (``apiome-worker``, or ``APIOME_REST_ROLE=all``).
    """
    seconds = int(timeout)
    unit = "second" if seconds == 1 else "seconds"
    state = last_state or "unknown"
    message = (
        f"Job {job_id} is still {state} after {seconds} {unit}. "
        f"Keep waiting with: apiome jobs show {job_id} --wait"
    )
    if state == "queued":
        message += (
            " A job that stays queued is waiting for a worker: check that `apiome-worker` is "
            "running (or that the REST service runs with APIOME_REST_ROLE=all)."
        )
    return message


def wait_for_job(
    client: RestClient,
    job_id: str,
    *,
    timeout: float = DEFAULT_JOB_TIMEOUT,
    poll_interval: float = DEFAULT_JOB_POLL_INTERVAL,
    no_progress: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Poll ``GET /v1/jobs/{job_id}`` until the job finishes.

    Args:
        client: The REST client.
        job_id: The job.
        timeout: The longest wait, in seconds.
        poll_interval: The shortest pause between reads.
        no_progress: Hide the spinner.
        sleep: Pause (tests pass a fake).
        monotonic: Clock (tests pass a fake).

    Returns:
        The job resource, once ``succeeded``.

    Raises:
        typer.Exit: ``1`` when the job failed, was cancelled or did not finish in time; the HTTP
            code (4xx → 2, 5xx → 1) when it could not be read.
    """
    with import_progress(enabled=not no_progress, initial_message="Waiting for the job…") as status:

        def _update(payload: dict[str, Any], elapsed: float) -> None:
            if status is not None:
                status.update(f"Job {payload.get('state', '…')}… ({max(0, int(elapsed))}s)")

        outcome = poll_status(
            client,
            api_paths.job(job_id),
            is_done=lambda payload: payload.get("state") in JOB_TERMINAL_STATES,
            timeout=timeout,
            poll_interval=poll_interval,
            on_update=_update,
            sleep=sleep,
            monotonic=monotonic,
        )
    job = outcome.payload or {}
    if not outcome.done:
        typer.echo(format_job_timeout(timeout, job_id, job.get("state")), err=True)
        raise typer.Exit(EXIT_ERROR)
    if job.get("state") == "succeeded":
        return job
    error = job.get("error")
    detail = f": {error}" if isinstance(error, str) and error.strip() else "."
    typer.echo(f"Job {job_id} {job.get('state')}{detail}", err=True)
    raise typer.Exit(EXIT_ERROR)


def wait_for_job_result(
    client: RestClient,
    job_id: str,
    *,
    timeout: float = DEFAULT_JOB_TIMEOUT,
    poll_interval: float = DEFAULT_JOB_POLL_INTERVAL,
    no_progress: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Wait for a job whose answer is the operation's own response, then read it (JOB-1.16).

    Conversion and round-trip answer ``202`` when their job outlasts the server's wait. This polls
    ``GET /v1/jobs/{job_id}`` until the job finishes (:func:`wait_for_job`), then reads
    ``GET /v1/jobs/{job_id}/result`` — the body the request would have returned.

    Args:
        client: The REST client.
        job_id: The job.
        timeout: The longest wait, in seconds.
        poll_interval: The shortest pause between reads.
        no_progress: Hide the spinner.
        sleep: Pause (tests pass a fake).
        monotonic: Clock (tests pass a fake).

    Returns:
        The operation's response body.

    Raises:
        typer.Exit: ``1`` when the job failed, was cancelled or did not finish in time; the HTTP
            code when the answer is a refusal (4xx → 2, 5xx → 1), with the server's message.
    """
    wait_for_job(
        client,
        job_id,
        timeout=timeout,
        poll_interval=poll_interval,
        no_progress=no_progress,
        sleep=sleep,
        monotonic=monotonic,
    )
    body = client.get(api_paths.job_result(job_id)).json()
    if not isinstance(body, dict):
        typer.echo("The job's result was not a JSON object.", err=True)
        raise typer.Exit(EXIT_ERROR)
    return body
