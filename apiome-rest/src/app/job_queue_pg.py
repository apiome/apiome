"""PostgreSQL implementation of the job contract (JOB-1.1, #7899).

PostgreSQL is the queue: a claim is one statement that locks due rows with
``FOR UPDATE SKIP LOCKED``, so any number of workers can claim at once without handing the same job
to two of them, and every state change is one fenced ``UPDATE`` (see :mod:`app.job_contract`).

The table is created by JOB-1.2 (#7900). The columns this module reads and writes are listed on the
docs page ``apiome-docs/docs/admin/background-jobs.mdx`` under *The job row*; the table name is a
constructor argument so that page's reference DDL can be tested in a scratch schema before the
migration lands.

Every method borrows the calling thread's connection, commits its own statement and rolls back on
error; none holds a transaction open across handler work.
"""

from __future__ import annotations

import json
import random
import re
import uuid
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from psycopg2.extras import RealDictCursor

from app.job_contract import (
    MAX_PAYLOAD_BYTES,
    MAX_RESULT_BYTES,
    BackoffPolicy,
    ClaimedJob,
    HeartbeatResult,
    Job,
    JobKind,
    JobState,
    LeaseLostError,
    NewJob,
    claimable_kinds,
    encode_bounded,
    truncate_error,
)
from .outcome_metrics import IMPORT_JOB_KIND, count_import_job, job_leases_expired

__all__ = ["DEFAULT_JOB_TABLE", "PostgresJobQueue"]

#: The shared job table (JOB-1.2).
DEFAULT_JOB_TABLE = "apiome.job"

#: ``schema.table`` or ``table``, lower-case identifiers only: the name is interpolated into SQL.
_TABLE_NAME = re.compile(r"^[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)?$")

#: A claim looks at up to this many due rows per job it may take, so the per-tenant cap can skip a
#: tenant that fills the head of the queue and still find other tenants' work.
_SCAN_FACTOR = 8
_SCAN_MAX = 1000

#: Columns returned for a :class:`~app.job_contract.Job`.
_COLUMNS = (
    "id, kind, state, tenant_id, priority, payload, payload_version, idempotency_key, attempts, "
    "max_attempts, retry_at, leased_by, leased_until, cancel_requested, last_error, result, result_ref, "
    "created_at, finished_at"
)

_LEASE_EXPIRED = "lease expired"


def _uuid_or_none(value: Any) -> Optional[str]:
    """``value`` as a canonical UUID string, or ``None`` when it is not one."""
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError, AttributeError):
        return None


def _to_job(row: Mapping[str, Any]) -> Job:
    """Build a :class:`~app.job_contract.Job` from a row of :data:`_COLUMNS`."""
    payload = row.get("payload")
    result = row.get("result")
    return Job(
        id=str(row["id"]),
        kind=str(row["kind"]),
        state=JobState(row["state"]),
        tenant_id=None if row.get("tenant_id") is None else str(row["tenant_id"]),
        priority=int(row["priority"]),
        payload=dict(json.loads(payload) if isinstance(payload, str) else payload or {}),
        payload_version=int(row["payload_version"]),
        idempotency_key=str(row["idempotency_key"]),
        attempts=int(row["attempts"]),
        max_attempts=int(row["max_attempts"]),
        retry_at=row.get("retry_at"),
        leased_by=row.get("leased_by"),
        leased_until=row.get("leased_until"),
        cancel_requested=bool(row.get("cancel_requested")),
        last_error=row.get("last_error"),
        result=None if result is None else dict(json.loads(result) if isinstance(result, str) else result),
        result_ref=row.get("result_ref"),
        created_at=row.get("created_at"),
        finished_at=row.get("finished_at"),
    )


