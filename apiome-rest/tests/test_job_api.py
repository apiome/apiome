"""The job API contract's helpers (JOB-1.7, #7905): Prefer, the wait, the resource, ETags."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import List, Optional

import pytest
from pydantic import BaseModel, Field

from app import job_api
from app.config import settings
from app.job_api import (
    conditional_response,
    etag_for,
    etag_matches,
    job_resource,
    job_retry_after,
    parse_prefer_wait,
    respond_after_wait,
    submit_responses,
    submit_wait_seconds,
    wait_for_job,
)
from app.job_contract import Job, JobState

_NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def _job(state: JobState = JobState.QUEUED, **changes) -> Job:
    """A stored job in ``state``."""
    base = dict(
        id="11111111-1111-1111-1111-111111111111",
        kind="import.spec",
        state=state,
        tenant_id="22222222-2222-2222-2222-222222222222",
        priority=0,
        payload={"secret": "never shown"},
        payload_version=1,
        idempotency_key="import.spec:k",
        attempts=1 if state is not JobState.QUEUED else 0,
        max_attempts=1,
        retry_at=_NOW,
        created_at=_NOW,
    )
    base.update(changes)
    return Job(**base)


class _Body(BaseModel):
    """A stand-in result body."""

    job_id: str
    state: str


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    monkeypatch.setattr(settings, "job_submit_wait_seconds", 2.0)
    monkeypatch.setattr(settings, "job_submit_max_wait_seconds", 10.0)
    monkeypatch.setattr(settings, "job_poll_retry_after_seconds", 2)


# -- Prefer ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "header, expected",
    [
        (None, None),
        ("", None),
        ("wait=5", 5.0),
        ("WAIT = 1.5", 1.5),
        ('wait="3"', 3.0),
        ("respond-async, wait=4", 4.0),
        ("respond-async", 0.0),
        ("return=minimal", None),
        ("wait=soon", None),
        ("handling=lenient; foo, wait=7", 7.0),
    ],
)
def test_parse_prefer_wait(header, expected):
    assert parse_prefer_wait(header) == expected


def test_the_wait_defaults_and_is_capped():
    assert submit_wait_seconds(None) == 2.0
    assert submit_wait_seconds("wait=0") == 0.0
    assert submit_wait_seconds("wait=8") == 8.0
    assert submit_wait_seconds("wait=600") == 10.0
    assert submit_wait_seconds("respond-async") == 0.0


# -- the resource ---------------------------------------------------------------------------------


def test_the_resource_hides_the_payload_and_links_the_job():
    resource = job_resource(_job(JobState.FAILED, last_error="boom", finished_at=_NOW))
    data = json.loads(resource.model_dump_json())
    assert data["state"] == "failed" and data["done"] is True and data["error"] == "boom"
    assert data["links"] == {
        "self": "/v1/jobs/11111111-1111-1111-1111-111111111111",
        "cancel": "/v1/jobs/11111111-1111-1111-1111-111111111111/cancel",
    }
    assert "payload" not in data and "secret" not in json.dumps(data)
    assert "idempotency_key" not in data and "leased_by" not in data


def test_progress_is_known_only_once_succeeded():
    assert job_resource(_job(JobState.RUNNING)).progress is None
    assert job_resource(_job(JobState.SUCCEEDED, finished_at=_NOW)).progress == 100


def test_retry_after_is_none_once_finished_and_honours_a_later_retry():
    assert job_retry_after(_job(JobState.SUCCEEDED)) is None
    assert job_retry_after(_job(JobState.RUNNING), now=_NOW) == 2
    later = _job(JobState.QUEUED, retry_at=_NOW + timedelta(seconds=30))
    assert job_retry_after(later, now=_NOW) == 30
    far = _job(JobState.QUEUED, retry_at=_NOW + timedelta(hours=2))
    assert job_retry_after(far, now=_NOW) == 300


# -- the wait -------------------------------------------------------------------------------------


class _Clock:
    """A clock that only moves when the code under test sleeps."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: List[float] = []

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


async def test_the_wait_returns_as_soon_as_the_job_finishes():
    clock = _Clock()
    states = iter([JobState.QUEUED, JobState.RUNNING, JobState.SUCCEEDED])

    def _get(_job_id: str) -> Optional[Job]:
        return _job(next(states))

    job = await wait_for_job("j", 5, get=_get, sleep=clock.sleep, monotonic=clock.monotonic)
    assert job.state is JobState.SUCCEEDED
    assert clock.sleeps == [0.05, 0.1]


async def test_the_wait_gives_up_at_its_deadline():
    clock = _Clock()
    job = await wait_for_job(
        "j", 1.0, get=lambda _id: _job(JobState.RUNNING), sleep=clock.sleep, monotonic=clock.monotonic
    )
    assert job.state is JobState.RUNNING
    assert clock.now == pytest.approx(1.0)


async def test_a_zero_wait_reads_once_and_a_missing_job_is_none():
    clock = _Clock()
    calls: List[str] = []

    def _get(job_id: str) -> Optional[Job]:
        calls.append(job_id)
        return _job(JobState.QUEUED)

    await wait_for_job("j", 0, get=_get, sleep=clock.sleep, monotonic=clock.monotonic)
    assert calls == ["j"] and clock.sleeps == []
    assert await wait_for_job("j", 5, get=lambda _id: None, sleep=clock.sleep, monotonic=clock.monotonic) is None


