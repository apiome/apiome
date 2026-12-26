"""Pact Broker commands — ``apiome pact`` (PFX-2.4, #6928; PFX-2.6, #6930).

``apiome pact publish-provider-contract <openapi-file> --provider … --provider-app-version …
--evidence <report>`` publishes a provider contract for bi-directional contract testing, with the
evidence that the provider honours it. The flags follow PactFlow's ``pactflow
publish-provider-contract`` where they overlap (``--provider-app-version``, ``--branch``, ``--tag``,
``--build-url``, ``--verification-exit-code``, ``--verifier``), so a pipeline moves over by
changing the command name.

``apiome pact export-consumer-contract`` / ``publish-consumer-contract --project … --consumer …``
turn a consumer surface declared in the UI picker into a Pact v4 file (sample values from the
specification's examples) and write it, or publish it to the workspace's Pact Broker.

``apiome pact export-postman --provider … --consumer …`` (or ``--pact-file``) writes a pact as a
Postman Collection v2.1 with test scripts, and prints what the collection does not carry (PFX-4.7).

``apiome pact scaffold-provider-tests --provider … --language …`` writes a provider verification
test (pact-js, pact-jvm, pact-go or pact-python) with a stub per provider state (PFX-8.19).

``apiome pact record --mock <project>/<version> --consumer … -- <command>`` runs a test command
against the hosted mock, then turns the calls it made into a pact and optionally publishes it
(PFX-9.4; see :mod:`apiome_cli.commands.pact_record`). It exits with the wrapped command's own code.
``apiome pact stub --provider … --pacts main,deployed`` serves the provider's pacts as a hosted mock
(PFX-9.7; see :mod:`apiome_cli.commands.pact_stub`).

``apiome pact publish-verification-results <report> --provider … --consumer … --pact-version …
--provider-app-version …`` publishes the result of a verification that ran elsewhere
(``pact_verifier_cli --json`` output or JUnit XML) as a verification result in the broker, so
can-i-deploy sees it (PFX-3.5).

PFX-4.1 (#6938) adds the ``pact-broker``-compatible commands (``publish``, ``list-pacticipants``,
``describe-version``, ``can-i-deploy``, ``record-deployment``, ``record-release``,
``create-environment``, ``create-webhook``, ``verify``, ``migrate``; see
:mod:`apiome_cli.commands.pact_broker`) and gives the whole group ``pact-broker``'s exit codes:
``0`` success, ``1`` any failure — a refusal by the server and a bad flag alike.

Every command reads ``PACT_BROKER_BASE_URL`` / ``PACT_BROKER_TOKEN`` as well as ``APIOME_*``, and
takes ``--broker-base-url`` / ``--broker-token`` (``-b`` / ``-k``); see
:mod:`apiome_cli.client.pact_broker_connection` for the precedence.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional
from urllib.parse import quote

import json

import click
import typer
from typer.core import TyperGroup

from apiome_cli.client.errors import CliError, exit_on_api_error
from apiome_cli.client.pact_broker_connection import connect
from apiome_cli.client.pact_consumer_export import (
    build_publish_body as build_consumer_publish_body,
)
from apiome_cli.client.pact_consumer_export import (
    consumer_pact_path,
    has_findings,
)
from apiome_cli.client.pact_consumer_export import (
    summary_lines as consumer_summary_lines,
)
from apiome_cli.client.pact_external_verification import (
    REPORT_FORMATS,
    external_results_path,
    report_content_type,
)
from apiome_cli.client.pact_external_verification import (
    summary_lines as verification_summary_lines,
)
from apiome_cli.client.pact_postman_export import (
    build_export_body,
    has_left_out,
    postman_export_path,
    refusal_message,
)
from apiome_cli.client.pact_postman_export import (
    summary_lines as postman_summary_lines,
)
from apiome_cli.client.pact_provider_scaffold import (
    LANGUAGES as SCAFFOLD_LANGUAGES,
)
from apiome_cli.client.pact_provider_scaffold import (
    has_unregistered,
    scaffold_path,
)
from apiome_cli.client.pact_provider_scaffold import (
    summary_lines as scaffold_summary_lines,
)
from apiome_cli.client.pact_provider_contract import (
    build_publish_body,
    build_verification_results,
    contract_content_type,
    evidence_content_type,
    is_verified,
    summary_lines,
)
from apiome_cli.commands import (
    pact_broker,
    pact_capture_settings,
    pact_record,
    pact_retention,
    pact_setup,
    pact_stub,
)
from apiome_cli.commands.pact_broker import BROKER_BASE_URL, BROKER_TOKEN
from apiome_cli.exit_codes import EXIT_ERROR, EXIT_SUCCESS, EXIT_USAGE
from apiome_cli.help_util import group_callback_without_subcommand
from apiome_cli.output import emit_json, json_mode_from_context

class PactBrokerGroup(TyperGroup):
    """The ``pact`` group, with ``pact-broker``'s exit codes: ``0`` success, ``1`` any failure.

    ``pact-broker`` exits 1 for every failure — a refused request, a bad flag, an undeployable
    version — and CI scripts test for exactly that. Elsewhere the Apiome CLI exits 2 for usage
    errors and 4xx refusals; inside this group both become 1. A :class:`CliError` raised by a
    command prints its message on stderr and exits with its code.
    """

    def invoke(self, ctx: click.Context) -> object:
        """Run the subcommand, mapping usage errors and exit 2 to exit 1.

        Args:
            ctx: The group's context.

        Returns:
            Whatever the subcommand returns.

        Raises:
            click.exceptions.Exit: with ``pact-broker``'s exit code.
        """
        try:
            return super().invoke(ctx)
        except CliError as exc:
            typer.echo(exc.message, err=True)
            raise click.exceptions.Exit(EXIT_ERROR if exc.exit_code == EXIT_USAGE else exc.exit_code) from exc
        except click.UsageError as exc:
            exc.show()
            raise click.exceptions.Exit(EXIT_ERROR) from exc
        except pact_record.PassthroughExit:
            raise
        except click.exceptions.Exit as exc:
            if exc.exit_code == EXIT_USAGE:
                raise click.exceptions.Exit(EXIT_ERROR) from exc
            raise


app = typer.Typer(
    name="pact",
    cls=PactBrokerGroup,
    help="Pact Broker: publish pacts, can-i-deploy, deployments, webhooks and verification, pact-broker compatible.",
    context_settings={"help_option_names": ["-h", "--help"]},
    add_completion=False,
)


@app.callback(invoke_without_command=True)
def pact_group(ctx: typer.Context) -> None:
    """Pact Broker command group."""
    group_callback_without_subcommand(ctx)


def provider_contract_path(tenant_slug: str, provider: str, version: str) -> str:
    """``/v1/tenants/{t}/pact-broker/contracts/provider/{p}/version/{v}``, each segment escaped."""
    return (
        f"/v1/tenants/{quote(tenant_slug, safe='')}/pact-broker/contracts/provider/"
        f"{quote(provider, safe='')}/version/{quote(version, safe='')}"
    )


@app.command("publish-provider-contract")
def publish_provider_contract(
    ctx: typer.Context,
    contract: Optional[Path] = typer.Argument(
        None,
        exists=True,
        dir_okay=False,
        readable=True,
        help="The provider's OpenAPI 3.x document (JSON or YAML). Omit with --apiome-version.",
    ),
    provider: str = typer.Option(..., "--provider", help="The provider's name in the broker."),
    provider_app_version: str = typer.Option(
        ..., "--provider-app-version", "-a", help="The provider build's version (a commit SHA is best)."
    ),
    apiome_version: Optional[str] = typer.Option(
        None,
        "--apiome-version",
        help="Render the contract from an Apiome version, '<project>@<version>', instead of a file.",
    ),
    content_type: Optional[str] = typer.Option(
        None, "--content-type", help="The contract's media type; inferred from .json / .yaml / .yml."
    ),
    branch: Optional[str] = typer.Option(None, "--branch", help="The branch the build came from."),
    tag: Optional[list[str]] = typer.Option(None, "--tag", "-t", help="Tag the provider version (repeatable)."),
    build_url: Optional[str] = typer.Option(None, "--build-url", help="http(s) URL of the CI build."),
    evidence: Optional[Path] = typer.Option(
        None,
        "--evidence",
        "--verification-results",
        exists=True,
        dir_okay=False,
        readable=True,
        help=(
            "Self-verification report: JUnit XML (Schemathesis, Dredd, Newman or any JUnit writer), "
            "Newman JSON or Schemathesis NDJSON."
        ),
    ),
    evidence_type: Optional[str] = typer.Option(
        None,
        "--evidence-content-type",
        "--verification-results-content-type",
        help="The report's media type; inferred from .xml / .json / .ndjson / .jsonl / .txt.",
    ),
    evidence_report: Optional[str] = typer.Option(
        None,
        "--evidence-report",
        help="An Apiome provider-verification report id instead of a report file.",
    ),
    exit_code: Optional[int] = typer.Option(
        None,
        "--verification-exit-code",
        help="The verifier's exit code; 0 is success. Without it a report file counts as success "
        "unless the report shows failures.",
    ),
    verifier: Optional[str] = typer.Option(
        None, "--verifier", help="The tool that wrote the report (schemathesis, dredd, newman)."
    ),
    verifier_version: Optional[str] = typer.Option(None, "--verifier-version", help="That tool's version."),
    fail_on_unverified: bool = typer.Option(
        False,
        "--fail-on-unverified",
        help="Exit 1 when the published contract has no passing self-verification evidence.",
    ),
    broker_base_url: Optional[str] = BROKER_BASE_URL,
    broker_token: Optional[str] = BROKER_TOKEN,
) -> None:
    """Publish a provider contract with its self-verification evidence (PUT …/contracts/provider/…).

    Prints what was published, what the evidence proved (verified, failed, inconclusive or missing,
    with the report's kind, tool, digest and counts) and the bi-directional comparisons the publish
    ran. Exits 1 when the server refuses the request (a bad document or report, with its location),
    or with --fail-on-unverified when the contract is unverified.
    """
    try:
        results = build_verification_results(
            evidence=evidence,
            evidence_content_type=evidence_content_type(evidence, evidence_type) if evidence else None,
            evidence_report=evidence_report,
            exit_code=exit_code,
            verifier=verifier,
            verifier_version=verifier_version,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--evidence") from exc
    try:
        body = build_publish_body(
            contract=contract,
            content_type=contract_content_type(contract, content_type) if contract else None,
            apiome_version=apiome_version,
            branch=branch,
            tags=tag,
            build_url=build_url,
            verification_results=results,
        )
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="CONTRACT / --apiome-version") from exc

    conn = connect(ctx, broker_base_url=broker_base_url, broker_token=broker_token)
    tenant_slug = conn.tenant(command="publish-provider-contract")
    response = conn.client.put(provider_contract_path(tenant_slug, provider, provider_app_version), json=body)
    payload = response.json()

    if json_mode_from_context(ctx):
        emit_json(payload)
    else:
        for line in summary_lines(payload, created=response.status_code == 201):
            typer.echo(line)
    raise typer.Exit(EXIT_ERROR if fail_on_unverified and not is_verified(payload) else EXIT_SUCCESS)


def _write_pact(payload: dict, output: Optional[Path]) -> None:
    """Write the generated Pact document to ``output``, or to stdout when it is ``None``."""
    text = json.dumps(payload.get("pact") or {}, indent=2, sort_keys=False) + "\n"
    if output is None:
        typer.echo(text, nl=False)
    else:
        output.write_text(text, encoding="utf-8")


def _report(ctx: typer.Context, payload: dict, *, to_stderr: bool) -> None:
    """Print the response (JSON mode) or its summary lines."""
    if json_mode_from_context(ctx):
        emit_json(payload)
        return
    for line in consumer_summary_lines(payload):
        typer.echo(line, err=to_stderr)


@app.command("export-consumer-contract")
def export_consumer_contract(
    ctx: typer.Context,
    project: str = typer.Option(..., "--project", "-p", help="The project the consumer consumes (slug or id)."),
    consumer: str = typer.Option(..., "--consumer", "-c", help="The consumer (slug or id)."),
    revision: Optional[int] = typer.Option(
        None, "--revision", min=1, help="A contract revision; defaults to the current one."
    ),
    provider: Optional[str] = typer.Option(
        None, "--provider", help="The provider pacticipant name; defaults to the project's bound pacticipant."
    ),
    output: Optional[Path] = typer.Option(
        None, "--output", "-o", dir_okay=False, writable=True, help="Write the Pact file here instead of stdout."
    ),
    fail_on_findings: bool = typer.Option(
        False, "--fail-on-findings", help="Exit 1 when any value was invented or anything was left out."
    ),
    broker_base_url: Optional[str] = BROKER_BASE_URL,
    broker_token: Optional[str] = BROKER_TOKEN,
) -> None:
    """Export a picker-declared consumer surface as a Pact v4 file (GET …/consumers/{c}/pact).

    The pact carries one interaction per declared operation and response status, only the declared
    fields, and the specification's examples as sample values. Prints the findings — every value
    that had to be invented (placeholder) and everything left out (omitted), with a reason. Without
    --output the Pact JSON goes to stdout and the summary to stderr. Exits 1 when the server refuses
    (a contract imported from a Pact file, or one that yields no interaction), or with
    --fail-on-findings when there are findings.
    """
    conn = connect(ctx, broker_base_url=broker_base_url, broker_token=broker_token)
    tenant_slug = conn.tenant(command="export-consumer-contract")
    payload = conn.client.get(
        consumer_pact_path(tenant_slug, project, consumer, revision=revision, provider=provider)
    ).json()

    if json_mode_from_context(ctx):
        if output is not None:
            _write_pact(payload, output)
        emit_json(payload)
    else:
        _write_pact(payload, output)
        _report(ctx, payload, to_stderr=output is None)
        if output is not None:
            typer.echo(f"  wrote {output}")
    raise typer.Exit(EXIT_ERROR if fail_on_findings and has_findings(payload) else EXIT_SUCCESS)


@app.command("export-postman")
def export_postman(
    ctx: typer.Context,
    provider: Optional[str] = typer.Option(
        None, "--provider", help="The provider pacticipant (handle, id or name); required for a stored pact."
    ),
    consumer: Optional[str] = typer.Option(
        None, "--consumer", help="The consumer pacticipant (handle, id or name); required for a stored pact."
    ),
    consumer_version: Optional[str] = typer.Option(
        None, "--consumer-version", help="The pact this consumer version published."
    ),
    tag: Optional[str] = typer.Option(None, "--tag", help="The latest pact of consumer versions with this tag."),
    branch: Optional[str] = typer.Option(None, "--branch", help="The latest pact of consumer versions on this branch."),
    pact_version: Optional[str] = typer.Option(
        None, "--pact-version", help="The pact with this content SHA (64 hex characters)."
    ),
    pact_file: Optional[Path] = typer.Option(
        None,
        "--pact-file",
        exists=True,
        dir_okay=False,
        readable=True,
        help="Export a local Pact file instead of a stored pact (nothing is published).",
    ),
    provider_base_url: Optional[str] = typer.Option(
        None, "--provider-base-url", help="The value of the {{baseUrl}} collection variable (http or https URL)."
    ),
    tests: bool = typer.Option(True, "--tests/--no-tests", help="Give each request a test script."),
    all_consumers: bool = typer.Option(
        False,
        "--all-consumers",
        help="Export the latest pact of every consumer of --provider (or the latest with --tag / on --branch), "
        "one folder per consumer.",
    ),
    state_setup: bool = typer.Option(
        False,
        "--state-setup",
        help="Give each request that needs provider states a pre-request script that sets them up "
        "through {{stateChangeUrl}}.",
    ),
    state_change_url: Optional[str] = typer.Option(
        None,
        "--state-change-url",
        help="The value of the {{stateChangeUrl}} variable (http or https URL); needs --state-setup.",
    ),
    output: Optional[Path] = typer.Option(
        None, "--output", "-o", dir_okay=False, writable=True, help="Write the collection here instead of stdout."
    ),
    fail_on_left_out: bool = typer.Option(
        False, "--fail-on-left-out", help="Exit 1 when any interaction was left out of the collection."
    ),
    broker_base_url: Optional[str] = BROKER_BASE_URL,
    broker_token: Optional[str] = BROKER_TOKEN,
) -> None:
    """Export a pact as a Postman Collection v2.1 (POST …/pact-postman-collections).

    One request per HTTP interaction against {{baseUrl}}, a saved example of the expected response
    and a test script checking it (status, headers, body by Pact's default rules). Name a stored
    pact with --provider and --consumer (the latest pact, or one of --consumer-version, --tag,
    --branch, --pact-version), every consumer's latest pact with --provider and --all-consumers, or
    send a local file with --pact-file. --state-setup adds a pre-request script per request that
    POSTs its provider states to {{stateChangeUrl}} (--state-change-url) first. Prints every notice — what was
    left out, not asserted or not applied, with a reason, and the provider states to set up.
    Without --output the collection goes to stdout and the summary to stderr. Exits 1 when the
    server refuses (no such pact, no HTTP interaction to export), or with --fail-on-left-out when an
    interaction was left out. For a collection from a specification, use apiome export postman.
    """
    document = None
    if pact_file is not None:
        try:
            document = json.loads(pact_file.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise CliError(f"{pact_file} is not a JSON Pact file: {exc}", exit_code=EXIT_ERROR) from exc
        if not isinstance(document, dict):
            raise CliError(f"{pact_file} is not a Pact file: the document must be a JSON object", exit_code=EXIT_ERROR)
    conn = connect(ctx, broker_base_url=broker_base_url, broker_token=broker_token)
    tenant_slug = conn.tenant(command="export-postman")
    response = conn.client.post_raw(
        postman_export_path(tenant_slug),
        json=build_export_body(
            provider=provider,
            consumer=consumer,
            consumer_version=consumer_version,
            tag=tag,
            branch=branch,
            pact_version=pact_version,
            pact=document,
            provider_base_url=provider_base_url,
            tests=tests,
            all_consumers=all_consumers,
            state_setup=state_setup,
            state_change_url=state_change_url,
        ),
    )
    if response.status_code >= 400:
        try:
            message = refusal_message(response.status_code, response.json())
        except ValueError:
            message = None
        if message is not None:
            raise CliError(message, exit_code=EXIT_ERROR)
        exit_on_api_error(response)
    payload = response.json()

    text = json.dumps(payload.get("collection") or {}, indent=2, ensure_ascii=False) + "\n"
    if output is not None:
        output.write_text(text, encoding="utf-8")
    if json_mode_from_context(ctx):
        emit_json(payload)
    else:
        if output is None:
            typer.echo(text, nl=False)
        for line in postman_summary_lines(payload):
            typer.echo(line, err=output is None)
        if output is not None:
            typer.echo(f"  wrote {output}")
    raise typer.Exit(EXIT_ERROR if fail_on_left_out and has_left_out(payload) else EXIT_SUCCESS)


@app.command("scaffold-provider-tests")
def scaffold_provider_tests(
    ctx: typer.Context,
    provider: str = typer.Option(..., "--provider", help="The provider pacticipant (handle, id or name)."),
    language: str = typer.Option(
        ...,
        "--language",
        "-l",
        click_type=click.Choice(SCAFFOLD_LANGUAGES),
        help="typescript (pact-js), java (pact-jvm, JUnit 5), go (pact-go v2) or python (pact-python 2).",
    ),
    output: Optional[Path] = typer.Option(
        None, "--output", "-o", dir_okay=False, writable=True, help="Write the test file here instead of stdout."
    ),
    fail_on_unregistered: bool = typer.Option(
        False, "--fail-on-unregistered", help="Exit 1 when a state the file handles is not registered in Apiome."
    ),
    broker_base_url: Optional[str] = BROKER_BASE_URL,
    broker_token: Optional[str] = BROKER_TOKEN,
) -> None:
    """Write a provider verification test from the provider's pacts (GET …/pact-provider-tests/{provider}).

    The file reads the broker from PACT_BROKER_BASE_URL and PACT_BROKER_TOKEN (no secret is
    written into it), selects pacts with the recommended selectors (main branch, deployed or
    released) with pending pacts on, and carries one state handler stub per provider state the
    pacts name, with the parameters they send. Prints the states, flags those not registered in
    Apiome and lists every notice. Without --output the file goes to stdout and the summary to
    stderr. Exits 1 when the server refuses (no such provider), or with --fail-on-unregistered.
    """
    conn = connect(ctx, broker_base_url=broker_base_url, broker_token=broker_token)
    tenant_slug = conn.tenant(command="scaffold-provider-tests")
    payload = conn.client.get(scaffold_path(tenant_slug, provider, language)).json()
    content = str(payload.get("content") or "")
    if output is not None:
        output.write_text(content, encoding="utf-8")
    if json_mode_from_context(ctx):
        emit_json(payload)
    else:
        if output is None:
            typer.echo(content, nl=False)
        for line in scaffold_summary_lines(payload):
            typer.echo(line, err=output is None)
        if output is not None:
            typer.echo(f"  wrote {output}")
    raise typer.Exit(EXIT_ERROR if fail_on_unregistered and has_unregistered(payload) else EXIT_SUCCESS)


@app.command("publish-consumer-contract")
def publish_consumer_contract(
    ctx: typer.Context,
    project: str = typer.Option(..., "--project", "-p", help="The project the consumer consumes (slug or id)."),
    consumer: str = typer.Option(..., "--consumer", "-c", help="The consumer (slug or id)."),
    consumer_app_version: str = typer.Option(
        ..., "--consumer-app-version", "-a", help="The consumer build's version (a commit SHA is best)."
    ),
    branch: Optional[str] = typer.Option(None, "--branch", help="The branch the build came from."),
    tag: Optional[list[str]] = typer.Option(None, "--tag", "-t", help="Tag the consumer version (repeatable)."),
    build_url: Optional[str] = typer.Option(None, "--build-url", help="http(s) URL of the CI build."),
    revision: Optional[int] = typer.Option(
        None, "--revision", min=1, help="A contract revision; defaults to the current one."
    ),
    provider: Optional[str] = typer.Option(
        None, "--provider", help="The provider pacticipant name; defaults to the project's bound pacticipant."
    ),
    output: Optional[Path] = typer.Option(
        None, "--output", "-o", dir_okay=False, writable=True, help="Also write the published Pact file here."
    ),
    fail_on_findings: bool = typer.Option(
        False, "--fail-on-findings", help="Exit 1 when any value was invented or anything was left out."
    ),
    broker_base_url: Optional[str] = BROKER_BASE_URL,
    broker_token: Optional[str] = BROKER_TOKEN,
) -> None:
    """Publish a picker-declared consumer surface to the Pact Broker (POST …/consumers/{c}/pact/publish).

    Generates the same Pact v4 file as export-consumer-contract and publishes it for the consumer
    version, as `pact-broker publish` would: branch, tags and build URL are recorded and the
    bi-directional comparisons run. Prints the findings and the broker's notices. Exits 1 when the
    server refuses (409 when that version already published a different pact), or with
    --fail-on-findings when there are findings.
    """
    body = build_consumer_publish_body(
        consumer_app_version=consumer_app_version,
        branch=branch,
        tags=tag,
        build_url=build_url,
        revision=revision,
        provider=provider,
    )
    conn = connect(ctx, broker_base_url=broker_base_url, broker_token=broker_token)
    tenant_slug = conn.tenant(command="publish-consumer-contract")
    payload = conn.client.post(consumer_pact_path(tenant_slug, project, consumer, publish=True), json=body).json()

    if output is not None:
        _write_pact(payload, output)
    _report(ctx, payload, to_stderr=False)
    raise typer.Exit(EXIT_ERROR if fail_on_findings and has_findings(payload) else EXIT_SUCCESS)


@app.command("publish-verification-results")
def publish_verification_results(
    ctx: typer.Context,
    report: Path = typer.Argument(
        ...,
        exists=True,
        dir_okay=False,
        readable=True,
        help="The report: pact_verifier_cli --json output, JUnit XML, or a Schemathesis, Newman or Dredd report.",
    ),
    provider: str = typer.Option(
        ..., "--provider", help="The provider's name in the broker."
    ),
    consumer: str = typer.Option(
        ..., "--consumer", help="The consumer's name in the broker."
    ),
    pact_version: str = typer.Option(
        ..., "--pact-version", help="The verified pact version's SHA-256."
    ),
    provider_app_version: str = typer.Option(
        ...,
        "--provider-app-version",
        "-a",
        help="The provider build's version (a commit SHA is best).",
    ),
    branch: Optional[str] = typer.Option(
        None, "--branch", help="The branch the provider build came from."
    ),
    tag: Optional[list[str]] = typer.Option(
        None, "--tag", "-t", help="Tag the provider version (repeatable)."
    ),
    build_url: Optional[str] = typer.Option(
        None, "--build-url", help="http(s) URL of the CI build."
    ),
    report_format: str = typer.Option(
        "auto",
        "--format",
        help=f"The report's format ({', '.join(REPORT_FORMATS)}); auto reads the file name, then the body.",
    ),
    content_type: Optional[str] = typer.Option(
        None,
        "--content-type",
        help="The report's media type; inferred from .json / .xml / .ndjson.",
    ),
    verifier: Optional[str] = typer.Option(
        None, "--verifier", help="The tool that wrote the report."
    ),
    verifier_version: Optional[str] = typer.Option(
        None, "--verifier-version", help="That tool's version."
    ),
    fail_on_failure: bool = typer.Option(
        False,
        "--fail-on-failure",
        help="Exit 1 when the published result is a failure.",
    ),
    broker_base_url: Optional[str] = BROKER_BASE_URL,
    broker_token: Optional[str] = BROKER_TOKEN,
) -> None:
    """Publish a verification report produced elsewhere (POST …/external-verification-results).

    Reads pact_verifier_cli --json output, JUnit XML, or a Schemathesis (NDJSON or JUnit), Newman
    (JSON or JUnit) or Dredd (xunit) report on the server, stores it as a verification
    result of the pact version and prints the verdict and every note about what could not be used.
    Exits 1 when the server refuses (a malformed or empty report, an unknown pact version), or
    with --fail-on-failure when the result is a failure.
    """
    if report_format not in REPORT_FORMATS:
        raise typer.BadParameter(
            f"must be one of {', '.join(REPORT_FORMATS)}", param_hint="--format"
        )
    conn = connect(ctx, broker_base_url=broker_base_url, broker_token=broker_token)
    tenant_slug = conn.tenant(command="publish-verification-results")
    path = external_results_path(
        tenant_slug,
        provider,
        consumer,
        pact_version,
        provider_app_version=provider_app_version,
        build_url=build_url,
        branch=branch,
        tags=tag,
        report_format=report_format,
        verifier=verifier,
        verifier_version=verifier_version,
    )
    response = conn.client.post(
        path,
        content=report.read_bytes(),
        headers={"Content-Type": report_content_type(report, content_type)},
    )
    payload = response.json()

    if json_mode_from_context(ctx):
        emit_json(payload)
    else:
        for line in verification_summary_lines(payload):
            typer.echo(line)
    raise typer.Exit(
        EXIT_ERROR if fail_on_failure and not payload.get("success") else EXIT_SUCCESS
    )


for _name, _command in pact_broker.COMMANDS:
    app.command(_name)(_command)

# PFX-9.4 (#7322): wrap a test command against the hosted mock and turn its calls into a pact.
app.command("record")(pact_record.record)

# PFX-9.7 (#7325): serve a provider's pacts as a hosted mock.
app.command("stub")(pact_stub.stub)

# `apiome pact retention show|set|preview` — the Pacts clean-up rules (PFX-8.14, #7311).
app.add_typer(pact_retention.app, name="retention")

# `apiome pact capture-settings show|set` — who may record mock calls without an API key (RMK-6, #7730).
app.add_typer(pact_capture_settings.app, name="capture-settings")

# PFX-8.20 (#7317): the guided set-up as one re-runnable command.
app.command("setup")(pact_setup.setup)
