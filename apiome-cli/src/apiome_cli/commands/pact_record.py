"""``apiome pact record`` — PFX-9.4 (#7322): a pact from a test run against the hosted mock.

::

    apiome pact record --mock billing-api/2.7.0 --consumer "Orders UI" \\
      [--consumer-app-version 3.4.0] [--matching type] [--fields all] [--publish] -- npm test

1. **Start.** Finds the mocked version and its hosted mock (refused, with how to turn it on, when
   the mock is off). An earlier capture of the same consumer version is deleted so the pact holds
   this run's calls only (``--append`` keeps it).
2. **Run.** Runs the command with ``APIOME_MOCK_URL`` (the mock's address),
   ``APIOME_MOCK_CAPTURE_HEADER`` (``X-Mock-Capture``) and ``APIOME_MOCK_CAPTURE``
   (``<consumer>@<version>``) added to its environment. The mock records a tagged call only with an
   API key of the workspace in ``X-Api-Key``, or from an allow-listed address (RMK-6, #7730).
   ``--capture-url`` also adds ``APIOME_MOCK_CAPTURE_URL``, a private capture URL for clients that
   cannot add a header or a key.
3. **Stop.** Waits until the mock has written the calls (the count stops changing), and revokes
   the capture URL.
4. **Generate.** ``POST …/pact-broker/pacts/generate`` (PFX-9.2) turns the session into a pact,
   written to ``--pact-dir`` (``pacts/<consumer>-<provider>.json``). ``--fields read`` (PFX-9.8)
   expects only the response fields the tests reported reading — wrap ``fetch`` with the SDK's
   ``fieldUsage`` hook (``recordFieldUsage({mockUrl: $APIOME_MOCK_CAPTURE_URL})``, with ``--capture-url``);
   without a report the generation is refused with the reason.
5. **Publish** (``--publish``): ``POST …/pact-broker/pacts/record`` (PFX-9.6) hands the pact, the
   command's result, the branch, tags and build URL to the mock's standing recording policy, which
   publishes it (by default only when the command passed), holds it for review when it got looser
   and the policy says so, or skips it — always with the reason.

The exit code is the command's when it failed; otherwise ``1`` when any step did not happen
(nothing recorded, nothing to put in a pact, the generation or the publish refused) and ``0`` when
everything worked — a pact held for review or skipped by the policy is reported, not a failure.
Every call that does not reach the pact is reported with its reason.

The version defaults to the commit (CI variables, then ``git rev-parse HEAD``) and the branch to the
CI branch or git's, like ``apiome pact publish --auto-detect-version-properties``. The server
enforces tenant isolation and the ``pacts`` permissions: reading captures and generating need
``pacts:view`` (and ``versions:view``), starting clean ``pacts:delete``, ``--capture-url``
``pacts:create`` and ``pacts:edit``, and ``--publish`` ``pacts:create`` (a ``pact:publish`` key may call it).
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Mapping, Optional
from urllib.parse import quote, urlencode

import click
import httpx
import typer

from apiome_cli.client.errors import CliError, format_api_error
from apiome_cli.client.list_response import fetch_envelope
from apiome_cli.client.mock_settings import fetch_version_record
from apiome_cli.client.pact_broker_connection import BrokerConnection, connect
from apiome_cli.client.pact_broker_requests import detect_version_properties
from apiome_cli.client.project_version_resolve import (
    resolve_project_uuid,
    resolve_version_uuid,
)
from apiome_cli.commands.pact_broker import (
    BROKER_BASE_URL,
    BROKER_TOKEN,
    OUTPUT,
    _format,
)
from apiome_cli.exit_codes import EXIT_ERROR
from apiome_cli.output import emit_json
from apiome_cli.pact_broker_output import publish_lines
from apiome_cli.pact_record import (
    DEFAULT_SETTLE_SECONDS,
    EXIT_INTERRUPTED,
    EXIT_NOT_FOUND,
    FIELDS,
    MATCHING,
    MockRef,
    MockTarget,
    RecordOutcome,
    child_environment,
    detect_commit,
    exit_code_of,
    find_session,
    mock_target,
    name_problem,
    pact_file_name,
    parse_mock_ref,
    report_lines,
    settled,
)

#: Seconds between two reads of the capture while waiting for it to settle (tests set it to 0).
#: Longer than the mock's flush interval (2 s), so two equal reads always span a flush and calls
#: still queued in the mock are never mistaken for a settled capture.
POLL_SECONDS = 2.5

#: Days a ``--capture-url`` link lasts; it is revoked when the run ends.
CAPTURE_URL_DAYS = 1
#: Page size for the mock's capture sessions: the server's maximum.
SESSIONS_PAGE_LIMIT = 200

#: The process's standard error, where the wrapped command's stdout goes when stdout carries a report.
STDERR_FD = 2

#: Sleep, replaced in tests.
_sleep = time.sleep


def _run_child(argv: list[str], env: Mapping[str, str], stdout: Any) -> int:
    """Run the wrapped command to completion, sharing this terminal's stdin and stderr (tests replace it).

    Args:
        argv: The command and its arguments (never run through a shell).
        env: Its environment.
        stdout: Where its standard output goes: ``None`` for the CLI's own stdout, or a file
            descriptor (:data:`STDERR_FD`).

    Returns:
        Its return code (negative for a signal).

    Raises:
        FileNotFoundError / PermissionError: when it cannot be started.
    """
    return subprocess.run(argv, env=dict(env), stdout=stdout, check=False).returncode


class PassthroughExit(click.exceptions.Exit):
    """Exit with the wrapped command's own code: ``PactBrokerGroup`` leaves it as it is (even 2)."""