# -- submit-and-wait ------------------------------------------------------------------------------


def _waiter(job: Optional[Job], seen: Optional[list] = None):
    async def _wait(job_id: str, seconds: float) -> Optional[Job]:
        if seen is not None:
            seen.append(seconds)
        return job

    return _wait


async def test_a_job_finished_in_the_wait_answers_200_with_the_result():
    seen: list = []

    async def _finished(job: Job) -> _Body:
        return _Body(job_id=job.id, state="completed")

    response = await respond_after_wait(
        "j",
        prefer="wait=4",
        accepted=_Body(job_id="j", state="queued"),
        finished=_finished,
        wait=_waiter(_job(JobState.SUCCEEDED, finished_at=_NOW), seen),
    )
    assert response.status_code == 200
    assert json.loads(response.body)["state"] == "completed"
    assert response.headers["Preference-Applied"] == "wait=4"
    assert "Location" not in response.headers
    assert seen == [4.0]


async def test_a_job_still_running_answers_202_with_location_and_retry_after():
    async def _finished(_job: Job) -> _Body:
        raise AssertionError("not finished")

    response = await respond_after_wait(
        "j",
        prefer=None,
        accepted=_Body(job_id="j", state="queued"),
        finished=_finished,
        wait=_waiter(_job(JobState.RUNNING)),
    )
    assert response.status_code == 202
    assert json.loads(response.body) == {"job_id": "j", "state": "queued"}
    assert response.headers["Location"] == "/v1/jobs/j"
    assert response.headers["Retry-After"] == "2"
    assert "Preference-Applied" not in response.headers


async def test_a_result_not_readable_yet_is_still_a_202():
    async def _finished(_job: Job) -> None:
        return None

    response = await respond_after_wait(
        "j",
        prefer="respond-async",
        accepted=_Body(job_id="j", state="queued"),
        finished=_finished,
        wait=_waiter(_job(JobState.SUCCEEDED, finished_at=_NOW)),
    )
    assert response.status_code == 202
    assert response.headers["Preference-Applied"] == "wait=0"


# -- status reads ---------------------------------------------------------------------------------


class _Request:
    """The one thing :func:`conditional_response` reads from a request."""

    def __init__(self, if_none_match: Optional[str] = None) -> None:
        self.headers = {"if-none-match": if_none_match} if if_none_match else {}


def test_etags_follow_the_body():
    a = etag_for(_Body(job_id="j", state="queued"))
    assert a == etag_for(_Body(job_id="j", state="queued"))
    assert a != etag_for(_Body(job_id="j", state="running"))
    assert a.startswith('W/"')


@pytest.mark.parametrize(
    "header, matches",
    [(None, False), ("*", True), ('"abc"', True), ('W/"abc"', True), ('"x", W/"abc"', True), ('"x"', False)],
)
def test_etag_matching_is_weak(header, matches):
    assert etag_matches(header, 'W/"abc"') is matches


def test_an_unchanged_status_is_a_304_and_a_changed_one_a_200():
    body = _Body(job_id="j", state="running")
    first = conditional_response(_Request(), body, retry_after=2)
    assert first.status_code == 200 and first.headers["Retry-After"] == "2"
    etag = first.headers["ETag"]

    again = conditional_response(_Request(etag), body, retry_after=2)
    assert again.status_code == 304 and again.body == b"" and again.headers["ETag"] == etag

    changed = conditional_response(_Request(etag), _Body(job_id="j", state="completed"), retry_after=None)
    assert changed.status_code == 200 and "Retry-After" not in changed.headers


def test_submit_responses_document_both_outcomes():
    responses = submit_responses(_Body, _Body)
    assert set(responses) == {200, 202}
    assert {"Location", "Retry-After"} <= set(responses[202]["headers"])


def test_the_module_lists_what_it_exports():
    for name in job_api.__all__:
        assert hasattr(job_api, name), name


class _AliasedBody(BaseModel):
    """A body whose field has a camelCase serialization alias."""

    job_id: str = Field(serialization_alias="jobId")


async def test_bodies_can_be_written_with_their_aliases():
    """JOB-1.17 (#8000): a camelCase operation keeps its wire names in 200 and 202."""

    async def _finished(job: Job) -> _AliasedBody:
        return _AliasedBody(job_id=job.id)

    done = await respond_after_wait(
        "j",
        prefer=None,
        accepted=_AliasedBody(job_id="j"),
        finished=_finished,
        wait=_waiter(_job(JobState.SUCCEEDED, finished_at=_NOW)),
        by_alias=True,
    )
    assert json.loads(done.body) == {"jobId": _job(JobState.SUCCEEDED).id}
    pending = await respond_after_wait(
        "j",
        prefer=None,
        accepted=_AliasedBody(job_id="j"),
        finished=_finished,
        wait=_waiter(_job(JobState.RUNNING)),
        by_alias=True,
    )
    assert pending.status_code == 202
    assert json.loads(pending.body) == {"jobId": "j"}
