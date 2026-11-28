"""Pure rules for ``apiome pact record`` — PFX-9.4 (#7322).

``apiome pact record --mock <project>/<version> --consumer … -- <command>`` wraps a test command:
it starts a capture against the hosted mock, runs the command with the mock's address and the
``X-Mock-Capture`` header in its environment, waits for the mock to store the calls, then turns
the capture session into a pact (PFX-9.2's generation route) and optionally publishes it.

This module holds everything that needs no network and no child process, so each rule is tested
on its own: reading ``--mock``, checking the consumer and version the way the mock does, finding
the commit to default the version to, the child's environment, when a capture has settled, the
pact file name, the exit code, and the report in table, markdown and JSON form. The command
itself is :mod:`apiome_cli.commands.pact_record`.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence
from urllib.parse import unquote, urlparse

#: The request header the hosted mock records a call for (PFX-9.1).
CAPTURE_HEADER = "X-Mock-Capture"

#: Environment variables the wrapped command receives.
ENV_MOCK_URL = "APIOME_MOCK_URL"
ENV_CAPTURE_HEADER = "APIOME_MOCK_CAPTURE_HEADER"
ENV_CAPTURE_VALUE = "APIOME_MOCK_CAPTURE"
ENV_CAPTURE_URL = "APIOME_MOCK_CAPTURE_URL"

#: ``--matching`` values the generation route accepts.
MATCHING = ("exact", "type", "spec")

#: ``--fields`` values the generation route accepts (``read`` needs field-usage reports, PFX-9.8).
FIELDS = ("all", "read")

#: The longest consumer name or version the mock records (``pact_capture.MAX_NAME_CHARS``).
MAX_NAME_CHARS = 200

#: Seconds to wait, after the command, for the mock to write its calls (it flushes every 2 s).
DEFAULT_SETTLE_SECONDS = 15.0

#: Exit code when the wrapped command cannot be started (as a shell reports it).
EXIT_NOT_FOUND = 127

#: Exit code when the run is interrupted with Ctrl-C (128 + SIGINT).
EXIT_INTERRUPTED = 130

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")

#: CI variables holding the commit a build runs on, most specific first.
_COMMIT_VARIABLES = (
    "GITHUB_SHA",  # GitHub Actions (the merge commit on a pull request; the action passes the head)
    "CI_COMMIT_SHA",  # GitLab
    "BITBUCKET_COMMIT",
    "BUILDKITE_COMMIT",
    "CIRCLE_SHA1",
    "TRAVIS_COMMIT",
    "BUILD_SOURCEVERSION",  # Azure DevOps
    "GIT_COMMIT",  # Jenkins
)

#: Why the mock did not store a call, by the reason the capture session counts.
REFUSED_REASONS = {
    "session-full": "the session already held the most calls one session stores (5,000)",
    "credential-residual": "a credential was still in the call after redaction, so it was not stored",
}


@dataclass(frozen=True)
class MockRef:
    """The mocked API ``--mock`` names.

    Attributes:
        project: The project (slug or id), as given.
        version: The version (label or id), as given.
    """

    project: str
    version: str


def parse_mock_ref(value: str) -> MockRef:
    """Read ``--mock <project>/<version>``.

    Args:
        value: The flag's value, e.g. ``billing-api/2.7.0``.

    Returns:
        The project and version.

    Raises:
        ValueError: when the value is not ``<project>/<version>`` with both parts present.
    """
    text = (value or "").strip()
    project, sep, version = text.partition("/")
    if not sep or not project.strip() or not version.strip() or "/" in version:
        raise ValueError(
            f"give the mocked API as <project>/<version>, such as billing-api/2.7.0 (got: {value!r})"
        )
    return MockRef(project=project.strip(), version=version.strip())


def name_problem(value: str, label: str) -> Optional[str]:
    """Why ``value`` cannot be recorded as the consumer or its version, or ``None``.

    The same rules as the mock's (``pact_capture.name_problem``), plus one: the mock splits
    ``X-Mock-Capture`` on its **last** ``@``, so a version with an ``@`` would be read wrongly.

    Args:
        value: The candidate.
        label: ``consumer`` or ``version``, named in the reason.

    Returns:
        The reason, or ``None`` when the value is fine.
    """
    if not value or not value.strip():
        return f"the {label} is empty"
    if value != value.strip():
        return f"the {label} has leading or trailing spaces"
    if len(value) > MAX_NAME_CHARS:
        return f"the {label} is longer than {MAX_NAME_CHARS} characters"
    if _CONTROL_CHARS.search(value):
        return f"the {label} contains a control character"
    if label == "version" and "@" in value:
        return "the version contains '@', and the mock splits the X-Mock-Capture header on its last '@'"
    return None


def capture_value(consumer: str, version: str) -> str:
    """The ``X-Mock-Capture`` value: ``<consumer>@<version>``."""
    return f"{consumer}@{version}"


def _git_commit() -> Optional[str]:
    """The checked-out commit from ``git``, or ``None`` (no git, no repository)."""
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    sha = completed.stdout.strip()
    return sha if completed.returncode == 0 and sha else None


def detect_commit(
    environ: Mapping[str, str],
    *,
    git_commit: Optional[Callable[[], Optional[str]]] = None,
) -> Optional[str]:
    """The commit to use as the consumer version when ``--consumer-app-version`` is not given.

    Args:
        environ: The environment (CI variables are read first).
        git_commit: Reads the commit from git when no CI variable names one; default
            ``git rev-parse HEAD`` (tests replace it).

    Returns:
        The commit SHA, or ``None`` when none could be found.
    """
    found = next(
        (
            environ[name].strip()
            for name in _COMMIT_VARIABLES
            if environ.get(name, "").strip()
        ),
        None,
    )
    return found or (git_commit or _git_commit)()


@dataclass(frozen=True)
class MockTarget:
    """The hosted mock being recorded against.

    Attributes:
        base_url: Where the mock answers, ``https://mock…/{tenant}/{project}/{version}``.
        project_slug: The project segment of that URL (what a capture session names).
        version_label: The version segment of that URL.
        private: Whether the mock needs an API key on every call.
    """

    base_url: str
    project_slug: str
    version_label: str
    private: bool = False


def mock_target(record: Mapping[str, Any], ref: MockRef) -> MockTarget:
    """The mock of a version record (``GET /v1/versions/…``).

    Args:
        record: The ``VersionSchema`` payload.
        ref: What ``--mock`` named, for the message.

    Returns:
        The mock.

    Raises:
        ValueError: when the mock is off for the version (with how to turn it on), or its address
            has no project and version segments.
    """
    base_url = str(record.get("mockBaseUrl") or "").strip()
    if not record.get("mockEnabled") or not base_url:
        raise ValueError(
            f"the hosted mock is off for {ref.project} {ref.version}: turn it on to record against it "
            f"(apiome mock enable {ref.project} {ref.version}, or the mock switch on the version's page)"
        )
    segments = [unquote(part) for part in urlparse(base_url).path.split("/") if part]
    if len(segments) < 2:
        raise ValueError(f"the mock address {base_url} names no project and version")
    return MockTarget(
        base_url=base_url.rstrip("/"),
        project_slug=segments[-2],
        version_label=segments[-1],
        private=bool(record.get("mockPrivate")),
    )


def child_environment(
    environ: Mapping[str, str],
    target: MockTarget,
    *,
    consumer: str,
    version: str,
    capture_url: Optional[str] = None,
) -> dict[str, str]:
    """The wrapped command's environment: the caller's, plus where the mock is and how to tag calls.

    Args:
        environ: The CLI's environment.
        target: The mock.
        consumer: The consumer.
        version: The consumer version.
        capture_url: A private capture URL, when ``--capture-url`` made one.

    Returns:
        A new mapping; ``environ`` is not changed.
    """
    env = dict(environ)
    env[ENV_MOCK_URL] = target.base_url
    env[ENV_CAPTURE_HEADER] = CAPTURE_HEADER
    env[ENV_CAPTURE_VALUE] = capture_value(consumer, version)
    if capture_url:
        env[ENV_CAPTURE_URL] = capture_url
    else:
        env.pop(ENV_CAPTURE_URL, None)
    return env


def find_session(
    sessions: Sequence[Mapping[str, Any]], consumer_version: str
) -> Optional[Mapping[str, Any]]:
    """The capture session for one consumer version among a listing filtered by mock and consumer.

    Args:
        sessions: ``GET …/pact-captures/sessions?project=&version=&consumer=`` rows.
        consumer_version: The version being recorded.

    Returns:
        The session, or ``None``.
    """
    return next(
        (row for row in sessions if row.get("consumer_version") == consumer_version),
        None,
    )


def settled(previous: Optional[int], current: Optional[int]) -> bool:
    """Whether the capture has stopped growing: two reads in a row show the same calls.

    Args:
        previous: The call count read before (``None`` when no session was seen yet).
        current: The call count now (``None`` when there is no session yet).

    Returns:
        ``True`` once a session exists and its count did not change between the two reads.
    """
    return current is not None and previous == current


def exit_code_of(returncode: int) -> int:
    """The process exit code for a child's ``returncode`` (a signal ``-N`` becomes ``128 + N``)."""
    return 128 - returncode if returncode < 0 else returncode


