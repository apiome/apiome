"""The ``apiome contract`` group: ``suite`` (ECA-1.1, #4729) and ``check`` (SCT-5.1, #7396).

``apiome contract check exchange.json --project petstore --version 1.0.0`` checks recorded HTTP
exchanges against a version through ``POST /v1/tenants/{tenant}/contracts/check`` and exits ``9``
when one fails its contract; the inputs, the request and the report rendering are in
:mod:`apiome_cli.contract_check`.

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
import sys
from pathlib import Path
from typing import Any, Optional

import httpx
import typer

from apiome_cli.client import api_paths
from apiome_cli.client.version_scope import tenant_scoped_client
from apiome_cli.contract_check import (
    FORMATS,
    MODES,
    PROFILES,
    CheckInput,
    CheckInputError,
    build_request_body,
    exit_code_for_report,
    operation_hint,
    parse_har_filters,
    parse_ignore_rules,
    read_body_exchange,
    read_inputs,
    render_report_text,
    spec_reference,
)
from apiome_cli.contract_exchange_sources import SOURCES
from apiome_cli.exit_codes import EXIT_ERROR, EXIT_USAGE
from apiome_cli.help_util import group_callback_without_subcommand
from apiome_cli.output import emit_json, json_mode_from_context

app = typer.Typer(
    name="contract",
    help="Check recorded exchanges against a version, and compile contract suites.",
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
        help="Project slug or UUID (or Catalog item slug/UUID with --kind catalog).",
    ),
    version: str = typer.Option(
        ...,
        "--version",
        help="Version label, revision UUID, or 'latest'.",
    ),
    kind: str = typer.Option(
        "project",
        "--kind",
        help="Which surface the artifact lives on: project (default) or catalog.",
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

#: HTTP statuses that mean "the check could not run" (exit 1) rather than "the request was wrong"
#: (exit 2): a batch over the size or time budget, the rate limit, and any server error.
_COULD_NOT_RUN = frozenset({413, 429})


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


def _refusal_message(response: httpx.Response) -> str:
    """One line (or a few) for a refused check: ``[code] message`` and where in the input.

    The route answers ``{"detail": {"code", "message", …}}``; anything else falls back to the
    status and the body text.

    :param response: The non-2xx response.
    :returns: The message for stderr.
    """
    try:
        payload = response.json()
    except ValueError:
        payload = None
    detail = payload.get("detail") if isinstance(payload, dict) else None
    if isinstance(detail, dict):
        line = f"HTTP {response.status_code} [{detail.get('code') or 'error'}] {detail.get('message') or ''}".rstrip()
        where = [f"{key} {detail[key]}" for key in ("reason", "index", "line", "location") if detail.get(key) is not None]
        return line + (f"\n  {', '.join(where)}" if where else "")
    if isinstance(detail, str):
        return f"HTTP {response.status_code}: {detail}"
    return f"HTTP {response.status_code}: {response.text.strip() or response.reason_phrase}"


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
    typer.echo(_refusal_message(response), err=True)
    status = response.status_code
    could_not_run = status in _COULD_NOT_RUN or status >= 500
    raise typer.Exit(EXIT_ERROR if could_not_run else EXIT_USAGE)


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
    catalog: Optional[str] = typer.Option(None, "--catalog", help="Catalog item slug or id to check against, instead of --project."),
    version: str = typer.Option(
        ...,
        "--version",
        help="Version label (drafts included), revision id, 'latest' or 'latest-published' (projects only).",
    ),
    source: Optional[str] = typer.Option(
        None,
        "--from",
        help=f"How to read the files: {', '.join(SOURCES)}. Detected per file when left out.",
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
        spec = spec_reference(project=project, catalog=catalog, version=version)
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
        body = build_request_body(
            spec=spec, exchanges=exchanges, profile=profile, mode=mode, ignore=rules, base_path=base_path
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
