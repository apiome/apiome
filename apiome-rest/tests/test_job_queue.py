"""The job contract, run against both queue implementations (JOB-1.1, #7899).

Every scenario runs on :class:`app.job_queue_memory.InMemoryJobQueue` and on
:class:`app.job_queue_pg.PostgresJobQueue`. The PostgreSQL runs need a database (``requires_db``):
each test creates the reference job table from the design page (*The job row* on
``apiome-docs/docs/admin/background-jobs.mdx``) in a scratch schema and drops it afterwards, so they
do not wait for the JOB-1.2 migration.
"""

from __future__ import annotations

import os
import random
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterator, List

import pytest

from app.job_contract import (
    BackoffPolicy,
    ClaimedJob,
    JobKind,
    JobState,
    LeaseLostError,
    NewJob,
    PayloadTooLargeError,
    idempotency_key,
)
from app.job_queue_memory import InMemoryJobQueue

#: The reference job table, as on the design page. JOB-1.2 (#7900) ships it as a migration.
REFERENCE_DDL = """
CREATE TABLE {table} (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kind             text NOT NULL,
    state            text NOT NULL
                     CHECK (state IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    tenant_id        uuid,
    priority         integer NOT NULL DEFAULT 100,
    payload          jsonb NOT NULL DEFAULT '{{}}'::jsonb,
    payload_version  integer NOT NULL DEFAULT 1,
    idempotency_key  text NOT NULL,
    attempts         integer NOT NULL DEFAULT 0,
    max_attempts     integer NOT NULL,
    retry_at         timestamptz NOT NULL DEFAULT now(),
    leased_by        text,
    leased_until     timestamptz,
    cancel_requested boolean NOT NULL DEFAULT false,
    last_error       text,
    result           jsonb,
    result_ref       text,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    started_at       timestamptz,
    finished_at      timestamptz,
    UNIQUE (kind, idempotency_key)
)
"""

EXPORT = JobKind("test.export", lease_seconds=30, max_attempts=3, backoff=BackoffPolicy(base_seconds=10, jitter=0))
SWEEP = JobKind("test.sweep", payload_version=2, min_payload_version=2)
TENANT_A = str(uuid.UUID(int=1))
TENANT_B = str(uuid.UUID(int=2))


class Harness:
    """A queue plus the two ways a test moves time: expire leases and make retries due."""

    def __init__(self, queue, expire_leases: Callable[[], None], make_due: Callable[[], None]) -> None:
        self.queue = queue
        self.expire_leases = expire_leases
        self.make_due = make_due


def _memory_harness() -> Harness:
    """An in-memory queue with a clock the test can move."""
    now = [datetime(2026, 12, 7, tzinfo=timezone.utc)]
    queue = InMemoryJobQueue(clock=lambda: now[0], rng=random.Random(7))

    def _advance() -> None:
        now[0] += timedelta(hours=2)

    return Harness(queue, _advance, _advance)


@pytest.fixture(params=["memory", pytest.param("postgres", marks=pytest.mark.requires_db)])
def harness(request) -> Iterator[Harness]:
    """Each test runs once per queue implementation."""
    if request.param == "memory":
        yield _memory_harness()
        return
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("PostgreSQL queue tests need DATABASE_URL")
    from app.database import db
    from app.job_queue_pg import PostgresJobQueue

    schema = f"job_contract_test_{uuid.uuid4().hex[:12]}"
    table = f"{schema}.job"
    conn = db.connect()
    with conn.cursor() as cursor:
        cursor.execute(f"CREATE SCHEMA {schema}")
        cursor.execute(REFERENCE_DDL.format(table=table))
    conn.commit()

    def _sql(statement: str) -> Callable[[], None]:
        def _run() -> None:
            c = db.connect()
            with c.cursor() as cursor:
                cursor.execute(statement.format(table=table))
            c.commit()

        return _run

    try:
        yield Harness(
            PostgresJobQueue(db.connect, table=table, rng=random.Random(7)),
            _sql("UPDATE {table} SET leased_until = now() - interval '1 second' WHERE state = 'running'"),
            _sql("UPDATE {table} SET retry_at = now() - interval '1 second' WHERE state = 'queued'"),
        )
    finally:
        conn = db.connect()
        conn.rollback()
        with conn.cursor() as cursor:
            cursor.execute(f"DROP SCHEMA {schema} CASCADE")
        conn.commit()


