"""Tests for ``apiome pact record`` — PFX-9.4 (#7322), against mocked REST (``pytest-httpx``).

A fake API answers every route the command uses (project and version lookup, the version's mock,
capture sessions and links, generation and publish) and records what it was sent; the wrapped
command is a stand-in that records its environment and exits with a chosen code — and, in two
tests, a real ``pytest`` run. Each step is tested on its own, and each failure path for its exit
code and message: the wrapped command's code passes through unchanged (even 2), and every step
that did not happen exits 1 with the reason.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from typer.testing import CliRunner

from apiome_cli.commands import pact_record as record_cmd
from apiome_cli.main import app
from apiome_cli.pact_record import (
    ENV_CAPTURE_HEADER,
    ENV_CAPTURE_URL,
    ENV_CAPTURE_VALUE,
    ENV_MOCK_URL,
)

runner = CliRunner()

_API = "http://localhost:8000"
_BROKER = f"{_API}/v1/tenants/acme/pact-broker"
_PROJECT_ID = "11111111-1111-4111-8111-111111111111"
_VERSION_ID = "22222222-2222-4222-8222-222222222222"
_MOCK_URL = "https://mock.example/acme/billing-api/2.7.0"
_SESSION_ID = "8c7b2f4e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"
_PACT = {
    "consumer": {"name": "Orders UI"},
    "provider": {"name": "Billing Service"},
    "interactions": [
        {"description": "GET /invoices/{id} returns 200", "type": "Synchronous/HTTP"}
    ],
    "metadata": {"pactSpecification": {"version": "4.0"}},
}


def _report(**overrides: Any) -> dict[str, Any]:
    report = {
        "provider": "Billing Service",
        "matching": "type",
        "summary": {"interactions": 1, "included": 3},
        "interactions": [
            {
                "description": "GET /invoices/{id} returns 200",
                "calls": 3,
                "left_out": [],
            }
        ],
        "excluded": [
            {
                "reason": "Injected by chaos mode, so not something the provider promises; left out."
            }
        ],
        "previous": {"compared": False, "reason": "No previous pact to compare with."},
        "empty_reason": None,
        "publish_problem": None,
    }
    report.update(overrides)
    return report


class FakeApi:
    """The REST routes ``record`` calls, with state: sessions appear once the command has run."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.ran = False
        self.mock = {
            "mockEnabled": True,
            "mockBaseUrl": _MOCK_URL,
            "mockPrivate": False,
        }
        self.earlier: Optional[dict[str, Any]] = None
        self.session: Optional[dict[str, Any]] = self._session(3)
        self.generated: dict[str, Any] = {"pact": _PACT, "report": _report()}
        self.status: dict[str, int] = {}
        self.bodies: dict[str, Any] = {}
        self.growth: list[int] = []
        #: What ``POST …/pacts/record`` answers; ``None`` = what a default policy would do
        #: (publish when the tests passed, else skip).
        self.recorded: Optional[dict[str, Any]] = None

    @staticmethod
    def _session(calls: int, **overrides: Any) -> dict[str, Any]:
        return {
            "id": _SESSION_ID,
            "project": "billing-api",
            "version": "2.7.0",
            "consumer": "Orders UI",
            "consumer_version": "3.4.0",
            "call_count": calls,
            "refused_count": 0,
            "refused": {},
            **overrides,
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        key = f"{request.method} {path}"
        for route, status in self.status.items():
            if re.fullmatch(route, key):
                return httpx.Response(
                    status, json={"code": "refused", "message": f"{route} refused"}
                )
        if key == "GET /v1/projects/acme/by-slug/billing-api":
            return httpx.Response(200, json={"id": _PROJECT_ID, "slug": "billing-api"})
        if key == f"GET /v1/versions/acme/{_PROJECT_ID}/by-version/2.7.0":
            return httpx.Response(200, json={"id": _VERSION_ID})
        if key == f"GET /v1/versions/acme/{_PROJECT_ID}/{_VERSION_ID}":
            return httpx.Response(
                200, json={"id": _VERSION_ID, "version_id": "2.7.0", **self.mock}
            )
        if key == "GET /v1/tenants/acme/pact-captures/sessions":
            if self.ran and self.growth:
                self.session = self._session(self.growth.pop(0))
            row = self.session if self.ran else self.earlier
            return httpx.Response(
                200, json={"sessions": [row] if row else [], "count": 1 if row else 0}
            )
        if key.startswith("DELETE /v1/tenants/acme/pact-captures/sessions/"):
            self.earlier = None
            return httpx.Response(204)
        if key == "POST /v1/tenants/acme/pact-captures/links":
            self.bodies["link"] = json.loads(request.content)
            return httpx.Response(
                201,
                json={
                    "id": "link-1",
                    "token_prefix": "mcap_k3f9",
                    "url": f"{_MOCK_URL}/~capture/mcap_k3f9secret",
                },
            )
        if key == "DELETE /v1/tenants/acme/pact-captures/links/link-1":
            return httpx.Response(200, json={"id": "link-1", "state": "revoked"})
        if key == "POST /v1/tenants/acme/pact-broker/pacts/generate":
            self.bodies["generate"] = json.loads(request.content)
            return httpx.Response(200, json=self.generated)
        if key == "POST /v1/tenants/acme/pact-broker/pacts/record":
            body = json.loads(request.content)
            self.bodies["publish"] = body
            if self.recorded is not None:
                return httpx.Response(200, json=self.recorded)
            if not body["tests_passed"]:
                return httpx.Response(
                    200,
                    json={
                        "outcome": "skipped",
                        "reason": f"Not published: the tests failed (exit {body['test_exit_code']}) and "
                        "this mock publishes only when they pass.",
                        "publish": None,
                        "held": None,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "outcome": "published",
                    "reason": "Published.",
                    "held": None,
                    "publish": {
                        "notices": [
                            {
                                "type": "success",
                                "text": "Published pact for Orders UI version 3.4.0",
                            }
                        ],
                        "_embedded": {
                            "pacticipant": {"name": "Orders UI"},
                            "version": {"number": "3.4.0"},
                        },
                    },
                },
            )
        return httpx.Response(599, json={"message": f"unexpected {key}"})

    def calls(self, method: str, pattern: str) -> list[httpx.Request]:
        return [
            r
            for r in self.requests
            if r.method == method and re.fullmatch(pattern, r.url.path)
        ]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No credential, CI variable or capture setting leaks in; the run happens in ``tmp_path``."""
    for name in list(__import__("os").environ):
        if name.startswith(("APIOME_", "PACT_BROKER_", "GITHUB_", "CI_")) or name in (
            "GIT_COMMIT",
            "GIT_BRANCH",
            "BUILD_URL",
            "BRANCH_NAME",
        ):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PACT_BROKER_BASE_URL", _BROKER)
    monkeypatch.setenv("PACT_BROKER_TOKEN", "broker-token")
    monkeypatch.setenv("GITHUB_SHA", "3.4.0")
    monkeypatch.setenv("GITHUB_HEAD_REF", "feature/invoices")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(record_cmd, "_sleep", lambda _seconds: None)
    monkeypatch.setattr(record_cmd, "POLL_SECONDS", 0.0)


@pytest.fixture
def api(httpx_mock: Any) -> FakeApi:
    fake = FakeApi()
    httpx_mock.add_callback(fake, is_reusable=True, is_optional=True)
    return fake


class Child:
    """A stand-in for the wrapped command: records how it was run, marks the API as run, exits."""

    def __init__(
        self, api: FakeApi, code: int = 0, effect: Optional[Callable[[], None]] = None
    ) -> None:
        self.api = api
        self.code = code
        self.effect = effect
        self.argv: Optional[list[str]] = None
        self.env: dict[str, str] = {}
        self.stdout: Any = "unset"

    def __call__(self, argv: list[str], env: Any, stdout: Any) -> int:
        self.argv, self.env, self.stdout = argv, dict(env), stdout
        self.api.ran = True
        if self.effect:
            self.effect()
        return self.code


def _child(
    monkeypatch: pytest.MonkeyPatch, api: FakeApi, code: int = 0, **kwargs: Any
) -> Child:
    child = Child(api, code, **kwargs)
    monkeypatch.setattr(record_cmd, "_run_child", child)
    return child


def _record(*args: str, command: tuple[str, ...] = ("npm", "test")) -> Any:
    return runner.invoke(
        app,
        [
            "pact",
            "record",
            "--mock",
            "billing-api/2.7.0",
            "--consumer",
            "Orders UI",
            *args,
            "--",
            *command,
        ],
    )


# --- the happy path -----------------------------------------------------------------------------


def test_records_generates_writes_and_publishes(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    child = _child(monkeypatch, api)
    result = _record("--publish", "--matching", "spec", "--tag", "rc")
    assert result.exit_code == 0, result.output
    assert child.argv == ["npm", "test"]
    assert child.env[ENV_MOCK_URL] == _MOCK_URL
    assert child.env[ENV_CAPTURE_HEADER] == "X-Mock-Capture"
    assert child.env[ENV_CAPTURE_VALUE] == "Orders UI@3.4.0"
    assert ENV_CAPTURE_URL not in child.env
    assert (
        child.stdout is None
    )  # table output: the tests print to the terminal as usual
    sessions = api.calls("GET", r"/v1/tenants/acme/pact-captures/sessions")
    assert parse_qs(urlparse(str(sessions[0].url)).query) == {
        "project": ["billing-api"],
        "version": ["2.7.0"],
        "consumer": ["Orders UI"],
        "limit": ["200"],
    }
    assert api.bodies["generate"] == {"session": _SESSION_ID, "matching": "spec"}
    written = tmp_path / "pacts" / "Orders-UI-Billing-Service.json"
    assert json.loads(written.read_text()) == _PACT
    body = api.bodies["publish"]
    assert body["session"] == _SESSION_ID and body["pact"] == _PACT
    assert body["tests_passed"] is True and body["test_exit_code"] == 0
    assert body["branch"] == "feature/invoices" and body["tags"] == ["rc"]
    assert "build_url" not in body
    for request in api.requests:
        assert request.headers["X-API-Key"] == "broker-token"
        assert "/tenants/acme/" in request.url.path or request.url.path.startswith(
            ("/v1/projects/acme/", "/v1/versions/acme/")
        )
    assert "Recorded Orders UI@3.4.0 against billing-api/2.7.0" in result.output
    assert "Left out 1 call: Injected by chaos mode" in result.output
    assert "Wrote pacts/Orders-UI-Billing-Service.json" in result.output
    assert "Published pact for Orders UI version 3.4.0" in result.output


def test_without_publish_nothing_is_published(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    _child(monkeypatch, api)
    result = _record("--provider", "Ledger", "--pact-dir", "out/pacts")
    assert result.exit_code == 0, result.output
    assert api.bodies["generate"] == {
        "session": _SESSION_ID,
        "matching": "type",
        "provider": "Ledger",
    }
    assert not api.calls("POST", r".*/pacts/record")
    assert Path("out/pacts/Orders-UI-Billing-Service.json").exists()


def test_version_and_branch_flags_win_over_detection(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.session = FakeApi._session(2, consumer_version="9.9.9")
    child = _child(monkeypatch, api)
    result = _record(
        "-a",
        "9.9.9",
        "--branch",
        "main",
        "--build-url",
        "https://ci.example/1",
        "--publish",
    )
    assert result.exit_code == 0, result.output
    assert child.env[ENV_CAPTURE_VALUE] == "Orders UI@9.9.9"
    assert (
        api.bodies["publish"]["branch"] == "main"
        and api.bodies["publish"]["build_url"] == "https://ci.example/1"
    )


def test_version_defaults_to_git_when_no_ci_variable(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GITHUB_SHA")
    monkeypatch.setattr("apiome_cli.pact_record._git_commit", lambda: "3.4.0")
    child = _child(monkeypatch, api)
    assert _record().exit_code == 0
    assert child.env[ENV_CAPTURE_VALUE] == "Orders UI@3.4.0"


def test_waits_until_the_capture_stops_growing(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.growth = [1, 2, 3, 3]
    _child(monkeypatch, api)
    result = _record()
    assert result.exit_code == 0, result.output
    # one read before the run (start clean), then 1 → 2 → 3 → 3: settled on the fourth
    assert len(api.calls("GET", r"/v1/tenants/acme/pact-captures/sessions")) == 5
    assert "Calls recorded: 3" in result.output


# --- start clean --------------------------------------------------------------------------------


def test_an_earlier_capture_of_the_version_is_deleted_first(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.earlier = FakeApi._session(7, id="old-session")
    _child(monkeypatch, api)
    result = _record()
    assert result.exit_code == 0, result.output
    assert api.calls("DELETE", r"/v1/tenants/acme/pact-captures/sessions/old-session")
    assert "Started clean: deleted 7 calls an earlier run recorded" in result.output


def test_append_keeps_the_earlier_capture(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.earlier = FakeApi._session(7, id="old-session")
    _child(monkeypatch, api)
    assert _record("--append").exit_code == 0
    assert not api.calls("DELETE", r".*/pact-captures/sessions/.*")


def test_a_refused_delete_stops_before_the_command_runs(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.earlier = FakeApi._session(7, id="old-session")
    api.status[r"DELETE .*/pact-captures/sessions/.*"] = 403
    child = _child(monkeypatch, api)
    result = _record()
    assert result.exit_code == 1
    assert child.argv is None
    assert (
        "already has 7 recorded calls" in result.output
        and "pacts:delete" in result.output
    )
    assert "--append" in result.output


# --- refusals before the run --------------------------------------------------------------------


def test_a_mock_that_is_off_is_refused_with_how_to_turn_it_on(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.mock = {"mockEnabled": False, "mockBaseUrl": None}
    child = _child(monkeypatch, api)
    result = _record()
    assert result.exit_code == 1
    assert child.argv is None
    assert "hosted mock is off for billing-api 2.7.0" in result.output
    assert "apiome mock enable billing-api 2.7.0" in result.output


def test_reading_sessions_without_permission_is_refused(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.status[r"GET .*/pact-captures/sessions"] = 403
    child = _child(monkeypatch, api)
    result = _record()
    assert result.exit_code == 1 and child.argv is None
    assert "could not read the capture sessions" in result.output


def test_an_unknown_project_is_refused(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.status[r"GET /v1/projects/acme/by-slug/billing-api"] = 404
    child = _child(monkeypatch, api)
    assert _record().exit_code == 1
    assert child.argv is None


@pytest.mark.parametrize(
    ("args", "command", "message"),
    [
        ((), (), "give the test command after --"),
        (
            ("--consumer-app-version", "1@2"),
            ("npm", "test"),
            "splits the X-Mock-Capture header",
        ),
        (
            ("--consumer-app-version", " 1"),
            ("npm", "test"),
            "leading or trailing spaces",
        ),
        (("--matching", "loose"), ("npm", "test"), "loose"),
    ],
)
def test_usage_errors_exit_1(
    api: FakeApi,
    monkeypatch: pytest.MonkeyPatch,
    args: tuple[str, ...],
    command: tuple[str, ...],
    message: str,
) -> None:
    child = _child(monkeypatch, api)
    result = _record(*args, command=command)
    assert result.exit_code == 1
    assert message in result.output
    assert child.argv is None and not api.requests


def test_a_bad_mock_reference_exits_1(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    _child(monkeypatch, api)
    result = runner.invoke(
        app,
        [
            "pact",
            "record",
            "--mock",
            "billing-api",
            "--consumer",
            "Orders UI",
            "--",
            "npm",
            "test",
        ],
    )
    assert result.exit_code == 1
    assert "<project>/<version>" in result.output


def test_no_commit_anywhere_asks_for_the_version(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GITHUB_SHA")
    monkeypatch.setattr("apiome_cli.pact_record._git_commit", lambda: None)
    _child(monkeypatch, api)
    result = _record()
    assert result.exit_code == 1
    assert "give the consumer version" in result.output


def test_a_tenant_host_alias_is_refused(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PACT_BROKER_BASE_URL", "https://acme.pact.example")
    child = _child(monkeypatch, api)
    result = _record()
    assert result.exit_code == 1 and child.argv is None
    assert "tenant-host alias" in result.output


# --- the wrapped command ------------------------------------------------------------------------


@pytest.mark.parametrize("code", [1, 2, 3])
def test_the_commands_exit_code_passes_through(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    _child(monkeypatch, api, code=code)
    result = _record("--publish")
    assert result.exit_code == code
    assert f"failed (exit {code})" in result.output
    assert Path(
        "pacts/Orders-UI-Billing-Service.json"
    ).exists()  # still written, to look at
    # The mock's policy decides, told the command failed; by default it skips.
    sent = api.bodies["publish"]
    assert sent["tests_passed"] is False and sent["test_exit_code"] == code
    assert f"Not published: the tests failed (exit {code})" in result.output


def test_a_failed_command_keeps_its_code_when_generation_fails_too(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.status[r"POST .*/pacts/generate"] = 422
    _child(monkeypatch, api, code=4)
    result = _record()
    assert result.exit_code == 4
    assert "the pact could not be generated" in result.output


def test_a_command_that_cannot_start_exits_127(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _record(command=("definitely-not-a-command-7322",))
    assert result.exit_code == 127
    assert "the command could not be started" in result.output
    assert not api.calls("POST", r".*/pacts/generate")


def test_an_interrupted_run_generates_nothing(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupt() -> None:
        raise KeyboardInterrupt

    _child(monkeypatch, api, effect=interrupt)
    result = _record()
    assert result.exit_code == 130
    assert "interrupted: no pact was generated" in result.output
    assert not api.calls("POST", r".*/pacts/generate")


# --- after the run ------------------------------------------------------------------------------


def test_no_recorded_call_exits_1_with_what_to_check(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.session = None
    _child(monkeypatch, api)
    result = _record("--settle-timeout", "0")
    assert result.exit_code == 1
    assert "no call was recorded for Orders UI@3.4.0" in result.output
    assert "$APIOME_MOCK_CAPTURE_HEADER" in result.output
    assert "X-Api-Key" in result.output and "--capture-url" in result.output
    assert not api.calls("POST", r".*/pacts/generate")


def test_refused_calls_are_reported(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.session = FakeApi._session(5000, refused_count=4, refused={"session-full": 4})
    _child(monkeypatch, api)
    result = _record()
    assert result.exit_code == 0
    assert (
        "4 calls not recorded: the session already held the most calls" in result.output
    )


def test_a_refused_read_after_the_run_is_reported_with_its_reason(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse_reads() -> None:
        api.status[r"GET .*/pact-captures/sessions"] = 403

    _child(monkeypatch, api, code=0, effect=refuse_reads)
    result = _record("--append")
    assert result.exit_code == 1
    assert "could not read the capture sessions" in result.output
    assert "no call was recorded" not in result.output


def test_a_lost_connection_after_failing_tests_keeps_their_code(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch, httpx_mock: Any
) -> None:
    def drop() -> None:
        api.status[r"GET .*/pact-captures/sessions"] = 0

    original = FakeApi.__call__

    def call(self: FakeApi, request: httpx.Request) -> httpx.Response:
        if self.status.get(
            r"GET .*/pact-captures/sessions"
        ) == 0 and request.url.path.endswith("/sessions"):
            raise httpx.ConnectError("connection refused", request=request)
        return original(self, request)

    monkeypatch.setattr(FakeApi, "__call__", call)
    _child(monkeypatch, api, code=3, effect=drop)
    result = _record("--append")
    assert result.exit_code == 3
    assert "the server could not be reached" in result.output


@pytest.mark.parametrize("status", [403, 404, 422, 429])
def test_a_refused_generation_exits_1(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    api.status[r"POST .*/pacts/generate"] = status
    _child(monkeypatch, api)
    result = _record("--publish")
    assert result.exit_code == 1
    assert "the pact could not be generated" in result.output
    assert not api.calls("POST", r".*/pacts/record")


def test_nothing_usable_exits_1_with_the_reason(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.generated = {
        "pact": None,
        "report": _report(empty_reason="Every call was off-spec.", interactions=[]),
    }
    _child(monkeypatch, api)
    result = _record("--publish")
    assert result.exit_code == 1
    assert "nothing to put in a pact: Every call was off-spec." in result.output
    assert not Path("pacts").exists()


def test_a_pact_over_the_publish_limit_is_not_published(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.generated = {
        "pact": _PACT,
        "report": _report(
            publish_problem="The pact is 9 bytes, over the publish limit of 1."
        ),
    }
    _child(monkeypatch, api)
    result = _record("--publish")
    assert result.exit_code == 1
    assert "over the publish limit" in result.output
    assert not api.calls("POST", r".*/pacts/record")


@pytest.mark.parametrize("status", [403, 409])
def test_a_refused_publish_exits_1(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    api.status[r"POST .*/pacts/record"] = status
    _child(monkeypatch, api)
    result = _record("--publish")
    assert result.exit_code == 1
    assert "the pact was not published" in result.output


def test_an_unwritable_pact_dir_exits_1(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "blocked").write_text("a file, not a folder")
    _child(monkeypatch, api)
    result = _record("--pact-dir", "blocked/pacts", "--publish")
    assert result.exit_code == 1
    assert "the pact could not be written" in result.output
    assert not api.calls("POST", r".*/pacts/record")


# --- --capture-url ------------------------------------------------------------------------------


def test_capture_url_is_exported_and_revoked(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    child = _child(monkeypatch, api)
    result = _record("--capture-url")
    assert result.exit_code == 0, result.output
    assert api.bodies["link"] == {
        "project": "billing-api",
        "version": "2.7.0",
        "consumer": "Orders UI",
        "consumer_version": "3.4.0",
        "expires_in_days": 1,
    }
    assert child.env[ENV_CAPTURE_URL] == f"{_MOCK_URL}/~capture/mcap_k3f9secret"
    assert api.calls("DELETE", r"/v1/tenants/acme/pact-captures/links/link-1")
    assert "mcap_k3f9secret" not in result.output


def test_a_refused_capture_url_stops_before_the_run(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.status[r"POST .*/pact-captures/links"] = 403
    child = _child(monkeypatch, api)
    result = _record("--capture-url")
    assert result.exit_code == 1 and child.argv is None
    assert "could not create a capture URL (needs pacts:create)" in result.output


def test_a_capture_url_that_cannot_be_revoked_is_reported(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.status[r"DELETE .*/pact-captures/links/.*"] = 403
    _child(monkeypatch, api)
    result = _record("--capture-url")
    assert result.exit_code == 0
    assert "the capture URL mcap_k3f9… could not be revoked" in result.output


def test_a_private_mock_is_noted(api: FakeApi, monkeypatch: pytest.MonkeyPatch) -> None:
    api.mock = {**api.mock, "mockPrivate": True}
    _child(monkeypatch, api)
    result = _record()
    assert "the mock is private" in result.output


# --- output formats -----------------------------------------------------------------------------


def test_json_output_keeps_the_commands_stdout_off_stdout(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    child = _child(monkeypatch, api)
    result = _record("--output", "json")
    assert result.exit_code == 0
    assert child.stdout == record_cmd.STDERR_FD
    payload = json.loads(result.stdout)
    assert payload["consumer"] == "Orders UI" and payload["command_exit_code"] == 0
    assert payload["session"]["id"] == _SESSION_ID and payload["exit_code"] == 0
    assert payload["pact_file"] == "pacts/Orders-UI-Billing-Service.json"


def test_markdown_output(api: FakeApi, monkeypatch: pytest.MonkeyPatch) -> None:
    child = _child(monkeypatch, api)
    result = _record("-o", "markdown", "--publish")
    assert result.exit_code == 0
    assert child.stdout == record_cmd.STDERR_FD
    assert "**Recorded `Orders UI@3.4.0` against `billing-api/2.7.0`**" in result.stdout
    assert "- Published pact for Orders UI version 3.4.0" in result.stdout


# --- a real test runner -------------------------------------------------------------------------

_PYTEST_FILE = """
import os

def test_runs_against_the_mock():
    assert os.environ["APIOME_MOCK_URL"] == "https://mock.example/acme/billing-api/2.7.0"
    assert os.environ["APIOME_MOCK_CAPTURE_HEADER"] == "X-Mock-Capture"
    assert os.environ["APIOME_MOCK_CAPTURE"] == "Orders UI@3.4.0"
    assert os.environ.get("SHOULD_FAIL") != "1"
"""


@pytest.mark.parametrize(("fail", "code"), [(False, 0), (True, 1)])
def test_works_with_a_real_pytest_run(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fail: bool, code: int
) -> None:
    test_file = tmp_path / "test_consumer.py"
    test_file.write_text(_PYTEST_FILE)
    if fail:
        monkeypatch.setenv("SHOULD_FAIL", "1")
    real = record_cmd._run_child

    def run(argv: list[str], env: Any, stdout: Any) -> int:
        api.ran = True
        return real(argv, env, stdout)

    monkeypatch.setattr(record_cmd, "_run_child", run)
    result = _record(
        "--publish",
        command=(
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            str(test_file),
        ),
    )
    assert result.exit_code == code, result.output
    assert api.bodies["publish"]["tests_passed"] is (not fail)
    assert ("Published pact for Orders UI" in result.output) is (not fail)


# --- the recording policy (PFX-9.6) ---------------------------------------------------------------


def test_a_held_pact_is_reported_with_where_to_review_it_and_exits_0(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.recorded = {
        "outcome": "held",
        "reason": "Held for review: the pact asks for less than the previous one. Approve it to publish "
        "exactly this pact.",
        "held": {"id": "held-1"},
        "publish": None,
        "looser": True,
    }
    _child(monkeypatch, api)
    result = _record("--publish")
    assert result.exit_code == 0, result.output
    assert "Held for review: the pact asks for less than the previous one" in result.output
    assert "Review held pact held-1 on Pacts → Generate a pact from a mock" in result.output
    assert "Published pact" not in result.output


def test_a_failed_command_is_published_when_the_policy_says_always(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.recorded = {
        "outcome": "published",
        "reason": "Published although the tests failed (exit 1) (this mock publishes always).",
        "held": None,
        "publish": {"notices": [{"type": "success", "text": "Published pact for Orders UI version 3.4.0"}]},
    }
    _child(monkeypatch, api, code=1)
    result = _record("--publish")
    assert result.exit_code == 1  # still the command's own code
    assert "Published although the tests failed" in result.output
    assert "Published pact for Orders UI version 3.4.0" in result.output


def test_the_json_report_carries_the_policys_answer(api: FakeApi, monkeypatch: pytest.MonkeyPatch) -> None:
    _child(monkeypatch, api)
    result = _record("-o", "json", "--publish")
    payload = json.loads(result.stdout)
    assert payload["published"] is True and payload["recording"]["outcome"] == "published"
    assert "publish" not in payload["recording"] and payload["publish"][0]["notices"]


# --- field usage (PFX-9.8) ---------------------------------------------------------------------


def test_fields_read_asks_for_only_what_was_read_and_says_so(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.generated = {"pact": _PACT, "report": _report(fields="read")}
    _child(monkeypatch, api)
    result = _record("--fields", "read")
    assert result.exit_code == 0, result.output
    assert api.bodies["generate"] == {
        "session": _SESSION_ID,
        "matching": "type",
        "fields": "read",
    }
    assert "only the fields read" in result.output


def test_fields_all_is_the_default_and_not_sent(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    _child(monkeypatch, api)
    result = _record()
    assert result.exit_code == 0, result.output
    assert "fields" not in api.bodies["generate"]
    assert "only the fields read" not in result.output


def test_fields_read_without_a_report_is_refused_with_the_reason(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    api.status[r"POST .*/pacts/generate"] = 422
    _child(monkeypatch, api)
    result = _record("--fields", "read")
    assert result.exit_code == 1
    assert "the pact could not be generated" in result.output


def test_an_unknown_fields_value_is_a_usage_error(
    api: FakeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    child = _child(monkeypatch, api)
    result = _record("--fields", "some")
    assert result.exit_code != 0
    assert child.argv is None and not api.requests
