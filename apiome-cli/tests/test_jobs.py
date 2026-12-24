"""The shared job behaviour and ``apiome jobs`` — JOB-1.7 (#7905)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
import typer
from pytest_httpx import HTTPXMock
from typer.testing import CliRunner

from apiome_cli.client.http import RestClient
from apiome_cli.config import CliSettings
from apiome_cli.exit_codes import EXIT_ERROR, EXIT_SUCCESS, EXIT_USAGE
from apiome_cli.import_.upload import resolve_import_result
from apiome_cli.job_wait import (
    format_job_timeout,
    poll_status,
    retry_after_seconds,
    submit_headers,
    wait_for_job,
)
from apiome_cli.main import app

runner = CliRunner()

_HOST = "http://localhost:8000"
_JOB_ID = "11111111-2222-3333-4444-555555555555"
_JOB_URL = f"{_HOST}/v1/jobs/{_JOB_ID}"


@pytest.fixture
def api_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APIOME_API_KEY", "test-key")
    monkeypatch.setenv("APIOME_BASE_URL", _HOST)
    monkeypatch.setenv("APIOME_TENANT_ID", "acme-corp")


def _job(state: str = "running", **extra: Any) -> dict[str, Any]:
    return {
        "id": _JOB_ID,
        "kind": "import.spec",
        "state": state,
        "done": state in ("succeeded", "failed", "cancelled"),
        "progress": None,
        "attempts": 1,
        "max_attempts": 1,
        "cancel_requested": False,
        "result": None,
        "result_ref": None,
        "error": None,
        "created_at": "2026-12-10T12:00:00Z",
        "finished_at": None,
        "links": {"self": f"/v1/jobs/{_JOB_ID}", "cancel": f"/v1/jobs/{_JOB_ID}/cancel"},
        **extra,
    }


class _Clock:
    """A clock that moves only when the code sleeps; records every pause."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _client() -> RestClient:
    return RestClient(CliSettings(base_url=_HOST, api_key="k"))


# -- the shared behaviour -------------------------------------------------------------------------


def test_no_wait_asks_for_an_immediate_202() -> None:
    assert submit_headers(True) == {}
    assert submit_headers(False) == {"Prefer": "respond-async"}


@pytest.mark.parametrize(
    ("header", "expected"),
    [(None, None), ("2", 2.0), ("0.5", 0.5), ("600", 60.0), ("-1", None), ("Wed, 21 Oct 2026 07:28:00 GMT", None)],
)
def test_retry_after(header: str | None, expected: float | None) -> None:
    headers = {"Retry-After": header} if header is not None else {}
    assert retry_after_seconds(httpx.Response(200, headers=headers)) == expected


def test_polling_honours_retry_after_and_sends_the_etag_back(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=_JOB_URL, json=_job("queued"), headers={"ETag": 'W/"a"', "Retry-After": "3"})
    httpx_mock.add_response(
        url=_JOB_URL, status_code=304, headers={"ETag": 'W/"a"', "Retry-After": "3"}, match_headers={"If-None-Match": 'W/"a"'}
    )
    httpx_mock.add_response(url=_JOB_URL, json=_job("succeeded"), match_headers={"If-None-Match": 'W/"a"'})
    clock = _Clock()

    outcome = poll_status(
        _client(),
        f"/v1/jobs/{_JOB_ID}",
        is_done=lambda payload: payload["state"] == "succeeded",
        timeout=60,
        poll_interval=1.0,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )

    assert outcome.done and outcome.payload["state"] == "succeeded" and outcome.polls == 3
    assert clock.sleeps == [3.0, 3.0]


