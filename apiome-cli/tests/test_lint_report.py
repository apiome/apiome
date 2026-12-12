"""Following a lint run (JOB-1.15, #7998): :func:`apiome_cli.lint_report.fetch_lint_report`."""

from __future__ import annotations

import pytest
import typer

from apiome_cli.client.http import RestClient
from apiome_cli.exit_codes import EXIT_ERROR
from apiome_cli.lint_report import fetch_lint_report

_BASE = "http://localhost:8000"
_LINT = "/v1/versions/acme/p1/r1/lint"
_RUN = "/v1/versions/acme/p1/r1/lint/runs/j1"
_ACCEPTED = {"job_id": "j1", "state": "queued", "status_path": _RUN}


class _Clock:
    """A clock that moves only when the poll sleeps."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> RestClient:
    from apiome_cli.config import load_settings

    monkeypatch.setenv("APIOME_API_KEY", "test-key")
    monkeypatch.setenv("APIOME_BASE_URL", _BASE)
    return RestClient(load_settings())


def _fetch(client: RestClient, clock: _Clock, **kwargs):
    return fetch_lint_report(client, _LINT, sleep=clock.sleep, monotonic=clock.monotonic, **kwargs)


def test_a_finished_report_is_returned_as_is(httpx_mock, client) -> None:
    httpx_mock.add_response(url=f"{_BASE}{_LINT}", json={"score": 90})
    assert _fetch(client, _Clock()) == {"score": 90}


def test_a_lint_run_is_followed_with_retry_after(httpx_mock, client) -> None:
    clock = _Clock()
    httpx_mock.add_response(url=f"{_BASE}{_LINT}", status_code=202, json=_ACCEPTED)
    httpx_mock.add_response(
        url=f"{_BASE}{_RUN}",
        json={"job_id": "j1", "state": "running", "done": False},
        headers={"Retry-After": "3"},
    )
    httpx_mock.add_response(
        url=f"{_BASE}{_RUN}", json={"job_id": "j1", "state": "succeeded", "done": True, "report": {"score": 7}}
    )
    assert _fetch(client, clock) == {"score": 7}
    assert clock.sleeps == [3.0]


def test_a_cancelled_run_exits_1(httpx_mock, client) -> None:
    httpx_mock.add_response(url=f"{_BASE}{_LINT}", status_code=202, json=_ACCEPTED)
    httpx_mock.add_response(url=f"{_BASE}{_RUN}", json={"job_id": "j1", "state": "cancelled", "done": True})
    with pytest.raises(typer.Exit) as raised:
        _fetch(client, _Clock())
    assert raised.value.exit_code == EXIT_ERROR


def test_a_run_still_going_at_the_timeout_exits_1(httpx_mock, client) -> None:
    httpx_mock.add_response(url=f"{_BASE}{_LINT}", status_code=202, json=_ACCEPTED)
    httpx_mock.add_response(
        url=f"{_BASE}{_RUN}", json={"job_id": "j1", "state": "running", "done": False}, is_reusable=True
    )
    with pytest.raises(typer.Exit) as raised:
        _fetch(client, _Clock(), timeout=5.0)
    assert raised.value.exit_code == EXIT_ERROR


def test_a_202_without_a_status_path_exits_1(httpx_mock, client) -> None:
    httpx_mock.add_response(url=f"{_BASE}{_LINT}", status_code=202, json={"job_id": "j1"})
    with pytest.raises(typer.Exit) as raised:
        _fetch(client, _Clock())
    assert raised.value.exit_code == EXIT_ERROR
