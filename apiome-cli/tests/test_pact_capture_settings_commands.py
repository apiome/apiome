"""Tests for ``apiome pact capture-settings show|set`` — RMK-6 (#7730), against mocked REST."""

from __future__ import annotations

import json
from typing import Any

import pytest
from typer.testing import CliRunner

from apiome_cli.exit_codes import EXIT_ERROR, EXIT_SUCCESS
from apiome_cli.main import app
from apiome_cli.pact_capture_settings_output import settings_lines

runner = CliRunner()

_API = "http://localhost:8000"
_SETTINGS = f"{_API}/v1/tenants/acme/pact-captures/settings"
_SAVED = {
    "retention_days": 7,
    "allowed_cidrs": ["203.0.113.0/24"],
    "configured": True,
    "refused_calls": 0,
    "can_edit": True,
    "limits": {"max_allowed_cidrs": 100},
}


@pytest.fixture(autouse=True)
def broker_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the variables Pact tooling reads; nothing from the developer's shell."""
    for name in ("APIOME_API_KEY", "APIOME_BASE_URL", "APIOME_TENANT_ID", "PACT_BROKER_USERNAME", "PACT_BROKER_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PACT_BROKER_BASE_URL", f"{_API}/v1/tenants/acme/pact-broker")
    monkeypatch.setenv("PACT_BROKER_TOKEN", "broker-token")


def _invoke(*args: str) -> Any:
    return runner.invoke(app, ["pact", "capture-settings", *args])


def test_show_lists_the_addresses_and_the_retention(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=_SETTINGS, json=_SAVED)
    result = _invoke("show")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "without an API key only from:" in result.output and "203.0.113.0/24" in result.output
    assert "Captured calls are kept 7 days." in result.output


def test_show_as_json_prints_the_servers_document(httpx_mock: Any) -> None:
    httpx_mock.add_response(url=_SETTINGS, json=_SAVED)
    result = _invoke("show", "-o", "json")
    assert result.exit_code == EXIT_SUCCESS and json.loads(result.output) == _SAVED


def test_the_lines_say_when_nobody_may_and_what_was_refused() -> None:
    settings = {"retention_days": 1, "refused_calls": 2, "last_refused_reason": "too-many-new-sessions"}
    text = "\n".join(settings_lines(settings, "table"))
    assert "no address may record without one" in text
    assert "kept 1 day." in text
    assert "2 tagged calls had no session to go to; last reason: too-many-new-sessions." in text
    assert "pacts:delete" in text


@pytest.mark.parametrize(
    "args, body",
    [
        (["--allow", "203.0.113.7", "--allow", "10.0.0.0/8"], {"allowed_cidrs": ["203.0.113.7", "10.0.0.0/8"]}),
        (["--no-allowed"], {"allowed_cidrs": []}),
        (["--retention-days", "14"], {"retention_days": 14}),
        (
            ["--allow", "0.0.0.0/0", "--confirm-any-address"],
            {"allowed_cidrs": ["0.0.0.0/0"], "confirm_any_address": True},
        ),
    ],
)
def test_set_sends_only_what_is_given(httpx_mock: Any, args: list[str], body: dict[str, Any]) -> None:
    httpx_mock.add_response(method="PUT", url=_SETTINGS, json=_SAVED)
    result = _invoke("set", *args)
    assert result.exit_code == EXIT_SUCCESS, result.output
    [request] = httpx_mock.get_requests()
    assert json.loads(request.content) == body
    assert result.output.startswith("Mock capture settings saved.")


@pytest.mark.parametrize(
    "args, says",
    [
        ([], "nothing to change"),
        (["--allow", "10.0.0.0/8", "--no-allowed"], "contradict"),
        (["--confirm-any-address"], "goes with --allow"),
        (["--retention-days", "31"], "31"),
    ],
)
def test_set_refuses_flags_that_make_no_sense_before_any_write(httpx_mock: Any, args: list[str], says: str) -> None:
    result = _invoke("set", *args)
    assert result.exit_code == EXIT_ERROR
    assert says in result.output
    assert httpx_mock.get_requests() == []


def test_a_refusal_exits_1_with_the_servers_reason(httpx_mock: Any) -> None:
    reason = "This list lets every address record without an API key."
    httpx_mock.add_response(method="PUT", url=_SETTINGS, status_code=422, json={"detail": reason})
    result = _invoke("set", "--allow", "0.0.0.0/0")
    assert result.exit_code == EXIT_ERROR
    assert "every address" in result.output