_FILE_NAME_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


def pact_file_name(consumer: str, provider: str) -> str:
    """``<consumer>-<provider>.json``, as Pact's own libraries name a pact file.

    Args:
        consumer: The consumer's name.
        provider: The provider's name.

    Returns:
        A file name with anything but letters, digits, ``.``, ``_`` and ``-`` turned into ``-``.
    """

    def part(name: str) -> str:
        return _FILE_NAME_UNSAFE.sub("-", name.strip()).strip("-.") or "pacticipant"

    return f"{part(consumer)}-{part(provider)}.json"


def refused_lines(session: Mapping[str, Any]) -> list[str]:
    """One line per kind of call the mock did not store, with the count and why.

    Args:
        session: A capture session (``refused`` maps reason → count).

    Returns:
        The lines; empty when every call was stored.
    """
    refused = session.get("refused") or {}
    lines = []
    for reason, count in sorted(refused.items()):
        if not count:
            continue
        why = REFUSED_REASONS.get(reason, f"refused by the mock ({reason})")
        lines.append(f"{count} call{'s' if count != 1 else ''} not recorded: {why}")
    return lines


@dataclass
class RecordOutcome:
    """Everything one run did, for the report and the exit code.

    Attributes:
        mock: The mock recorded against.
        consumer: The consumer.
        consumer_version: Its version.
        branch: Its branch, when known.
        command: The wrapped command's words.
        command_exit_code: Its exit code (``None`` when it never ran).
        cleared: Calls deleted from an earlier capture of the same version before the run.
        session: The capture session after the run, or ``None`` when no call was recorded.
        report: The generation report, or ``None`` when nothing was generated.
        pact_file: Where the pact was written, or ``None``.
        published: Whether the pact was published.
        publish_responses: The broker's publish answers.
        recording: The recording policy's answer (``POST …/pacts/record``, PFX-9.6): ``outcome``
            (published / held / skipped), ``reason``, ``held``, …; ``None`` without ``--publish``.
        problems: Why something did not happen, in order (each is printed).
        notes: Things worth knowing that are not failures.
    """

    mock: MockTarget
    consumer: str
    consumer_version: str
    branch: Optional[str]
    command: list[str]
    command_exit_code: Optional[int] = None
    cleared: int = 0
    session: Optional[Mapping[str, Any]] = None
    report: Optional[Mapping[str, Any]] = None
    pact_file: Optional[Path] = None
    published: bool = False
    publish_responses: list[Mapping[str, Any]] = field(default_factory=list)
    recording: Optional[Mapping[str, Any]] = None
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def exit_code(self) -> int:
        """The command's exit code: the wrapped command's when it failed, else 1 for any problem.

        Returns:
            ``0`` when the command passed and every asked-for step worked.
        """
        if self.command_exit_code:
            return self.command_exit_code
        return 1 if self.problems else 0

    def as_json(self) -> dict[str, Any]:
        """The machine-readable account of the run (``--output json``)."""
        return {
            "mock": {
                "url": self.mock.base_url,
                "project": self.mock.project_slug,
                "version": self.mock.version_label,
                "private": self.mock.private,
            },
            "consumer": self.consumer,
            "consumer_version": self.consumer_version,
            "branch": self.branch,
            "command": self.command,
            "command_exit_code": self.command_exit_code,
            "cleared_calls": self.cleared,
            "session": self.session,
            "report": self.report,
            "pact_file": str(self.pact_file) if self.pact_file else None,
            "published": self.published,
            "publish": self.publish_responses,
            "recording": (
                {key: value for key, value in self.recording.items() if key != "publish"}
                if self.recording is not None
                else None
            ),
            "problems": self.problems,
            "notes": self.notes,
            "exit_code": self.exit_code(),
        }


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _excluded_by_reason(report: Mapping[str, Any]) -> list[tuple[str, int]]:
    """The calls left out of the pact, grouped by their reason, in first-seen order."""
    counts: dict[str, int] = {}
    for row in report.get("excluded") or []:
        reason = str(row.get("reason") or "left out")
        counts[reason] = counts.get(reason, 0) + 1
    return list(counts.items())


