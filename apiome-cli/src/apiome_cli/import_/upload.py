"""Upload OpenAPI documents to apiome-rest and resolve import results."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from re import Pattern, compile as compile_regex
from typing import Any, Literal

import httpx
import typer

from apiome_cli.client.http import RestClient
from apiome_cli.exit_codes import EXIT_ERROR
from apiome_cli.extract.slug import PROJECT_SLUG_RE, VERSION_SLUG_RE
from apiome_cli.import_.jobs import (
    DEFAULT_POLL_INTERVAL,
    exit_for_unfinished_import,
    wait_for_import_job,
)
# OpenAPI ``info`` extensions carrying CLI slug overrides in the import request body.
X_APIOME_PROJECT_SLUG = "x-apiome-project-slug"
X_APIOME_VERSION_SLUG = "x-apiome-version-slug"
X_APIOME_PROJECT_NAME_FIELD = "x-apiome-project-name-field"

_MAX_SLUG_LENGTH = 255
_MAX_PROJECT_NAME_FIELD_LENGTH = 255
_PROJECT_NAME_FIELD_RE = compile_regex(r"^[#]?[/a-zA-Z0-9._~-]+$")


@dataclass(frozen=True)
class ImportResolution:
    """Import response payload with an explicit outcome kind."""

    kind: Literal["completed", "accepted"]
    payload: dict[str, Any]


def _normalize_slug_override(
    value: str,
    *,
    label: str,
    pattern: Pattern[str],
) -> str:
    """Validate a user-supplied slug override against DB ``CHECK`` rules."""
    trimmed = value.strip()
    if not trimmed:
        msg = f"{label} cannot be empty."
        raise ValueError(msg)
    if len(trimmed) > _MAX_SLUG_LENGTH:
        msg = f"{label} exceeds maximum length of {_MAX_SLUG_LENGTH} characters."
        raise ValueError(msg)
    if not pattern.fullmatch(trimmed):
        msg = (
            f"{label} {trimmed!r} is invalid; "
            f"must satisfy the database slug pattern."
        )
        raise ValueError(msg)
    return trimmed


def _normalize_project_name_field_override(value: str) -> str:
    """Validate a user-supplied project-name field path."""
    trimmed = value.strip()
    if not trimmed:
        msg = "Project name field cannot be empty."
        raise ValueError(msg)
    if len(trimmed) > _MAX_PROJECT_NAME_FIELD_LENGTH:
        msg = (
            "Project name field exceeds maximum length of "
            f"{_MAX_PROJECT_NAME_FIELD_LENGTH} characters."
        )
        raise ValueError(msg)
    if not _PROJECT_NAME_FIELD_RE.fullmatch(trimmed):
        msg = (
            f"Project name field {trimmed!r} is invalid; "
            "must use dot paths or JSON Pointers such as info.summary or #/info/summary."
        )
        raise ValueError(msg)
    return trimmed


def apply_info_overrides(
    spec: dict[str, Any],
    *,
    project_name: str | None = None,
    version: str | None = None,
    project_slug: str | None = None,
    version_slug: str | None = None,
    project_name_field: str | None = None,
) -> dict[str, Any]:
    """Return *spec* with CLI overrides applied to the ``info`` block.

    Name and version overrides update ``info.title`` and ``info.version``.
    Slug and project-name field overrides are stored as ``x-apiome-*``
    extensions on ``info`` so they are included in the ``POST /imports/openapi``
    JSON body and honoured by the REST importer.

    When no override is set, returns the original mapping without copying.
    """
    if (
        project_name is None
        and version is None
        and project_slug is None
        and version_slug is None
        and project_name_field is None
    ):
        return spec

    updated = copy.deepcopy(spec)
    info = updated.get("info")
    if not isinstance(info, dict):
        info = {}
        updated["info"] = info
    if project_name is not None:
        info["title"] = project_name
    if version is not None:
        info["version"] = version
    if project_slug is not None:
        info[X_APIOME_PROJECT_SLUG] = _normalize_slug_override(
            project_slug,
            label="Project slug",
            pattern=PROJECT_SLUG_RE,
        )
    if version_slug is not None:
        info[X_APIOME_VERSION_SLUG] = _normalize_slug_override(
            version_slug,
            label="Version slug",
            pattern=VERSION_SLUG_RE,
        )
    if project_name_field is not None:
        info[X_APIOME_PROJECT_NAME_FIELD] = _normalize_project_name_field_override(
            project_name_field,
        )
    return updated


def resolve_import_result(
    response: httpx.Response,
    client: RestClient,
    tenant_slug: str,
    *,
    wait: bool = True,
    poll_interval: float = DEFAULT_POLL_INTERVAL,
    timeout: float,
    no_progress: bool = False,
) -> ImportResolution:
    """Return the import payload from a spec import start response.

    ``200`` means the import finished within the server's wait (JOB-1.7): the body is its final
    status and nothing is polled. ``202`` is an accepted job, polled until it ends unless
    ``wait`` is false.
    """
    if response.status_code == 200:
        final = response.json()
        if not isinstance(final, dict) or not isinstance(final.get("job_id"), str):
            typer.echo("Import response was not a job status.", err=True)
            raise typer.Exit(EXIT_ERROR)
        exit_for_unfinished_import(final)
        return ImportResolution(kind="completed", payload=_completed_payload(final, final["job_id"]))

    if response.status_code == 202:
        accepted = response.json()
        if not isinstance(accepted, dict):
            typer.echo("Import accept response was not a JSON object.", err=True)
            raise typer.Exit(EXIT_ERROR)
        job_id = accepted.get("job_id")
        if not isinstance(job_id, str) or not job_id.strip():
            typer.echo("Import accept response missing job_id.", err=True)
            raise typer.Exit(EXIT_ERROR)

        if not wait:
            return ImportResolution(kind="accepted", payload=accepted)

        final_job = wait_for_import_job(
            client,
            tenant_slug,
            job_id.strip(),
            poll_interval=poll_interval,
            timeout=timeout,
            no_progress=no_progress,
        )
        return ImportResolution(kind="completed", payload=_completed_payload(final_job, job_id.strip()))

    typer.echo(
        f"Unexpected import response status {response.status_code}.",
        err=True,
    )
    raise typer.Exit(EXIT_ERROR)


def _completed_payload(final_job: dict[str, Any], job_id: str) -> dict[str, Any]:
    """The payload a completed import prints: its ``result``, else its ``summary``.

    Args:
        final_job: The import's final status.
        job_id: The import job.

    Returns:
        The payload, always with ``job_id``.
    """
    result = final_job.get("result")
    summary = final_job.get("summary")
    payload: dict[str, Any]
    if isinstance(result, dict):
        payload = dict(result)
    elif isinstance(summary, dict):
        payload = dict(summary)
    else:
        payload = {"job_id": job_id, "state": final_job.get("state")}
    payload.setdefault("job_id", job_id)
    # FMT-3 (#8019): the format's maturity and its beta warning sit on the job status, not its result.
    maturity = final_job.get("maturity")
    if isinstance(maturity, str) and maturity:
        payload["maturity"] = maturity
    notes = [note for note in final_job.get("warnings") or [] if isinstance(note, str)]
    # #7685: what the server changed or could not do is in the job's warn-level events
    # (the document normalisations among them, each with the pointer of what was changed).
    reported = [*server_warnings_from_events(final_job.get("events")), *notes]
    if reported:
        existing = payload.get("warnings")
        payload["warnings"] = [*(existing if isinstance(existing, list) else []), *reported]
    return payload


def server_warnings_from_events(events: Any) -> list[dict[str, str]]:
    """The warnings an import job reported, read from its warn-level events.

    The server normalises the document it is sent and reports each change as an event with
    ``level: "warn"``, a ``code``, a ``message`` and, in ``context.pointer``, the JSON Pointer of
    the changed value. The CLI changes nothing itself: it only shows these.

    Args:
        events: The job status's ``events`` (anything else yields no warnings).

    Returns:
        One ``{"message", "code"?, "path"?}`` mapping per warn-level event, in the server's order.
    """
    if not isinstance(events, list):
        return []
    warnings: list[dict[str, str]] = []
    for event in events:
        if not isinstance(event, dict) or event.get("level") != "warn":
            continue
        message = event.get("message")
        if not isinstance(message, str) or not message:
            continue
        warning = {"message": message}
        code = event.get("code")
        if isinstance(code, str) and code:
            warning["code"] = code
        context = event.get("context")
        pointer = context.get("pointer") if isinstance(context, dict) else None
        if isinstance(pointer, str) and pointer:
            warning["path"] = pointer
        warnings.append(warning)
    return warnings


def import_result_has_errors(payload: dict[str, Any]) -> bool:
    """Return True when the server reported one or more import errors."""
    errors = payload.get("errors")
    return isinstance(errors, list) and len(errors) > 0
