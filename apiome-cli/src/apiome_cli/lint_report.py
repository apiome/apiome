"""Read a version's lint report, following a lint run when it is not ready — JOB-1.15 (#7998).

``GET …/lint`` serves the report stored on the revision. When there is none, or the content
changed, apiome-rest has a worker lint the revision: the route waits a moment and answers ``200``
with the report, or ``202`` with ``{job_id, status_path}``. :func:`fetch_lint_report` asks for the
longest wait and, on a ``202``, polls ``status_path`` (:func:`apiome_cli.job_wait.poll_status`:
``Retry-After``, ``If-None-Match``) until the run is done.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import typer

from apiome_cli.client.errors import exit_on_api_error
from apiome_cli.client.http import RestClient
from apiome_cli.exit_codes import EXIT_ERROR
from apiome_cli.job_wait import DEFAULT_JOB_POLL_INTERVAL, format_job_timeout, poll_status

__all__ = ["DEFAULT_LINT_TIMEOUT", "LINT_PREFER_WAIT", "fetch_lint_report"]

#: The ``Prefer`` value of the lint read: wait up to 10 s (the server caps it) before ``202``.
LINT_PREFER_WAIT = "wait=10"

#: Seconds to follow a lint run before giving up.
DEFAULT_LINT_TIMEOUT = 300.0


def fetch_lint_report(
    client: RestClient,
    path: str,
    *,
    timeout: float = DEFAULT_LINT_TIMEOUT,
    poll_interval: float = DEFAULT_JOB_POLL_INTERVAL,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """GET a lint route and return its report, following the lint run on a ``202``.

    Args:
        client: The REST client.
        path: The lint route (``api_paths.version_lint``, with any query).
        timeout: The longest time to follow a run, in seconds.
        poll_interval: The shortest pause between status reads, in seconds.
        sleep: Pause (tests pass a fake).
        monotonic: Clock (tests pass a fake).

    Returns:
        The lint report.

    Raises:
        typer.Exit: The HTTP code (4xx → 2, 5xx → 1) when the route refused; ``1`` when the run
            failed, was cancelled, named no status path, or was still going at ``timeout``.
    """
    response = client.get_raw(path, headers={"Prefer": LINT_PREFER_WAIT})
    exit_on_api_error(response)
    body = response.json()
    if response.status_code != 202:
        return body
    job_id = str((body or {}).get("job_id") or "")
    status_path = (body or {}).get("status_path")
    if not isinstance(status_path, str) or not status_path:
        typer.echo("The lint run gave no status path.", err=True)
        raise typer.Exit(EXIT_ERROR)
    outcome = poll_status(
        client,
        status_path,
        is_done=lambda payload: bool(payload.get("done")),
        timeout=timeout,
        poll_interval=poll_interval,
        sleep=sleep,
        monotonic=monotonic,
    )
    run = outcome.payload or {}
    if not outcome.done:
        typer.echo(format_job_timeout(timeout, job_id, run.get("state")), err=True)
        raise typer.Exit(EXIT_ERROR)
    report = run.get("report")
    if run.get("state") == "succeeded" and isinstance(report, dict):
        return report
    error = run.get("error")
    detail = f": {error}" if isinstance(error, str) and error.strip() else "."
    typer.echo(f"Lint run {job_id} {run.get('state')}{detail}", err=True)
    raise typer.Exit(EXIT_ERROR)