def _new(key: str, *, kind: JobKind = EXPORT, tenant: str | None = TENANT_A, **kw) -> NewJob:
    """A NewJob for ``kind`` with a key derived from ``key``."""
    return NewJob(kind=kind.name, idempotency_key=idempotency_key(kind.name, key), tenant_id=tenant, **kw)


def _claim_one(h: Harness, kinds=(EXPORT,), worker: str = "w1") -> ClaimedJob:
    """Claim exactly one job."""
    claimed = h.queue.claim(worker, list(kinds), limit=1)
    assert len(claimed) == 1
    return claimed[0]


# -- enqueue --------------------------------------------------------------------------------------


def test_enqueue_is_idempotent_per_kind(harness):
    """The same key for the same kind returns the first job; another kind gets its own job."""
    first, created = harness.queue.enqueue(_new("run-1", payload={"run": 1}), EXPORT)
    again, created_again = harness.queue.enqueue(_new("run-1", payload={"run": 2}), EXPORT)
    assert created and not created_again
    assert again.id == first.id and again.payload == {"run": 1}
    other = NewJob(kind=SWEEP.name, idempotency_key=first.idempotency_key)
    assert harness.queue.enqueue(other, SWEEP)[0].id != first.id


def test_enqueue_defaults_from_kind(harness):
    """Priority, payload version and attempt budget come from the kind."""
    job, _ = harness.queue.enqueue(_new("d"), EXPORT)
    assert job.state is JobState.QUEUED
    assert (job.priority, job.payload_version, job.max_attempts, job.attempts) == (100, 1, 3, 0)


def test_enqueue_refuses_large_payload_and_wrong_kind(harness):
    """Payloads over the limit go to object storage instead; the kind must match."""
    with pytest.raises(PayloadTooLargeError):
        harness.queue.enqueue(_new("big", payload={"blob": "x" * (64 * 1024)}), EXPORT)
    with pytest.raises(ValueError):
        harness.queue.enqueue(_new("k", kind=SWEEP), EXPORT)


def test_finished_job_is_not_enqueued_again(harness):
    """Idempotency covers work that already ran."""
    harness.queue.enqueue(_new("done"), EXPORT)
    harness.queue.complete(_claim_one(harness))
    job, created = harness.queue.enqueue(_new("done"), EXPORT)
    assert not created and job.state is JobState.SUCCEEDED


# -- claim ----------------------------------------------------------------------------------------


def test_claim_marks_running_with_lease_and_attempt(harness):
    """A claim moves the job to running, counts the attempt and leases it to the worker."""
    harness.queue.enqueue(_new("c"), EXPORT)
    claimed = _claim_one(harness)
    assert claimed.attempt == 1 and claimed.worker_id == "w1"
    stored = harness.queue.get(claimed.id)
    assert stored.state is JobState.RUNNING and stored.leased_by == "w1" and stored.leased_until is not None
    assert harness.queue.claim("w2", [EXPORT], limit=5) == []


def test_claim_order_is_priority_then_age(harness):
    """Lower priority numbers first; equal priorities oldest first."""
    harness.queue.enqueue(_new("old", tenant=None), EXPORT)
    harness.queue.enqueue(_new("urgent", tenant=None, priority=0), EXPORT)
    harness.queue.enqueue(_new("new", tenant=None), EXPORT)
    keys = []
    for _ in range(3):
        keys.append(_claim_one(harness).job.idempotency_key)
    assert keys == [idempotency_key(EXPORT.name, k) for k in ("urgent", "old", "new")]