def _refuse(message: str) -> CliError:
    """A refusal before the command runs (exit 1)."""
    return CliError(f"apiome pact record: {message}", exit_code=EXIT_ERROR)


def _sessions_path(conn: BrokerConnection, target: MockTarget, consumer: str) -> str:
    """``GET …/pact-captures/sessions`` filtered to this mock and consumer."""
    query = urlencode(
        {
            "project": target.project_slug,
            "version": target.version_label,
            "consumer": consumer,
            "limit": SESSIONS_PAGE_LIMIT,
        }
    )
    return conn.api_path(f"/pact-captures/sessions?{query}", command="record")


def _read_session(
    conn: BrokerConnection, target: MockTarget, consumer: str, version: str
) -> Optional[dict[str, Any]]:
    """The capture session of this consumer version, or ``None``.

    Raises:
        CliError: when the server refuses the read (no ``pacts:view``, …).
    """

    def read(path: str) -> httpx.Response:
        response = conn.client.get_raw(path)
        if response.status_code >= 400:
            raise _refuse(
                f"could not read the capture sessions: {format_api_error(response)}"
            )
        return response

    body = fetch_envelope(read, _sessions_path(conn, target, consumer), "sessions") or {}
    found = find_session(body.get("sessions") or [], version)
    return dict(found) if found is not None else None


def _resolve_mock(conn: BrokerConnection, ref: MockRef) -> MockTarget:
    """The hosted mock of ``--mock``: its address, and the project and version a session names."""
    tenant = conn.tenant(command="record")
    project_id = resolve_project_uuid(conn.client, tenant, ref.project)
    version_id = resolve_version_uuid(
        conn.client, tenant_slug=tenant, project_id=project_id, version_ref=ref.version
    )
    try:
        return mock_target(
            fetch_version_record(conn.client, tenant, project_id, version_id), ref
        )
    except ValueError as exc:
        raise _refuse(str(exc)) from exc


def _start_clean(
    conn: BrokerConnection, target: MockTarget, consumer: str, version: str
) -> int:
    """Delete an earlier capture of this consumer version, so the pact holds this run's calls only.

    Returns:
        The number of calls deleted (``0`` when there was no earlier capture).

    Raises:
        CliError: when the delete is refused, with what to do instead.
    """
    earlier = _read_session(conn, target, consumer, version)
    if earlier is None:
        return 0
    response = conn.client.delete_raw(
        conn.api_path(
            f"/pact-captures/sessions/{quote(str(earlier['id']), safe='')}",
            command="record",
        )
    )
    if response.status_code == 404:
        return 0
    if response.status_code >= 400:
        raise _refuse(
            f"{consumer}@{version} already has {earlier.get('call_count', 0)} recorded calls and they could not be "
            f"deleted ({format_api_error(response)}). Starting clean needs pacts:delete; record a new consumer "
            "version, or pass --append to add this run's calls to them"
        )
    return int(earlier.get("call_count") or 0)


def _open_capture_url(
    conn: BrokerConnection, target: MockTarget, consumer: str, version: str
) -> dict[str, Any]:
    """Create a private capture URL for this run (``POST …/pact-captures/links``).

    Raises:
        CliError: when the server refuses it.
    """
    response = conn.client.post_raw(
        conn.api_path("/pact-captures/links", command="record"),
        json={
            "project": target.project_slug,
            "version": target.version_label,
            "consumer": consumer,
            "consumer_version": version,
            "expires_in_days": CAPTURE_URL_DAYS,
        },
    )
    if response.status_code >= 400:
        raise _refuse(
            f"could not create a capture URL (needs pacts:create): {format_api_error(response)}"
        )
    return dict(response.json())


