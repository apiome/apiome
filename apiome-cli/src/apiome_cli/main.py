"""Typer application entry point for the apiome CLI."""

from typing import Annotated

import click
import typer

from apiome_cli import version_label
from apiome_cli.client.errors import handle_cli_failure, is_verbose
from apiome_cli.commands import (
    arazzo,
    auth,
    browse,
    catalog,
    checks,
    classes,
    compat,
    config,
    connectors,
    contract,
    convert,
    diff,
    doctor,
    export,
    formats,
    graph,
    health,
    jobs,
    lint,
    login,
    mcp,
    mock,
    operations,
    pact,
    paths,
    primitives,
    projects,
    properties,
    registry,
    repos,
    repository,
    schema,
    schemas,
    sdk,
    spec,
    tags,
    teams,
    types,
    upgrade,
    usage,
    verify,
    versions,
)
from apiome_cli.commands import import_ as import_commands
from apiome_cli.config import EnvFileNotFoundError, resolve_env_file_path
from apiome_cli.exit_codes import EXIT_ERROR, EXIT_SUCCESS, EXIT_USAGE
from apiome_cli.help_util import (
    build_command_directory,
    echo_concise_help,
    show_cli_help,
)
from apiome_cli.secret_input import read_secret_file


class _ApiomeCLI(typer.core.TyperGroup):
    """Root Typer group that appends the full command directory to ``--help``."""

    def format_help(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        super().format_help(ctx, formatter)
        formatter.write("\n")
        formatter.write(build_command_directory(app))
        formatter.write("\n")


app = typer.Typer(
    name="apiome",
    help="Command-line client for the Apiome REST API.",
    no_args_is_help=False,
    add_completion=True,
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
    cls=_ApiomeCLI,
)

app.add_typer(auth.app, name="auth")
app.command("login")(login.login)
app.command("logout")(login.logout)
app.add_typer(config.app, name="config")
app.add_typer(doctor.app, name="doctor")
app.add_typer(health.app, name="health")
app.add_typer(projects.app, name="projects")
app.add_typer(properties.app, name="properties")
app.add_typer(classes.app, name="classes")
app.add_typer(repos.app, name="repos")
app.add_typer(repository.app, name="repository")
app.add_typer(browse.app, name="browse")
app.add_typer(schema.app, name="schema")
app.add_typer(schemas.app, name="schemas")
app.add_typer(types.app, name="types")
app.add_typer(primitives.app, name="primitives")
app.add_typer(versions.app, name="versions")
app.add_typer(tags.app, name="tags")
app.add_typer(paths.app, name="paths")
app.add_typer(lint.app, name="lint")
app.add_typer(compat.app, name="compat")
app.add_typer(contract.app, name="contract")
app.add_typer(pact.app, name="pact")
app.add_typer(verify.app, name="verify")
app.add_typer(checks.app, name="checks")
app.add_typer(catalog.app, name="catalog")
app.add_typer(connectors.app, name="api-sources")
# ENF-1.3 (#7989): ``apiome connectors …`` keeps working as a hidden, deprecated alias of ``apiome api-sources``.
app.add_typer(connectors.app, name="connectors", hidden=True, deprecated=True)
app.add_typer(teams.app, name="teams")
app.add_typer(graph.app, name="graph")
app.add_typer(registry.app, name="registry")
app.add_typer(sdk.app, name="sdk")
app.add_typer(usage.app, name="usage")
app.command("diff")(diff.diff)
app.add_typer(spec.app, name="spec")
app.add_typer(operations.app, name="operations")
app.add_typer(arazzo.app, name="arazzo")
app.add_typer(mcp.app, name="mcp")
app.add_typer(mock.app, name="mock")
app.add_typer(import_commands.app, name="import")
# JOB-1.7 (#7905): the shared job resource — show / wait for / list / cancel any background job.
app.add_typer(jobs.app, name="jobs")
app.add_typer(export.app, name="export")
app.command("convert")(convert.convert)
app.command("upgrade")(upgrade.upgrade)
app.command("formats")(formats.formats)


@app.command("help")
def help_command(
    command: Annotated[
        list[str] | None,
        typer.Argument(
            help="Subcommand path (e.g. projects list, import openapi).",
        ),
    ] = None,
) -> None:
    """Show concise usage, or ``--help`` for a subcommand."""
    raise typer.Exit(show_cli_help(command))


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        help="Show the CLI version and exit.",
    ),
    base_url: str | None = typer.Option(
        None,
        "--base-url",
        help=(
            "REST API base URL (overrides APIOME_BASE_URL, config file, and .env)."
        ),
    ),
    tenant: str | None = typer.Option(
        None,
        "--tenant",
        help=(
            "Tenant UUID (overrides APIOME_TENANT_ID, config file, and .env)."
        ),
    ),
    api_key: str | None = typer.Option(
        None,
        "--api-key",
        help=(
            "API key for Tier 2 endpoints "
            "(overrides APIOME_API_KEY, config file, and .env). "
            "Prefer --api-key-file: a secret in argv is visible to other processes."
        ),
    ),
    api_key_file: str | None = typer.Option(
        None,
        "--api-key-file",
        metavar="PATH",
        help="Read the API key from a file, or from stdin with '-'.",
    ),
    session_token: str | None = typer.Option(
        None,
        "--session-token",
        help=(
            "UI session bearer token for auth and MCP governance commands "
            "(overrides APIOME_SESSION_TOKEN, config file, and .env). "
            "Prefer --session-token-file."
        ),
    ),
    session_token_file: str | None = typer.Option(
        None,
        "--session-token-file",
        metavar="PATH",
        help="Read the session token from a file, or from stdin with '-'.",
    ),
    env_file: str | None = typer.Option(
        None,
        "--env-file",
        help=(
            "Load settings from this dotenv file. No .env file is read unless you name it here."
        ),
    ),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Emit raw API JSON on stdout (machine-readable).",
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        "--debug",
        "-d",
        "-v",
        help="Show Python tracebacks on unexpected failures.",
    ),
    quiet: bool = typer.Option(
        False,
        "--quiet",
        "-q",
        help="Suppress non-essential output. Errors and --json output are unaffected.",
    ),
    no_color: bool = typer.Option(
        False,
        "--no-color",
        help=(
            "Disable colour. Also honoured: NO_COLOR, APIOME_NO_COLOR, TERM=dumb, "
            "and any non-terminal stdout."
        ),
    ),
    no_input: bool = typer.Option(
        False,
        "--no-input",
        help=(
            "Never prompt. Commands needing confirmation fail with the flag to pass "
            "instead of hanging."
        ),
    ),
    timeout: float | None = typer.Option(
        None,
        "--timeout",
        min=0.1,
        help=(
            "HTTP timeout in seconds (default 30; import wait uses 120 unless set). "
            "For imports, prefer the per-command --import-timeout."
        ),
    ),
    no_progress: bool = typer.Option(
        False,
        "--no-progress",
        help="Disable stderr progress spinner during long imports.",
    ),
    insecure: bool = typer.Option(
        False,
        "--insecure",
        help=(
            "Disable TLS certificate verification. "
            "For local development with self-signed certificates only."
        ),
    ),
    insecure_http: bool = typer.Option(
        False,
        "--insecure-http",
        help="Allow plain http:// to a non-loopback host (credentials are sent unencrypted).",
    ),
    yes: bool = typer.Option(
        False,
        "--yes",
        help="Send the saved API key to a server other than the one it was issued for.",
    ),
) -> None:
    """Apiome REST client and import tool."""
    ctx.ensure_object(dict)
    resolved_env_file: str | None = None
    if env_file is not None:
        try:
            resolved_env_file = str(resolve_env_file_path(env_file))
        except EnvFileNotFoundError as exc:
            typer.echo(f"Env file not found: {exc.filename}", err=True)
            raise typer.Exit(EXIT_USAGE) from exc

    # Colour, quiet and no-input must land on the context before anything can emit, so
    # that a failure in secret resolution below already respects them.
    ctx.obj["quiet"] = quiet
    ctx.obj["no_color"] = no_color
    ctx.obj["no_input"] = no_input

    # A file-sourced secret wins over the same secret passed inline: a caller who
    # supplies both has moved to the safe form and the flag is likely a stale alias.
    api_key = read_secret_file(api_key_file, label="--api-key-file") or api_key
    session_token = (
        read_secret_file(session_token_file, label="--session-token-file")
        or session_token
    )

    ctx.obj["base_url"] = base_url
    ctx.obj["tenant_id"] = tenant
    ctx.obj["api_key"] = api_key
    ctx.obj["session_token"] = session_token
    ctx.obj["env_file"] = resolved_env_file
    ctx.obj["json"] = json_output
    ctx.obj["verbose"] = verbose
    ctx.obj["timeout"] = timeout
    ctx.obj["no_progress"] = no_progress
    ctx.obj["insecure"] = insecure
    ctx.obj["insecure_http"] = insecure_http
    ctx.obj["yes"] = yes

    if version:
        typer.echo(f"apiome {version_label()}")
        raise typer.Exit(EXIT_SUCCESS)

    if ctx.invoked_subcommand is None:
        echo_concise_help()
        raise typer.Exit(EXIT_SUCCESS)


def run() -> None:
    """Console script entry: delegate to Typer (Click handles exit codes).

    With standalone_mode=False, Click swallows typer.Exit internally and returns
    the integer exit code as the call's return value instead of re-raising the
    exception.  We must inspect that return value and forward it to the OS so
    that failure commands (which raise typer.Exit(EXIT_ERROR)) actually exit 1.
    """
    try:
        result = app(standalone_mode=False)
    except typer.Exit as exit_exc:
        # Defensive path: typer.Exit raised outside the app() call itself.
        raise SystemExit(exit_exc.exit_code) from exit_exc
    except Exception as exc:
        try:
            handle_cli_failure(exc, verbose=is_verbose())
        except typer.Exit as exit_exc:
            raise SystemExit(exit_exc.exit_code) from exit_exc
        raise SystemExit(EXIT_ERROR) from exc
    # Forward the exit code returned by Click when a command raised typer.Exit.
    if isinstance(result, int):
        raise SystemExit(result)


if __name__ == "__main__":
    run()