def test_claim_caps_jobs_per_tenant_and_skips_excluded(harness):
    """One claim takes at most ``per_tenant`` jobs of a tenant and none of an excluded tenant."""
    for i in range(3):
        harness.queue.enqueue(_new(f"a{i}", tenant=TENANT_A), EXPORT)
    harness.queue.enqueue(_new("b0", tenant=TENANT_B), EXPORT)
    claimed = harness.queue.claim("w1", [EXPORT], limit=10, per_tenant=1)
    assert sorted(c.job.tenant_id for c in claimed) == [TENANT_A, TENANT_B]
    claimed = harness.queue.claim("w1", [EXPORT], limit=10, per_tenant=2, exclude_tenants=[TENANT_A])
    assert claimed == []
    claimed = harness.queue.claim("w1", [EXPORT], limit=10, per_tenant=2, exclude_tenants=["not-a-uuid"])
    assert [c.job.tenant_id for c in claimed] == [TENANT_A, TENANT_A]


def test_claim_leaves_unknown_kinds_and_versions(harness):
    """A worker only claims kinds and payload versions it reads; the rest wait for a newer worker."""
    harness.queue.enqueue(_new("v1", kind=SWEEP, payload_version=1), SWEEP)
    harness.queue.enqueue(_new("v3", kind=SWEEP, payload_version=3), SWEEP)
    harness.queue.enqueue(_new("e"), EXPORT)
    claimed = harness.queue.claim("w1", [SWEEP], limit=10, per_tenant=10)
    assert claimed == []
    newer = JobKind("test.sweep", payload_version=3, min_payload_version=1)
    assert len(harness.queue.claim("w1", [newer], limit=10, per_tenant=10)) == 2
    assert harness.queue.claim("w1", [], limit=10) == []


def test_delayed_job_waits(harness):
    """A job enqueued with a delay is not claimed before it is due."""
    harness.queue.enqueue(_new("later", delay_seconds=600), EXPORT)
    assert harness.queue.claim("w1", [EXPORT], limit=1) == []
    harness.make_due()
    assert len(harness.queue.claim("w1", [EXPORT], limit=1)) == 1


