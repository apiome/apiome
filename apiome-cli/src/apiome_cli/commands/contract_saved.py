"""``apiome contract list | show | push | pull | runs | delete | restore`` — SCT-5.3 (#7398).

Saved contracts (SCT-3.2) from a terminal or a pipeline:

* ``list`` — the workspace's contracts, with the REST list's filters;
* ``show SLUG`` — settings, cases and the latest verdict per version the policy names;
* ``push PATH…`` — make each saved contract what its contract file says (created when the handle is
  free); ``--dry-run`` prints the case diff and saves nothing;
* ``pull SLUG… --out DIR`` — download contracts as files, cases inline or each exchange as a ``$file``;
* ``runs SLUG`` / ``runs show SLUG NUMBER`` — run history and one run, ``--format junit|md|sarif``;
* ``delete SLUG…`` (asks unless ``--yes``) and ``restore``.

The commands are registered on the ``apiome contract`` group in :mod:`apiome_cli.commands.contract`;
what they share is in :mod:`apiome_cli.contract_manage`.

Exit codes: ``0`` done, ``2`` a usage, input or credential problem (or a refused request), ``1`` the
server could not answer.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import quote

import click
import typer
from typer.core import TyperGroup

from apiome_cli.client import api_paths
from apiome_cli.client.version_scope import tenant_scoped_client
from apiome_cli.contract_check import FORMATS, render_report_text
from apiome_cli.contract_file import ContractFileError
from apiome_cli.contract_manage import (
    PULL_FORMATS,
    ManageError,
    create_body,
    diff_contract,
    list_contracts,
    list_runs,
    overwritten,
    pull_targets,
    push_document,
    read_saved_document,
    render_diff,
    request,
    slug_for_file,
    stale_case_files,
    write_pulled,
)
from apiome_cli.contract_test_run import load_suite
from apiome_cli.exit_codes import EXIT_USAGE
from apiome_cli.help_util import group_callback_without_subcommand
from apiome_cli.output import emit_json, emit_list_table, join_list, json_mode_from_context
from apiome_cli.terminal import confirm_action

#: ``list --verdict`` values (the latest finished run's verdict, or none yet).
_VERDICTS = ("passed", "failed", "unchecked", "never-run")

#: ``runs --verdict`` values (a verdict, or a state).
_RUN_VERDICTS = ("passed", "failed", "unchecked", "running", "error")

#: ``runs --trigger`` values.
_TRIGGERS = ("manual", "cli", "publish", "schedule", "draft-change")

#: What ``pull --format`` asks ``GET …/file`` for.
_EXPORT = {"yaml": ("yaml", "application/yaml"), "json": ("json", "application/json"), "files": ("zip", "application/zip")}


def _fail(exc: ManageError | ContractFileError | str, code: int = EXIT_USAGE) -> NoReturn:
    """Print a problem on stderr and exit with its code."""
    typer.echo(str(exc), err=True)
    raise typer.Exit(getattr(exc, "exit_code", code))


def _usage(message: str) -> NoReturn:
    """Print a usage problem and exit 2."""
    _fail(message, EXIT_USAGE)


def _choice(value: str | None, allowed: tuple[str, ...], flag: str) -> None:
    """Refuse a value that is not one of ``allowed`` (exit 2)."""
    if value is not None and value not in allowed:
        _usage(f"{flag} must be one of {', '.join(allowed)}.")


# ------------------------------------------------------------------------------------------- list


def _count(value: Any) -> str:
    """A contract's case count from its revision head."""
    return "" if not isinstance(value, dict) else str(value.get("case_count") or 0)


def _ref(value: Any) -> str:
    """A binding (project, owner team) as its handle."""
    return "" if not isinstance(value, dict) else str(value.get("slug") or value.get("name") or value.get("id") or "")


