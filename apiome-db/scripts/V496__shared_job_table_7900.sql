-- The shared job table, its wake-up notification and the scheduler's table (JOB-1.2, #7900).
--
-- JOB-1.1 (#7899) defined the job contract and its PostgreSQL queue (apiome-rest
-- app/job_queue_pg.py, table `apiome.job`). This script creates the tables it runs on; the rules
-- they serve are on apiome-docs/docs/admin/background-jobs.mdx.
--
-- 1. apiome.job — one row per unit of background work, in the five contract states. The columns
--    are the reference DDL of the contract (background-jobs.mdx "The job row" and
--    apiome-rest tests/test_job_queue.py REFERENCE_DDL) plus a tenant foreign key and three CHECKs
--    that pin what the queue already guarantees: counts are sane, a running job has a lease, and
--    a job has `finished_at` exactly when it is in a terminal state.
-- 2. Indexes for the hot statements: the claim (queued rows in claim order), lease expiry
--    (running rows by `leased_until`), retention (terminal rows by `finished_at`) and a tenant's
--    jobs newest first (also the tenant foreign key's index).
-- 3. trg_job_notify — an AFTER INSERT statement trigger that sends one
--    `pg_notify('apiome_jobs', <kind>)` per job kind a statement queued, not one per row (#7800).
--    An `ON CONFLICT DO NOTHING` enqueue of an existing key inserts nothing and sends nothing.
-- 4. apiome.job_schedule — the scheduler's periodic entries: a name, a fixed interval or a cron
--    expression, `next_run_at`, `last_run_at`, `enabled`.
-- 5. apiome.job_history and apiome.prune_finished_jobs() — retention for finished jobs: a slim
--    summary row, then the delete, then the history's own prune. It replaces the bespoke
--    async_job retention for work on the shared table; `apiome.async_job` keeps its own sweep until
--    spec import and export move onto the queue (JOB-1.6, #7904).
--
-- `apiome.async_job` is not touched here.
--
-- Cost: three new, empty tables, their indexes, one trigger and two functions. No existing table is
-- locked or rewritten (#7789).
--
-- Rollback notes:
--   DROP FUNCTION IF EXISTS apiome.prune_finished_jobs(interval, interval, integer, text);
--   DROP TABLE IF EXISTS apiome.job_history, apiome.job_schedule, apiome.job;
--   DROP FUNCTION IF EXISTS apiome.job_notify_inserted();
--   Nothing outside the job queue reads these tables yet.

SET search_path TO apiome, public;

-- 1. The job row ---------------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS apiome.job (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kind             text NOT NULL,
    state            text NOT NULL
                     CONSTRAINT job_state_check
                     CHECK (state IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    tenant_id        uuid REFERENCES apiome.tenants (id) ON DELETE CASCADE,
    priority         integer NOT NULL DEFAULT 100,
    payload          jsonb NOT NULL DEFAULT '{}'::jsonb,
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
    CONSTRAINT job_kind_idempotency_key_key UNIQUE (kind, idempotency_key),
    CONSTRAINT job_counts_check
        CHECK (attempts >= 0 AND max_attempts >= 1 AND payload_version >= 1),
    CONSTRAINT job_lease_check
        CHECK ((state = 'running') = (leased_by IS NOT NULL AND leased_until IS NOT NULL)),
    CONSTRAINT job_finished_check
        CHECK ((state IN ('succeeded', 'failed', 'cancelled')) = (finished_at IS NOT NULL))
);

COMMENT ON TABLE apiome.job IS
    'Shared background job queue (JOB-1.2, #7900): one row per unit of work, claimed with FOR UPDATE SKIP LOCKED under a lease. Contract: apiome-rest app/job_contract.py; docs admin/background-jobs.';
COMMENT ON COLUMN apiome.job.kind IS 'Job kind name (JobKind.name), e.g. export.run';
COMMENT ON COLUMN apiome.job.state IS 'queued | running | succeeded | failed | cancelled; the last three are terminal';
COMMENT ON COLUMN apiome.job.tenant_id IS 'Owning tenant; NULL for installation-wide work. Fairness caps jobs per tenant per claim';
COMMENT ON COLUMN apiome.job.priority IS 'Lower runs first: 0 when a person waits, 100 by default, 200 for background work';
COMMENT ON COLUMN apiome.job.payload IS 'Small JSON input (at most 64 KiB); larger inputs live in object storage';
COMMENT ON COLUMN apiome.job.payload_version IS 'Payload schema version; a worker claims only the versions its kind reads';
COMMENT ON COLUMN apiome.job.idempotency_key IS 'Unique per kind: enqueueing an existing key returns the existing job';
COMMENT ON COLUMN apiome.job.attempts IS 'Claims so far; also the fencing token every write of a worker checks';
COMMENT ON COLUMN apiome.job.max_attempts IS 'Attempts before the job fails';
COMMENT ON COLUMN apiome.job.retry_at IS 'When a queued job is due (now on enqueue, later after a failed attempt)';
COMMENT ON COLUMN apiome.job.leased_by IS 'Worker holding a running job';
COMMENT ON COLUMN apiome.job.leased_until IS 'Lease end of a running job; past it the job is recovered';
COMMENT ON COLUMN apiome.job.cancel_requested IS 'Someone asked a running job to stop; the next heartbeat reports it';
COMMENT ON COLUMN apiome.job.last_error IS 'Last error, at most 4,000 characters';
COMMENT ON COLUMN apiome.job.result IS 'Small JSON outcome (at most 64 KiB)';
COMMENT ON COLUMN apiome.job.result_ref IS 'Object storage reference of a larger outcome';
COMMENT ON COLUMN apiome.job.started_at IS 'First claim';
COMMENT ON COLUMN apiome.job.finished_at IS 'When the job reached a terminal state; set exactly for terminal states';

-- 2. Indexes -------------------------------------------------------------------------------------

-- The claim: due queued rows in claim order (PostgresJobQueue.claim).
CREATE INDEX IF NOT EXISTS idx_job_claim
    ON apiome.job (priority, retry_at, created_at, id)
    WHERE state = 'queued';

-- The stuck-job rule: running rows whose lease ran out (PostgresJobQueue.recover_expired_leases).
CREATE INDEX IF NOT EXISTS idx_job_lease_expiry
    ON apiome.job (leased_until)
    WHERE state = 'running';

-- Retention: finished rows oldest first (apiome.prune_finished_jobs).
CREATE INDEX IF NOT EXISTS idx_job_finished
    ON apiome.job (finished_at)
    WHERE state IN ('succeeded', 'failed', 'cancelled');

-- A tenant's jobs newest first; also serves the tenant foreign key.
CREATE INDEX IF NOT EXISTS idx_job_tenant_created
    ON apiome.job (tenant_id, created_at DESC)
    WHERE tenant_id IS NOT NULL;

-- 3. Wake-up notification ------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION apiome.job_notify_inserted()
RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    queued_kind text;
BEGIN
    -- One notification per kind the statement queued; never one per row (#7800).
    FOR queued_kind IN
        SELECT DISTINCT kind FROM inserted_jobs WHERE state = 'queued' ORDER BY kind
    LOOP
        PERFORM pg_notify('apiome_jobs', queued_kind);
    END LOOP;
    RETURN NULL;
END;
$$;

COMMENT ON FUNCTION apiome.job_notify_inserted() IS
    'JOB-1.2 (#7900): NOTIFY apiome_jobs with each job kind an INSERT statement queued, once per statement';

DROP TRIGGER IF EXISTS trg_job_notify ON apiome.job;
CREATE TRIGGER trg_job_notify
    AFTER INSERT ON apiome.job
    REFERENCING NEW TABLE AS inserted_jobs
    FOR EACH STATEMENT
    EXECUTE FUNCTION apiome.job_notify_inserted();

-- 4. The scheduler's table -----------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS apiome.job_schedule (
    name            text PRIMARY KEY,
    run_interval    interval,
    cron_expression text,
    next_run_at     timestamptz NOT NULL,
    last_run_at     timestamptz,
    enabled         boolean NOT NULL DEFAULT true,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT job_schedule_one_rule_check CHECK (num_nonnulls(run_interval, cron_expression) = 1),
    CONSTRAINT job_schedule_interval_check CHECK (run_interval IS NULL OR run_interval > interval '0'),
    CONSTRAINT job_schedule_cron_check CHECK (cron_expression IS NULL OR btrim(cron_expression) <> '')
);

COMMENT ON TABLE apiome.job_schedule IS
    'Periodic work the scheduler enqueues (JOB-1.2, #7900): each due row becomes a job, then next_run_at moves on';
COMMENT ON COLUMN apiome.job_schedule.name IS 'Stable schedule name; the scheduler maps it to the job kind it enqueues';
COMMENT ON COLUMN apiome.job_schedule.run_interval IS 'Fixed interval between runs; set this or cron_expression';
COMMENT ON COLUMN apiome.job_schedule.cron_expression IS 'Cron expression (UTC); set this or run_interval';
COMMENT ON COLUMN apiome.job_schedule.next_run_at IS 'When the schedule is next due';
COMMENT ON COLUMN apiome.job_schedule.last_run_at IS 'When the scheduler last enqueued it';
COMMENT ON COLUMN apiome.job_schedule.enabled IS 'A disabled schedule is never due';

-- The scheduler's due scan.
CREATE INDEX IF NOT EXISTS idx_job_schedule_due
    ON apiome.job_schedule (next_run_at)
    WHERE enabled;

-- 5. Retention -----------------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS apiome.job_history (
    id          uuid PRIMARY KEY,
    kind        text NOT NULL,
    tenant_id   uuid REFERENCES apiome.tenants (id) ON DELETE CASCADE,
    state       text NOT NULL
                CONSTRAINT job_history_state_check CHECK (state IN ('succeeded', 'failed', 'cancelled')),
    attempts    integer NOT NULL,
    created_at  timestamptz NOT NULL,
    started_at  timestamptz,
    finished_at timestamptz NOT NULL,
    last_error  text,
    result_ref  text,
    recorded_at timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE apiome.job_history IS
    'Slim summary of finished jobs deleted by apiome.prune_finished_jobs (JOB-1.2, #7900); no payload or result';
COMMENT ON COLUMN apiome.job_history.id IS 'The deleted job''s id';
COMMENT ON COLUMN apiome.job_history.state IS 'Terminal state the job finished in';
COMMENT ON COLUMN apiome.job_history.attempts IS 'Attempts the job used';
COMMENT ON COLUMN apiome.job_history.finished_at IS 'When the job finished; the history''s retention clock';
COMMENT ON COLUMN apiome.job_history.recorded_at IS 'When the summary was written';

CREATE INDEX IF NOT EXISTS idx_job_history_tenant_finished
    ON apiome.job_history (tenant_id, finished_at DESC)
    WHERE tenant_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_job_history_finished
    ON apiome.job_history (finished_at);

CREATE OR REPLACE FUNCTION apiome.prune_finished_jobs(
    p_keep interval,
    p_history_keep interval,
    p_limit integer DEFAULT 1000,
    p_kind text DEFAULT NULL
)
RETURNS TABLE (jobs_deleted integer, history_pruned integer)
LANGUAGE plpgsql
AS $$
BEGIN
    IF p_limit IS NULL OR p_limit < 1 THEN
        RAISE EXCEPTION 'prune_finished_jobs: p_limit must be at least 1' USING ERRCODE = '22023';
    END IF;

    jobs_deleted := 0;
    history_pruned := 0;

    -- Finished jobs older than p_keep: summary first, then the delete. SKIP LOCKED lets several
    -- schedulers run this at once without waiting on each other.
    IF p_keep IS NOT NULL THEN
        WITH expired AS (
            SELECT j.id
            FROM apiome.job j
            WHERE j.state IN ('succeeded', 'failed', 'cancelled')
              AND j.finished_at < now() - p_keep
              AND (p_kind IS NULL OR j.kind = p_kind)
            ORDER BY j.finished_at
            LIMIT p_limit
            FOR UPDATE SKIP LOCKED
        ),
        removed AS (
            DELETE FROM apiome.job j
            USING expired e
            WHERE j.id = e.id
            RETURNING j.id, j.kind, j.tenant_id, j.state, j.attempts, j.created_at, j.started_at,
                      j.finished_at, j.last_error, j.result_ref
        ),
        recorded AS (
            INSERT INTO apiome.job_history (id, kind, tenant_id, state, attempts, created_at, started_at,
                                            finished_at, last_error, result_ref)
            SELECT id, kind, tenant_id, state, attempts, created_at, started_at, finished_at, last_error,
                   result_ref
            FROM removed
            ON CONFLICT (id) DO NOTHING
            RETURNING 1
        )
        SELECT count(*)::integer INTO jobs_deleted FROM removed;
    END IF;

    -- The history's own window.
    IF p_history_keep IS NOT NULL THEN
        WITH old AS (
            SELECT h.id
            FROM apiome.job_history h
            WHERE h.finished_at < now() - p_history_keep
              AND (p_kind IS NULL OR h.kind = p_kind)
            ORDER BY h.finished_at
            LIMIT p_limit
            FOR UPDATE SKIP LOCKED
        ),
        pruned AS (
            DELETE FROM apiome.job_history h USING old o WHERE h.id = o.id RETURNING 1
        )
        SELECT count(*)::integer INTO history_pruned FROM pruned;
    END IF;

    RETURN NEXT;
END;
$$;

COMMENT ON FUNCTION apiome.prune_finished_jobs(interval, interval, integer, text) IS
    'JOB-1.2 (#7900): move up to p_limit finished jobs older than p_keep into job_history and delete them, then prune history older than p_history_keep. NULL window = keep forever; p_kind limits both steps to one kind.';
