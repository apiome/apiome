"""Tests for the pure rules of ``apiome pact record`` — PFX-9.4 (#7322).

Each rule of :mod:`apiome_cli.pact_record` on its own: ``--mock``, the consumer and version checks,
the commit default, the mock's address, the child's environment, when a capture has settled, the
pact file name, the exit code and the report.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apiome_cli import pact_record
from apiome_cli.pact_record import (
    CAPTURE_HEADER,
    ENV_CAPTURE_HEADER,
    ENV_CAPTURE_URL,
    ENV_CAPTURE_VALUE,
    ENV_MOCK_URL,
    MockRef,
    MockTarget,
    RecordOutcome,
    capture_value,
    child_environment,
    detect_commit,
    exit_code_of,
    find_session,
    mock_target,
    name_problem,
    pact_file_name,
    parse_mock_ref,
    refused_lines,
    report_lines,
    settled,
)

_TARGET = MockTarget(
    base_url="https://mock.example/acme/billing-api/2.7.0",
    project_slug="billing-api",
    version_label="2.7.0",
)


# --- --mock -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("billing-api/2.7.0", MockRef("billing-api", "2.7.0")),
        ("  billing-api / v2 ", MockRef("billing-api", "v2")),
        ("6f1e…/2.7.0", MockRef("6f1e…", "2.7.0")),
    ],
)
def test_parse_mock_ref_reads_project_and_version(
    value: str, expected: MockRef
) -> None:
    assert parse_mock_ref(value) == expected


@pytest.mark.parametrize(
    "value", ["", "billing-api", "billing-api/", "/2.7.0", "a/b/c"]
)
def test_parse_mock_ref_refuses_anything_else(value: str) -> None:
    with pytest.raises(ValueError, match="<project>/<version>"):
        parse_mock_ref(value)


# --- consumer and version -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "label", "reason"),
    [
        ("", "consumer", "empty"),
        ("   ", "consumer", "empty"),
        (" Orders UI", "consumer", "leading or trailing spaces"),
        ("x" * 201, "consumer", "longer than 200"),
        ("Orders\tUI", "consumer", "control character"),
        ("1.0@beta", "version", "splits the X-Mock-Capture header on its last '@'"),
    ],
)
def test_name_problem_names_each_reason(value: str, label: str, reason: str) -> None:
    problem = name_problem(value, label)
    assert problem is not None and reason in problem


def test_name_problem_accepts_a_scoped_consumer() -> None:
    assert name_problem("@acme/web", "consumer") is None
    assert name_problem("3.4.0+a1c9e02", "version") is None
    assert capture_value("@acme/web", "1.2.0") == "@acme/web@1.2.0"


# --- the commit ---------------------------------------------------------------------------------


def test_detect_commit_reads_ci_variables_first() -> None:
    assert (
        detect_commit({"GITHUB_SHA": " abc123 "}, git_commit=lambda: "fromgit")
        == "abc123"
    )
    assert (
        detect_commit({"CI_COMMIT_SHA": "gitlab"}, git_commit=lambda: None) == "gitlab"
    )
    assert (
        detect_commit({"GIT_COMMIT": "jenkins"}, git_commit=lambda: None) == "jenkins"
    )


def test_detect_commit_falls_back_to_git_then_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert detect_commit({}, git_commit=lambda: "fromgit") == "fromgit"
    monkeypatch.setattr(pact_record, "_git_commit", lambda: None)
    assert detect_commit({"GITHUB_SHA": "  "}) is None


def test_git_commit_reads_the_repository() -> None:
    sha = pact_record._git_commit()
    assert sha is None or len(sha) >= 7


# --- the mock -----------------------------------------------------------------------------------


def test_mock_target_reads_the_address_segments() -> None:
    target = mock_target(
        {
            "mockEnabled": True,
            "mockBaseUrl": "https://mock.example/acme/billing%20api/2.7.0/",
            "mockPrivate": True,
        },
        MockRef("billing api", "2.7.0"),
    )
    assert target == MockTarget(
        base_url="https://mock.example/acme/billing%20api/2.7.0",
        project_slug="billing api",
        version_label="2.7.0",
        private=True,
    )


def test_mock_target_refuses_a_mock_that_is_off() -> None:
    with pytest.raises(
        ValueError,
        match=r"hosted mock is off for billing-api 2.7.0.*apiome mock enable billing-api 2.7.0",
    ):
        mock_target(
            {"mockEnabled": False, "mockBaseUrl": None}, MockRef("billing-api", "2.7.0")
        )
    with pytest.raises(ValueError, match="hosted mock is off"):
        mock_target(
            {"mockEnabled": True, "mockBaseUrl": ""}, MockRef("billing-api", "2.7.0")
        )


def test_mock_target_refuses_an_address_without_segments() -> None:
    with pytest.raises(ValueError, match="names no project and version"):
        mock_target(
            {"mockEnabled": True, "mockBaseUrl": "https://mock.example/"},
            MockRef("p", "v"),
        )


def test_child_environment_adds_the_mock_and_the_header() -> None:
    parent = {"PATH": "/bin", ENV_CAPTURE_URL: "stale"}
    env = child_environment(parent, _TARGET, consumer="Orders UI", version="3.4.0")
    assert env[ENV_MOCK_URL] == _TARGET.base_url
    assert env[ENV_CAPTURE_HEADER] == CAPTURE_HEADER == "X-Mock-Capture"
    assert env[ENV_CAPTURE_VALUE] == "Orders UI@3.4.0"
    assert ENV_CAPTURE_URL not in env  # a stale one from the parent is never passed on
    assert env["PATH"] == "/bin"
    assert parent == {"PATH": "/bin", ENV_CAPTURE_URL: "stale"}
    with_url = child_environment(
        {},
        _TARGET,
        consumer="c",
        version="v",
        capture_url="https://mock.example/~capture/t",
    )
    assert with_url[ENV_CAPTURE_URL] == "https://mock.example/~capture/t"


# --- sessions -----------------------------------------------------------------------------------


def test_find_session_matches_the_consumer_version() -> None:
    rows = [{"id": "a", "consumer_version": "1"}, {"id": "b", "consumer_version": "2"}]
    assert find_session(rows, "2") == {"id": "b", "consumer_version": "2"}
    assert find_session(rows, "3") is None


@pytest.mark.parametrize(
    ("previous", "current", "expected"),
    [
        (None, None, False),
        (None, 3, False),
        (2, 3, False),
        (3, 3, True),
        (0, 0, True),
        (3, None, False),
    ],
)
def test_settled_needs_two_equal_reads(
    previous: int | None, current: int | None, expected: bool
) -> None:
    assert settled(previous, current) is expected


def test_refused_lines_explain_each_reason() -> None:
    lines = refused_lines(
        {
            "refused": {
                "session-full": 3,
                "credential-residual": 1,
                "other": 2,
                "none": 0,
            }
        }
    )
    assert lines == [
        "1 call not recorded: a credential was still in the call after redaction, so it was not stored",
        "2 calls not recorded: refused by the mock (other)",
        "3 calls not recorded: the session already held the most calls one session stores (5,000)",
    ]
    assert refused_lines({}) == []


# --- files and exit codes -----------------------------------------------------------------------


def test_pact_file_name_is_safe() -> None:
    assert (
        pact_file_name("Orders UI", "Billing Service")
        == "Orders-UI-Billing-Service.json"
    )
    assert pact_file_name("@acme/web", "../etc") == "acme-web-etc.json"
    assert pact_file_name("", "  ") == "pacticipant-pacticipant.json"


@pytest.mark.parametrize(
    ("returncode", "expected"), [(0, 0), (1, 1), (2, 2), (-2, 130), (-15, 143)]
)
def test_exit_code_of_maps_signals(returncode: int, expected: int) -> None:
    assert exit_code_of(returncode) == expected


def _outcome(**overrides: object) -> RecordOutcome:
    outcome = RecordOutcome(
        mock=_TARGET,
        consumer="Orders UI",
        consumer_version="3.4.0",
        branch="main",
        command=["npm", "test"],
    )
    for key, value in overrides.items():
        setattr(outcome, key, value)
    return outcome


def test_exit_code_prefers_the_commands_own() -> None:
    assert _outcome(command_exit_code=0).exit_code() == 0
    assert _outcome(command_exit_code=0, problems=["x"]).exit_code() == 1
    assert _outcome(command_exit_code=2, problems=["x"]).exit_code() == 2
    assert _outcome(command_exit_code=None, problems=["x"]).exit_code() == 1


# --- the report ---------------------------------------------------------------------------------

_REPORT = {
    "provider": "Billing Service",
    "matching": "type",
    "summary": {"interactions": 2, "included": 5},
    "interactions": [
        {
            "description": "GET /invoices/{id} returns 200",
            "calls": 4,
            "left_out": [{"path": "$.phone", "reason": "Not in every response."}],
        },
        {"description": "POST /invoices returns 201", "calls": 1, "left_out": []},
    ],
    "excluded": [
        {"reason": "Injected by chaos mode; left out."},
        {"reason": "Nothing in the spec matched this call; left out."},
        {"reason": "Injected by chaos mode; left out."},
    ],
    "previous": {
        "compared": True,
        "same": False,
        "looser": True,
        "consumer_version": "3.3.0",
    },
}


def test_report_lines_account_for_every_call() -> None:
    outcome = _outcome(
        command_exit_code=0,
        cleared=3,
        session={"call_count": 8, "refused": {"session-full": 1}},
        report=_REPORT,
        pact_file=Path("pacts/Orders-UI-Billing-Service.json"),
        notes=["the mock is private"],
        problems=["the pact was not published: HTTP 409"],
    )
    lines = report_lines(
        outcome,
        "table",
        publish_lines=["Published the pacts of Orders UI version 3.4.0"],
    )
    assert lines == [
        "Recorded Orders UI@3.4.0 against billing-api/2.7.0",
        "  Command npm test: passed",
        "  Started clean: deleted 3 calls an earlier run recorded",
        "  Calls recorded: 8",
        "  1 call not recorded: the session already held the most calls one session stores (5,000)",
        "  Pact: 2 interactions from 5 calls, matching type, provider Billing Service",
        "  Left out 2 calls: Injected by chaos mode; left out.",
        "  Left out 1 call: Nothing in the spec matched this call; left out.",
        "  GET /invoices/{id} returns 200 — 4 calls",
        "    field $.phone left out: Not in every response.",
        "  POST /invoices returns 201 — 1 call",
        "  Looser than the pact of version 3.3.0: it no longer expects something the last one did",
        "  Wrote pacts/Orders-UI-Billing-Service.json",
        "  Published the pacts of Orders UI version 3.4.0",
        "  Note: the mock is private",
        "  Not done: the pact was not published: HTTP 409",
    ]


def test_report_lines_in_markdown() -> None:
    outcome = _outcome(
        command_exit_code=1,
        report={
            **_REPORT,
            "previous": {"compared": True, "same": True, "consumer_version": "3.3.0"},
        },
    )
    lines = report_lines(outcome, "markdown")
    assert lines[0] == "**Recorded `Orders UI@3.4.0` against `billing-api/2.7.0`**"
    assert "- Command `npm test`: failed (exit 1)" in lines
    assert "- Same as the pact of version 3.3.0" in lines
    changed = report_lines(
        _outcome(
            report={
                **_REPORT,
                "previous": {"compared": True, "consumer_version": "3.3.0"},
            }
        ),
        "markdown",
    )
    assert "- Changed since the pact of version 3.3.0" in changed
    failed = report_lines(_outcome(problems=["nothing to put in a pact"]), "markdown")
    assert failed[-1] == "- **Not done:** nothing to put in a pact"


def test_as_json_carries_the_whole_run() -> None:
    payload = _outcome(
        command_exit_code=0,
        report=_REPORT,
        pact_file=Path("pacts/x.json"),
        published=True,
    ).as_json()
    assert payload["mock"] == {
        "url": _TARGET.base_url,
        "project": "billing-api",
        "version": "2.7.0",
        "private": False,
    }
    assert (
        payload["consumer"] == "Orders UI"
        and payload["consumer_version"] == "3.4.0"
        and payload["branch"] == "main"
    )
    assert payload["command"] == ["npm", "test"] and payload["command_exit_code"] == 0
    assert (
        payload["pact_file"] == "pacts/x.json"
        and payload["published"] is True
        and payload["exit_code"] == 0
    )
    assert _outcome().as_json()["pact_file"] is None
