-- Field usage names a capture session of its own tenant — REL-2 (#8082).
--
-- V465 (PFX-9.8, #7326) added mock_consumer_capture_field_usage with a single-column reference to
-- its session: session_id → mock_consumer_capture_session (id). Both rows carry tenant_id, so a
-- usage row of tenant A could name a session of tenant B. The Pact tenant-isolation guard
-- (apiome-rest/tests/test_pact_tenant_isolation_migration.py, V447's rule) refuses that shape.
--
-- The reference becomes a composite (session_id, tenant_id) → (id, tenant_id), ON DELETE CASCADE
-- as before. The mock writes every usage row with its session's tenant (apiome_mock.consumer_capture),
-- so existing rows validate; a row that does not fails the migration loudly rather than staying
-- crossed.
--
-- mock_consumer_capture_session gains UNIQUE (id, tenant_id) so the reference can name it, and the
-- reference gets an index led by its columns (the #7195 coverage gate).
--
-- Rollback notes:
--   ALTER TABLE apiome.mock_consumer_capture_field_usage
--       DROP CONSTRAINT IF EXISTS mock_consumer_capture_field_usage_session_fk,
--       ADD CONSTRAINT mock_consumer_capture_field_usage_session_id_fkey
--           FOREIGN KEY (session_id) REFERENCES apiome.mock_consumer_capture_session (id) ON DELETE CASCADE;
--   DROP INDEX IF EXISTS apiome.idx_mock_consumer_capture_field_usage_session_tenant;
--   ALTER TABLE apiome.mock_consumer_capture_session DROP CONSTRAINT IF EXISTS mock_consumer_capture_session_id_tenant_key;

SET search_path TO apiome, public;

CREATE INDEX IF NOT EXISTS idx_mock_consumer_capture_field_usage_session_tenant
    ON mock_consumer_capture_field_usage (session_id, tenant_id);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'mock_consumer_capture_session_id_tenant_key'
          AND conrelid = 'apiome.mock_consumer_capture_session'::regclass
    ) THEN
        ALTER TABLE apiome.mock_consumer_capture_session
            ADD CONSTRAINT mock_consumer_capture_session_id_tenant_key UNIQUE (id, tenant_id);
    END IF;

    -- A usage row names a session of its own tenant.
    ALTER TABLE apiome.mock_consumer_capture_field_usage
        DROP CONSTRAINT IF EXISTS mock_consumer_capture_field_usage_session_id_fkey;
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'mock_consumer_capture_field_usage_session_fk'
          AND conrelid = 'apiome.mock_consumer_capture_field_usage'::regclass
    ) THEN
        ALTER TABLE apiome.mock_consumer_capture_field_usage
            ADD CONSTRAINT mock_consumer_capture_field_usage_session_fk
                FOREIGN KEY (session_id, tenant_id)
                REFERENCES apiome.mock_consumer_capture_session (id, tenant_id) ON DELETE CASCADE;
    END IF;
END $$;

COMMENT ON CONSTRAINT mock_consumer_capture_field_usage_session_fk ON mock_consumer_capture_field_usage IS
    'A usage row names a capture session of its own tenant (REL-2, #8082)';