def list_saved_contracts(
    ctx: typer.Context,
    project: str | None = typer.Option(None, "--project", help="Only contracts bound to this project (slug or id)."),
    owner: str | None = typer.Option(None, "--owner", help="Only contracts owned by this team (slug or id)."),
    label: str | None = typer.Option(None, "--label", help="Only contracts carrying this label."),
    verdict: str | None = typer.Option(
        None, "--verdict", help=f"Only contracts whose latest run has this verdict: {', '.join(_VERDICTS)}."
    ),
    search: str | None = typer.Option(None, "--search", "-q", help="Only contracts whose handle, name or description contains this text."),
    deleted: bool = typer.Option(False, "--deleted", help="List the deleted contracts (restore one with 'apiome contract restore')."),
    limit: int = typer.Option(100, "--limit", min=1, max=10_000, help="The most contracts to list."),
    json_output: bool = typer.Option(False, "--json", help="Print the list as JSON (same as the global --json)."),
) -> None:
    """List saved contracts (GET /v1/tenants/{tenant}/contracts).

    One row per contract: its handle, name, project, version policy, case count and the verdict of
    its latest run. The filters are the REST list's.
    """
    _choice(verdict, _VERDICTS, "--verdict")
    client, tenant = tenant_scoped_client(ctx)
    filters = {"q": search, "project": project, "owner": owner, "label": label, "verdict": verdict}
    if deleted:
        filters["state"] = "deleted"
    try:
        page = list_contracts(client, tenant, filters, limit=limit)
    except ManageError as exc:
        _fail(exc)
    if json_output or json_mode_from_context(ctx):
        emit_json(page)
        return
    columns: list[tuple[str, str, Any]] = [
        ("Handle", "slug", None),
        ("Name", "name", None),
        ("Project", "project", _ref),
        ("Version policy", "version_policy", None),
        ("Cases", "revision", _count),
    ]
    if deleted:
        columns += [("Deleted", "deleted_at", None), ("Id (to restore)", "id", None)]
    else:
        columns.append(("Latest verdict", "latest_verdict", None))
    emit_list_table(page["items"], columns, empty_message="No contracts.", min_width=140)
    if page.get("next_cursor"):
        typer.echo(f"More contracts match; raise --limit (now {limit}) to list them.")


# ------------------------------------------------------------------------------------------- show


def _operation(value: Any) -> str:
    """A case's operation hint as text."""
    if not isinstance(value, dict):
        return ""
    if value.get("operationId"):
        return str(value["operationId"])
    return " ".join(str(value[key]) for key in ("method", "path") if value.get(key))


def _case_row(case: dict[str, Any]) -> dict[str, Any]:
    """A case as the table shows it: a schema case names its schema where others name their operation."""
    payload = case.get("payload") or {}
    against = f"schema {payload['schema']}" if payload.get("schema") else _operation(case.get("operation"))
    return {**case, "against": against}


def show_saved_contract(
    ctx: typer.Context,
    slug: str = typer.Argument(..., metavar="SLUG", help="The contract's handle."),
    json_output: bool = typer.Option(False, "--json", help="Print contract, cases and status as JSON (same as the global --json)."),
) -> None:
    """Show a saved contract: its settings, its cases and the latest verdict per version.

    Reads GET …/contracts/{slug}, …/cases and …/status. The verdicts are those of the newest
    finished run against each version the contract's policy names.
    """
    client, tenant = tenant_scoped_client(ctx)
    try:
        contract = request(client, "GET", api_paths.saved_contract(tenant, slug)).json()
        cases = request(client, "GET", api_paths.saved_contract_cases(tenant, slug)).json().get("items") or []
        status = request(client, "GET", api_paths.saved_contract_status(tenant, slug)).json()
    except ManageError as exc:
        _fail(exc)
    if json_output or json_mode_from_context(ctx):
        emit_json({"contract": contract, "cases": cases, "status": status})
        return
    revision = contract.get("revision") or {}
    lines = [f"{contract.get('name')} ({contract.get('slug')})"]
    if contract.get("description"):
        lines.append(f"  {contract['description']}")
    project = _ref(contract.get("project"))
    if contract.get("binding") == "project-deleted":
        project += " (deleted: the contract cannot run until it is bound to a live project)"
    lines.append(f"  project:        {project}")
    lines.append(f"  version policy: {contract.get('version_policy')}")
    lines.append(f"  profile:        {contract.get('profile')} · mode: {contract.get('mode')}")
    if contract.get("owner_team"):
        lines.append(f"  owner:          {_ref(contract['owner_team'])}")
    if contract.get("consumer"):
        lines.append(f"  consumer:       {_ref(contract['consumer'])}")
    if contract.get("labels"):
        lines.append(f"  labels:         {', '.join(contract['labels'])}")
    for rule in contract.get("ignore") or []:
        lines.append(f"  ignores:        {rule.get('code')} — {rule.get('reason') or ''}".rstrip(" —"))
    lines.append(f"  revision:       {revision.get('number')} · {revision.get('case_count', len(cases))} cases")
    lines.append("")
    lines.append(f"Latest verdict: {status.get('verdict')}")
    for target in status.get("targets") or []:
        run = target.get("run") or {}
        where = target.get("version_label") or "(no version yet)"
        detail = f"run #{run['number']}" if run.get("number") else "no finished run"
        lines.append(f"  {where}: {target.get('verdict')} ({detail})")
    lines.append("")
    typer.echo("\n".join(lines))
    emit_list_table(
        [_case_row(case) for case in cases],
        [
            ("#", "position", lambda value: str(int(value) + 1) if value is not None else ""),
            ("Name", "name", None),
            ("Kind", "kind", None),
            ("Expect", "expect", None),
            ("Enabled", "enabled", lambda value: "yes" if value is not False else "no"),
            ("Tags", "tags", join_list),
            ("Operation or schema", "against", None),
        ],
        empty_message="No cases.",
        min_width=140,
    )