def _wait_for_capture(
    conn: BrokerConnection,
    target: MockTarget,
    consumer: str,
    version: str,
    timeout: float,
) -> Optional[dict[str, Any]]:
    """Wait until the mock has written the run's calls: two reads in a row show the same count.

    Returns:
        The session, or ``None`` when no call was recorded before ``timeout``.

    Raises:
        CliError: when the server refuses a read (the reason, not "no call was recorded").
    """
    deadline = time.monotonic() + max(0.0, timeout)
    previous: Optional[int] = None
    while True:
        session = _read_session(conn, target, consumer, version)
        current = int(session["call_count"]) if session is not None else None
        if settled(previous, current) or time.monotonic() >= deadline:
            return session
        previous = current
        _sleep(POLL_SECONDS)


def _generate(
    conn: BrokerConnection,
    outcome: RecordOutcome,
    session_id: str,
    *,
    matching: str,
    provider: Optional[str],
    fields: str = "all",
) -> Optional[dict[str, Any]]:
    """``POST …/pacts/generate``; records a problem and returns ``None`` when it is refused."""
    body: dict[str, Any] = {"session": session_id, "matching": matching}
    if fields != "all":
        body["fields"] = fields
    if provider:
        body["provider"] = provider
    response = conn.client.post_raw(conn.broker_path("/pacts/generate"), json=body)
    if response.status_code >= 400:
        outcome.problems.append(
            f"the pact could not be generated: {format_api_error(response)}"
        )
        return None
    return dict(response.json())


def _publish(
    conn: BrokerConnection,
    outcome: RecordOutcome,
    pact: dict[str, Any],
    *,
    session_id: str,
    tags: Optional[list[str]],
    build_url: Optional[str],
) -> None:
    """Hand the pact to the mock's recording policy (``POST …/pacts/record``, PFX-9.6).

    The server publishes it, holds it for review or skips it, and says why; a refusal (an invalid
    pact, a conflicting pact for this version, no ``pacts:create``) is recorded as a problem.
    """
    exit_code = outcome.command_exit_code or 0
    body: dict[str, Any] = {
        "session": session_id,
        "pact": pact,
        "tests_passed": exit_code == 0,
        "test_exit_code": exit_code,
        "tags": list(tags or []),
    }
    if outcome.branch:
        body["branch"] = outcome.branch
    if build_url:
        body["build_url"] = build_url
    response = conn.client.post_raw(conn.broker_path("/pacts/record"), json=body)
    if response.status_code >= 400:
        outcome.problems.append(
            f"the pact was not published: {format_api_error(response)}"
        )
        return
    answer = dict(response.json())
    outcome.recording = answer
    if answer.get("publish"):
        outcome.publish_responses.append(answer["publish"])
    outcome.published = answer.get("outcome") == "published"