def test_concurrent_claims_never_share_a_job(harness):
    """Workers claiming at the same time get disjoint jobs."""
    for i in range(20):
        harness.queue.enqueue(_new(f"p{i}", tenant=None), EXPORT)
    got: List[str] = []
    lock = threading.Lock()

    def _worker(name: str) -> None:
        try:
            while True:
                claimed = harness.queue.claim(name, [EXPORT], limit=3, per_tenant=3)
                if not claimed:
                    return
                with lock:
                    got.extend(c.id for c in claimed)
        finally:
            _release_thread_connection()

    threads = [threading.Thread(target=_worker, args=(f"w{i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(got) == 20 and len(set(got)) == 20


def _release_thread_connection() -> None:
    """Give a test thread's database connection back (no-op without the shared handle)."""
    try:
        from app.database import db

        db.release_connections(this_thread_only=True)
    except Exception:  # noqa: BLE001 - memory runs need no database
        pass


# -- heartbeat, complete, fail, release -----------------------------------------------------------


def test_heartbeat_extends_lease_and_reports_cancel(harness):
    """The heartbeat moves the lease forward and tells the handler about a cancel request."""
    harness.queue.enqueue(_new("hb"), EXPORT)
    claimed = _claim_one(harness)
    before = harness.queue.get(claimed.id).leased_until
    beat = harness.queue.heartbeat(claimed, 300)
    assert beat.leased_until > before and beat.cancel_requested is False
    harness.queue.request_cancel(claimed.id)
    assert harness.queue.heartbeat(claimed, 300).cancel_requested is True


def test_complete_stores_small_result_and_reference(harness):
    """Success keeps a small result and an object-storage reference, and clears the lease."""
    harness.queue.enqueue(_new("ok"), EXPORT)
    claimed = _claim_one(harness)
    with pytest.raises(PayloadTooLargeError):
        harness.queue.complete(claimed, {"blob": "x" * (64 * 1024)})
    job = harness.queue.complete(claimed, {"rows": 3}, result_ref="s3://bucket/run.json")
    assert job.state is JobState.SUCCEEDED and job.result == {"rows": 3}
    assert job.result_ref == "s3://bucket/run.json" and job.leased_by is None and job.finished_at is not None


def test_fail_retries_with_backoff_then_fails_for_good(harness):
    """A failed attempt is retried after the back-off until the attempts run out."""
    harness.queue.enqueue(_new("flaky"), EXPORT)
    for attempt in (1, 2):
        claimed = _claim_one(harness)
        assert claimed.attempt == attempt
        job = harness.queue.fail(claimed, RuntimeError(f"boom {attempt}"), backoff=EXPORT.backoff)
        assert job.state is JobState.QUEUED and job.last_error == f"boom {attempt}"
        assert harness.queue.claim("w1", [EXPORT], limit=1) == []  # back-off not over yet
        harness.make_due()
    job = harness.queue.fail(_claim_one(harness), RuntimeError("boom 3"))
    assert job.state is JobState.FAILED and job.attempts == 3 and job.last_error == "boom 3"


def test_non_retryable_failure_is_terminal(harness):
    """An error another attempt cannot fix fails the job at once."""
    harness.queue.enqueue(_new("bad"), EXPORT)
    job = harness.queue.fail(_claim_one(harness), ValueError(), retryable=False)
    assert job.state is JobState.FAILED and job.last_error == "ValueError"


def test_release_hands_back_without_counting_the_attempt(harness):
    """A worker shutting down gives the job back; the attempt does not count."""
    harness.queue.enqueue(_new("rel"), EXPORT)
    job = harness.queue.release(_claim_one(harness))
    assert job.state is JobState.QUEUED and job.attempts == 0
    assert _claim_one(harness).attempt == 1


# -- leases and fencing ---------------------------------------------------------------------------


def test_expired_lease_requeues_and_fences_the_old_worker(harness):
    """An expired lease returns the job to the queue; the old worker's writes are refused."""
    harness.queue.enqueue(_new("stuck"), EXPORT)
    old = _claim_one(harness, worker="w1")
    harness.expire_leases()
    assert harness.queue.recover_expired_leases() == 1
    assert harness.queue.get(old.id).last_error == "lease expired"
    new = _claim_one(harness, worker="w2")
    assert new.attempt == 2
    for call in (
        lambda: harness.queue.heartbeat(old, 60),
        lambda: harness.queue.complete(old),
        lambda: harness.queue.fail(old, "late"),
        lambda: harness.queue.release(old),
        lambda: harness.queue.cancelled(old),
    ):
        with pytest.raises(LeaseLostError):
            call()
    assert harness.queue.complete(new).state is JobState.SUCCEEDED


def test_same_worker_reclaim_is_still_fenced_by_attempt(harness):
    """A worker that lost a lease and claimed the job again cannot write with the old claim."""
    harness.queue.enqueue(_new("same"), EXPORT)
    old = _claim_one(harness, worker="w1")
    harness.expire_leases()
    harness.queue.recover_expired_leases()
    _claim_one(harness, worker="w1")
    with pytest.raises(LeaseLostError):
        harness.queue.complete(old)


def test_expired_lease_on_last_attempt_fails(harness):
    """A job whose last attempt lost its lease fails for good."""
    kind = JobKind("test.once", max_attempts=1)
    harness.queue.enqueue(_new("once", kind=kind), kind)
    claimed = _claim_one(harness, kinds=(kind,))
    harness.expire_leases()
    assert harness.queue.recover_expired_leases() == 1
    job = harness.queue.get(claimed.id)
    assert job.state is JobState.FAILED and job.last_error == "lease expired"


def test_live_lease_is_not_recovered(harness):
    """Only expired leases are touched."""
    harness.queue.enqueue(_new("alive"), EXPORT)
    _claim_one(harness)
    assert harness.queue.recover_expired_leases() == 0


# -- cancellation ---------------------------------------------------------------------------------


def test_cancel_queued_job_is_immediate(harness):
    """A queued job is cancelled at once and never claimed."""
    job, _ = harness.queue.enqueue(_new("q"), EXPORT)
    cancelled = harness.queue.request_cancel(job.id)
    assert cancelled.state is JobState.CANCELLED and cancelled.finished_at is not None
    assert harness.queue.claim("w1", [EXPORT], limit=1) == []


def test_cancel_running_job_waits_for_its_handler(harness):
    """A running job is asked to stop; the handler finishes it as cancelled."""
    harness.queue.enqueue(_new("r"), EXPORT)
    claimed = _claim_one(harness)
    asked = harness.queue.request_cancel(claimed.id)
    assert asked.state is JobState.RUNNING and asked.cancel_requested
    assert harness.queue.cancelled(claimed).state is JobState.CANCELLED


def test_cancel_requested_job_with_expired_lease_is_cancelled(harness):
    """A job asked to stop whose worker died is cancelled, not retried."""
    harness.queue.enqueue(_new("gone"), EXPORT)
    claimed = _claim_one(harness)
    harness.queue.request_cancel(claimed.id)
    harness.expire_leases()
    harness.queue.recover_expired_leases()
    assert harness.queue.get(claimed.id).state is JobState.CANCELLED


def test_cancel_respects_tenant_and_finished_jobs(harness):
    """Another tenant's job is not found; a finished job is returned unchanged."""
    job, _ = harness.queue.enqueue(_new("t"), EXPORT)
    assert harness.queue.request_cancel(job.id, tenant_id=TENANT_B) is None
    assert harness.queue.request_cancel(str(uuid.uuid4())) is None
    assert harness.queue.request_cancel("not-a-uuid") is None
    harness.queue.complete(_claim_one(harness))
    assert harness.queue.request_cancel(job.id, tenant_id=TENANT_A).state is JobState.SUCCEEDED


# -- list (JOB-1.7, #7905) ------------------------------------------------------------------------


def test_list_jobs_is_one_tenants_newest_first_and_pages_by_cursor(harness):
    """The tenant list never shows another tenant's or installation-wide work, and pages cleanly."""
    mine = [harness.queue.enqueue(_new(f"mine-{i}"), EXPORT)[0] for i in range(5)]
    harness.queue.enqueue(_new("theirs", tenant=TENANT_B), EXPORT)
    harness.queue.enqueue(_new("install", tenant=None), EXPORT)

    seen: List[str] = []
    before = None
    for _ in range(10):
        page = harness.queue.list_jobs(TENANT_A, limit=2, before=before)
        if not page:
            break
        keys = [(j.created_at, j.id) for j in page]
        assert keys == sorted(keys, reverse=True)
        seen.extend(j.id for j in page)
        before = (page[-1].created_at, page[-1].id)
    assert sorted(seen) == sorted(j.id for j in mine)


def test_list_jobs_filters_by_state_and_kind(harness):
    """``states`` and ``kind`` narrow the list."""
    harness.queue.enqueue(_new("a"), EXPORT)
    harness.queue.enqueue(_new("b"), EXPORT)
    harness.queue.enqueue(_new("s", kind=SWEEP), SWEEP)
    running = _claim_one(harness)

    only_running = harness.queue.list_jobs(TENANT_A, limit=10, states=[JobState.RUNNING])
    assert [j.id for j in only_running] == [running.id]
    sweeps = harness.queue.list_jobs(TENANT_A, limit=10, kind=SWEEP.name)
    assert [j.kind for j in sweeps] == [SWEEP.name]
    assert harness.queue.list_jobs(TENANT_A, limit=10, states=[JobState.FAILED]) == []
    assert harness.queue.list_jobs("not-a-uuid", limit=10) == []