class PostgresJobQueue:
    """A :class:`~app.job_contract.JobQueue` on a PostgreSQL table.

    Args:
        connect: Returns the calling thread's psycopg2 connection (``app.database.db.connect``).
            The queue commits or rolls back on it but never closes it.
        table: The job table, ``schema.table``.
        rng: Random source for back-off jitter.

    Raises:
        ValueError: ``table`` is not a plain lower-case identifier.
    """

    def __init__(
        self,
        connect: Optional[Callable[[], Any]] = None,
        *,
        table: str = DEFAULT_JOB_TABLE,
        rng: Optional[random.Random] = None,
    ) -> None:
        if not _TABLE_NAME.match(table or ""):
            raise ValueError(f"not a table name: {table!r}")
        self._connect = connect
        self._table = table
        self._rng = rng

    # -- plumbing -----------------------------------------------------------------------------

    def _conn(self) -> Any:
        """The connection to use (the shared database handle unless one was given)."""
        if self._connect is not None:
            return self._connect()
        from app.database import db  # noqa: PLC0415 - imported late: tests construct queues without it

        return db.connect()

    def _run(self, sql: str, params: Mapping[str, Any]) -> List[Dict[str, Any]]:
        """Run one statement, commit, and return its rows.

        Args:
            sql: The statement; ``{table}`` is replaced with the job table.
            params: Named parameters.

        Returns:
            The rows as dicts (empty when the statement returns none).
        """
        conn = self._conn()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(sql.replace("{table}", self._table), dict(params))
                rows = [dict(r) for r in cursor.fetchall()] if cursor.description else []
            conn.commit()
            return rows
        except BaseException:
            conn.rollback()
            raise

    def _fenced(self, claimed: ClaimedJob, set_sql: str, params: Mapping[str, Any]) -> Dict[str, Any]:
        """Update the job ``claimed`` holds and return the row.

        Args:
            claimed: The job and the attempt the worker holds.
            set_sql: The ``SET`` list.
            params: Parameters for ``set_sql``.

        Returns:
            The updated row.

        Raises:
            LeaseLostError: The job is no longer running under this worker and attempt.
        """
        rows = self._run(
            f"""
            UPDATE {{table}} j
            SET {set_sql}, updated_at = now()
            WHERE j.id = %(id)s::uuid
              AND j.state = 'running'
              AND j.leased_by = %(worker)s
              AND j.attempts = %(attempt)s
            RETURNING {_COLUMNS}
            """,
            {**params, "id": claimed.id, "worker": claimed.worker_id, "attempt": claimed.attempt},
        )
        if not rows:
            raise LeaseLostError(f"job {claimed.id} attempt {claimed.attempt} is no longer held by {claimed.worker_id}")
        return rows[0]

    # -- writes -------------------------------------------------------------------------------

    def enqueue(self, new_job: NewJob, kind: JobKind) -> Tuple[Job, bool]:
        """See :meth:`app.job_contract.JobQueue.enqueue`."""
        if new_job.kind != kind.name:
            raise ValueError(f"job kind {new_job.kind!r} does not match {kind.name!r}")
        payload = encode_bounded(dict(new_job.payload), MAX_PAYLOAD_BYTES, "payload")
        tenant = None
        if new_job.tenant_id is not None:
            tenant = _uuid_or_none(new_job.tenant_id)
            if tenant is None:
                raise ValueError(f"tenant_id is not a UUID: {new_job.tenant_id!r}")
        params = {
            "kind": kind.name,
            "tenant": tenant,
            "priority": kind.priority if new_job.priority is None else int(new_job.priority),
            "payload": payload,
            "version": kind.payload_version if new_job.payload_version is None else int(new_job.payload_version),
            "key": new_job.idempotency_key,
            "max_attempts": kind.max_attempts,
            "delay": max(0.0, float(new_job.delay_seconds)),
        }
        rows = self._run(
            f"""
            INSERT INTO {{table}} (kind, state, tenant_id, priority, payload, payload_version,
                                   idempotency_key, attempts, max_attempts, retry_at)
            VALUES (%(kind)s, 'queued', %(tenant)s::uuid, %(priority)s, %(payload)s::jsonb, %(version)s,
                    %(key)s, 0, %(max_attempts)s, now() + make_interval(secs => %(delay)s))
            ON CONFLICT (kind, idempotency_key) DO NOTHING
            RETURNING {_COLUMNS}
            """,
            params,
        )
        if rows:
            return _to_job(rows[0]), True
        existing = self._run(
            f"SELECT {_COLUMNS} FROM {{table}} WHERE kind = %(kind)s AND idempotency_key = %(key)s",
            params,
        )
        return _to_job(existing[0]), False

    def claim(
        self,
        worker_id: str,
        kinds: Sequence[JobKind],
        *,
        limit: int,
        per_tenant: int = 1,
        exclude_tenants: Iterable[str] = (),
    ) -> List[ClaimedJob]:
        """See :meth:`app.job_contract.JobQueue.claim`.

        One statement: lock up to ``limit * 8`` due rows of the known ``(kind, payload_version)``
        pairs with ``SKIP LOCKED``, keep at most ``per_tenant`` per tenant, take the first ``limit``
        by priority and age, and mark them running with a lease. Rows locked but not taken are
        released at commit.
        """
        rows_for_kinds = claimable_kinds(kinds)
        if not rows_for_kinds:
            return []
        limit = max(1, int(limit))
        excluded = [t for t in (_uuid_or_none(x) for x in exclude_tenants) if t is not None]
        rows = self._run(
            f"""
            WITH known AS (
                SELECT *
                FROM unnest(%(kinds)s::text[], %(min_v)s::int[], %(max_v)s::int[], %(lease)s::int[])
                     AS k(kind, min_version, max_version, lease_seconds)
            ),
            candidates AS (
                SELECT j.id, j.tenant_id, j.priority, j.retry_at, j.created_at
                FROM {{table}} j
                JOIN known k
                  ON k.kind = j.kind
                 AND j.payload_version BETWEEN k.min_version AND k.max_version
                WHERE j.state = 'queued'
                  AND j.retry_at <= now()
                  AND (j.tenant_id IS NULL OR NOT (j.tenant_id = ANY(%(excluded)s::uuid[])))
                ORDER BY j.priority, j.retry_at, j.created_at, j.id
                LIMIT %(scan)s
                FOR UPDATE OF j SKIP LOCKED
            ),
            picked AS (
                SELECT ranked.id
                FROM (
                    SELECT c.*,
                           row_number() OVER (
                               PARTITION BY c.tenant_id ORDER BY c.priority, c.retry_at, c.created_at, c.id
                           ) AS tenant_rank
                    FROM candidates c
                ) ranked
                WHERE ranked.tenant_rank <= %(per_tenant)s
                ORDER BY ranked.priority, ranked.retry_at, ranked.created_at, ranked.id
                LIMIT %(limit)s
            )
            UPDATE {{table}} j
            SET state = 'running',
                attempts = j.attempts + 1,
                leased_by = %(worker)s,
                leased_until = now() + make_interval(secs => k.lease_seconds),
                started_at = COALESCE(j.started_at, now()),
                updated_at = now()
            FROM picked p, known k
            WHERE j.id = p.id AND k.kind = j.kind
            RETURNING {", ".join("j." + c.strip() for c in _COLUMNS.split(","))}
            """,
            {
                "kinds": [r[0] for r in rows_for_kinds],
                "min_v": [r[1] for r in rows_for_kinds],
                "max_v": [r[2] for r in rows_for_kinds],
                "lease": [r[3] for r in rows_for_kinds],
                "excluded": excluded,
                "scan": min(_SCAN_MAX, limit * _SCAN_FACTOR),
                "per_tenant": max(1, int(per_tenant)),
                "limit": limit,
                "worker": worker_id,
            },
        )
        jobs = sorted((_to_job(r) for r in rows), key=lambda j: (j.priority, j.retry_at, j.created_at, j.id))
        return [ClaimedJob(job=j, worker_id=worker_id, attempt=j.attempts) for j in jobs]

    def heartbeat(self, claimed: ClaimedJob, lease_seconds: int) -> HeartbeatResult:
        """See :meth:`app.job_contract.JobQueue.heartbeat`."""
        row = self._fenced(
            claimed,
            "leased_until = now() + make_interval(secs => %(lease)s)",
            {"lease": max(1, int(lease_seconds))},
        )
        return HeartbeatResult(leased_until=row["leased_until"], cancel_requested=bool(row["cancel_requested"]))

    def complete(
        self, claimed: ClaimedJob, result: Optional[Mapping[str, Any]] = None, result_ref: Optional[str] = None
    ) -> Job:
        """See :meth:`app.job_contract.JobQueue.complete`."""
        encoded = None if result is None else encode_bounded(dict(result), MAX_RESULT_BYTES, "result")
        row = self._fenced(
            claimed,
            "state = 'succeeded', result = %(result)s::jsonb, result_ref = %(ref)s, "
            "leased_by = NULL, leased_until = NULL, finished_at = now()",
            {"result": encoded, "ref": result_ref},
        )
        return _to_job(row)

    def fail(
        self, claimed: ClaimedJob, error: Any, *, retryable: bool = True, backoff: Optional[BackoffPolicy] = None
    ) -> Job:
        """See :meth:`app.job_contract.JobQueue.fail`."""
        delay = (backoff or BackoffPolicy()).delay_seconds(claimed.attempt, self._rng)
        row = self._fenced(
            claimed,
            """
            state = CASE WHEN %(retryable)s AND j.attempts < j.max_attempts THEN 'queued' ELSE 'failed' END,
            retry_at = CASE WHEN %(retryable)s AND j.attempts < j.max_attempts
                            THEN now() + make_interval(secs => %(delay)s) ELSE j.retry_at END,
            finished_at = CASE WHEN %(retryable)s AND j.attempts < j.max_attempts THEN NULL ELSE now() END,
            last_error = %(error)s,
            leased_by = NULL,
            leased_until = NULL
            """,
            {"retryable": bool(retryable), "delay": delay, "error": truncate_error(error)},
        )
        return _to_job(row)

    def release(self, claimed: ClaimedJob) -> Job:
        """See :meth:`app.job_contract.JobQueue.release`."""
        row = self._fenced(
            claimed,
            "state = 'queued', attempts = GREATEST(0, j.attempts - 1), leased_by = NULL, leased_until = NULL",
            {},
        )
        return _to_job(row)

    def cancelled(self, claimed: ClaimedJob, reason: Optional[str] = None) -> Job:
        """See :meth:`app.job_contract.JobQueue.cancelled`."""
        row = self._fenced(
            claimed,
            "state = 'cancelled', leased_by = NULL, leased_until = NULL, finished_at = now(), "
            "last_error = COALESCE(%(reason)s, j.last_error)",
            {"reason": None if reason is None else truncate_error(reason)},
        )
        return _to_job(row)

    def request_cancel(self, job_id: str, tenant_id: Optional[str] = None) -> Optional[Job]:
        """See :meth:`app.job_contract.JobQueue.request_cancel`.

        A job claimed between the read and the write is still handled: the ``UPDATE`` re-reads the
        row it waited for, so it asks the now-running job to stop instead of cancelling it.
        """
        job_uuid = _uuid_or_none(job_id)
        if job_uuid is None:
            return None
        tenant = None if tenant_id is None else _uuid_or_none(tenant_id)
        if tenant_id is not None and tenant is None:
            return None
        params = {"id": job_uuid, "tenant": tenant, "any_tenant": tenant_id is None}
        rows = self._run(
            f"""
            UPDATE {{table}} j
            SET state = CASE WHEN j.state = 'queued' THEN 'cancelled' ELSE j.state END,
                cancel_requested = j.cancel_requested OR j.state = 'running',
                finished_at = CASE WHEN j.state = 'queued' THEN now() ELSE j.finished_at END,
                updated_at = now()
            WHERE j.id = %(id)s::uuid
              AND j.state IN ('queued', 'running')
              AND (%(any_tenant)s OR j.tenant_id = %(tenant)s::uuid)
            RETURNING {_COLUMNS}
            """,
            params,
        )
        if rows:
            return _to_job(rows[0])
        existing = self._run(
            f"""
            SELECT {_COLUMNS} FROM {{table}} j
            WHERE j.id = %(id)s::uuid AND (%(any_tenant)s OR j.tenant_id = %(tenant)s::uuid)
            """,
            params,
        )
        return _to_job(existing[0]) if existing else None

    def recover_expired_leases(self, limit: int = 500) -> int:
        """See :meth:`app.job_contract.JobQueue.recover_expired_leases`."""
        rows = self._run(
            """
            WITH expired AS (
                SELECT id
                FROM {table}
                WHERE state = 'running' AND leased_until < now()
                ORDER BY leased_until
                LIMIT %(limit)s
                FOR UPDATE SKIP LOCKED
            )
            UPDATE {table} j
            SET state = CASE WHEN j.cancel_requested THEN 'cancelled'
                             WHEN j.attempts >= j.max_attempts THEN 'failed'
                             ELSE 'queued' END,
                last_error = CASE WHEN j.cancel_requested THEN j.last_error ELSE %(error)s END,
                retry_at = CASE WHEN j.cancel_requested OR j.attempts >= j.max_attempts
                                THEN j.retry_at ELSE now() END,
                finished_at = CASE WHEN j.cancel_requested OR j.attempts >= j.max_attempts
                                   THEN now() ELSE NULL END,
                leased_by = NULL,
                leased_until = NULL,
                updated_at = now()
            FROM expired e
            WHERE j.id = e.id
            RETURNING j.kind, j.state
            """,
            {"limit": max(1, int(limit)), "error": _LEASE_EXPIRED},
        )
        for row in rows:
            job_leases_expired.add(row["kind"])
            if row["kind"] == IMPORT_JOB_KIND:
                count_import_job(row["state"])  # its worker died, so nobody else counts it
        return len(rows)

    # -- reads --------------------------------------------------------------------------------

    def get(self, job_id: str) -> Optional[Job]:
        """See :meth:`app.job_contract.JobQueue.get`."""
        job_uuid = _uuid_or_none(job_id)
        if job_uuid is None:
            return None
        rows = self._run(f"SELECT {_COLUMNS} FROM {{table}} WHERE id = %(id)s::uuid", {"id": job_uuid})
        return _to_job(rows[0]) if rows else None

    def list_jobs(
        self,
        tenant_id: str,
        *,
        limit: int,
        states: Optional[Sequence[JobState]] = None,
        kind: Optional[str] = None,
        before: Optional[Tuple[datetime, str]] = None,
    ) -> List[Job]:
        """See :meth:`app.job_contract.JobQueue.list_jobs`.

        Walks ``idx_job_tenant_created`` (``tenant_id, created_at DESC``) from the cursor, so a
        late page costs what the first one does.
        """
        tenant = _uuid_or_none(tenant_id)
        if tenant is None:
            return []
        before_id = None if before is None else _uuid_or_none(before[1])
        if before is not None and before_id is None:
            return []
        rows = self._run(
            f"""
            SELECT {_COLUMNS} FROM {{table}}
            WHERE tenant_id = %(tenant)s::uuid
              AND (%(no_states)s OR state = ANY(%(states)s::text[]))
              AND (%(kind)s::text IS NULL OR kind = %(kind)s::text)
              AND (%(no_cursor)s OR created_at <= %(before_at)s::timestamptz)
              AND (%(no_cursor)s OR (created_at, id) <(%(before_at)s::timestamptz, %(before_id)s::uuid))
            ORDER BY created_at DESC, id DESC
            LIMIT %(limit)s
            """,
            {
                "tenant": tenant,
                "no_states": not states,
                "states": [JobState(s).value for s in (states or [])],
                "kind": kind or None,
                "no_cursor": before is None,
                "before_at": None if before is None else before[0],
                "before_id": before_id,
                "limit": max(1, int(limit)),
            },
        )
        return [_to_job(r) for r in rows]
