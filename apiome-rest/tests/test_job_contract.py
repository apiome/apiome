"""The pure rules of the job contract (JOB-1.1, #7899): states, back-off, limits, keys and kinds.

The queue behaviour itself is in ``tests/test_job_queue.py``.
"""

from __future__ import annotations

import random

import pytest

from app.job_contract import (
    MAX_ERROR_CHARS,
    MAX_IDEMPOTENCY_KEY_CHARS,
    TERMINAL_STATES,
    TRANSITIONS,
    BackoffPolicy,
    InvalidTransitionError,
    JobKind,
    JobKindRegistry,
    JobState,
    PayloadTooLargeError,
    check_transition,
    claimable_kinds,
    encode_bounded,
    failure_outcome,
    idempotency_key,
    truncate_error,
)
from app.job_queue_pg import PostgresJobQueue


def test_one_state_vocabulary():
    """The five states and no others."""
    assert [s.value for s in JobState] == ["queued", "running", "succeeded", "failed", "cancelled"]
    assert set(TRANSITIONS) == set(JobState)


@pytest.mark.parametrize(
    "current,target",
    [
        ("queued", "running"),
        ("queued", "cancelled"),
        ("running", "queued"),
        ("running", "succeeded"),
        ("running", "failed"),
        ("running", "cancelled"),
    ],
)
def test_allowed_transitions(current, target):
    """The moves the contract allows."""
    check_transition(JobState(current), JobState(target))


@pytest.mark.parametrize(
    "current,target",
    [
        ("queued", "succeeded"),
        ("queued", "failed"),
        ("succeeded", "queued"),
        ("failed", "running"),
        ("cancelled", "queued"),
    ],
)
def test_refused_transitions(current, target):
    """A job never skips running to finish, and a finished job never moves again."""
    with pytest.raises(InvalidTransitionError):
        check_transition(JobState(current), JobState(target))


def test_terminal_states_have_no_exits():
    """Terminal means terminal."""
    assert all(not TRANSITIONS[s] for s in TERMINAL_STATES)


def test_backoff_grows_and_caps():
    """Without jitter the delay doubles from the base and stops at the cap."""
    policy = BackoffPolicy(base_seconds=5, factor=2, max_seconds=30, jitter=0)
    assert [policy.delay_seconds(n) for n in (0, 1, 2, 3, 4, 10)] == [5, 5, 10, 20, 30, 30]


def test_backoff_jitter_stays_within_share():
    """Jitter takes at most ``jitter`` of the delay off and never goes negative."""
    policy = BackoffPolicy(base_seconds=100, jitter=0.5)
    rng = random.Random(3)
    delays = [policy.delay_seconds(1, rng) for _ in range(200)]
    assert all(50 <= d <= 100 for d in delays) and len(set(delays)) > 1
    assert 0 <= BackoffPolicy(jitter=5).delay_seconds(1, rng) <= 5


def test_encode_bounded():
    """Compact, sorted JSON within the limit; over it or not JSON is refused."""
    assert encode_bounded({"b": 1, "a": [1, 2]}, 100, "payload") == '{"a":[1,2],"b":1}'
    with pytest.raises(PayloadTooLargeError, match="payload is 8 bytes; the limit is 7"):
        encode_bounded({"a": 12}, 7, "payload")
    with pytest.raises(TypeError):
        encode_bounded({"a": object()}, 100, "payload")


def test_truncate_error():
    """Errors keep their message, empty ones their type name, long ones are cut."""
    assert truncate_error(RuntimeError("boom")) == "boom"
    assert truncate_error(KeyError()) == "KeyError"
    assert truncate_error(None) == ""
    long = truncate_error("x" * (MAX_ERROR_CHARS + 50))
    assert len(long) == MAX_ERROR_CHARS and long.endswith("…")


def test_idempotency_key():
    """Stable, kind-prefixed, order-sensitive and bounded; parts are required."""
    a = idempotency_key("export.webhook", "run-1", 2)
    assert a == idempotency_key("export.webhook", "run-1", 2)
    assert a.startswith("export.webhook:")
    assert a != idempotency_key("export.webhook", 2, "run-1")
    assert a != idempotency_key("export.git", "run-1", 2)
    assert idempotency_key("k", None) != idempotency_key("k", "")
    assert len(idempotency_key("k" * 300, 1)) == MAX_IDEMPOTENCY_KEY_CHARS
    with pytest.raises(ValueError):
        idempotency_key("export.webhook")


def test_job_kind_validation_and_reads():
    """Kinds check their settings and say which payload versions they read."""
    kind = JobKind("x.y", payload_version=3, min_payload_version=2)
    assert [kind.reads(v) for v in (1, 2, 3, 4)] == [False, True, True, False]
    for bad in (
        dict(name=" "),
        dict(name="a", payload_version=1, min_payload_version=2),
        dict(name="a", min_payload_version=0),
        dict(name="a", max_attempts=0),
        dict(name="a", lease_seconds=4),
    ):
        with pytest.raises(ValueError):
            JobKind(**bad)


def test_registry():
    """A registry holds one definition per name."""
    a = JobKind("a.run")
    registry = JobKindRegistry([a])
    registry.register(JobKind("a.run"))  # the same settings again is fine
    assert "a.run" in registry and registry.get("a.run") is a and registry.get("b") is None
    assert len(registry) == 1 and list(registry) == [a]
    with pytest.raises(ValueError):
        registry.register(JobKind("a.run", max_attempts=9))
    assert claimable_kinds(registry) == [("a.run", 1, 1, 60)]


@pytest.mark.parametrize(
    "attempt,max_attempts,retryable,expected",
    [(1, 3, True, "queued"), (2, 3, True, "queued"), (3, 3, True, "failed"), (1, 3, False, "failed")],
)
def test_failure_outcome(attempt, max_attempts, retryable, expected):
    """Retry while attempts remain and the error is retryable."""
    assert failure_outcome(attempt, max_attempts, retryable=retryable) is JobState(expected)


@pytest.mark.parametrize("table", ["", "Job", "apiome.job; DROP TABLE x", "a.b.c", "1job"])
def test_postgres_queue_refuses_unsafe_table_names(table):
    """The table name is interpolated into SQL, so only plain identifiers are accepted."""
    with pytest.raises(ValueError):
        PostgresJobQueue(lambda: None, table=table)


def test_postgres_queue_rejects_bad_tenant_before_sql():
    """A tenant id that is not a UUID is refused without touching the database."""
    from app.job_contract import NewJob

    queue = PostgresJobQueue(lambda: pytest.fail("no connection expected"), table="apiome.job")
    with pytest.raises(ValueError, match="tenant_id"):
        queue.enqueue(NewJob(kind="a", idempotency_key="k", tenant_id="nope"), JobKind("a"))
    assert queue.get("not-a-uuid") is None
    assert queue.claim("w", [], limit=1) == []