def record(
    ctx: typer.Context,
    command: Optional[list[str]] = typer.Argument(
        None,
        help="The test command, after --: e.g. -- npm test. It runs as given, not through a shell.",
    ),
    mock: str = typer.Option(
        ...,
        "--mock",
        help="The mocked API, <project>/<version> (slug or id, version label).",
    ),
    consumer: str = typer.Option(
        ..., "--consumer", "-c", help="The consumer's name, as its pacts name it."
    ),
    consumer_app_version: Optional[str] = typer.Option(
        None,
        "--consumer-app-version",
        "-a",
        help="The consumer build's version. Default: the commit (CI variables, then git rev-parse HEAD).",
    ),
    branch: Optional[str] = typer.Option(
        None,
        "--branch",
        help="The branch the build came from. Default: the CI branch, then git's.",
    ),
    tag: Optional[list[str]] = typer.Option(
        None,
        "--tag",
        "-t",
        help="Tag the consumer version when publishing (repeatable).",
    ),
    build_url: Optional[str] = typer.Option(
        None, "--build-url", help="http(s) URL of the CI build. Default: the CI's."
    ),
    provider: Optional[str] = typer.Option(
        None,
        "--provider",
        help="The provider's name. Default: the pacticipant bound to the mocked project.",
    ),
    matching: str = typer.Option(
        "type",
        "--matching",
        click_type=click.Choice(MATCHING),
        help="exact: the recorded values; type: any value of the same type; spec: type plus the spec's formats.",
    ),
    fields: str = typer.Option(
        "all",
        "--fields",
        click_type=click.Choice(FIELDS),
        help=(
            "all: every response field the mock returned; read: only the fields the tests reported reading "
            "(the SDK's fieldUsage hook or the mock's browser recorder)."
        ),
    ),
    publish: bool = typer.Option(
        False,
        "--publish",
        help=(
            "Publish the pact through the mock's recording policy: by default only when the command passed, "
            "and a pact that got looser is published with its owners told, or held for review."
        ),
    ),
    pact_dir: Path = typer.Option(
        Path("pacts"),
        "--pact-dir",
        file_okay=False,
        help="Where to write <consumer>-<provider>.json.",
    ),
    append: bool = typer.Option(
        False,
        "--append",
        help="Keep calls an earlier run recorded for this consumer version (default: start clean).",
    ),
    capture_url: bool = typer.Option(
        False,
        "--capture-url",
        help="Also export APIOME_MOCK_CAPTURE_URL, a private capture URL for clients that cannot add a header or an API key.",
    ),
    settle_timeout: float = typer.Option(
        DEFAULT_SETTLE_SECONDS,
        "--settle-timeout",
        min=0,
        help="Seconds to wait, after the command, for the mock to write the calls.",
    ),
    output: str = OUTPUT,
    broker_base_url: Optional[str] = BROKER_BASE_URL,
    broker_token: Optional[str] = BROKER_TOKEN,
) -> None:
    """Record a pact from a test run against the hosted mock: start a capture, run, stop, generate, publish.

    Runs the command after -- with APIOME_MOCK_URL, APIOME_MOCK_CAPTURE_HEADER (X-Mock-Capture) and
    APIOME_MOCK_CAPTURE (<consumer>@<version>) in its environment; point the tests at the mock and send
    the header together with an API key of the workspace in X-Api-Key, or use --capture-url, which needs
    neither. Then turns the calls into a pact (pacts/<consumer>-<provider>.json) and, with --publish,
    hands it to the mock's recording policy, which publishes it, holds it for review or skips it. Exits with
    the command's code when it failed, 1 when nothing was recorded or the generation or publish was refused,
    else 0.
    """
    fmt = _format(ctx, output)
    argv = list(command or [])
    if not argv:
        raise typer.BadParameter(
            "give the test command after --, such as -- npm test", param_hint="COMMAND"
        )
    try:
        ref = parse_mock_ref(mock)
    except ValueError as exc:
        raise typer.BadParameter(str(exc), param_hint="--mock") from exc
    detected = detect_version_properties(os.environ)
    version = (
        consumer_app_version
        if consumer_app_version is not None
        else detect_commit(os.environ)
    )
    if version is None:
        raise typer.BadParameter(
            "no commit could be found from the CI environment or git; give the consumer version",
            param_hint="--consumer-app-version",
        )
    for value, label, hint in (
        (consumer, "consumer", "--consumer"),
        (version, "version", "--consumer-app-version"),
    ):
        problem = name_problem(value, label)
        if problem:
            raise typer.BadParameter(problem, param_hint=hint)
    branch = branch or detected.branch
    build_url = build_url or detected.build_url

    conn = connect(ctx, broker_base_url=broker_base_url, broker_token=broker_token)
    target = _resolve_mock(conn, ref)
    outcome = RecordOutcome(
        mock=target,
        consumer=consumer,
        consumer_version=version,
        branch=branch,
        command=argv,
    )
    if target.private:
        outcome.notes.append(
            "the mock is private: the tests must also send an API key that may read it"
        )
    if not append:
        outcome.cleared = _start_clean(conn, target, consumer, version)
    link = _open_capture_url(conn, target, consumer, version) if capture_url else None

    # The wrapped command's own output stays off stdout when stdout carries a report.
    child_stdout = STDERR_FD if fmt in ("json", "markdown") else None
    env = child_environment(
        os.environ,
        target,
        consumer=consumer,
        version=version,
        capture_url=link.get("url") if link else None,
    )
    typer.echo(
        f"apiome pact record: running {' '.join(argv)} against {target.base_url} as {consumer}@{version}",
        err=True,
    )
    interrupted = False
    try:
        outcome.command_exit_code = exit_code_of(_run_child(argv, env, child_stdout))
    except (FileNotFoundError, PermissionError) as exc:
        outcome.command_exit_code = EXIT_NOT_FOUND
        outcome.problems.append(f"the command could not be started: {exc}")
    except KeyboardInterrupt:
        interrupted = True
        outcome.command_exit_code = EXIT_INTERRUPTED
        outcome.problems.append("interrupted: no pact was generated")

    if link is not None:
        revoked = conn.client.delete_raw(
            conn.api_path(
                f"/pact-captures/links/{quote(str(link.get('id')), safe='')}",
                command="record",
            )
        )
        if revoked.status_code >= 400:
            outcome.notes.append(
                f"the capture URL {link.get('token_prefix')}… could not be revoked ({format_api_error(revoked)}); "
                f"it expires in {CAPTURE_URL_DAYS} day — revoke it on Generate a pact from a mock"
            )

    if not interrupted and outcome.command_exit_code != EXIT_NOT_FOUND:
        _finish(
            conn,
            outcome,
            matching=matching,
            fields=fields,
            provider=provider,
            pact_dir=pact_dir,
            publish=publish,
            tags=tag,
            build_url=build_url,
            settle_timeout=settle_timeout,
        )

    if fmt == "json":
        emit_json(outcome.as_json())
    else:
        rendered = (
            publish_lines(outcome.publish_responses, fmt)
            if outcome.publish_responses
            else []
        )
        for line in report_lines(outcome, fmt, publish_lines=rendered):
            typer.echo(line)
    code = outcome.exit_code()
    if code:
        raise PassthroughExit(code)


