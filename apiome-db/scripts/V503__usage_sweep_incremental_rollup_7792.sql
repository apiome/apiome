-- The usage index sweep gets V429's treatment: incremental rollups, a loose scan for its start day,
-- retention evaluated once, TID / primary-key deletes; and presence heartbeats stop rewriting
-- indexes nothing reads (RDB-23, #7792).
--
-- V429 (#7206) rewrote the apiome-mcp agent_invocation_* sweep; its twin, V290's usage sweep, kept
-- statements whose cost follows the table size, not the work to do. On every tick:
--
--   * rollup_usage_days found its start day with an aggregate over an anti-join over a full index
--     scan of usage_hourly: every retained hourly row was read;
--   * rollup_usage_day re-aggregated the whole of each open day and upserted every usage_daily row;
--   * purge_usage deleted with `ctid IN (SELECT … LIMIT)`, which may plan as a hash semi-join over
--     the whole table, and evaluated usage_retention() (every tenant × license) six times.
--
-- This migration:
--
--   1. Indexes usage_hourly (day, updated_at), replacing (day): the same day lookups, plus "which
--      grains were written since T" for the incremental rollup.
--   2. usage_open_days(p_now) — the days a tick rolls up: from the day after the newest finalized
--      day, reaching back by a loose scan of the distinct hourly days (one index descent per retained
--      day, never one per row) to any hourly day that is not finalized.
--   3. rollup_usage_day gains p_since: only the grains with an hourly row written at or after p_since
--      are recomputed, each from all of its hours that day, so totals stay exact.
--      rollup_usage_open_day rolls up one day with p_since = the day's previous rollup minus the
--      grace period, and finalizes it when due. The grace period already must exceed the longest
--      delay between a call and its ingest; an ingest transaction is far shorter, so an hourly row
--      the previous rollup did not see was written (updated_at = its transaction start) after that
--      rollup started minus the grace. rollup_usage_days keeps its signature and loops over the two
--      in one transaction; apiome-rest's sweep calls them one day per transaction instead.
--      Every other writer of usage_hourly already stamps updated_at (ingest's upsert, the consumer
--      erasure of V384, which also rewrites usage_daily itself); the purge only deletes rows of
--      finalized days, and deleting a project, source or tenant cascades to usage_daily too.
--   4. purge_usage evaluates usage_retention(p_now) once per call, finds the (tenant, project) or
--      tenant keys that have rows with a loose scan, reads each one's oldest rows below its cutoff
--      from an index range, and deletes them with `= ANY(ARRAY(…))` (primary-key or TID probes).
--      usage_field_daily and usage_unmatched_daily get (tenant_id, day) indexes for that, replacing
--      their (day) indexes, which only the purge read. What each prune deletes is unchanged.
--      apiome-rest repeats the call until every table's count comes back short of the batch, or its
--      time budget runs out.
--   5. Drops idx_element_locks_expiry and idx_project_presence_seen: every presence query is by
--      project_id and served by the primary keys, so each heartbeat rewrote two indexes no query
--      reads. With no index on last_seen_at / expires_at left, and fillfactor 70 on both tables,
--      a heartbeat can be a HOT update.
--
-- Not done here: mock_session_slots is still one global row (RMK-25, #7749, which owns the session
-- cap's semantics), and purge_usage_unattributed / purge_usage_sdk_beacons keep their SQL; the sweep
-- now repeats them until they come back short, like purge_usage.
--
-- Lock impact:
--   * Each CREATE INDEX takes a SHARE lock on its table for the build, blocking usage ingest writes
--     to it for that time. On a large database build them ahead with CREATE INDEX CONCURRENTLY IF NOT
--     EXISTS (same names and definitions); every CREATE INDEX below is IF NOT EXISTS and then finds
--     it in place. Each replaced index is dropped only after its replacement exists.
--   * DROP INDEX takes a brief ACCESS EXCLUSIVE lock on its table (usage_hourly, usage_field_daily,
--     usage_unmatched_daily, element_locks, project_presence); no scan, no rewrite.
--   * ALTER TABLE … SET (fillfactor = 70) takes a SHARE UPDATE EXCLUSIVE lock and changes the catalog
--     only: existing pages are not rewritten; new and updated tuples follow it.
--   * DROP FUNCTION / CREATE FUNCTION lock only the functions. Between the two a concurrent sweep
--     call would fail and retry on its next tick; the sweep takes its advisory lock first.
--   * No row is inserted, updated or deleted by this script.
--
-- Rollback notes:
--   DROP FUNCTION IF EXISTS apiome.purge_usage_tenant_days(TEXT, UUID[], DATE[], INTEGER);
--   DROP FUNCTION IF EXISTS apiome.rollup_usage_open_day(DATE, TIMESTAMPTZ, INTERVAL);
--   DROP FUNCTION IF EXISTS apiome.usage_open_days(TIMESTAMPTZ);
--   DROP FUNCTION IF EXISTS apiome.rollup_usage_day(DATE, TIMESTAMPTZ, TIMESTAMPTZ);
--   (and re-create V290's rollup_usage_day(DATE, TIMESTAMPTZ), rollup_usage_days and purge_usage)
--   CREATE INDEX IF NOT EXISTS idx_usage_hourly_day ON apiome.usage_hourly (day);
--   CREATE INDEX IF NOT EXISTS idx_usage_field_daily_day ON apiome.usage_field_daily (day);
--   CREATE INDEX IF NOT EXISTS idx_usage_unmatched_daily_day ON apiome.usage_unmatched_daily (day);
--   DROP INDEX IF EXISTS apiome.idx_usage_hourly_day_updated;
--   DROP INDEX IF EXISTS apiome.idx_usage_field_daily_tenant_day;
--   DROP INDEX IF EXISTS apiome.idx_usage_unmatched_daily_tenant_day;
--   CREATE INDEX IF NOT EXISTS idx_project_presence_seen ON apiome.project_presence (project_id, last_seen_at DESC);
--   CREATE INDEX IF NOT EXISTS idx_element_locks_expiry ON apiome.element_locks (expires_at);
--   ALTER TABLE apiome.project_presence RESET (fillfactor);
--   ALTER TABLE apiome.element_locks RESET (fillfactor);
--   Roll apiome-rest back with it: this release's sweep calls usage_open_days and
--   rollup_usage_open_day.

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- Indexes.
-- ---------------------------------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_usage_hourly_day_updated
    ON usage_hourly (day, updated_at);

-- Covered by idx_usage_hourly_day_updated (same leading column).
DROP INDEX IF EXISTS idx_usage_hourly_day;

CREATE INDEX IF NOT EXISTS idx_usage_field_daily_tenant_day
    ON usage_field_daily (tenant_id, day);

-- Only purge_usage read it; it now reads idx_usage_field_daily_tenant_day.
DROP INDEX IF EXISTS idx_usage_field_daily_day;

CREATE INDEX IF NOT EXISTS idx_usage_unmatched_daily_tenant_day
    ON usage_unmatched_daily (tenant_id, day);

-- Only purge_usage read it; it now reads idx_usage_unmatched_daily_tenant_day.
DROP INDEX IF EXISTS idx_usage_unmatched_daily_day;

-- ---------------------------------------------------------------------------------------------------
-- Rollups.
-- ---------------------------------------------------------------------------------------------------
DROP FUNCTION IF EXISTS rollup_usage_day(DATE, TIMESTAMPTZ);

-- One UTC day. p_since NULL: recompute every usage_daily grain (as V290). Otherwise only the grains
-- with an hourly row written at or after p_since; each of those is recomputed from all of its hours
-- that day. A no-op on a finalized day. Returns the number of grains written.
CREATE OR REPLACE FUNCTION rollup_usage_day(
    p_day DATE,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    p_since TIMESTAMPTZ DEFAULT NULL
)
RETURNS INTEGER AS $$
DECLARE
    v_groups INTEGER;
    v_start TIMESTAMPTZ := p_day::timestamp AT TIME ZONE 'UTC';
    v_end TIMESTAMPTZ := (p_day + 1)::timestamp AT TIME ZONE 'UTC';
BEGIN
    IF EXISTS (
        SELECT 1 FROM apiome.usage_rollup_days
        WHERE day = p_day AND finalized_at IS NOT NULL
    ) THEN
        RETURN 0;
    END IF;

    -- EXECUTE: planned for this day's sizes on every call (a cached generic plan would serve the
    -- full recompute and the few-grains case with the same join).
    EXECUTE $sql$
    WITH active AS MATERIALIZED (
        -- The grains to recompute, from the (day, updated_at) index range. A full recompute passes
        -- -infinity: updated_at is the ingest time, which need not fall on the counted day.
        SELECT DISTINCT a.tenant_id, a.project_id, a.source_id, a.environment, a.version_record_id,
               a.operation_key, a.status_code, a.consumer_binding_id
        FROM apiome.usage_hourly a
        WHERE a.day = $1
          AND a.updated_at >= $3
    )
    INSERT INTO apiome.usage_daily AS d (
        tenant_id, project_id, source_id, environment, day, version_record_id, operation_key,
        status_code, consumer_binding_id, calls, latency_buckets, latency_sum_ms, latency_max_ms,
        auth_present_calls, auth_unknown_calls, versioned_calls, version_unknown_calls, https_calls,
        request_bytes, response_bytes, computed_at
    )
    SELECT h.tenant_id, h.project_id, h.source_id, h.environment, $1, h.version_record_id,
           h.operation_key, h.status_code, h.consumer_binding_id,
           sum(h.calls),
           -- The element-wise sum of the hourly histograms (twelve buckets, V290 rule 3).
           ARRAY[sum(h.latency_buckets[1]), sum(h.latency_buckets[2]), sum(h.latency_buckets[3]),
                 sum(h.latency_buckets[4]), sum(h.latency_buckets[5]), sum(h.latency_buckets[6]),
                 sum(h.latency_buckets[7]), sum(h.latency_buckets[8]), sum(h.latency_buckets[9]),
                 sum(h.latency_buckets[10]), sum(h.latency_buckets[11]),
                 sum(h.latency_buckets[12])]::BIGINT[],
           sum(h.latency_sum_ms),
           max(h.latency_max_ms),
           sum(h.auth_present_calls),
           sum(h.auth_unknown_calls),
           sum(h.versioned_calls),
           sum(h.version_unknown_calls),
           sum(h.https_calls),
           sum(h.request_bytes),
           sum(h.response_bytes),
           $2
    FROM active g
    JOIN apiome.usage_hourly h
      ON h.tenant_id = g.tenant_id
     AND h.project_id = g.project_id
     AND h.source_id = g.source_id
     AND h.environment = g.environment
     -- The same UTC day as a range on hour, so usage_hourly_grain_uq serves a few grains.
     AND h.hour >= $4
     AND h.hour < $5
     AND h.version_record_id IS NOT DISTINCT FROM g.version_record_id
     AND h.operation_key = g.operation_key
     AND h.status_code = g.status_code
     AND h.consumer_binding_id IS NOT DISTINCT FROM g.consumer_binding_id
    GROUP BY h.tenant_id, h.project_id, h.source_id, h.environment, h.version_record_id,
             h.operation_key, h.status_code, h.consumer_binding_id
    ON CONFLICT ON CONSTRAINT usage_daily_grain_uq DO UPDATE SET
        calls = EXCLUDED.calls,
        latency_buckets = EXCLUDED.latency_buckets,
        latency_sum_ms = EXCLUDED.latency_sum_ms,
        latency_max_ms = EXCLUDED.latency_max_ms,
        auth_present_calls = EXCLUDED.auth_present_calls,
        auth_unknown_calls = EXCLUDED.auth_unknown_calls,
        versioned_calls = EXCLUDED.versioned_calls,
        version_unknown_calls = EXCLUDED.version_unknown_calls,
        https_calls = EXCLUDED.https_calls,
        request_bytes = EXCLUDED.request_bytes,
        response_bytes = EXCLUDED.response_bytes,
        computed_at = EXCLUDED.computed_at
    $sql$ USING p_day, p_now, COALESCE(p_since, '-infinity'::timestamptz), v_start, v_end;
    GET DIAGNOSTICS v_groups = ROW_COUNT;

    INSERT INTO apiome.usage_rollup_days (day, rolled_up_at)
    VALUES (p_day, p_now)
    ON CONFLICT (day) DO UPDATE SET rolled_up_at = EXCLUDED.rolled_up_at;

    RETURN v_groups;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION rollup_usage_day(DATE, TIMESTAMPTZ, TIMESTAMPTZ) IS
    'Recompute usage_daily for one UTC day from usage_hourly (idempotent upsert): every grain, or '
    'with p_since only the grains with an hourly row written at or after p_since. No-op on a '
    'finalized day. Returns the number of grains written (RDG-1.1 #5759, RDB-23 #7792).';

-- The UTC days a sweep tick rolls up, oldest first: from the day after the newest finalized day (or,
-- reaching back, the oldest hourly day that is not finalized) through today. Empty when there is
-- nothing to roll up.
CREATE OR REPLACE FUNCTION usage_open_days(p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP)
RETURNS SETOF DATE AS $$
DECLARE
    v_today DATE := (p_now AT TIME ZONE 'UTC')::date;
    v_after_final DATE;
    v_from DATE;
BEGIN
    -- Newest finalized day: a backward walk of the primary key past the few open days.
    SELECT r.day + 1 INTO v_after_final
    FROM apiome.usage_rollup_days r
    WHERE r.finalized_at IS NOT NULL
    ORDER BY r.day DESC
    LIMIT 1;

    -- Loose scan of the distinct hourly days before v_after_final (one descent of
    -- idx_usage_hourly_day_updated each), stopping at the first that is not finalized (e.g. the very
    -- first sweep, or counts for a day that were ingested late).
    WITH RECURSIVE hourly_days(day) AS (
        (SELECT h.day FROM apiome.usage_hourly h ORDER BY h.day LIMIT 1)
        UNION ALL
        SELECT (SELECT h.day FROM apiome.usage_hourly h
                WHERE h.day > hd.day ORDER BY h.day LIMIT 1)
        FROM hourly_days hd
        WHERE hd.day IS NOT NULL
          AND (v_after_final IS NULL OR hd.day < v_after_final)
          AND EXISTS (
              SELECT 1 FROM apiome.usage_rollup_days r
              WHERE r.day = hd.day AND r.finalized_at IS NOT NULL
          )
    )
    SELECT LEAST(v_after_final, min(hd.day)) INTO v_from
    FROM hourly_days hd
    WHERE hd.day IS NOT NULL
      AND NOT EXISTS (
          SELECT 1 FROM apiome.usage_rollup_days r
          WHERE r.day = hd.day AND r.finalized_at IS NOT NULL
      );

    IF v_from IS NULL THEN
        v_from := v_after_final;
    END IF;
    IF v_from IS NULL THEN
        RETURN;
    END IF;

    RETURN QUERY SELECT g::date FROM generate_series(v_from, v_today, INTERVAL '1 day') g;
END;
$$ LANGUAGE plpgsql STABLE;

COMMENT ON FUNCTION usage_open_days(TIMESTAMPTZ) IS
    'UTC days a usage sweep tick rolls up, oldest first: from the day after the newest finalized day '
    '(or the oldest usage_hourly day not finalized) through today. RDB-23 (#7792).';

-- One sweep step: roll up p_day incrementally and finalize it once it ended more than p_grace ago
-- (p_grace must exceed the longest delay between a call and its ingest). Returns the grains written.
CREATE OR REPLACE FUNCTION rollup_usage_open_day(
    p_day DATE,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    p_grace INTERVAL DEFAULT INTERVAL '6 hours'
)
RETURNS INTEGER AS $$
DECLARE
    v_since TIMESTAMPTZ;
    v_final BOOLEAN;
    v_groups INTEGER;
BEGIN
    -- LEAST with now(): updated_at comes from the database clock, so a caller passing a p_now ahead
    -- of it (a test's fixed clock) must not skip rows written before that p_now. The sweep passes
    -- CURRENT_TIMESTAMP, where this is the previous rollup's instant.
    SELECT LEAST(r.rolled_up_at, now()) - p_grace, r.finalized_at IS NOT NULL INTO v_since, v_final
    FROM apiome.usage_rollup_days r
    WHERE r.day = p_day;
    IF v_final THEN
        RETURN 0;
    END IF;

    -- v_since is NULL (full recompute) the first time the day is rolled up.
    v_groups := apiome.rollup_usage_day(p_day, p_now, v_since);

    -- The day ended at (p_day + 1) 00:00 UTC.
    IF ((p_day + 1)::timestamp AT TIME ZONE 'UTC') + p_grace <= p_now THEN
        UPDATE apiome.usage_rollup_days
        SET finalized_at = p_now
        WHERE day = p_day AND finalized_at IS NULL;
    END IF;
    RETURN v_groups;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION rollup_usage_open_day(DATE, TIMESTAMPTZ, INTERVAL) IS
    'Roll up one UTC day into usage_daily, recomputing only the grains with an hourly row written '
    'since the day''s previous rollup minus p_grace, and finalize it once it ended more than p_grace '
    'ago. Returns the grains written (RDB-23, #7792).';

-- Same signature and result as V290, in one transaction; apiome-rest's sweep calls usage_open_days
-- and rollup_usage_open_day one day per transaction instead.
CREATE OR REPLACE FUNCTION rollup_usage_days(
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    p_grace INTERVAL DEFAULT INTERVAL '6 hours'
)
RETURNS INTEGER AS $$
DECLARE
    v_day DATE;
    v_days INTEGER := 0;
BEGIN
    FOR v_day IN SELECT d FROM apiome.usage_open_days(p_now) d LOOP
        PERFORM apiome.rollup_usage_open_day(v_day, p_now, p_grace);
        v_days := v_days + 1;
    END LOOP;
    RETURN v_days;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION rollup_usage_days(TIMESTAMPTZ, INTERVAL) IS
    'Roll up every open UTC day through today into usage_daily (incrementally) and finalize days '
    'that ended more than p_grace ago. Returns the number of days processed (RDG-1.1 #5759, '
    'RDB-23 #7792).';

-- ---------------------------------------------------------------------------------------------------
-- Purges.
-- ---------------------------------------------------------------------------------------------------

-- Up to p_batch rows of one tenant-and-day table whose day is before the tenant's cutoff, oldest
-- first per tenant. The tenants come from a loose scan of the table's (tenant_id, day) index; the
-- cutoffs from usage_retention, passed in as two parallel arrays (a NULL cutoff keeps forever).
-- Only the usage tables listed below are accepted. Returns the rows deleted.
CREATE OR REPLACE FUNCTION purge_usage_tenant_days(
    p_table TEXT,
    p_tenants UUID[],
    p_cutoffs DATE[],
    p_batch INTEGER DEFAULT 10000
)
RETURNS INTEGER AS $$
DECLARE
    v_day_column TEXT;
    v_purged INTEGER;
BEGIN
    v_day_column := CASE p_table
        WHEN 'usage_field_daily' THEN 'day'
        WHEN 'usage_unmatched_daily' THEN 'day'
        WHEN 'usage_ingest_batch' THEN 'received_day'
    END;
    IF v_day_column IS NULL THEN
        RAISE EXCEPTION 'purge_usage_tenant_days does not purge %', p_table
            USING ERRCODE = 'invalid_parameter_value';
    END IF;

    EXECUTE format($sql$
    WITH RECURSIVE tenants_with_rows(tenant_id) AS (
        (SELECT t.tenant_id FROM apiome.%1$I t ORDER BY t.tenant_id LIMIT 1)
        UNION ALL
        SELECT (SELECT t.tenant_id FROM apiome.%1$I t
                WHERE t.tenant_id > w.tenant_id ORDER BY t.tenant_id LIMIT 1)
        FROM tenants_with_rows w
        WHERE w.tenant_id IS NOT NULL
    ),
    cutoffs AS MATERIALIZED (
        SELECT w.tenant_id, c.cutoff
        FROM tenants_with_rows w
        JOIN unnest($1::uuid[], $2::date[]) AS c(tenant_id, cutoff) ON c.tenant_id = w.tenant_id
        WHERE c.cutoff IS NOT NULL
    ),
    doomed AS (
        SELECT x.row_id
        FROM cutoffs c
        CROSS JOIN LATERAL (
            SELECT t.ctid AS row_id
            FROM apiome.%1$I t
            WHERE t.tenant_id = c.tenant_id AND t.%2$I < c.cutoff
            ORDER BY t.%2$I
            LIMIT $3
        ) x
        LIMIT $3
    )
    -- A TID scan of the chosen rows (ctid is stable within the statement).
    DELETE FROM apiome.%1$I
    WHERE ctid = ANY (ARRAY(SELECT row_id FROM doomed))
    $sql$, p_table, v_day_column) USING p_tenants, p_cutoffs, GREATEST(p_batch, 1);
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_usage_tenant_days(TEXT, UUID[], DATE[], INTEGER) IS
    'Delete up to p_batch rows of usage_field_daily, usage_unmatched_daily or usage_ingest_batch '
    'whose day is before their tenant''s cutoff (parallel arrays; NULL keeps forever), oldest first '
    'per tenant. Returns the rows deleted. purge_usage''s helper (RDB-23, #7792).';

-- One pass of every prune, each bounded by p_batch rows (the caller repeats it until every count
-- comes back short of p_batch). Same rules as V290:
--   hourly    usage_hourly past the tier's hourly retention, only on finalized days (rule 6);
--   samples   usage_sample older than 7 days, whatever the tier;
--   daily / fields / unmatched / batches   past the tier's rollup retention.
CREATE OR REPLACE FUNCTION purge_usage(
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    p_batch INTEGER DEFAULT 10000
)
RETURNS JSONB AS $$
DECLARE
    v_batch INTEGER := GREATEST(p_batch, 1);
    v_tenants UUID[];
    v_hourly_cutoffs TIMESTAMPTZ[];
    v_rollup_cutoffs DATE[];
    v_final_end TIMESTAMPTZ;
    v_hourly INTEGER := 0;
    v_samples INTEGER;
    v_daily INTEGER;
    v_fields INTEGER;
    v_unmatched INTEGER;
    v_batches INTEGER;
BEGIN
    -- Every tenant's cutoffs, once per call (V290 evaluated usage_retention once per table).
    SELECT array_agg(r.tenant_id), array_agg(r.hourly_cutoff), array_agg(r.rollup_cutoff)
    INTO v_tenants, v_hourly_cutoffs, v_rollup_cutoffs
    FROM apiome.usage_retention(p_now) r;

    -- Only finalized days may be pruned: nothing at or after the end of the newest one.
    SELECT (r.day + 1)::timestamp AT TIME ZONE 'UTC' INTO v_final_end
    FROM apiome.usage_rollup_days r
    WHERE r.finalized_at IS NOT NULL
    ORDER BY r.day DESC
    LIMIT 1;

    IF v_final_end IS NOT NULL THEN
        WITH RECURSIVE keys_with_rows(tenant_id, project_id) AS (
            -- Loose scan of the (tenant, project) pairs with hourly rows
            -- (idx_usage_hourly_project_hour leads with both).
            (SELECT h.tenant_id, h.project_id FROM apiome.usage_hourly h
             ORDER BY h.tenant_id, h.project_id LIMIT 1)
            UNION ALL
            SELECT n.tenant_id, n.project_id
            FROM keys_with_rows k
            CROSS JOIN LATERAL (
                SELECT h.tenant_id, h.project_id FROM apiome.usage_hourly h
                WHERE (h.tenant_id, h.project_id) > (k.tenant_id, k.project_id)
                ORDER BY h.tenant_id, h.project_id
                LIMIT 1
            ) n
        ),
        cutoffs AS MATERIALIZED (
            SELECT k.tenant_id, k.project_id, LEAST(c.cutoff, v_final_end) AS cutoff
            FROM keys_with_rows k
            JOIN unnest(v_tenants, v_hourly_cutoffs) AS c(tenant_id, cutoff) ON c.tenant_id = k.tenant_id
            -- NULL cutoff = keep forever (LEAST alone would ignore the NULL).
            WHERE c.cutoff IS NOT NULL
        ),
        doomed AS (
            SELECT x.id
            FROM cutoffs c
            CROSS JOIN LATERAL (
                SELECT h.id
                FROM apiome.usage_hourly h
                WHERE h.tenant_id = c.tenant_id
                  AND h.project_id = c.project_id
                  AND h.hour < c.cutoff
                  AND EXISTS (
                      SELECT 1 FROM apiome.usage_rollup_days d
                      WHERE d.day = h.day AND d.finalized_at IS NOT NULL
                  )
                ORDER BY h.hour
                LIMIT v_batch
            ) x
            LIMIT v_batch
        )
        -- = ANY(ARRAY(...)): primary-key probes, never a hash join over the whole table.
        DELETE FROM apiome.usage_hourly
        WHERE id = ANY (ARRAY(SELECT id FROM doomed));
        GET DIAGNOSTICS v_hourly = ROW_COUNT;
    END IF;

    DELETE FROM apiome.usage_sample
    WHERE id = ANY (ARRAY(
        SELECT s.id FROM apiome.usage_sample s
        WHERE s.captured_at < p_now - INTERVAL '7 days'
        ORDER BY s.captured_at
        LIMIT v_batch
    ));
    GET DIAGNOSTICS v_samples = ROW_COUNT;

    WITH RECURSIVE keys_with_rows(tenant_id, project_id) AS (
        -- Loose scan of the (tenant, project) pairs with daily rows (idx_usage_daily_project_day).
        (SELECT u.tenant_id, u.project_id FROM apiome.usage_daily u
         ORDER BY u.tenant_id, u.project_id LIMIT 1)
        UNION ALL
        SELECT n.tenant_id, n.project_id
        FROM keys_with_rows k
        CROSS JOIN LATERAL (
            SELECT u.tenant_id, u.project_id FROM apiome.usage_daily u
            WHERE (u.tenant_id, u.project_id) > (k.tenant_id, k.project_id)
            ORDER BY u.tenant_id, u.project_id
            LIMIT 1
        ) n
    ),
    cutoffs AS MATERIALIZED (
        SELECT k.tenant_id, k.project_id, c.cutoff
        FROM keys_with_rows k
        JOIN unnest(v_tenants, v_rollup_cutoffs) AS c(tenant_id, cutoff) ON c.tenant_id = k.tenant_id
        WHERE c.cutoff IS NOT NULL
    ),
    doomed AS (
        SELECT x.id
        FROM cutoffs c
        CROSS JOIN LATERAL (
            SELECT u.id
            FROM apiome.usage_daily u
            WHERE u.tenant_id = c.tenant_id AND u.project_id = c.project_id AND u.day < c.cutoff
            ORDER BY u.day
            LIMIT v_batch
        ) x
        LIMIT v_batch
    )
    DELETE FROM apiome.usage_daily
    WHERE id = ANY (ARRAY(SELECT id FROM doomed));
    GET DIAGNOSTICS v_daily = ROW_COUNT;

    v_fields := apiome.purge_usage_tenant_days('usage_field_daily', v_tenants, v_rollup_cutoffs, v_batch);
    v_unmatched := apiome.purge_usage_tenant_days('usage_unmatched_daily', v_tenants, v_rollup_cutoffs, v_batch);
    v_batches := apiome.purge_usage_tenant_days('usage_ingest_batch', v_tenants, v_rollup_cutoffs, v_batch);

    RETURN jsonb_build_object(
        'hourly', v_hourly,
        'samples', v_samples,
        'daily', v_daily,
        'fields', v_fields,
        'unmatched', v_unmatched,
        'batches', v_batches
    );
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_usage(TIMESTAMPTZ, INTEGER) IS
    'Prune the usage index per tier (at most p_batch rows per table per call, oldest first): hourly '
    'rows past usage_hourly_retention_days on finalized days only, samples after 7 days, daily / '
    'field / unmatched rows and ledger batches past usage_rollup_retention_days. Returns the rows '
    'deleted per table as JSON (RDG-1.1 #5759, RDB-23 #7792).';

-- ---------------------------------------------------------------------------------------------------
-- Presence heartbeats (COL-4.1, V375): no index on the columns a heartbeat rewrites.
-- ---------------------------------------------------------------------------------------------------

-- Every element_locks query is by project_id (primary key); none reads expires_at alone.
DROP INDEX IF EXISTS idx_element_locks_expiry;

-- Every project_presence query is by project_id (primary key); the last_seen_at filter is a recheck.
DROP INDEX IF EXISTS idx_project_presence_seen;

-- Room on each page for the heartbeat's new tuple version, so the update stays HOT.
ALTER TABLE element_locks SET (fillfactor = 70);
ALTER TABLE project_presence SET (fillfactor = 70);
