-- Retention that runs: batched, clamped purges; purges for tables that had none; the retired
-- sign-up queue dropped (RDB-18, #7787).
--
-- Nine purge functions shipped as "run from cron" and nothing called them until the scheduler
-- (JOB-1.4, #7902) gave each a daily job. Each was one unbatched DELETE, and four of them
-- (purge_preservation_claims, purge_provider_verification_reports, purge_verification_schedule_runs,
-- purge_security_probe_reports) put their cutoff in the future on a negative argument and deleted
-- every row. Other tables had no retention at all. This script:
--
--   1. Rewrites the nine purges in the V429 shape: `p_batch` rows per call, oldest first
--      (`id = ANY(ARRAY(SELECT … ORDER BY … LIMIT p_batch))`), a retention of at least one day
--      (`GREATEST(p_retention_days, 1)`), and `p_now` so a test can set the clock. A caller repeats
--      the call until it returns less than `p_batch`. What each one deletes is unchanged.
--      The old one-argument signatures are dropped, not overloaded: `purge_x(365)` still resolves,
--      to the new function with its defaults.
--   2. Adds the index each age-ordered purge reads, where the table had none on that column alone.
--   3. Adds purges for tables without retention:
--        purge_export_git_delivery_runs, purge_export_webhook_delivery_runs,
--        purge_export_object_storage_delivery_runs, purge_export_auto_runs   by start time;
--        purge_portal_magic_links, purge_portal_reader_sessions,
--        purge_email_verification_tokens                                     by expiry.
--   4. Stops keeping a finished webhook delivery's body and token. `payload` (the signed request
--      body, up to 1 MiB) becomes nullable; scrub_export_webhook_delivery_runs() sets it to NULL on
--      runs that are `delivered` or `failed` and replaces the query string of `target_url` (which
--      may carry a token) with `?redacted`. apiome-rest does the same in the statement that closes
--      a run; the function covers the runs closed before this release. `payload_sha256` and
--      `signature` stay, so the record still says what was sent.
--   5. Drops `apiome.signup` (V009) and `apiome.legacy_signup_invitation` (V314) with the
--      read-only trigger function. V314 kept them "for one release"; no application reads or
--      writes them (apiome-ui/tests/signup-queue-retired.test.ts). Nothing is archived: the rows
--      are names, e-mail addresses and bcrypt password hashes of requests that were never
--      accounts, and keeping them is what this ticket reports. To keep a copy, export it BEFORE
--      upgrading:
--        \copy (SELECT name, email_address, signup_source, signup_date FROM apiome.signup) TO 'signup.tsv'
--        \copy (SELECT * FROM apiome.legacy_signup_invitation) TO 'legacy_signup_invitation.tsv'
--
-- Not done here: the verification purges still fail on a row whose delete sets a write-once row's
-- column to NULL (a schedule run pointing at a purged report) until the write-once triggers let
-- foreign-key actions through (RDB-12, #7781). Monthly partitioning of the append-only tables is
-- not adopted (see V429 for the per-tenant reasons); the batched deletes below keep up.
--
-- Lock impact:
--   * Each CREATE INDEX takes a SHARE lock on its table for the build, blocking writes to it for
--     that time. On a large table build it ahead with CREATE INDEX CONCURRENTLY IF NOT EXISTS (same
--     name and definition); every CREATE INDEX below is IF NOT EXISTS and then finds it in place.
--   * ALTER COLUMN payload DROP NOT NULL takes a brief ACCESS EXCLUSIVE lock on
--     export_webhook_delivery_runs; it changes the catalog only, no rewrite and no scan.
--   * DROP FUNCTION / CREATE FUNCTION lock only the functions. Between the two a concurrent purge
--     call would fail; the purges run from the worker, which is restarted with the release.
--   * DROP TABLE takes an ACCESS EXCLUSIVE lock on two tables nothing reads.
--   * No row is deleted or updated by this script: the scheduled jobs do that, in batches.
--
-- Rollback notes:
--   DROP FUNCTION IF EXISTS apiome.purge_email_verification_tokens(INTEGER, INTEGER, TIMESTAMPTZ);
--   DROP FUNCTION IF EXISTS apiome.purge_portal_reader_sessions(INTEGER, INTEGER, TIMESTAMPTZ);
--   DROP FUNCTION IF EXISTS apiome.purge_portal_magic_links(INTEGER, INTEGER, TIMESTAMPTZ);
--   DROP FUNCTION IF EXISTS apiome.purge_export_auto_runs(INTEGER, INTEGER, TIMESTAMPTZ);
--   DROP FUNCTION IF EXISTS apiome.purge_export_object_storage_delivery_runs(INTEGER, INTEGER, TIMESTAMPTZ);
--   DROP FUNCTION IF EXISTS apiome.purge_export_webhook_delivery_runs(INTEGER, INTEGER, TIMESTAMPTZ);
--   DROP FUNCTION IF EXISTS apiome.purge_export_git_delivery_runs(INTEGER, INTEGER, TIMESTAMPTZ);
--   DROP FUNCTION IF EXISTS apiome.scrub_export_webhook_delivery_runs(INTEGER);
--   DROP FUNCTION IF EXISTS apiome.export_webhook_scrubbed_url(TEXT);
--   For each of the nine rewritten purges: DROP FUNCTION IF EXISTS apiome.<name>(INTEGER, INTEGER,
--   TIMESTAMPTZ) (purge_mock_capture_exchanges(INTEGER, TIMESTAMPTZ)) and re-create it from V184,
--   V209, V211, V212, V215, V248, V252, V253 or V386.
--   DROP INDEX IF EXISTS apiome.<each index created below>;
--   `payload` cannot be made NOT NULL again once a run was scrubbed, and scrubbed bodies and query
--   strings are gone. Re-create the two sign-up tables from V009 and V314 (their rows are gone
--   unless exported). Roll apiome-rest back with it: this release's worker closes webhook runs with
--   export_webhook_scrubbed_url().

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- Indexes: each age-ordered purge reads its oldest rows from one index range, empty when nothing is
-- due. payload_analysis, conversion_evidence_snapshot, version_preservation_claims and
-- mock_capture_exchange already have theirs (V209, V215, V184, V248).
-- ---------------------------------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_verification_run_created_at
    ON verification_run (created_at);

CREATE INDEX IF NOT EXISTS idx_verification_target_audit_created_at
    ON verification_target_audit (created_at);

CREATE INDEX IF NOT EXISTS idx_provider_verification_report_created_at
    ON provider_verification_report (created_at);

CREATE INDEX IF NOT EXISTS idx_verification_schedule_run_created_at
    ON verification_schedule_run (created_at);

CREATE INDEX IF NOT EXISTS idx_security_probe_reports_created_at
    ON security_probe_reports (created_at);

CREATE INDEX IF NOT EXISTS idx_export_git_delivery_runs_started_at
    ON export_git_delivery_runs (started_at);

CREATE INDEX IF NOT EXISTS idx_export_webhook_delivery_runs_started_at
    ON export_webhook_delivery_runs (started_at);

CREATE INDEX IF NOT EXISTS idx_export_object_storage_delivery_runs_started_at
    ON export_object_storage_delivery_runs (started_at);

CREATE INDEX IF NOT EXISTS idx_export_auto_runs_created_at
    ON export_auto_runs (created_at);

CREATE INDEX IF NOT EXISTS idx_portal_magic_links_expires_at
    ON portal_magic_links (expires_at);

CREATE INDEX IF NOT EXISTS idx_portal_reader_sessions_expires_at
    ON portal_reader_sessions (expires_at);

CREATE INDEX IF NOT EXISTS idx_email_verification_token_expires_at
    ON email_verification_token (expires_at);

-- ---------------------------------------------------------------------------------------------------
-- A finished webhook delivery keeps neither its body nor its token.
-- ---------------------------------------------------------------------------------------------------
ALTER TABLE export_webhook_delivery_runs ALTER COLUMN payload DROP NOT NULL;

-- Closed runs that still hold their body: what scrub_export_webhook_delivery_runs() reads. Empty
-- once the backlog is scrubbed, because apiome-rest now clears the body as it closes a run.
CREATE INDEX IF NOT EXISTS idx_export_webhook_delivery_runs_unscrubbed
    ON export_webhook_delivery_runs (started_at)
    WHERE payload IS NOT NULL AND status IN ('delivered', 'failed');

CREATE OR REPLACE FUNCTION export_webhook_scrubbed_url(p_url TEXT)
RETURNS TEXT AS $$
    SELECT CASE WHEN position('?' IN u) > 0 THEN split_part(u, '?', 1) || '?redacted' ELSE u END
    FROM (SELECT split_part(p_url, '#', 1) AS u) s;
$$ LANGUAGE sql IMMUTABLE;

COMMENT ON FUNCTION export_webhook_scrubbed_url(TEXT) IS
    'A webhook receiver URL without its fragment and with its query string, which may carry a '
    'token, replaced by ?redacted. What a closed export webhook delivery keeps (RDB-18, #7787).';

CREATE OR REPLACE FUNCTION scrub_export_webhook_delivery_runs(p_batch INTEGER DEFAULT 10000)
RETURNS INTEGER AS $$
DECLARE
    v_scrubbed INTEGER;
BEGIN
    UPDATE apiome.export_webhook_delivery_runs
       SET payload = NULL,
           target_url = apiome.export_webhook_scrubbed_url(target_url)
     WHERE id = ANY (ARRAY(
        SELECT r.id FROM apiome.export_webhook_delivery_runs r
        WHERE r.payload IS NOT NULL
          AND r.status IN ('delivered', 'failed')
        ORDER BY r.started_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_scrubbed = ROW_COUNT;
    RETURN v_scrubbed;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION scrub_export_webhook_delivery_runs(INTEGER) IS
    'Clear the signed body and redact the URL query of up to p_batch export webhook deliveries that '
    'are delivered or failed, oldest first. Returns the rows changed (RDB-18, #7787).';

COMMENT ON COLUMN export_webhook_delivery_runs.payload IS
    'The exact signed request body while the run can still be attempted: retries re-send these '
    'bytes with the stored signature. NULL once the run is delivered or failed (RDB-18, #7787).';

COMMENT ON COLUMN export_webhook_delivery_runs.target_url IS
    'The receiver URL. Once the run is delivered or failed its query string, which may carry a '
    'token, is replaced by ?redacted (RDB-18, #7787).';

-- ---------------------------------------------------------------------------------------------------
-- The nine purges, batched and clamped. Same rows as before; at most p_batch a call.
-- ---------------------------------------------------------------------------------------------------

-- ECA-1.3 (V212): runs, with their cascaded operations, assertions and artifact references.
DROP FUNCTION IF EXISTS purge_verification_evidence(INTEGER);

CREATE OR REPLACE FUNCTION purge_verification_evidence(
    p_retention_days INTEGER DEFAULT 365,
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
    v_cutoff TIMESTAMPTZ := p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day');
BEGIN
    DELETE FROM apiome.verification_run
    WHERE id = ANY (ARRAY(
        SELECT v.id FROM apiome.verification_run v
        WHERE v.created_at < v_cutoff
        ORDER BY v.created_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_verification_evidence(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Hard-delete up to p_batch verification runs (and their cascaded operations, assertions and '
    'artifact references) older than p_retention_days (at least 1), oldest first. Returns the runs '
    'deleted (ECA-1.3 #4731, RDB-18 #7787).';

-- ECA-1.2 (V211): the verification-target audit ledger.
DROP FUNCTION IF EXISTS purge_verification_target_audit(INTEGER);

CREATE OR REPLACE FUNCTION purge_verification_target_audit(
    p_retention_days INTEGER DEFAULT 365,
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
    v_cutoff TIMESTAMPTZ := p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day');
BEGIN
    DELETE FROM apiome.verification_target_audit
    WHERE id = ANY (ARRAY(
        SELECT a.id FROM apiome.verification_target_audit a
        WHERE a.created_at < v_cutoff
        ORDER BY a.created_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_verification_target_audit(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Hard-delete up to p_batch verification-target audit entries older than p_retention_days (at '
    'least 1), oldest first. Returns the rows deleted (ECA-1.2 #4730, RDB-18 #7787).';

-- CPDO-1.1 (V209): analyses a newer one replaced, or of a revision deleted before the cutoff. The
-- current analysis of a live revision is never deleted, however old.
DROP FUNCTION IF EXISTS purge_payload_analysis(INTEGER);

CREATE OR REPLACE FUNCTION purge_payload_analysis(
    p_retention_days INTEGER DEFAULT 90,
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
    v_cutoff TIMESTAMPTZ := p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day');
BEGIN
    DELETE FROM apiome.payload_analysis
    WHERE id = ANY (ARRAY(
        SELECT pa.id FROM apiome.payload_analysis pa
        WHERE pa.created_at < v_cutoff
          AND (
                EXISTS (
                    SELECT 1
                    FROM apiome.payload_analysis newer
                    WHERE newer.version_id = pa.version_id
                      AND newer.analysis_sequence > pa.analysis_sequence
                )
                OR EXISTS (
                    SELECT 1
                    FROM apiome.versions v
                    WHERE v.id = pa.version_id
                      AND v.deleted_at IS NOT NULL
                      AND v.deleted_at < v_cutoff
                )
          )
        ORDER BY pa.created_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_payload_analysis(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Hard-delete up to p_batch payload analyses older than p_retention_days (at least 1) that a '
    'newer analysis of the same revision replaced, or whose revision was soft-deleted before the '
    'cutoff; oldest first. The current analysis of a live revision is never deleted. Returns the '
    'rows deleted (CPDO-1.1 #4794, RDB-18 #7787).';

-- CPDO-3.3 (V215): snapshots no conversion_provenance row names (crash orphans). The table's key is
-- (tenant_id, manifest_hash); it has no id.
DROP FUNCTION IF EXISTS purge_conversion_evidence_snapshots(INTEGER);

CREATE OR REPLACE FUNCTION purge_conversion_evidence_snapshots(
    p_retention_days INTEGER DEFAULT 90,
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
    v_cutoff TIMESTAMPTZ := p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day');
BEGIN
    DELETE FROM apiome.conversion_evidence_snapshot d
    WHERE (d.tenant_id, d.manifest_hash) IN (
        SELECT s.tenant_id, s.manifest_hash
        FROM apiome.conversion_evidence_snapshot s
        WHERE s.created_at < v_cutoff
          AND NOT EXISTS (
                SELECT 1
                FROM apiome.conversion_provenance cp
                WHERE cp.tenant_id = s.tenant_id
                  AND cp.projection_manifest_hash = s.manifest_hash
          )
        ORDER BY s.created_at
        LIMIT GREATEST(p_batch, 1)
    );
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_conversion_evidence_snapshots(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Delete up to p_batch conversion evidence snapshots older than p_retention_days (at least 1) '
    'that no conversion_provenance row references, oldest first. Only crash orphans ever match. '
    'Returns the rows deleted (CPDO-3.3 #4803, RDB-18 #7787).';

-- DCW-2.1 (V184): claims soft-deleted longer ago than the retention. Before this script a negative
-- argument put the cutoff in the future and deleted every soft-deleted claim.
DROP FUNCTION IF EXISTS purge_preservation_claims(INTEGER);

CREATE OR REPLACE FUNCTION purge_preservation_claims(
    p_retention_days INTEGER DEFAULT 30,
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
    v_cutoff TIMESTAMPTZ := p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day');
BEGIN
    DELETE FROM apiome.version_preservation_claims
    WHERE id = ANY (ARRAY(
        SELECT c.id FROM apiome.version_preservation_claims c
        WHERE c.deleted_at IS NOT NULL
          AND c.deleted_at < v_cutoff
        ORDER BY c.deleted_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_preservation_claims(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Hard-delete up to p_batch preservation claims soft-deleted more than p_retention_days (at '
    'least 1) ago, oldest first. Returns the rows deleted (DCW-2.1 private-suite#2352, RDB-18 #7787).';

-- PMR-2.4 (V248): captured traffic past its own expiry. No retention argument: each row carries
-- the instant it expires.
DROP FUNCTION IF EXISTS purge_mock_capture_exchanges();

CREATE OR REPLACE FUNCTION purge_mock_capture_exchanges(
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
BEGIN
    DELETE FROM apiome.mock_capture_exchange
    WHERE id = ANY (ARRAY(
        SELECT m.id FROM apiome.mock_capture_exchange m
        WHERE m.expires_at <= p_now
        ORDER BY m.expires_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_mock_capture_exchanges(INTEGER, TIMESTAMPTZ) IS
    'Delete up to p_batch mock capture exchanges past their expires_at, oldest first. Returns the '
    'rows deleted (PMR-2.4 #4747, RDB-18 #7787).';

-- CTG-4.3 (V252). Before this script a negative argument deleted every report.
DROP FUNCTION IF EXISTS purge_provider_verification_reports(INTEGER);

CREATE OR REPLACE FUNCTION purge_provider_verification_reports(
    p_retention_days INTEGER DEFAULT 365,
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
    v_cutoff TIMESTAMPTZ := p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day');
BEGIN
    DELETE FROM apiome.provider_verification_report
    WHERE id = ANY (ARRAY(
        SELECT r.id FROM apiome.provider_verification_report r
        WHERE r.created_at < v_cutoff
        ORDER BY r.created_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_provider_verification_reports(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Delete up to p_batch provider verification reports older than p_retention_days (at least 1), '
    'oldest first. Returns the rows deleted (CTG-4.3, RDB-18 #7787).';

-- CTG-4.4 (V253). Before this script a negative argument deleted every run.
DROP FUNCTION IF EXISTS purge_verification_schedule_runs(INTEGER);

CREATE OR REPLACE FUNCTION purge_verification_schedule_runs(
    p_retention_days INTEGER DEFAULT 365,
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
    v_cutoff TIMESTAMPTZ := p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day');
BEGIN
    DELETE FROM apiome.verification_schedule_run
    WHERE id = ANY (ARRAY(
        SELECT r.id FROM apiome.verification_schedule_run r
        WHERE r.created_at < v_cutoff
        ORDER BY r.created_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_verification_schedule_runs(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Delete up to p_batch verification schedule runs older than p_retention_days (at least 1), '
    'oldest first. Returns the rows deleted (CTG-4.4, RDB-18 #7787).';

-- ASP-4.1 (V386). Before this script a negative argument deleted every report.
DROP FUNCTION IF EXISTS purge_security_probe_reports(INTEGER);

CREATE OR REPLACE FUNCTION purge_security_probe_reports(
    p_retention_days INTEGER DEFAULT 365,
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
    v_cutoff TIMESTAMPTZ := p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day');
BEGIN
    DELETE FROM apiome.security_probe_reports
    WHERE id = ANY (ARRAY(
        SELECT r.id FROM apiome.security_probe_reports r
        WHERE r.created_at < v_cutoff
        ORDER BY r.created_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_security_probe_reports(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Delete up to p_batch security probe reports older than p_retention_days (at least 1), oldest '
    'first. Returns the rows deleted (ASP-4.1, RDB-18 #7787).';

-- ---------------------------------------------------------------------------------------------------
-- Export runs: the three delivery records and the auto-export runs. The export history ledger they
-- hang off is pruned after 90 days (MFX-46.1); these had no retention. A run is deleted by the time
-- it started, whatever its status: a run still open after a day or more is not going to finish.
-- ---------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION purge_export_git_delivery_runs(
    p_retention_days INTEGER DEFAULT 90,
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
    v_cutoff TIMESTAMPTZ := p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day');
BEGIN
    DELETE FROM apiome.export_git_delivery_runs
    WHERE id = ANY (ARRAY(
        SELECT r.id FROM apiome.export_git_delivery_runs r
        WHERE r.started_at < v_cutoff
        ORDER BY r.started_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_export_git_delivery_runs(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Delete up to p_batch export git delivery runs started more than p_retention_days (at least 1) '
    'ago, oldest first. Returns the rows deleted (RDB-18, #7787).';

CREATE OR REPLACE FUNCTION purge_export_webhook_delivery_runs(
    p_retention_days INTEGER DEFAULT 90,
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
    v_cutoff TIMESTAMPTZ := p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day');
BEGIN
    DELETE FROM apiome.export_webhook_delivery_runs
    WHERE id = ANY (ARRAY(
        SELECT r.id FROM apiome.export_webhook_delivery_runs r
        WHERE r.started_at < v_cutoff
        ORDER BY r.started_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_export_webhook_delivery_runs(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Delete up to p_batch export webhook delivery runs started more than p_retention_days (at least '
    '1) ago, oldest first. Returns the rows deleted (RDB-18, #7787).';

CREATE OR REPLACE FUNCTION purge_export_object_storage_delivery_runs(
    p_retention_days INTEGER DEFAULT 90,
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
    v_cutoff TIMESTAMPTZ := p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day');
BEGIN
    DELETE FROM apiome.export_object_storage_delivery_runs
    WHERE id = ANY (ARRAY(
        SELECT r.id FROM apiome.export_object_storage_delivery_runs r
        WHERE r.started_at < v_cutoff
        ORDER BY r.started_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_export_object_storage_delivery_runs(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Delete up to p_batch export object-storage delivery runs started more than p_retention_days '
    '(at least 1) ago, oldest first. Returns the rows deleted (RDB-18, #7787).';

CREATE OR REPLACE FUNCTION purge_export_auto_runs(
    p_retention_days INTEGER DEFAULT 90,
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
    v_cutoff TIMESTAMPTZ := p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day');
BEGIN
    DELETE FROM apiome.export_auto_runs
    WHERE id = ANY (ARRAY(
        SELECT r.id FROM apiome.export_auto_runs r
        WHERE r.created_at < v_cutoff
        ORDER BY r.created_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_export_auto_runs(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Delete up to p_batch auto-export runs created more than p_retention_days (at least 1) ago, '
    'oldest first. Returns the rows deleted (RDB-18, #7787).';

-- ---------------------------------------------------------------------------------------------------
-- Portal sign-in links and reader sessions, and e-mail verification links: one row per sign-in or
-- sign-up, useless once expired. p_retention_days counts from the row's expiry, so a link that has
-- just expired is still answered as "expired", not as unknown.
-- ---------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION purge_portal_magic_links(
    p_retention_days INTEGER DEFAULT 7,
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
    v_cutoff TIMESTAMPTZ := p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day');
BEGIN
    DELETE FROM apiome.portal_magic_links
    WHERE id = ANY (ARRAY(
        SELECT l.id FROM apiome.portal_magic_links l
        WHERE l.expires_at < v_cutoff
        ORDER BY l.expires_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_portal_magic_links(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Delete up to p_batch portal sign-in links that expired more than p_retention_days (at least 1) '
    'ago, used or not, oldest first. Returns the rows deleted (RDB-18, #7787).';

CREATE OR REPLACE FUNCTION purge_portal_reader_sessions(
    p_retention_days INTEGER DEFAULT 30,
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
    v_cutoff TIMESTAMPTZ := p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day');
BEGIN
    DELETE FROM apiome.portal_reader_sessions
    WHERE id = ANY (ARRAY(
        SELECT s.id FROM apiome.portal_reader_sessions s
        WHERE s.expires_at < v_cutoff
        ORDER BY s.expires_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_portal_reader_sessions(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Delete up to p_batch portal reader sessions that expired more than p_retention_days (at least '
    '1) ago, revoked or not, oldest first. Returns the rows deleted (RDB-18, #7787).';

-- An abandoned sign-up left its bcrypt pending_password_hash here for good (V318).
CREATE OR REPLACE FUNCTION purge_email_verification_tokens(
    p_retention_days INTEGER DEFAULT 7,
    p_batch INTEGER DEFAULT 10000,
    p_now TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
)
RETURNS INTEGER AS $$
DECLARE
    v_purged INTEGER;
    v_cutoff TIMESTAMPTZ := p_now - (GREATEST(p_retention_days, 1) * INTERVAL '1 day');
BEGIN
    DELETE FROM apiome.email_verification_token
    WHERE id = ANY (ARRAY(
        SELECT t.id FROM apiome.email_verification_token t
        WHERE t.expires_at < v_cutoff
        ORDER BY t.expires_at
        LIMIT GREATEST(p_batch, 1)
    ));
    GET DIAGNOSTICS v_purged = ROW_COUNT;
    RETURN v_purged;
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION purge_email_verification_tokens(INTEGER, INTEGER, TIMESTAMPTZ) IS
    'Delete up to p_batch e-mail verification links (with any pending password hash) that expired '
    'more than p_retention_days (at least 1) ago, used or not, oldest first. Returns the rows '
    'deleted (RDB-18, #7787).';

-- ---------------------------------------------------------------------------------------------------
-- The retired sign-up request queue (V009, read-only since V314) and its invitation ledger.
-- No CASCADE: an object that still depends on one of these tables fails the migration.
-- ---------------------------------------------------------------------------------------------------
DROP TABLE IF EXISTS apiome.legacy_signup_invitation;
DROP TABLE IF EXISTS apiome.signup;
DROP FUNCTION IF EXISTS apiome.signup_read_only();
