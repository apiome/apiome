"""Tests for ``apiome pact stub`` — PFX-9.7 (#7325).

The command runs against mocked REST (``pytest-httpx``): the request it sends (path, body), what it
prints and its exit code. Unreadable sources, a bad name and a spec fallback without a spec mock are
refused before any request; the server's refusal exits 1 with its message.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from typer.testing import CliRunner

from apiome_cli.exit_codes import EXIT_ERROR, EXIT_SUCCESS
from apiome_cli.main import app
from apiome_cli.pact_stub import (
    default_name,
    fallback_mock,
    parse_sources,
    report_lines,
)

runner = CliRunner()

_API = "http://localhost:8000"
_BROKER = f"{_API}/v1/tenants/acme/pact-broker"
_STUBS = f"{_API}/v1/tenants/acme/pact-stubs"

_ANSWER = {
    "id": "s-1",
    "provider": "Billing Service",
    "provider_slug": "billing-service",
    "name": "main-deployed",
    "sources": [{"kind": "main"}, {"kind": "deployed"}],
    "source_tokens": ["main", "deployed"],
    "source_labels": ["All consumers · latest on main", "Whatever is deployed"],
    "fallback": "spec",
    "fallback_mock": {"project": "billing-api", "version": "2.7.0"},
    "path": "/acme/~pacts/billing-service/main-deployed",
    "url": "https://mock.apiome.dev/acme/~pacts/billing-service/main-deployed",
    "created_at": "2026-11-28T12:00:00Z",
    "updated_at": "2026-11-28T12:00:00Z",
    "updated_by_label": "ci",
    "created": True,
    "report": {
        "pacts": [
            {
                "consumer": "Orders UI",
                "consumer_version": "3.4.0",
                "sha": "a" * 64,
                "interactions": 2,
                "sources": ["main"],
            }
        ],
        "interactions": [
            {
                "consumer": "Orders UI",
                "consumer_version": "3.4.0",
                "description": "an invoice",
                "method": "GET",
                "path": "/invoices/7",
                "status": 200,
                "states": ["invoice 7 exists"],
            },
            {
                "consumer": "Orders UI",
                "consumer_version": "3.4.0",
                "description": "no invoice",
                "method": "GET",
                "path": "/invoices/7",
                "status": 404,
                "states": ["no invoice exists"],
            },
        ],
        "skipped": [
            {
                "reason": "No consumer version with a pact for this provider is deployed anywhere.",
                "source": "deployed",
            },
            {
                "reason": "It is a message, which has no HTTP request to answer.",
                "consumer": "Orders UI",
                "consumer_version": "3.4.0",
                "description": "an invoice was paid",
            },
        ],
        "notes": [],
        "scenarios": ["invoice 7 exists", "no invoice exists"],
    },
}


@pytest.fixture(autouse=True)
def broker_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the variables Pact tooling reads; nothing from the developer's shell."""
    for name in (
        "APIOME_API_KEY",
        "APIOME_BASE_URL",
        "APIOME_TENANT_ID",
        "PACT_BROKER_USERNAME",
        "PACT_BROKER_PASSWORD",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PACT_BROKER_BASE_URL", _BROKER)
    monkeypatch.setenv("PACT_BROKER_TOKEN", "broker-token")


def _invoke(*args: str) -> Any:
    return runner.invoke(app, ["pact", "stub", *args])


def test_stub_saves_the_stub_and_prints_what_it_serves(httpx_mock: Any) -> None:
    httpx_mock.add_response(
        method="PUT", url=f"{_STUBS}/Billing%20Service/main-deployed", json=_ANSWER
    )
    result = _invoke(
        "--provider",
        "Billing Service",
        "--pacts",
        "main,deployed",
        "--fallback-mock",
        "billing-api/2.7.0",
    )
    assert result.exit_code == EXIT_SUCCESS, result.output
    sent = httpx_mock.get_requests()[0]
    assert sent.headers["X-API-Key"] == "broker-token"
    assert json.loads(sent.content) == {
        "sources": [{"kind": "main"}, {"kind": "deployed"}],
        "fallback": "spec",
        "fallback_mock": {"project": "billing-api", "version": "2.7.0"},
    }
    assert (
        "Created stub main-deployed for Billing Service: 2 interactions from 1 pact."
        in result.output
    )
    assert (
        "URL: https://mock.apiome.dev/acme/~pacts/billing-service/main-deployed"
        in result.output
    )
    assert "No match: answered by the spec mock of billing-api 2.7.0." in result.output
    assert "invoice 7 exists" in result.output
    assert "deployed — No consumer version" in result.output
    assert "Orders UI 3.4.0: an invoice was paid — It is a message" in result.output


def test_stub_with_a_name_and_a_501_fallback(httpx_mock: Any) -> None:
    answer = {
        **_ANSWER,
        "name": "orders",
        "fallback": "not-implemented",
        "fallback_mock": None,
        "created": False,
    }
    httpx_mock.add_response(
        method="PUT", url=f"{_STUBS}/billing-service/orders", json=answer
    )
    result = _invoke(
        "--provider",
        "billing-service",
        "--pacts",
        "Orders UI@3.4.0",
        "--name",
        "orders",
        "--fallback",
        "not-implemented",
    )
    assert result.exit_code == EXIT_SUCCESS, result.output
    body = json.loads(httpx_mock.get_requests()[0].content)
    assert body == {
        "sources": [{"kind": "version", "consumer": "Orders UI", "version": "3.4.0"}],
        "fallback": "not-implemented",
    }
    assert "Updated stub orders" in result.output and "No match: 501." in result.output


def test_json_output_is_the_servers_answer(httpx_mock: Any) -> None:
    httpx_mock.add_response(method="PUT", json=_ANSWER)
    result = runner.invoke(
        app,
        [
            "--json",
            "pact",
            "stub",
            "--provider",
            "x",
            "--pacts",
            "main",
            "--fallback",
            "not-implemented",
        ],
    )
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert json.loads(result.output)["report"]["scenarios"] == [
        "invoice 7 exists",
        "no invoice exists",
    ]


def test_delete_stops_serving_the_stub(httpx_mock: Any) -> None:
    httpx_mock.add_response(
        method="DELETE", url=f"{_STUBS}/billing-service/main", status_code=204
    )
    result = _invoke("--provider", "billing-service", "--name", "main", "--delete")
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "Deleted stub main of billing-service." in result.output


@pytest.mark.parametrize(
    "args",
    [
        ["--provider", "x"],
        ["--provider", "x", "--pacts", "latest", "--fallback", "not-implemented"],
        ["--provider", "x", "--pacts", "main,main", "--fallback", "not-implemented"],
        [
            "--provider",
            "x",
            "--pacts",
            "main",
            "--name",
            "Bad Name",
            "--fallback",
            "not-implemented",
        ],
        ["--provider", "x", "--pacts", "main"],
        ["--provider", "x", "--pacts", "main", "--fallback-mock", "billing-api"],
        ["--provider", "x", "--pacts", "main", "--fallback", "proxy"],
        ["--provider", "x", "--delete"],
    ],
)
def test_bad_flags_are_refused_before_any_request(
    httpx_mock: Any, args: list[str]
) -> None:
    result = _invoke(*args)
    assert result.exit_code != EXIT_SUCCESS
    assert httpx_mock.get_requests() == []


def test_a_server_refusal_exits_1_with_its_message(httpx_mock: Any) -> None:
    httpx_mock.add_response(
        method="PUT",
        status_code=404,
        json={
            "detail": {
                "code": "pacticipant-not-found",
                "message": "No pacticipant 'nobody'.",
            }
        },
    )
    result = _invoke(
        "--provider", "nobody", "--pacts", "main", "--fallback", "not-implemented"
    )
    assert result.exit_code == EXIT_ERROR
    assert "No pacticipant 'nobody'." in result.output


def test_the_helpers() -> None:
    assert parse_sources(["main, deployed:production", "me@corp@1.0"]) == [
        {"kind": "main"},
        {"kind": "deployed", "environment": "production"},
        {"kind": "version", "consumer": "me@corp", "version": "1.0"},
    ]
    assert (
        default_name([{"kind": "main"}, {"kind": "deployed", "environment": "Prod EU"}])
        == "main-deployed-prod-eu"
    )
    assert (
        default_name([{"kind": "version", "consumer": "Orders UI", "version": "3.4.0"}])
        == "orders-ui-3-4-0"
    )
    assert (
        default_name([{"kind": "version", "consumer": "???", "version": "!"}]) == "stub"
    )
    assert fallback_mock(None) is None
    assert fallback_mock("billing-api/2.7.0/rc") == {
        "project": "billing-api",
        "version": "2.7.0/rc",
    }
    with pytest.raises(ValueError):
        parse_sources(["x"] * 0)
    with pytest.raises(ValueError):
        parse_sources([",".join(f"c{i}@1" for i in range(11))])
    markdown = report_lines(_ANSWER, "markdown")
    assert "- Orders UI 3.4.0 — 2 interactions (main)" in markdown