def test_polling_stops_at_the_timeout(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=_JOB_URL, json=_job("running"), is_reusable=True)
    clock = _Clock()
    outcome = poll_status(
        _client(),
        f"/v1/jobs/{_JOB_ID}",
        is_done=lambda _payload: False,
        timeout=2.5,
        poll_interval=1.0,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    assert not outcome.done and outcome.polls == 3 and clock.now == pytest.approx(2.5)


def test_wait_for_job_returns_a_succeeded_job(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=_JOB_URL, json=_job("succeeded", result={"state": "completed"}))
    clock = _Clock()
    job = wait_for_job(_client(), _JOB_ID, no_progress=True, sleep=clock.sleep, monotonic=clock.monotonic)
    assert job["result"] == {"state": "completed"}


@pytest.mark.parametrize("state", ["failed", "cancelled"])
def test_wait_for_job_exits_1_when_the_job_did_not_succeed(
    httpx_mock: HTTPXMock, state: str, capsys: pytest.CaptureFixture[str]
) -> None:
    httpx_mock.add_response(url=_JOB_URL, json=_job(state, error="boom" if state == "failed" else None))
    clock = _Clock()
    with pytest.raises(typer.Exit) as exc:
        wait_for_job(_client(), _JOB_ID, no_progress=True, sleep=clock.sleep, monotonic=clock.monotonic)
    assert exc.value.exit_code == EXIT_ERROR
    assert f"Job {_JOB_ID} {state}" in capsys.readouterr().err


def test_wait_for_job_timeout_says_how_to_keep_waiting(
    httpx_mock: HTTPXMock, capsys: pytest.CaptureFixture[str]
) -> None:
    httpx_mock.add_response(url=_JOB_URL, json=_job("running"), is_reusable=True)
    clock = _Clock()
    with pytest.raises(typer.Exit) as exc:
        wait_for_job(_client(), _JOB_ID, timeout=2, no_progress=True, sleep=clock.sleep, monotonic=clock.monotonic)
    assert exc.value.exit_code == EXIT_ERROR
    assert format_job_timeout(2, _JOB_ID, "running") in capsys.readouterr().err


def test_format_job_timeout_queued_names_the_worker() -> None:
    message = format_job_timeout(120, "j", "queued")
    assert "still queued after 120 seconds" in message
    assert "apiome-worker" in message
    assert "APIOME_REST_ROLE=all" in message
    assert "apiome-worker" not in format_job_timeout(120, "j", "running")


def test_format_job_timeout() -> None:
    assert format_job_timeout(1, "j", None) == (
        "Job j is still unknown after 1 second. Keep waiting with: apiome jobs show j --wait"
    )


# -- an import answered within the server's wait --------------------------------------------------


def _import_status(state: str, **extra: Any) -> dict[str, Any]:
    return {
        "job_id": _JOB_ID,
        "state": state,
        "percent": 100,
        "events": [],
        "summary": {},
        "result": {"project_slug": "payments-api", "version_id": "1.0.0"} if state == "completed" else None,
        **extra,
    }


def test_an_import_answered_200_is_complete_without_polling() -> None:
    response = httpx.Response(200, json=_import_status("completed"))
    resolution = resolve_import_result(response, _client(), "acme-corp", timeout=10, no_progress=True)
    assert resolution.kind == "completed"
    assert resolution.payload == {"project_slug": "payments-api", "version_id": "1.0.0", "job_id": _JOB_ID}


def test_an_import_answered_200_as_failed_exits_with_its_code(capsys: pytest.CaptureFixture[str]) -> None:
    response = httpx.Response(
        200,
        json=_import_status(
            "failed", error={"code": "PARSE_FAILED", "category": "input", "message": "bad document"}
        ),
    )
    with pytest.raises(typer.Exit) as exc:
        resolve_import_result(response, _client(), "acme-corp", timeout=10, no_progress=True)
    assert exc.value.exit_code != EXIT_SUCCESS
    assert "Import failed" in capsys.readouterr().err


def test_an_import_answered_200_without_a_job_is_an_error() -> None:
    with pytest.raises(typer.Exit) as exc:
        resolve_import_result(httpx.Response(200, json=[]), _client(), "acme-corp", timeout=10, no_progress=True)
    assert exc.value.exit_code == EXIT_ERROR


# -- apiome jobs ----------------------------------------------------------------------------------


@pytest.mark.usefixtures("api_key_env")
def test_jobs_show_prints_the_job(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=_JOB_URL, json=_job("running"))
    result = runner.invoke(app, ["jobs", "show", _JOB_ID])
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "import.spec" in result.output and "running" in result.output


@pytest.mark.usefixtures("api_key_env")
def test_jobs_show_json(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=_JOB_URL, json=_job("succeeded"))
    result = runner.invoke(app, ["--json", "jobs", "show", _JOB_ID])
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert json.loads(result.output)["state"] == "succeeded"


@pytest.mark.usefixtures("api_key_env")
def test_jobs_show_wait_exits_1_for_a_failed_job(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=_JOB_URL, json=_job("failed", error="boom"))
    result = runner.invoke(app, ["jobs", "show", _JOB_ID, "--wait", "--poll-interval", "0.1"])
    assert result.exit_code == EXIT_ERROR


@pytest.mark.usefixtures("api_key_env")
def test_jobs_show_an_unknown_job_exits_2(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(url=_JOB_URL, status_code=404, json={"detail": "Job not found"})
    result = runner.invoke(app, ["jobs", "show", _JOB_ID])
    assert result.exit_code == EXIT_USAGE


@pytest.mark.usefixtures("api_key_env")
def test_jobs_list_sends_filters_and_offers_the_next_page(httpx_mock: HTTPXMock) -> None:
    httpx_mock.add_response(
        url=f"{_HOST}/v1/tenants/acme-corp/jobs?limit=10&state=running&state=queued&kind=import.spec",
        json={"jobs": [_job("running")], "limit": 10, "has_more": True, "next_cursor": "abc"},
    )
    result = runner.invoke(
        app,
        ["jobs", "list", "--limit", "10", "--state", "running", "--state", "queued", "--kind", "import.spec"],
    )
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert "apiome jobs list --cursor abc" in result.output


@pytest.mark.usefixtures("api_key_env")
def test_jobs_list_refuses_an_unknown_state() -> None:
    result = runner.invoke(app, ["jobs", "list", "--state", "done"])
    assert result.exit_code == EXIT_USAGE


@pytest.mark.usefixtures("api_key_env")
@pytest.mark.parametrize(
    ("state", "message"),
    [
        ("cancelled", "cancelled."),
        ("running", "asked to stop"),
        ("succeeded", "already finished"),
    ],
)
def test_jobs_cancel_says_what_happened(httpx_mock: HTTPXMock, state: str, message: str) -> None:
    httpx_mock.add_response(method="POST", url=f"{_JOB_URL}/cancel", json=_job(state, cancel_requested=state == "running"))
    result = runner.invoke(app, ["jobs", "cancel", _JOB_ID])
    assert result.exit_code == EXIT_SUCCESS, result.output
    assert message in result.output
