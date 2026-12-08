"""Human-readable formatters for path and operation CLI commands."""

from __future__ import annotations

from typing import Any

import typer
from rich.table import Table

from apiome_cli.output import ListColumn, emit_json, emit_list_table
from apiome_cli.terminal import make_console


def _schema_kind(row: dict[str, Any]) -> str:
    """Return ``$ref``, ``inline``, or empty for a parameter/content row."""
    if row.get("class_id"):
        return "$ref"
    if row.get("inline_schema") is not None:
        return "inline"
    return ""


def _format_tags(tags: object) -> str:
    if isinstance(tags, list):
        return ", ".join(str(tag) for tag in tags)
    return ""


def _media_types_from_contents(contents: object) -> str:
    if not isinstance(contents, list):
        return ""
    media_types = [
        str(item.get("media_type"))
        for item in contents
        if isinstance(item, dict) and item.get("media_type")
    ]
    return ", ".join(media_types)


def emit_paths_grouped_table(rows: list[dict[str, Any]], *, total: int | None = None) -> None:
    """Render one row per path: its methods, operation ids and tags (``paths list``, #3237)."""
    columns: tuple[ListColumn, ...] = (
        ("Path", "pathname", None),
        ("Methods", "methods", _format_tags),
        ("Operations", "operations", _format_tags),
        ("Tags", "tags", _format_tags),
    )
    emit_list_table(rows, columns, total=total, empty_message="No paths.")


def emit_path_tree(full: dict[str, Any]) -> None:
    """Render one path as a compact ASCII tree (``paths show``, #3237)."""
    from apiome_cli.paths_view import render_tree

    typer.echo("\n".join(render_tree(full)))


def emit_operation_show(
    path_record: dict[str, Any],
    operation_record: dict[str, Any],
    *,
    parameters: list[dict[str, Any]],
    request_body: dict[str, Any] | None,
    responses: list[dict[str, Any]],
) -> None:
    """Render detailed operation inspection output."""
    typer.echo(f"Path: {path_record.get('pathname', '')}")
    typer.echo(f"Method: {operation_record.get('operation', '')}")
    description = operation_record.get("description")
    if isinstance(description, dict):
        if description.get("operation_id"):
            typer.echo(f"Operation ID: {description['operation_id']}")
        if description.get("summary"):
            typer.echo(f"Summary: {description['summary']}")
        if description.get("description"):
            typer.echo(f"Description: {description['description']}")
        tags = _format_tags(description.get("tags"))
        if tags:
            typer.echo(f"Tags: {tags}")

    typer.echo(f"Parameters: {len(parameters)}")
    if parameters:
        param_table = Table(show_header=True, header_style="bold")
        param_table.add_column("Name")
        param_table.add_column("In")
        param_table.add_column("Schema")
        for parameter in parameters:
            param_table.add_row(
                str(parameter.get("name", "")),
                str(parameter.get("in_location", parameter.get("in", ""))),
                _schema_kind(parameter),
            )
        make_console().print(param_table)

    if request_body is None:
        typer.echo("Request body: (none)")
    else:
        body = request_body.get("body")
        contents = request_body.get("contents")
        typer.echo("Request body:")
        if isinstance(body, dict):
            typer.echo(f"  Required: {body.get('required', False)}")
        typer.echo(f"  Media types: {_media_types_from_contents(contents)}")
        if isinstance(contents, list):
            for content in contents:
                if isinstance(content, dict):
                    typer.echo(
                        f"    {content.get('media_type', '')}: {_schema_kind(content)}",
                    )

    typer.echo(f"Responses: {len(responses)}")
    if responses:
        response_table = Table(show_header=True, header_style="bold")
        response_table.add_column("Name")
        response_table.add_column("Status")
        response_table.add_column("Media types")
        response_table.add_column("Schema kinds")
        for entry in responses:
            response_row = entry.get("response")
            contents = entry.get("contents")
            if not isinstance(response_row, dict):
                continue
            kinds = []
            if isinstance(contents, list):
                kinds = [_schema_kind(content) for content in contents if isinstance(content, dict)]
            response_table.add_row(
                str(response_row.get("name", "")),
                str(response_row.get("status_code", response_row.get("status", ""))),
                _media_types_from_contents(contents),
                ", ".join(kind for kind in kinds if kind),
            )
        make_console().print(response_table)


def emit_operation_show_json(
    path_record: dict[str, Any],
    operation_record: dict[str, Any],
    *,
    parameters: list[dict[str, Any]],
    request_body: dict[str, Any] | None,
    responses: list[dict[str, Any]],
) -> None:
    """Emit enriched operation detail for ``operations show --json``."""
    emit_json(
        {
            "path": path_record,
            "operation": operation_record,
            "parameters": parameters,
            "request_body": request_body,
            "responses": responses,
        },
    )
