"""Poll specification import jobs until a terminal REST state is returned."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import typer

from apiome_cli.client import api_paths
from apiome_cli.client.http import RestClient
from apiome_cli.cli_context import DEFAULT_IMPORT_TIMEOUT
from apiome_cli.exit_codes import EXIT_ERROR
from apiome_cli.job_wait import poll_status
from apiome_cli.progress import import_progress
from apiome_cli.taxonomy_exit import taxonomy_failure_from_payload

DEFAULT_POLL_INTERVAL = 1.0

_TERMINAL_STATES = frozenset({"completed", "failed", "canceled", "rolled-back"})


def format_import_progress(state: str, *, elapsed_seconds: float) -> str:
    """Build a single-line stderr status message for the import poll loop."""
    elapsed = max(0, int(elapsed_seconds))
    return f"Import {state}… ({elapsed}s)"


def format_import_timeout(
    timeout: float,
    job_id: str,
    *,
    last_state: str | None = None,
    last_percent: float | None = None,
    polls: int = 0,
) -> str:
    """Build the error line for an import that did not finish before the deadline.

    The first sentence is the long-standing "Import timed out after N seconds." The second names the
    job, the last state the server reported and how many status checks answered, so a timed-out CI
    run shows whether the job was still working (and how far it got) or never left its first state,
    and whether the server answered quickly (many checks) or slowly (few — each check may take up to
    the timeout).

    Args:
        timeout: The wait limit, in seconds.
        job_id: The import job that was being polled.
        last_state: The state of the last successful poll, or ``None`` when no poll completed.
        last_percent: The ``percent`` of the last poll when the server sent one.
        polls: How many status checks the server answered.

    Returns:
        For example ``Import timed out after 900 seconds. Job 3f2a… was last reported as running
        (42%) after 873 status checks.``
    """
    timeout_seconds = int(timeout)
    unit = "second" if timeout_seconds == 1 else "seconds"
    message = f"Import timed out after {timeout_seconds} {unit}."
    if last_state is None:
        return f"{message} Job {job_id} never reported a state."
    progress = f" ({last_percent:g}%)" if last_percent is not None else ""
    checks = "status check" if polls == 1 else "status checks"
    return f"{message} Job {job_id} was last reported as {last_state}{progress} after {polls} {checks}."


def _failure_detail(payload: dict[str, Any]) -> str | None:
    """Best-effort human-readable reason for a non-completed terminal import.

    Prefers the structured taxonomy ``error`` object (IXH-6.4), then
    ``summary.message``, then error-level events. Returns ``None`` when the
    payload carries no usable detail.
    """
    taxonomy_detail, _ = taxonomy_failure_from_payload(payload)
    if taxonomy_detail:
        return taxonomy_detail

    summary = payload.get("summary")
    if isinstance(summary, dict):
        message = summary.get("message")
        if isinstance(message, str) and message.strip():
            return message.strip()

    events = payload.get("events")
    if isinstance(events, list):
        messages: list[str] = []
        for event in events:
            if not isinstance(event, dict):
                continue
            if str(event.get("level") or "").lower() != "error":
                continue
            message = event.get("message")
            if not isinstance(message, str) or not message.strip():
                continue
            code = event.get("code")
            if isinstance(code, str) and code.strip():
                messages.append(f"[{code.strip()}] {message.strip()}")
            else:
                messages.append(message.strip())
        if messages:
            return "; ".join(messages)

    return None


def _exit_code_for_failure(payload: dict[str, Any]) -> int:
    """Derive the process exit code from the taxonomy category when present."""
    _, exit_code = taxonomy_failure_from_payload(payload)
    error = payload.get("error")
    if isinstance(error, dict) and (
        (isinstance(error.get("code"), str) and error["code"].strip())
        or (isinstance(error.get("category"), str) and error["category"].strip())
    ):
        return exit_code
    return EXIT_ERROR


def exit_for_unfinished_import(payload: dict[str, Any]) -> None:
    """Exit when a final import status is not ``completed``; return when it is.

    Shared by the poll loop and a start request the server answered ``200`` (the import finished
    within its wait, JOB-1.7).

    Args:
        payload: A final import status.

    Raises:
        typer.Exit: The import ended ``failed``, ``canceled``, ``rolled-back`` or
            ``pending-approval`` (the taxonomy's exit code, else ``1``).
    """
    job_state = payload.get("state")
    if job_state == "completed":
        return
    detail = _failure_detail(payload)
    typer.echo(f"Import {job_state}: {detail}" if detail else f"Import {job_state}.", err=True)
    raise typer.Exit(_exit_code_for_failure(payload))


def wait_for_import_job(
    client: RestClient,
    tenant_slug: str,
    job_id: str,
    *,
    poll_interval: float = DEFAULT_POLL_INTERVAL,
    timeout: float = DEFAULT_IMPORT_TIMEOUT,
    no_progress: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Poll ``GET /v1/tenants/{tenant_slug}/imports/{job_id}`` until terminal.

    Polling is the shared job behaviour (:func:`apiome_cli.job_wait.poll_status`, JOB-1.7): it
    honours ``Retry-After`` and answers ``304`` for an unchanged status.

    Args:
        client: The REST client.
        tenant_slug: The importing tenant.
        job_id: The import job.
        poll_interval: The shortest pause between reads.
        timeout: The longest wait, in seconds.
        no_progress: Hide the spinner.
        sleep: Pause (tests pass a fake).
        monotonic: Clock (tests pass a fake).

    Returns:
        The final status, once ``completed``.

    Raises:
        typer.Exit: The import failed (the taxonomy's code), timed out (``1``) or answered a status
            that cannot be read (``1``).
    """
    # Error messaging is deferred until after the progress spinner's context exits: printing while the
    # Rich spinner is live renders the message on top of the spinner line (e.g.
    # "Import running… (0s)Import failed: …"). Inside the loop we only set `error_message`; the
    # message is echoed below, once the spinner has been cleared.
    error_message: str | None = None
    last: dict[str, Any] = {"state": None, "percent": None}

    with import_progress(enabled=not no_progress) as status:

        def _update(payload: dict[str, Any], elapsed: float) -> None:
            job_state = payload.get("state")
            if not isinstance(job_state, str) or not job_state:
                return
            percent = payload.get("percent")
            last["state"] = job_state
            last["percent"] = (
                float(percent)
                if isinstance(percent, (int, float)) and not isinstance(percent, bool)
                else None
            )
            if status is not None:
                status.update(format_import_progress(job_state, elapsed_seconds=elapsed))

        def _is_done(payload: dict[str, Any]) -> bool:
            nonlocal error_message
            job_state = payload.get("state")
            if not isinstance(job_state, str) or not job_state:
                error_message = "Import status response missing state field."
                return True
            return job_state in _TERMINAL_STATES

        outcome = poll_status(
            client,
            api_paths.tenant_import(tenant_slug, job_id),
            is_done=_is_done,
            timeout=timeout,
            poll_interval=poll_interval,
            on_update=_update,
            sleep=sleep,
            monotonic=monotonic,
        )

    payload = outcome.payload or {}
    if error_message is None and not outcome.done:
        error_message = format_import_timeout(
            timeout,
            job_id,
            last_state=last["state"],
            last_percent=last["percent"],
            polls=outcome.polls if last["state"] is not None else 0,
        )
    elif error_message is None:
        exit_for_unfinished_import(payload)
        return payload

    typer.echo(error_message, err=True)
    raise typer.Exit(EXIT_ERROR)