def _finish(
    conn: BrokerConnection,
    outcome: RecordOutcome,
    *,
    matching: str,
    fields: str,
    provider: Optional[str],
    pact_dir: Path,
    publish: bool,
    tags: Optional[list[str]],
    build_url: Optional[str],
    settle_timeout: float,
) -> None:
    """Stop, generate, write and publish — each step recorded on ``outcome``.

    Nothing here exits the process: a refusal or a lost connection becomes a problem on
    ``outcome``, so the wrapped command's exit code still decides the run's.
    """
    try:
        _finish_steps(
            conn,
            outcome,
            matching=matching,
            fields=fields,
            provider=provider,
            pact_dir=pact_dir,
            publish=publish,
            tags=tags,
            build_url=build_url,
            settle_timeout=settle_timeout,
        )
    except CliError as exc:
        outcome.problems.append(exc.message.removeprefix("apiome pact record: "))
    except click.exceptions.Exit:
        # The HTTP client already printed why (a lost connection); the report still follows.
        outcome.problems.append(
            "the server could not be reached; see the message above"
        )


def _finish_steps(
    conn: BrokerConnection,
    outcome: RecordOutcome,
    *,
    matching: str,
    fields: str,
    provider: Optional[str],
    pact_dir: Path,
    publish: bool,
    tags: Optional[list[str]],
    build_url: Optional[str],
    settle_timeout: float,
) -> None:
    """The steps of :func:`_finish`, which may raise."""
    session = _wait_for_capture(
        conn, outcome.mock, outcome.consumer, outcome.consumer_version, settle_timeout
    )
    outcome.session = session
    if session is None or not session.get("call_count"):
        outcome.problems.append(
            f"no call was recorded for {outcome.consumer}@{outcome.consumer_version}: point the tests at "
            "$APIOME_MOCK_URL and send the header $APIOME_MOCK_CAPTURE_HEADER: $APIOME_MOCK_CAPTURE on every request, "
            "with an API key of the workspace in X-Api-Key (or use --capture-url, which needs neither); the mock "
            "answers X-Mock-Capture: refused when a call may not be recorded"
        )
        return
    answer = _generate(
        conn, outcome, str(session["id"]), matching=matching, provider=provider, fields=fields
    )
    if answer is None:
        return
    report = answer.get("report") or {}
    outcome.report = report
    pact = answer.get("pact")
    if not pact:
        outcome.problems.append(
            f"nothing to put in a pact: {report.get('empty_reason') or 'no call could become an interaction'}"
        )
        return
    content = (json.dumps(pact, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    pact_consumer = str((pact.get("consumer") or {}).get("name") or outcome.consumer)
    pact_provider = str(
        (pact.get("provider") or {}).get("name") or report.get("provider") or "provider"
    )
    path = pact_dir / pact_file_name(pact_consumer, pact_provider)
    try:
        pact_dir.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    except OSError as exc:
        outcome.problems.append(f"the pact could not be written to {path}: {exc}")
        return
    outcome.pact_file = path
    if not publish:
        return
    if report.get("publish_problem"):
        outcome.problems.append(
            f"the pact was not published: {report['publish_problem']}"
        )
        return
    # The mock's policy decides, the command's result included (it may publish "always").
    _publish(
        conn,
        outcome,
        dict(pact),
        session_id=str(session["id"]),
        tags=tags,
        build_url=build_url,
    )
