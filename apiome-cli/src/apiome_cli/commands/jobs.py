"""Background jobs from the command line — JOB-1.7 (#7905).

``apiome jobs show|list|cancel`` read the one job resource every kind of background work shares
(``GET /v1/jobs/{id}``, ``GET /v1/tenants/{tenant}/jobs``, ``POST /v1/jobs/{id}/cancel``). A
job-creating command's ``--no-wait`` prints a job id; ``apiome jobs show <id> --wait`` picks the wait
up again, with the same polling and exit codes (:mod:`apiome_cli.job_wait`).

Exit codes: ``0`` on success; with ``show --wait``, ``1`` when the job failed, was cancelled or did
not finish within ``--timeout``; a refused request exits with its HTTP-derived code (4xx → 2,
5xx → 1), so an unknown job id is ``2``.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

import typer

from apiome_cli.cli_context import json_mode_from_context, no_progress_from_context
from apiome_cli.client import api_paths
from apiome_cli.client.version_scope import tenant_scoped_client
from apiome_cli.help_util import group_callback_without_subcommand
from apiome_cli.job_wait import (
    DEFAULT_JOB_POLL_INTERVAL,
    DEFAULT_JOB_TIMEOUT,
    JOB_TERMINAL_STATES,
    wait_for_job,
)
from apiome_cli.output import emit_json, emit_list_table, emit_record_table

app = typer.Typer(
    name="jobs",
    help="Background jobs: see, wait for and cancel imports and other queued work.",
    context_settings={"help_option_names": ["-h", "--help"]},
    add_completion=False,
)

_STATES = ("queued", "running", "succeeded", "failed", "cancelled")

_JOB_COLUMNS = (
    ("ID", "id", None),
    ("Kind", "kind", None),
    ("State", "state", None),
    ("Attempts", "attempts", None),
    ("Created", "created_at", None),
    ("Finished", "finished_at", None),
)

_JOB_FIELDS = (
    ("ID", "id", None),
    ("Kind", "kind", None),
    ("State", "state", None),
    ("Progress", "progress", lambda value: "" if value is None else f"{value}%"),
    ("Attempts", "attempts", None),
    ("Max attempts", "max_attempts", None),
    ("Cancel requested", "cancel_requested", lambda value: "yes" if value else "no"),
    ("Error", "error", None),
    ("Result reference", "result_ref", None),
    ("Created", "created_at", None),
    ("Finished", "finished_at", None),
)


@app.callback(invoke_without_command=True)
def jobs_group(ctx: typer.Context) -> None:
    """Jobs command group."""
    group_callback_without_subcommand(ctx)


def _emit_job(ctx: typer.Context, job: dict[str, Any]) -> None:
    """Print one job: its JSON under ``--json``, else a field table.

    Args:
        ctx: The Typer context (carries ``--json``).
        job: The job resource.
    """
    if json_mode_from_context(ctx):
        emit_json(job)
        return
    emit_record_table(job, _JOB_FIELDS)


@app.command("show")
def show_job(
    ctx: typer.Context,
    job_id: str = typer.Argument(..., help="The job id (a --no-wait command prints it)."),
    wait: bool = typer.Option(
        False,
        "--wait/--no-wait",
        help="Wait until the job finishes, then exit with its outcome (default: show it now).",
    ),
    timeout: float = typer.Option(
        DEFAULT_JOB_TIMEOUT, "--timeout", min=0.0, help="With --wait: the longest wait, in seconds."
    ),
    poll_interval: float = typer.Option(
        DEFAULT_JOB_POLL_INTERVAL,
        "--poll-interval",
        min=0.1,
        help="With --wait: the shortest pause between polls, in seconds (the server's Retry-After wins when longer).",
    ),
) -> None:
    """Show a job's state, attempts and error (GET /v1/jobs/{id}).

    With --wait it polls until the job finishes and exits 0 when it succeeded, 1 when it failed,
    was cancelled or is still unfinished after --timeout.
    """
    client, _tenant = tenant_scoped_client(ctx)
    if wait:
        job = wait_for_job(
            client,
            job_id,
            timeout=timeout,
            poll_interval=poll_interval,
            no_progress=no_progress_from_context(ctx),
        )
    else:
        job = client.get(api_paths.job(job_id)).json()
    _emit_job(ctx, job)


@app.command("list")
def list_jobs(
    ctx: typer.Context,
    state: list[str] = typer.Option(
        [],
        "--state",
        help="Only jobs in this state: queued, running, succeeded, failed or cancelled. Repeatable.",
    ),
    kind: str | None = typer.Option(None, "--kind", help="Only jobs of this kind, such as import.spec."),
    limit: int = typer.Option(50, "--limit", min=1, max=200, help="Jobs per page (at most 200)."),
    cursor: str | None = typer.Option(
        None, "--cursor", help="Start after this cursor (the previous page's next_cursor)."
    ),
) -> None:
    """List the workspace's jobs, newest first (GET /v1/tenants/{tenant}/jobs)."""
    unknown = [s for s in state if s not in _STATES]
    if unknown:
        raise typer.BadParameter(
            f"{', '.join(unknown)} is not a job state; use {', '.join(_STATES)}", param_hint="--state"
        )
    client, tenant = tenant_scoped_client(ctx)
    query: list[tuple[str, str]] = [("limit", str(limit))]
    query.extend(("state", s) for s in state)
    if kind:
        query.append(("kind", kind))
    if cursor:
        query.append(("cursor", cursor))
    body = client.get(f"{api_paths.tenant_jobs(tenant)}?{urlencode(query)}").json()
    if json_mode_from_context(ctx):
        emit_json(body)
        return
    emit_list_table(body.get("jobs") or [], _JOB_COLUMNS, empty_message="No jobs.", min_width=140)
    if body.get("has_more") and body.get("next_cursor"):
        typer.echo(f"More jobs: apiome jobs list --cursor {body['next_cursor']}")


@app.command("cancel")
def cancel_job(
    ctx: typer.Context,
    job_id: str = typer.Argument(..., help="The job id."),
) -> None:
    """Cancel a job (POST /v1/jobs/{id}/cancel).

    A queued job is cancelled at once; a running one is asked to stop and stops at its next safe
    point (follow it with: apiome jobs show <id> --wait). A finished job is left as it is.
    """
    client, _tenant = tenant_scoped_client(ctx)
    job = client.post(api_paths.job_cancel(job_id)).json()
    if json_mode_from_context(ctx):
        emit_json(job)
        return
    state = job.get("state")
    if state == "cancelled":
        typer.echo(f"Job {job_id} cancelled.")
    elif state in JOB_TERMINAL_STATES:
        typer.echo(f"Job {job_id} had already finished ({state}); nothing to cancel.")
    else:
        typer.echo(f"Job {job_id} is {state}; it was asked to stop and will at its next safe point.")
