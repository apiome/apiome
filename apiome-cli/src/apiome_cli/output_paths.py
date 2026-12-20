"""Human-readable formatters for path and operation CLI commands."""

from __future__ import annotations

from typing import Any

import typer
from rich.table import Table

from apiome_cli.output import ListColumn, emit_json, emit_list_table
from apiome_cli.terminal import make_console


def _schema_kind(row: dict[str, Any]) -> str:
    """Return ``$ref``, ``inline``, or empty for a parameter, content or response row.

    A parameter keeps its schema under ``data.schema``; the others have ``class_id`` or
    ``inline_schema``.
    """
    data = row.get("data")
    schema = data.get("schema") if isinstance(data, dict) else None
    if row.get("class_id") or (isinstance(schema, dict) and schema.get("$ref")):
        return "$ref"
    if row.get("inline_schema") is not None or schema:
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


def emit_operation_show(path_record: dict[str, Any], operation: dict[str, Any]) -> None:
    """Render detailed operation inspection output.

    Args:
        path_record: The operation's path.
        operation: The operation's entry of ``GET …/{path_id}/full``.
    """
    parameters = operation.get("parameters") or []
    request_body = operation.get("requestBody")
    responses = operation.get("responses") or []
    typer.echo(f"Path: {path_record.get('pathname', '')}")
    typer.echo(f"Method: {operation.get('operation', '')}")
    description = operation.get("description")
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

    if not request_body:
        typer.echo("Request body: (none)")
    else:
        contents = request_body.get("content_types") or []
        typer.echo("Request body:")
        typer.echo(f"  Required: {request_body.get('required', False)}")
        typer.echo(f"  Media types: {_media_types_from_contents(contents)}")
        for content in contents:
            typer.echo(f"    {content.get('media_type', '')}: {_schema_kind(content)}")

    typer.echo(f"Responses: {len(responses)}")
    if responses:
        response_table = Table(show_header=True, header_style="bold")
        response_table.add_column("Status")
        response_table.add_column("Media types")
        response_table.add_column("Schema kinds")
        for response in responses:
            contents = response.get("content_types") or []
            # A response without content types may hold the schema itself.
            kinds = [_schema_kind(row) for row in contents or [response]]
            response_table.add_row(
                str(response.get("status_code", "")),
                _media_types_from_contents(contents),
                ", ".join(kind for kind in kinds if kind),
            )
        make_console().print(response_table)


def emit_operation_show_json(path_record: dict[str, Any], operation: dict[str, Any]) -> None:
    """Emit ``operations show --json``: the path, the operation and its linked rows as the API has them.

    Args:
        path_record: The operation's path.
        operation: The operation's entry of ``GET …/{path_id}/full``.
    """
    details = ("parameters", "requestBody", "responses")
    emit_json(
        {
            "path": path_record,
            "operation": {key: value for key, value in operation.items() if key not in details},
            "parameters": operation.get("parameters") or [],
            "request_body": operation.get("requestBody"),
            "responses": operation.get("responses") or [],
        },
    )
