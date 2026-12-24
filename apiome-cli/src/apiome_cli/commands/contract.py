"""The ``apiome contract`` group: ``suite`` (ECA-1.1, #4729), ``check`` (SCT-5.1, #7396), ``test`` (SCT-5.2, #7397)
and the saved-contract commands ``list | show | push | pull | runs | delete | restore`` (SCT-5.3, #7398,
in :mod:`apiome_cli.commands.contract_saved`).

``apiome contract test ./contracts`` runs a suite: every ``apiome.contract/v1`` file is checked
locally (nothing stored), or with ``--contract SLUG`` / ``--all --project P`` every saved contract
is run on the server; one summary, ``--junit FILE`` for CI, exit codes as ``check``. The calls are
in :mod:`apiome_cli.contract_test_run`, the model and renderings in :mod:`apiome_cli.contract_test`.

``apiome contract check exchange.json --project petstore --version 1.0.0`` checks recorded HTTP
exchanges against a version through ``POST /v1/tenants/{tenant}/contracts/check`` and exits ``9``
when one fails its contract; the inputs, the request and the report rendering are in
:mod:`apiome_cli.contract_check`.

``apiome contract trace trace.json --project shop --version 1.0.0 --workflow checkout`` checks a recorded run
of an Arazzo workflow (SCT-5.4, #7399) through ``POST …/contracts/check-trace``; the input and the step
table are in :mod:`apiome_cli.contract_trace`.

``apiome contract suite --project petstore --version 1.0.0`` compiles a published version into
an executable contract suite and prints — or writes — the manifest.

Two things make this worth having in CI rather than only in the API:

* ``--out`` writes the **canonical bytes** of the manifest: sorted keys, tight separators, one
  trailing newline. Those are the exact bytes the server's digest is taken over, so a suite can
  be committed to a repository and a later run can prove, with ``git diff``, that the contract
  did not move.
* The digest is **re-derived locally** from those bytes and compared with the one the server
  reported. A mismatch means the manifest was altered in transit or the two sides disagree about
  what the suite is, and the command fails rather than writing a file that only looks canonical.

The CLI implements no compilation logic: it calls
``POST /v1/tenants/{tenant}/contracts/{ref}/suite`` and formats the answer.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

import httpx
import typer

from apiome_cli.client import api_paths
from apiome_cli.client.version_scope import tenant_scoped_client
from apiome_cli.commands import contract_saved
from apiome_cli.contract_check import (
    FORMATS,
    MODES,
    PROFILES,
    CheckInput,
    CheckInputError,
    build_request_body,
    exit_code_for_refusal,
    exit_code_for_report,
    operation_hint,
    parse_har_filters,
    parse_ignore_rules,
    read_body_exchange,
    read_inputs,
    refusal_message,
    render_report_text,
    spec_reference,
)
from apiome_cli.contract_exchange_sources import SOURCES
from apiome_cli.contract_trace import (
    TRACE_SOURCES,
    build_trace_request,
    exit_code_for_trace_report,
    read_inputs_file,
    render_trace_text,
    resolve_source,
    trace_reference,
)
from apiome_cli.contract_file import ContractFileError
from apiome_cli.contract_local_spec import is_local_path, read_local_document
from apiome_cli.credential_mask import mask_exchanges
from apiome_cli.contract_test import (
    SuiteResult,
    detect_build_url,
    exit_code_for_suite,
    render_junit,
    render_markdown,
    render_text,
    suite_json,
)
from apiome_cli.contract_test_run import (
    SuiteAborted,
    SuiteOptions,
    check_contract_file,
    list_project_contracts,
    load_suite,
    record_contract_file,
    run_saved_contract,
)
from apiome_cli.exit_codes import EXIT_ERROR, EXIT_USAGE
from apiome_cli.help_util import group_callback_without_subcommand
from apiome_cli.output import emit_json, json_mode_from_context
from apiome_cli.pact_record import detect_commit

app = typer.Typer(
    name="contract",
    help=(
        "Check recorded exchanges or workflow traces against a version, run contract suites, manage saved contracts "
        "(list, show, push, pull, runs, delete, restore), and compile contract suites."
    ),
    context_settings={"help_option_names": ["-h", "--help"]},
    add_completion=False,
)

#: Reference kinds the suite endpoint addresses, mirroring the REST reference grammar.
_KINDS = ("project", "catalog")

#: Algorithm prefix the server reports its digest under.
_DIGEST_PREFIX = "sha256:"


@app.callback(invoke_without_command=True)
def contract_group(ctx: typer.Context) -> None:
    """Contract-assurance command group."""
    group_callback_without_subcommand(ctx)


# Saved contracts (SCT-5.3): the commands live in contract_saved.
app.command("list")(contract_saved.list_saved_contracts)
app.command("show")(contract_saved.show_saved_contract)
app.command("push")(contract_saved.push_contract_files)
app.command("pull")(contract_saved.pull_contracts)
app.add_typer(contract_saved.runs_app, name="runs")
app.command("delete")(contract_saved.delete_saved_contracts)
app.command("restore")(contract_saved.restore_saved_contract)


def canonical_manifest_text(manifest: dict[str, Any]) -> str:
    """Render a manifest as the canonical text its digest is taken over.

    Mirrors ``app.contract_suite.canonical_manifest_bytes`` exactly — sorted keys, no spaces
    after separators, non-ASCII left as-is, one trailing newline — so a file written here and a
    digest computed on the server describe the same bytes.

    :param manifest: The manifest as received from the API.
    :returns: The canonical JSON text, newline-terminated.
    """
    return json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n"


def recompute_digest(manifest: dict[str, Any]) -> str:
    """Recompute a manifest's digest from its own canonical bytes.

    The server hashes the manifest with ``digest`` blanked, so the same blanking is applied here
    before hashing. Any difference in either side's serialization shows up as a mismatch, which
    is the point.

    :param manifest: The manifest as received from the API.
    :returns: The digest, prefixed with its algorithm (``sha256:…``).
    """
    blanked = dict(manifest)
    blanked["digest"] = ""
    payload = canonical_manifest_text(blanked).encode("utf-8")
    return _DIGEST_PREFIX + hashlib.sha256(payload).hexdigest()


@app.command("suite")
def compile_suite(
    ctx: typer.Context,
    project: str = typer.Option(
        ...,
        "--project",
        help="Project slug or UUID (or Library item slug/UUID with --kind catalog).",
    ),
    version: str = typer.Option(
        ...,
        "--version",
        help="Version label, revision UUID, or 'latest'.",
    ),
    kind: str = typer.Option(
        "project",
        "--kind",
        help="Which surface the artifact lives on: project (default) or catalog (the API Library).",
    ),
    seed: int = typer.Option(
        0,
        "--seed",
        min=0,
        help="Seed for generated values. The same version and seed give the same suite.",
    ),
    examples: bool = typer.Option(
        True,
        "--examples/--no-examples",
        help="Compile the examples declared in the source document (on by default).",
    ),
    generated: bool = typer.Option(
        True,
        "--generated/--no-generated",
        help="Compile schema-valid generated bodies (on by default).",
    ),
    negative: bool = typer.Option(
        True,
        "--negative/--no-negative",
        help="Compile the negative cases a contract needs to be worth running (on by default).",
    ),
    operation: Optional[list[str]] = typer.Option(
        None,
        "--operation",
        help="Restrict to this operation key (repeatable), e.g. 'GET /pets/{petId}'.",
    ),
    max_operations: Optional[int] = typer.Option(
        None,
        "--max-operations",
        min=1,
        help="Cap on compiled operations. Truncation is reported as a finding.",
    ),
    out: Optional[Path] = typer.Option(
        None,
        "--out",
        help="Write the manifest's canonical bytes to this file (the bytes the digest covers).",
    ),
) -> None:
    """Compile a contract suite (POST /v1/tenants/{tenant}/contracts/{ref}/suite).

    Prints a summary, or the whole manifest with the global ``--json`` flag. Exits non-zero when
    the version yields no suite, or when the digest does not match the manifest's own bytes.
    """
    reference_kind = (kind or "project").strip().lower()
    if reference_kind not in _KINDS:
        raise typer.BadParameter("must be one of project, catalog", param_hint="--kind")

    options: dict[str, Any] = {
        "seed": seed,
        "include_declared_examples": examples,
        "include_generated": generated,
        "include_negative": negative,
    }
    if operation:
        options["operations"] = list(operation)
    if max_operations is not None:
        options["max_operations"] = max_operations

    client, tenant_slug = tenant_scoped_client(ctx)
    reference = f"{reference_kind}/{project}/{version}"
    payload = client.post(
        api_paths.contract_suite(tenant_slug, reference),
        json={"options": options},
        headers={"Accept": "application/json"},
    ).json()

    json_mode = json_mode_from_context(ctx)
    if not payload.get("ok"):
        error = payload.get("error") or {}
        if json_mode:
            emit_json(payload)
        else:
            code = error.get("code") or "ERROR"
            typer.echo(f"No contract suite could be compiled for {reference}.")
            typer.echo(f"  [{code}] {error.get('message') or ''}")
            if error.get("remediation"):
                typer.echo(f"  remediation: {error['remediation']}")
        raise typer.Exit(EXIT_ERROR)

    manifest = payload.get("manifest") or {}
    reported = str(manifest.get("digest") or "")
    recomputed = recompute_digest(manifest)

    # Checked before anything is written: a file that does not hash to its own digest is worse
    # than no file, because the next run would compare against it.
    if reported != recomputed:
        typer.echo(
            f"Digest mismatch: the server reported {reported or '(none)'} but these manifest "
            f"bytes hash to {recomputed}. The suite was altered in transit or the two sides "
            "disagree about its content.",
            err=True,
        )
        raise typer.Exit(EXIT_ERROR)

    if out is not None:
        out.write_text(canonical_manifest_text(manifest), encoding="utf-8")

    if json_mode:
        emit_json(payload)
    else:
        _emit_summary(manifest, reference=reference, out=out)


def _emit_summary(manifest: dict[str, Any], *, reference: str, out: Optional[Path]) -> None:
    """Print the human-readable summary of one compiled suite.

    :param manifest: The manifest as received from the API.
    :param reference: The reference that was compiled, for the heading.
    :param out: The file the canonical bytes were written to, when one was given.
    """
    counts = manifest.get("counts") or {}
    source = manifest.get("source") or {}
    api = manifest.get("api") or {}

    published = source.get("published")
    published_text = "published" if published else ("unpublished" if published is False else "publication state unknown")
    typer.echo(f"Contract suite for {reference} ({api.get('title') or api.get('name') or '?'}) — {published_text}")
    typer.echo(f"  digest: {manifest.get('digest')}")
    typer.echo(
        "  operations: {compiled} compiled, {skipped} not compiled".format(
            compiled=counts.get("operations_compiled", 0),
            skipped=counts.get("operations_skipped", 0),
        )
    )
    typer.echo(
        "  cases: {total} ({examples} declared, {negative} negative)".format(
            total=counts.get("cases", 0),
            examples=counts.get("declared_example", 0),
            negative=counts.get("negative_cases", 0),
        )
    )

    findings = list(manifest.get("findings") or [])
    if findings:
        typer.echo(f"  findings ({len(findings)}):")
        for finding in findings:
            scope = finding.get("operation_key") or "-"
            typer.echo(
                f"    [{finding.get('level')}] {finding.get('code')} {scope}: {finding.get('message')}"
            )

    if out is not None:
        typer.echo(f"  wrote {out}")


# ------------------------------------------------------------------------------------------ check

def _read_input(path: str) -> CheckInput:
    """Read one ``FILE`` argument (``-`` is stdin).

    :param path: The argument.
    :returns: The input with its label.
    :raises CheckInputError: The file cannot be read.
    """
    if path == "-":
        return CheckInput("stdin", sys.stdin.buffer.read())
    try:
        return CheckInput(path, Path(path).read_bytes())
    except OSError as exc:
        raise CheckInputError(f"{path}: cannot be read ({exc.strerror or exc}).") from exc


def _post_check(client: Any, path: str, body: dict[str, Any], accept: str) -> httpx.Response:
    """Send the check and exit on a refusal.

    :param client: The REST client.
    :param path: The route.
    :param body: The request body.
    :param accept: The ``Accept`` header: JSON, or the rendering ``--format`` asks for.
    :returns: The successful response.
    :raises typer.Exit: ``1`` when the check could not run (413, 429, 5xx), ``2`` for any other
        refusal (a bad reference, an unreadable input, a rejected credential).
    """
    response = client.post_raw(path, json=body, headers={"Accept": accept})
    if response.is_success:
        return response
    typer.echo(refusal_message(response), err=True)
    raise typer.Exit(exit_code_for_refusal(response.status_code))


def _check_target(
    *, project: Optional[str], catalog: Optional[str], version: Optional[str], spec_file: Optional[str]
) -> tuple[Optional[str], Optional[dict]]:
    """What ``contract check`` checks against: a version reference, or a local spec file (SCT-5.7).

    Args:
        project: ``--project``.
        catalog: ``--catalog``.
        version: ``--version``.
        spec_file: ``--spec FILE``.

    Returns:
        ``(reference, None)`` or ``(None, spec_document)``.

    Raises:
        CheckInputError: Both or neither of a version and ``--spec``.
    """
    if spec_file is not None:
        if project or catalog or version is not None:
            raise CheckInputError("--spec FILE checks against a file; leave out --project, --catalog and --version.")
        return None, read_local_document(spec_file)
    if version is None:
        raise CheckInputError("Give --project (or --catalog) with --version, or --spec FILE.")
    return spec_reference(project=project, catalog=catalog, version=version), None


@app.command("check")
def check_exchanges(
    ctx: typer.Context,
    files: Optional[list[str]] = typer.Argument(
        None,
        metavar="[FILE]...",
        help="Exchange JSON, HAR captures, raw HTTP messages or curl commands. '-' (or no file, with piped input) reads stdin.",
        show_default=False,
    ),
    project: Optional[str] = typer.Option(None, "--project", help="Project slug or id to check against."),
    catalog: Optional[str] = typer.Option(None, "--catalog", help="Library item slug or id to check against, instead of --project."),
    version: Optional[str] = typer.Option(
        None,
        "--version",
        help="Version label (drafts included), revision id, 'latest' or 'latest-published' (projects only). Required with --project / --catalog.",
    ),
    spec_file: Optional[str] = typer.Option(
        None,
        "--spec",
        help="Check against this OpenAPI / Swagger file (or folder, or .zip / .tar.gz) instead of an imported version. Normalized in memory on the server; nothing is stored.",
    ),
    source: Optional[str] = typer.Option(
        None,
        "--from",
        help=f"How to read the files: {', '.join(SOURCES)}. Detected per file when left out. `message` reads event messages, checked against the version's AsyncAPI document; `graphql` reads GraphQL calls, checked against its GraphQL schema; `grpc` reads gRPC calls, checked against its protobuf descriptors.",
    ),
    operation: Optional[str] = typer.Option(
        None,
        "--operation",
        help="The operation to check against, as an operationId or 'METHOD /path/{template}'. Set on every exchange that names none.",
    ),
    request_body: Optional[Path] = typer.Option(
        None, "--request-body", help="Check a request body on its own (needs --operation)."
    ),
    response_body: Optional[Path] = typer.Option(
        None, "--response-body", help="Check a response body on its own (needs --operation and --status)."
    ),
    status: Optional[int] = typer.Option(None, "--status", min=100, max=599, help="The status of --response-body."),
    profile: str = typer.Option("balanced", "--profile", help=f"Strictness: {', '.join(PROFILES)}."),
    mode: str = typer.Option(
        "provider", "--mode", help="How responses are read: provider (must satisfy the schema) or consumer (fields relied on)."
    ),
    ignore: Optional[list[str]] = typer.Option(
        None, "--ignore", help="Ignore a rule code, with an optional reason: CODE[:reason]. Repeatable."
    ),
    base_path: Optional[str] = typer.Option(
        None, "--base-path", help="Remove this base path from every request path instead of the spec's servers (/api)."
    ),
    har_filter: Optional[list[str]] = typer.Option(
        None,
        "--har-filter",
        help="Keep only matching HAR entries: url=PATTERN, method=GET or status=2xx. Repeatable.",
    ),
    keep_credentials: bool = typer.Option(
        False,
        "--keep-credentials",
        help="Send credential header values (Authorization, Cookie, Set-Cookie, X-API-Key, ...) as recorded. "
        "By default they are masked on this machine (the Authorization scheme word and cookie names are kept).",
    ),
    output_format: Optional[str] = typer.Option(
        None, "--format", help="Also render the report as junit, md or sarif (to --out, or stdout instead of the table)."
    ),
    out: Optional[Path] = typer.Option(None, "--out", help="Write the --format rendering to this file."),
    json_output: bool = typer.Option(False, "--json", help="Print the report as JSON (same as the global --json)."),
    fail_on_unchecked: bool = typer.Option(
        False, "--fail-on-unchecked", help="Exit 8 when an exchange could not be checked and none failed."
    ),
) -> None:
    """Check recorded exchanges against a version (POST /v1/tenants/{tenant}/contracts/check).

    Reads each file — exchange JSON, a HAR capture, raw HTTP messages or a curl command — sends
    them as one batch, and prints one block per exchange with its findings. Nothing is stored.

    What is uploaded: every exchange kept — its method, URL (query values included), headers and
    bodies. Credential header values are masked on this machine unless --keep-credentials is given;
    bodies and URLs are sent as recorded. A whole-browser HAR holds every site's traffic: keep only
    yours with --har-filter url=PATTERN.

    A payload on its own, with no request or response around it, is checked against a schema:
    apiome schema test --schema project/shop/2.0.0/Order --payload order.json --profile strict

    Exit codes: 0 passed, 9 an exchange failed its contract, 8 an exchange was unchecked (with
    --fail-on-unchecked), 1 the check could not run, 2 usage, input or credential problems.
    """
    as_json = json_output or json_mode_from_context(ctx)
    try:
        if profile not in PROFILES:
            raise CheckInputError(f"--profile must be one of {', '.join(PROFILES)}.")
        if mode not in MODES:
            raise CheckInputError(f"--mode must be one of {', '.join(MODES)}.")
        if output_format is not None and output_format not in FORMATS:
            raise CheckInputError(f"--format must be one of {', '.join(FORMATS)}.")
        if out is not None and output_format is None:
            raise CheckInputError("--out writes the --format rendering; give --format junit, md or sarif.")
        if as_json and output_format is not None and out is None:
            raise CheckInputError("--json and --format both print to stdout; write the --format rendering with --out FILE.")
        spec, spec_document = _check_target(project=project, catalog=catalog, version=version, spec_file=spec_file)
        hint = operation_hint(operation)
        rules = parse_ignore_rules(ignore)
        filters = parse_har_filters(har_filter)
        if request_body is not None or response_body is not None:
            if files:
                raise CheckInputError("Give FILE arguments or --request-body / --response-body, not both.")
            exchanges = [
                read_body_exchange(
                    operation=hint,
                    request_body=_read_input(str(request_body)) if request_body is not None else None,
                    response_body=_read_input(str(response_body)) if response_body is not None else None,
                    status=status,
                )
            ]
        else:
            if status is not None:
                raise CheckInputError("--status goes with --response-body.")
            paths = list(files or [])
            if not paths:
                if sys.stdin.isatty():
                    raise CheckInputError("Give a FILE, '-' for stdin, or --request-body / --response-body.")
                paths = ["-"]
            if paths.count("-") > 1:
                raise CheckInputError("stdin ('-') can be read once.")
            exchanges = read_inputs(
                [_read_input(path) for path in paths], source=source, har_filters=filters, operation=hint
            ).exchanges
            if not keep_credentials:
                exchanges, _ = mask_exchanges(exchanges)
        body = build_request_body(
            spec=spec,
            exchanges=exchanges,
            profile=profile,
            mode=mode,
            ignore=rules,
            base_path=base_path,
            spec_document=spec_document,
        )
    except CheckInputError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(EXIT_USAGE) from exc

    client, tenant_slug = tenant_scoped_client(ctx)
    path = api_paths.contract_check(tenant_slug)
    report = _post_check(client, path, body, "application/json").json()

    if output_format is not None:
        rendered = _post_check(client, path, body, FORMATS[output_format]).text
        if out is not None:
            out.write_text(rendered, encoding="utf-8")
        else:
            typer.echo(rendered, nl=not rendered.endswith("\n"))

    if as_json:
        emit_json(report)
    elif output_format is None or out is not None:
        typer.echo(render_report_text(report), nl=False)
        if out is not None:
            typer.echo(f"Wrote the {output_format} report to {out}")

    code = exit_code_for_report(report, fail_on_unchecked=fail_on_unchecked)
    if code:
        raise typer.Exit(code)


# ------------------------------------------------------------------------------------------ trace


@app.command("trace")
def check_trace(
    ctx: typer.Context,
    file: str = typer.Argument(
        ...,
        metavar="FILE",
        help="A trace document (apiome.contract.trace/v1) or a HAR capture. '-' reads stdin.",
    ),
    project: Optional[str] = typer.Option(None, "--project", help="Project whose version stores the workflow."),
    catalog: Optional[str] = typer.Option(None, "--catalog", help="Library item that stores the workflow, instead of --project."),
    version: Optional[str] = typer.Option(
        None,
        "--version",
        help="Version that stores the workflow: a label (drafts included), revision id, 'latest' or 'latest-published' (projects only). Required unless --arazzo.",
    ),
    arazzo: Optional[str] = typer.Option(
        None,
        "--arazzo",
        help="Read the workflow from this Arazzo file (or folder, or archive) instead of a stored version. Needs --spec. Nothing is stored.",
    ),
    workflow: Optional[str] = typer.Option(
        None,
        "--workflow",
        help="The workflowId the trace ran. Required for a HAR; a trace document names its own.",
    ),
    source: Optional[str] = typer.Option(
        None, "--from", help=f"How to read FILE: {', '.join(TRACE_SOURCES)}. Detected when left out."
    ),
    inputs: Optional[Path] = typer.Option(
        None, "--inputs", help="A JSON file with the workflow's inputs for a HAR (a trace document holds its own)."
    ),
    har_filter: Optional[list[str]] = typer.Option(
        None, "--har-filter", help="HAR only: keep entries matching url=PATTERN, method=GET or status=2xx. Repeatable."
    ),
    spec: Optional[str] = typer.Option(
        None,
        "--spec",
        help="The OpenAPI the steps are checked against: a file, folder or archive in the working tree (read when the path exists), or a version as project/SLUG/VERSION or catalog/ITEM/VERSION. Default: the one version the workflow's steps resolve to.",
    ),
    profile: str = typer.Option("balanced", "--profile", help=f"Strictness: {', '.join(PROFILES)}."),
    mode: str = typer.Option(
        "provider", "--mode", help="How responses are read: provider (must satisfy the schema) or consumer (fields relied on)."
    ),
    ignore: Optional[list[str]] = typer.Option(
        None, "--ignore", help="Ignore a rule code, with an optional reason: CODE[:reason]. Repeatable."
    ),
    base_path: Optional[str] = typer.Option(
        None, "--base-path", help="Remove this base path from every request path instead of the spec's servers (/api)."
    ),
    output_format: Optional[str] = typer.Option(
        None, "--format", help="Also render the report as junit (a test per step), md or sarif (to --out, or stdout instead of the table)."
    ),
    out: Optional[Path] = typer.Option(None, "--out", help="Write the --format rendering to this file."),
    json_output: bool = typer.Option(False, "--json", help="Print the report as JSON (same as the global --json)."),
    fail_on_unchecked: bool = typer.Option(
        False, "--fail-on-unchecked", help="Exit 8 when a step could not be checked and none failed."
    ),
) -> None:
    """Check a recorded workflow run against its Arazzo workflow (POST /v1/tenants/{tenant}/contracts/check-trace).

    Maps each recorded call to a step of the stored workflow and checks it: the operation, the
    step's success criteria, the values passed between steps and the order. Prints a step table.
    Nothing is stored. This command only CHECKS a recording; `apiome arazzo run` EXECUTES a
    workflow, and `apiome arazzo run --save-trace FILE` writes a trace this command can check.

    Exit codes: 0 passed, 9 a step failed its contract, 8 a step was unchecked (with
    --fail-on-unchecked), 1 the check could not run, 2 usage, input or credential problems.
    """
    as_json = json_output or json_mode_from_context(ctx)
    try:
        if profile not in PROFILES:
            raise CheckInputError(f"--profile must be one of {', '.join(PROFILES)}.")
        if mode not in MODES:
            raise CheckInputError(f"--mode must be one of {', '.join(MODES)}.")
        if output_format is not None and output_format not in FORMATS:
            raise CheckInputError(f"--format must be one of {', '.join(FORMATS)}.")
        if out is not None and output_format is None:
            raise CheckInputError("--out writes the --format rendering; give --format junit, md or sarif.")
        if as_json and output_format is not None and out is None:
            raise CheckInputError("--json and --format both print to stdout; write the --format rendering with --out FILE.")
        if arazzo is not None:
            if project or catalog or version is not None:
                raise CheckInputError("--arazzo FILE holds the workflow; leave out --project, --catalog and --version.")
            if not spec:
                raise CheckInputError("--arazzo FILE needs --spec: the OpenAPI file (or version) its steps call.")
            reference, workflow_document = None, read_local_document(arazzo, option="--arazzo")
        else:
            if version is None:
                raise CheckInputError("Give --project (or --catalog) with --version, or --arazzo FILE.")
            reference, workflow_document = trace_reference(project=project, catalog=catalog, version=version), None
        spec_document = read_local_document(spec) if is_local_path(spec) else None
        rules = parse_ignore_rules(ignore)
        item = _read_input(file)
        kind, trace = resolve_source(item.label, item.data, source)
        inputs_doc = None
        if inputs is not None:
            inputs_doc = read_inputs_file(str(inputs), _read_input(str(inputs)).data)
        body = build_trace_request(
            workflow=reference,
            workflow_id=workflow,
            kind=kind,
            trace=trace,
            raw=item.data,
            inputs=inputs_doc,
            har_filter=har_filter,
            spec=None if spec_document is not None else spec,
            profile=profile,
            mode=mode,
            ignore=rules,
            base_path=base_path,
            workflow_document=workflow_document,
            spec_document=spec_document,
        )
    except CheckInputError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(EXIT_USAGE) from exc

    client, tenant_slug = tenant_scoped_client(ctx)
    path = api_paths.contract_check_trace(tenant_slug)
    report = _post_check(client, path, body, "application/json").json()

    if output_format is not None:
        rendered = _post_check(client, path, body, FORMATS[output_format]).text
        if out is not None:
            out.write_text(rendered, encoding="utf-8")
        else:
            typer.echo(rendered, nl=not rendered.endswith("\n"))

    if as_json:
        emit_json(report)
    elif output_format is None or out is not None:
        typer.echo(render_trace_text(report), nl=False)
        if out is not None:
            typer.echo(f"Wrote the {output_format} report to {out}")

    code = exit_code_for_trace_report(report, fail_on_unchecked=fail_on_unchecked)
    if code:
        raise typer.Exit(code)


# ------------------------------------------------------------------------------------------- test

#: ``--format`` values of ``apiome contract test``.
_TEST_FORMATS = ("text", "md")


def _test_usage(message: str) -> None:
    """Print a usage problem of ``apiome contract test`` and exit 2."""
    typer.echo(message, err=True)
    raise typer.Exit(EXIT_USAGE)


@app.command("test")
def test_contracts(
    ctx: typer.Context,
    paths: list[Path] | None = typer.Argument(
        None,
        metavar="[PATH]...",
        help="Contract files (*.contract.yaml|yml|json) or directories searched for them. Default: the current directory.",
        show_default=False,
    ),
    contract: list[str] | None = typer.Option(
        None, "--contract", help="Run this saved contract (its handle) on the server instead of files. Repeatable."
    ),
    run_all: bool = typer.Option(False, "--all", help="Run every saved contract of --project on the server."),
    project: str | None = typer.Option(None, "--project", help="The project whose saved contracts --all runs."),
    version: str | None = typer.Option(
        None,
        "--version",
        help="Check this version instead of the one each contract's policy names (a label, drafts included, a revision id, 'latest' or 'latest-published').",
    ),
    spec_file: str | None = typer.Option(
        None,
        "--spec",
        help="Check every contract file against this OpenAPI / Swagger file (or folder, or archive) instead of the version its policy names. Nothing is stored.",
    ),
    arazzo: str | None = typer.Option(
        None,
        "--arazzo",
        help="Read trace cases' workflow from this Arazzo file (or folder, or archive) instead of a stored version.",
    ),
    profile: str | None = typer.Option(
        None,
        "--profile",
        help=f"Check with this strictness instead of each contract's own: {', '.join(PROFILES)}.",
    ),
    live: str | None = typer.Option(
        None,
        "--live",
        metavar="TARGET",
        help="Run saved contracts live: send each case's stored request to this verification target (its slug or id) and check the answer. With --contract or --all.",
    ),
    allow_mutating: bool = typer.Option(
        False,
        "--allow-mutating",
        help="With --live, also send requests that change data (POST, PUT, PATCH, DELETE, GraphQL mutations). The target's policy must allow them; never sent to a production target.",
    ),
    tag: list[str] | None = typer.Option(None, "--tag", help="Check only cases with this tag. Repeatable (any matches)."),
    case: list[str] | None = typer.Option(None, "--case", help="Check only the case with this name. Repeatable."),
    junit: Path | None = typer.Option(None, "--junit", help="Also write the results as a JUnit XML file."),
    output_format: str = typer.Option(
        "text", "--format", help="How to print the results: text, or md (Markdown, for a pull-request comment)."
    ),
    json_output: bool = typer.Option(False, "--json", help="Print the results as JSON (same as the global --json)."),
    record: bool = typer.Option(
        False,
        "--record",
        help="Also store a run (trigger cli) of the saved contract with each file's project and name.",
    ),
    commit: str | None = typer.Option(
        None, "--commit", help="The commit stored runs name. Default: the CI's commit variable, else git HEAD."
    ),
    build_url: str | None = typer.Option(
        None, "--build-url", help="The CI build stored runs link to. Default: read from the CI's variables."
    ),
    fail_on_unchecked: bool = typer.Option(
        False, "--fail-on-unchecked", help="Exit 8 when a case could not be checked and none failed."
    ),
    timeout: int = typer.Option(
        900, "--timeout", min=1, help="Seconds to wait for each saved contract's run to finish."
    ),
) -> None:
    """Run a suite of contracts: contract files checked locally, or saved contracts run on the server.

    With PATHs (the default), every apiome.contract/v1 file is read with its $file cases and
    checked against the version its policy names (or --version), with its own profile (or
    --profile); nothing is stored unless --record. With --contract SLUG or --all --project P,
    each saved contract is run on the server (a stored run, trigger cli) and the command waits
    for it.

    A contract file may hold exchanges, traces of a workflow (kind: trace) and payloads checked
    against a schema of the spec (kind: schema). To check one payload once, without a contract
    file, use apiome schema test.

    With --live TARGET a saved contract's run is live: the server sends each HTTP and GraphQL
    case's stored request to that verification target and checks the answer against the version
    and against the response the case stores. A request that changes data is refused (unchecked)
    without --allow-mutating. A target that never answers ends the run "could not connect"
    (exit 1), not failed. A live run is stored and never changes a contract's status.

    Prints one block per contract and a summary; --junit FILE writes a JUnit file whose test names
    stay the same across runs.

    Exit codes: 0 passed, 9 a case failed, 8 a case was unchecked (with --fail-on-unchecked),
    1 a contract could not run, 2 usage, input or credential problems.
    """
    as_json = json_output or json_mode_from_context(ctx)
    saved_mode = bool(contract) or run_all
    if output_format not in _TEST_FORMATS:
        _test_usage(f"--format must be one of {', '.join(_TEST_FORMATS)}.")
    if as_json and output_format != "text":
        _test_usage("--json and --format md both print to stdout; give one.")
    if saved_mode and paths:
        _test_usage("Give PATHs (contract files) or --contract / --all (saved contracts), not both.")
    if contract and run_all:
        _test_usage("Give --contract SLUG or --all --project P, not both.")
    if run_all != bool(project):
        _test_usage("--all needs --project, and --project goes with --all.")
    if record and saved_mode:
        _test_usage("--record stores a run of a contract file's saved contract; a saved contract's run is stored already.")
    if version is not None and not version.strip():
        _test_usage("--version must not be empty.")
    if (spec_file or arazzo) and saved_mode:
        _test_usage("--spec and --arazzo check contract files; saved contracts run against imported versions.")
    if spec_file and version is not None:
        _test_usage("--spec FILE replaces the version; give --spec or --version, not both.")
    if (spec_file or arazzo) and record:
        _test_usage("--record stores runs against imported versions; leave out --spec and --arazzo.")
    if profile is not None and profile not in PROFILES:
        _test_usage(f"--profile must be one of {', '.join(PROFILES)}.")
    if live is not None and not live.strip():
        _test_usage("--live must name a verification target.")
    if live and not saved_mode:
        _test_usage(
            "--live sends a saved contract's requests from the server; give --contract SLUG or --all --project P "
            "(push a contract file first with 'apiome contract push')."
        )
    if allow_mutating and not live:
        _test_usage("--allow-mutating goes with --live.")

    suite_files = []
    if not saved_mode:
        try:
            suite_files = load_suite(list(paths or [Path(".")]))
        except ContractFileError as exc:
            _test_usage(str(exc))
        if not suite_files:
            _test_usage(f"No contract files (*.contract.yaml, .yml or .json) under {', '.join(str(p) for p in paths or ['.'])}.")

    progress_on = sys.stderr.isatty() and not as_json
    needs_ci = record or saved_mode
    try:
        spec_document = read_local_document(spec_file) if spec_file else None
        workflow_document = read_local_document(arazzo, option="--arazzo") if arazzo else None
    except CheckInputError as exc:
        _test_usage(str(exc))
    options = SuiteOptions(
        version=version.strip() if version else None,
        spec_document=spec_document,
        workflow_document=workflow_document,
        profile=profile,
        live=live.strip() if live else None,
        allow_mutating=allow_mutating,
        tags=tuple(tag or ()),
        names=tuple(case or ()),
        commit=(commit or detect_commit(os.environ)) if needs_ci else None,
        build_url=(build_url or detect_build_url(os.environ)) if needs_ci else None,
        timeout=float(timeout),
        progress=(lambda line: typer.echo(line, err=True)) if progress_on else (lambda _line: None),
    )

    client, tenant_slug = tenant_scoped_client(ctx)
    suite = SuiteResult()
    try:
        if saved_mode:
            slugs = list(contract or []) if contract else list_project_contracts(client, tenant_slug, str(project))
            if not slugs:
                _test_usage(f"Project {project} has no saved contracts.")
            for slug in slugs:
                suite.contracts.append(run_saved_contract(client, tenant_slug, slug, options))
        else:
            for item in suite_files:
                result = check_contract_file(client, tenant_slug, item, options)
                if record and not result.error:
                    record_contract_file(client, tenant_slug, item, result, options)
                suite.contracts.append(result)
    except SuiteAborted as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(exc.exit_code) from exc

    if junit is not None:
        junit.write_text(render_junit(suite), encoding="utf-8")
    if as_json:
        emit_json(suite_json(suite))
    else:
        typer.echo(render_markdown(suite) if output_format == "md" else render_text(suite), nl=False)
        if junit is not None:
            typer.echo(f"Wrote the JUnit report to {junit}", err=output_format == "md")

    code = exit_code_for_suite(suite, fail_on_unchecked=fail_on_unchecked)
    unmatched = [name for name in options.names if name not in options.matched_names]
    if unmatched:
        typer.echo(f"--case matched no case: {', '.join(unmatched)}", err=True)
    if (tag or case) and not any(contract_result.cases for contract_result in suite.contracts) and code == 0:
        typer.echo("No case matches --tag / --case.", err=True)
        code = EXIT_USAGE
    record_exits = [r.recorded.get("exit") for r in suite.contracts if r.recorded and r.recorded.get("exit")]
    if record_exits and code == 0:
        code = max(record_exits)
    if unmatched and code == 0:
        code = EXIT_USAGE
    if code:
        raise typer.Exit(code)