def report_lines(
    outcome: RecordOutcome, fmt: str, *, publish_lines: Sequence[str] = ()
) -> list[str]:
    """The human report of a run (``table`` or ``markdown``).

    Every call that did not make it into the pact is accounted for: refused by the mock, left out
    by the generator (grouped by reason), or a field left out of an interaction.

    Args:
        outcome: The run.
        fmt: ``table`` or ``markdown``.
        publish_lines: The broker's publish notices, already rendered for ``fmt``.

    Returns:
        The lines.
    """
    md = fmt == "markdown"
    bullet = "- " if md else "  "
    code = (lambda text: f"`{text}`") if md else (lambda text: text)
    lines: list[str] = []
    head = (
        f"Recorded {code(capture_value(outcome.consumer, outcome.consumer_version))} against "
        f"{code(outcome.mock.project_slug + '/' + outcome.mock.version_label)}"
    )
    lines.append(f"**{head}**" if md else head)
    if outcome.command_exit_code is not None:
        verdict = (
            "passed"
            if outcome.command_exit_code == 0
            else f"failed (exit {outcome.command_exit_code})"
        )
        lines.append(f"{bullet}Command {code(' '.join(outcome.command))}: {verdict}")
    if outcome.cleared:
        lines.append(
            f"{bullet}Started clean: deleted {_plural(outcome.cleared, 'call')} an earlier run recorded"
        )
    session = outcome.session
    if session is not None:
        lines.append(f"{bullet}Calls recorded: {session.get('call_count', 0)}")
        lines += [f"{bullet}{line}" for line in refused_lines(session)]
    report = outcome.report
    if report is not None:
        summary = report.get("summary") or {}
        lines.append(
            f"{bullet}Pact: {_plural(int(summary.get('interactions') or 0), 'interaction')} from "
            f"{_plural(int(summary.get('included') or 0), 'call')}, matching {report.get('matching')}, "
            + ("only the fields read, " if report.get("fields") == "read" else "")
            + f"provider {code(str(report.get('provider')))}"
        )
        for reason, count in _excluded_by_reason(report):
            lines.append(f"{bullet}Left out {_plural(count, 'call')}: {reason}")
        for row in report.get("interactions") or []:
            lines.append(
                f"{bullet}{code(str(row.get('description')))} — {_plural(int(row.get('calls') or 0), 'call')}"
            )
            for left in row.get("left_out") or []:
                lines.append(
                    f"{bullet}  field {code(str(left.get('path')))} left out: {left.get('reason')}"
                )
        previous = report.get("previous") or {}
        if previous.get("compared"):
            if previous.get("same"):
                lines.append(
                    f"{bullet}Same as the pact of version {previous.get('consumer_version')}"
                )
            elif previous.get("looser"):
                lines.append(
                    f"{bullet}Looser than the pact of version {previous.get('consumer_version')}: "
                    "it no longer expects something the last one did"
                )
            else:
                lines.append(
                    f"{bullet}Changed since the pact of version {previous.get('consumer_version')}"
                )
    if outcome.pact_file is not None:
        lines.append(f"{bullet}Wrote {code(str(outcome.pact_file))}")
    lines += [f"{bullet}{line}" for line in publish_lines]
    lines += [f"{bullet}{line}" for line in recording_lines(outcome.recording)]
    lines += [f"{bullet}Note: {note}" for note in outcome.notes]
    lines += [
        f"{bullet}{'**Not done:** ' if md else 'Not done: '}{problem}"
        for problem in outcome.problems
    ]
    return lines


#: Where a held pact is reviewed, for the report.
HELD_REVIEW_PAGE = "Contracts → Generate a pact from a mock → Keep it current from CI"


def recording_lines(recording: Optional[Mapping[str, Any]]) -> list[str]:
    """What the mock's recording policy did with the pact (``POST …/pacts/record``, PFX-9.6).

    Args:
        recording: The policy's answer, or ``None`` when the pact was not handed to it.

    Returns:
        The policy's reason and, for a held pact, where to review it.
    """
    if not recording:
        return []
    lines = [str(recording.get("reason") or recording.get("outcome") or "")]
    held = recording.get("held") or {}
    if recording.get("outcome") == "held" and held.get("id"):
        lines.append(f"Review held pact {held['id']} on {HELD_REVIEW_PAGE}")
    return [line for line in lines if line]