# ------------------------------------------------------------------------------------------- push


def push_contract_files(
    ctx: typer.Context,
    paths: list[Path] | None = typer.Argument(
        None,
        metavar="[PATH]...",
        help="Contract files (*.contract.yaml|yml|json) or directories searched for them. Default: the current directory.",
        show_default=False,
    ),
    message: str | None = typer.Option(None, "--message", "-m", help="The message of the revision each push adds."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print what would change (settings and cases) and save nothing."),
    json_output: bool = typer.Option(False, "--json", help="Print the outcome per file as JSON (same as the global --json)."),
) -> None:
    """Create or update saved contracts from contract files (PUT …/contracts/{slug}/file).

    The file's name is the contract's handle: checkout.contract.yaml is the contract checkout,
    created when no live contract has that handle. The file states the whole contract — its
    settings replace the saved ones and its cases become a new revision (none when nothing
    changed). $file cases are read locally and sent with the file.

    Each file prints what changes: settings, and cases added (+), changed (~) or removed (-), matched
    by name. With --dry-run nothing is saved.
    """
    as_json = json_output or json_mode_from_context(ctx)
    try:
        files = load_suite(list(paths or [Path(".")]))
    except ContractFileError as exc:
        _usage(str(exc))
    if not files:
        _usage(f"No contract files (*.contract.yaml, .yml or .json) under {', '.join(str(p) for p in paths or ['.'])}.")
    slugs: dict[str, str] = {}
    try:
        for item in files:
            slug = slug_for_file(item.contract.path)
            if slug in slugs:
                _usage(f"{slugs[slug]} and {item.label} both name the contract {slug}; push one of them.")
            slugs[slug] = item.label
    except ManageError as exc:
        _fail(exc)

    client, tenant = tenant_scoped_client(ctx)
    outcomes: list[dict[str, Any]] = []
    code = 0
    for item in files:
        slug = slug_for_file(item.contract.path)
        outcome: dict[str, Any] = {"file": item.label, "slug": slug}
        outcomes.append(outcome)
        try:
            diff = diff_contract(
                read_saved_document(client, tenant, slug), (item.contract.document, item.contract.cases)
            )
            outcome["diff"] = diff.as_dict()
            if not as_json:
                typer.echo(render_diff(item.label, slug, diff, dry_run=dry_run), nl=False)
            if dry_run or not diff.changed:
                continue
            if diff.created:
                request(client, "POST", api_paths.saved_contracts(tenant), body=create_body(item.contract.document, slug))
            query = f"?message={_quote(message)}" if message else ""
            saved = request(
                client, "PUT", api_paths.saved_contract_file(tenant, slug) + query, body=push_document(item.contract)
            ).json()
        except ManageError as exc:
            outcome["error"] = str(exc)
            typer.echo(f"{item.label} → {slug}: {exc}", err=True)
            code = code or exc.exit_code
            continue
        revision = (saved.get("contract") or {}).get("revision") or {}
        outcome["revision"] = revision.get("number")
        outcome["revision_created"] = bool(saved.get("revision_created"))
        advice = saved.get("advice") or {}
        outcome["advice"] = advice
        if not as_json:
            if saved.get("revision_created"):
                typer.echo(f"  saved as revision {revision.get('number')}")
            for warning in _advice_warnings(advice):
                typer.echo(f"  {warning}", err=True)
    if as_json:
        emit_json({"dry_run": dry_run, "files": outcomes})
    if code:
        raise typer.Exit(code)


def _quote(text: str) -> str:
    """URL-encode a query value."""
    return quote(text, safe="")


def _advice_warnings(advice: dict[str, Any]) -> list[str]:
    """Warnings from a write's ``advice``: the version cannot be read, or cases match no operation
    (a schema case: no schema)."""
    if advice.get("status") == "unavailable":
        return [f"warning: the version the policy names cannot be read yet ({advice.get('reason') or 'no reason given'})"]
    unresolved = [case for case in advice.get("cases") or [] if not case.get("resolved")]
    return [
        f"warning: case {case.get('name') or '#' + str((case.get('position') or 0) + 1)} "
        f"{'names no schema' if case.get('outcome') == 'schema-missing' else 'matches no operation'} of "
        f"{advice.get('reference') or 'the version'}: {case.get('reason') or case.get('outcome')}"
        for case in unresolved
    ]


# ------------------------------------------------------------------------------------------- pull


def pull_contracts(
    ctx: typer.Context,
    slugs: list[str] = typer.Argument(..., metavar="SLUG...", help="The handles of the contracts to download."),
    out: Path = typer.Option(Path("."), "--out", help="The folder to write the files to (created when missing)."),
    output_format: str = typer.Option(
        "yaml",
        "--format",
        help="yaml or json (one <slug>.contract.<ext> file, cases inline), or files (<slug>/<slug>.contract.yaml with each case's exchange in <slug>/cases/, named by $file; a schema case's payload is named by file).",
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Replace files that differ without asking."),
    json_output: bool = typer.Option(False, "--json", help="Print the files written as JSON (same as the global --json)."),
) -> None:
    """Download saved contracts as contract files (GET …/contracts/{slug}/file).

    The files are canonical — the same contract always gives the same bytes — so they can be
    committed and a later pull shows in git diff only what changed. Pushing a pulled file changes
    nothing. Bodies are the stored ones, already redacted.

    Replacing a file whose content differs asks first, unless --yes.
    """
    _choice(output_format, PULL_FORMATS, "--format")
    if len(set(slugs)) != len(slugs):
        _usage("Name each contract once.")
    client, tenant = tenant_scoped_client(ctx)
    fmt, accept = _EXPORT[output_format]
    planned = []
    remove = []
    try:
        for slug in slugs:
            data = request(client, "GET", f"{api_paths.saved_contract_file(tenant, slug)}?format={fmt}", accept=accept).content
            files = pull_targets(slug, output_format, data, out)
            planned.extend(files)
            remove.extend(stale_case_files(slug, out, files) if output_format == "files" else [])
    except ManageError as exc:
        _fail(exc)
    replaced = overwritten(planned)
    if replaced or remove:
        names = [str(path) for path in [*replaced, *remove]]
        shown = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
        confirm_action(
            f"Replace or remove {len(names)} local file{'s' if len(names) != 1 else ''} that differ ({shown})?",
            skip=yes,
        )
    write_pulled(planned, remove)
    if json_output or json_mode_from_context(ctx):
        emit_json({"written": [str(item.path) for item in planned], "removed": [str(path) for path in remove]})
        return
    for item in planned:
        typer.echo(f"wrote {item.path}")
    for path in remove:
        typer.echo(f"removed {path}")


# ------------------------------------------------------------------------------------------- runs


class _RunsGroup(TyperGroup):
    """``runs SLUG`` lists runs; ``runs show SLUG NUMBER`` reads one. A first word that is not a
    subcommand is the handle of ``runs list``."""

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        """Route ``runs SLUG …`` to ``runs list SLUG …``."""
        if args and args[0] not in self.commands and args[0] not in ctx.help_option_names:
            args = ["list", *args]
        return super().parse_args(ctx, args)


runs_app = typer.Typer(
    name="runs",
    cls=_RunsGroup,
    help="A saved contract's run history (runs SLUG) and one run (runs show SLUG NUMBER).",
    context_settings={"help_option_names": ["-h", "--help"]},
    add_completion=False,
)


@runs_app.callback(invoke_without_command=True)
def runs_group(ctx: typer.Context) -> None:
    """Run history of a saved contract."""
    group_callback_without_subcommand(ctx)


def _counts(value: Any) -> str:
    """A run's counts as ``passed/failed/unchecked``."""
    if not isinstance(value, dict):
        return ""
    return " · ".join(f"{value[key]} {key}" for key in ("passed", "failed", "unchecked", "disabled") if value.get(key))


@runs_app.command("list")
def list_contract_runs(
    ctx: typer.Context,
    slug: str = typer.Argument(..., metavar="SLUG", help="The contract's handle."),
    verdict: str | None = typer.Option(
        None, "--verdict", help=f"Only runs with this verdict or state: {', '.join(_RUN_VERDICTS)}."
    ),
    trigger: str | None = typer.Option(None, "--trigger", help=f"Only runs started this way: {', '.join(_TRIGGERS)}."),
    version: str | None = typer.Option(None, "--version", help="Only runs against this version label."),
    limit: int = typer.Option(20, "--limit", min=1, max=10_000, help="The most runs to list (newest first)."),
    json_output: bool = typer.Option(False, "--json", help="Print the runs as JSON (same as the global --json)."),
) -> None:
    """List a saved contract's runs, newest first (GET …/contracts/{slug}/runs).

    Also invoked as 'apiome contract runs SLUG'.
    """
    _choice(verdict, _RUN_VERDICTS, "--verdict")
    _choice(trigger, _TRIGGERS, "--trigger")
    client, tenant = tenant_scoped_client(ctx)
    try:
        page = list_runs(client, tenant, slug, {"verdict": verdict, "trigger": trigger, "version": version}, limit=limit)
    except ManageError as exc:
        _fail(exc)
    if json_output or json_mode_from_context(ctx):
        emit_json(page)
        return
    rows = [dict(run, outcome=run.get("verdict") or run.get("state")) for run in page["items"]]
    emit_list_table(
        rows,
        [
            ("#", "number", None),
            ("Verdict", "outcome", None),
            ("Version", "version_label", None),
            ("Revision", "revision_number", None),
            ("Trigger", "trigger", None),
            ("Cases", "counts", _counts),
            ("By", "actor_label", None),
            ("Finished", "finished_at", None),
        ],
        empty_message=f"No runs of {slug}.",
        min_width=140,
    )
    if page.get("next_before"):
        typer.echo(f"Older runs exist; raise --limit (now {limit}) to list them.")


@runs_app.command("show")
def show_contract_run(
    ctx: typer.Context,
    slug: str = typer.Argument(..., metavar="SLUG", help="The contract's handle."),
    number: int = typer.Argument(..., metavar="NUMBER", min=1, help="The run's number (from 'apiome contract runs SLUG')."),
    output_format: str | None = typer.Option(
        None, "--format", help="Print the run's report as junit, md or sarif instead (a finished run only)."
    ),
    out: Path | None = typer.Option(None, "--out", help="Write the --format rendering to this file."),
    json_output: bool = typer.Option(False, "--json", help="Print the run and its report as JSON (same as the global --json)."),
) -> None:
    """Show one run of a saved contract (GET …/contracts/{slug}/runs/{number}).

    Prints the run — the revision and version it checked, its verdict and counts — and each case
    with its findings. --format junit|md|sarif prints the stored report in that format, ready for a
    CI system or a pull-request comment.
    """
    _choice(output_format, tuple(FORMATS), "--format")
    if out is not None and output_format is None:
        _usage("--out writes the --format rendering; give --format junit, md or sarif.")
    client, tenant = tenant_scoped_client(ctx)
    path = api_paths.saved_contract_run(tenant, slug, number)
    try:
        if output_format is not None:
            rendered = request(client, "GET", path, accept=FORMATS[output_format]).text
            if out is not None:
                out.write_text(rendered, encoding="utf-8")
                typer.echo(f"Wrote the {output_format} report of {slug} run #{number} to {out}")
            else:
                typer.echo(rendered, nl=not rendered.endswith("\n"))
            return
        detail = request(client, "GET", path).json()
    except ManageError as exc:
        _fail(exc)
    if json_output or json_mode_from_context(ctx):
        emit_json(detail)
        return
    run = detail.get("run") or {}
    lines = [
        f"{slug} run #{run.get('number')}: {run.get('verdict') or run.get('state')}",
        f"  revision {run.get('revision_number')} against {run.get('version_label') or run.get('spec_ref')}"
        f" · {run.get('profile')} · {run.get('mode')}",
        f"  trigger {run.get('trigger')}" + (f" by {run['actor_label']}" if run.get("actor_label") else "")
        + (f" · {run['finished_at']}" if run.get("finished_at") else ""),
    ]
    if run.get("message"):
        lines.append(f"  {run['message']}")
    if run.get("state") == "running":
        lines.append(f"  running: {run.get('cases_done', 0)} of {run.get('case_count', '?')} cases checked")
    if run.get("state") == "error":
        lines.append(f"  error: {run.get('error') or 'no reason given'}")
    typer.echo("\n".join(lines))
    if detail.get("report"):
        typer.echo("")
        typer.echo(render_report_text(detail["report"]), nl=False)


# ---------------------------------------------------------------------------------- delete / restore


def delete_saved_contracts(
    ctx: typer.Context,
    slugs: list[str] = typer.Argument(..., metavar="SLUG...", help="The handles of the contracts to delete."),
    reason: str | None = typer.Option(None, "--reason", help="Why (kept with the contract)."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Delete without asking."),
    json_output: bool = typer.Option(False, "--json", help="Print the deleted contracts as JSON (same as the global --json)."),
) -> None:
    """Delete saved contracts (DELETE …/contracts/{slug}); asks first unless --yes.

    A deleted contract leaves the list but keeps its handle, cases, revisions and runs:
    'apiome contract list --deleted' shows it and 'apiome contract restore' brings it back.
    """
    if len(set(slugs)) != len(slugs):
        _usage("Name each contract once.")
    confirm_action(
        f"Delete {len(slugs)} contract{'s' if len(slugs) != 1 else ''} ({', '.join(slugs)})? "
        "They can be restored with 'apiome contract restore'.",
        skip=yes,
    )
    client, tenant = tenant_scoped_client(ctx)
    query = f"?reason={_quote(reason)}" if reason else ""
    deleted: list[dict[str, Any]] = []
    for slug in slugs:
        try:
            contract = request(client, "DELETE", api_paths.saved_contract(tenant, slug) + query).json()
        except ManageError as exc:
            if json_output or json_mode_from_context(ctx):
                emit_json({"deleted": deleted})
            _fail(f"{slug}: {exc}", exc.exit_code)
        deleted.append(contract)
        if not (json_output or json_mode_from_context(ctx)):
            typer.echo(f"Deleted {slug}; restore it with: apiome contract restore {contract.get('id')}")
    if json_output or json_mode_from_context(ctx):
        emit_json({"deleted": deleted})


def restore_saved_contract(
    ctx: typer.Context,
    ref: str = typer.Argument(
        ..., metavar="ID|SLUG", help="The deleted contract's id, or the handle it had (the most recently deleted one)."
    ),
    json_output: bool = typer.Option(False, "--json", help="Print the restored contract as JSON (same as the global --json)."),
) -> None:
    """Restore a deleted contract with its cases, revisions and runs (POST …/contracts/{ref}/restore).

    A deleted contract keeps its handle, so no new contract can have taken it.
    """
    client, tenant = tenant_scoped_client(ctx)
    try:
        contract = request(client, "POST", api_paths.saved_contract_restore(tenant, ref)).json()
    except ManageError as exc:
        _fail(exc)
    if json_output or json_mode_from_context(ctx):
        emit_json(contract)
        return
    typer.echo(f"Restored {contract.get('slug')} ({contract.get('name')})")
