-- Indexes for the five foreign keys added since DBP-1.12 without one (RDB-26, #7795).
--
-- The schema CI job's foreign-key index coverage test (test/foreign-key-index-coverage.test.ts,
-- #7195) has failed on main since these keys landed; RDB-26 makes that job run the whole suite on a
-- migrated database, so the gap is closed here. Each index is led by exactly the key's columns, so
-- PostgreSQL's referential check (`WHERE <cols> = $1 … FOR KEY SHARE`) is an index probe instead of
-- a sequential scan of the child table for every deleted parent row:
--
--   agreement_comment.agreement_comment_parent_fk                  (parent_id, agreement_id)  V483
--   agreement_signed_document.agreement_signed_document_agreement_fk (agreement_id, tenant_id) V484
--   contract_run_queue.contract_run_queue_contract_fk              (contract_id, tenant_id)   V470
--   contract_run_queue.contract_run_queue_tenant_id_fkey           (tenant_id)                V470
--   verification_schedule.verification_schedule_contract_fk        (contract_id, tenant_id)   V470
--
-- `parent_id` and `verification_schedule.contract_id` are nullable and mostly NULL, so those two
-- are partial on `IS NOT NULL` (the planner proves it from the check's `= $1`; no write for a NULL
-- row). The others are plain.
--
-- Lock impact: CREATE INDEX (not CONCURRENTLY: the migrator runs each script in a transaction)
-- takes a SHARE lock on each table, blocking writes to it until the build ends. All four tables are
-- small (comments and documents of agreements, the contract run queue and schedules), so the build
-- takes milliseconds.
--
-- Rollback:
--   DROP INDEX IF EXISTS apiome.idx_agreement_comment_parent_fk,
--     apiome.idx_agreement_signed_document_agreement_fk, apiome.idx_contract_run_queue_contract_fk,
--     apiome.idx_contract_run_queue_tenant_id_fk, apiome.idx_verification_schedule_contract_fk;
--   Nothing reads the indexes by name; the previous release runs unchanged on either schema.

SET search_path TO apiome, public;

CREATE INDEX IF NOT EXISTS idx_agreement_comment_parent_fk
    ON agreement_comment (parent_id, agreement_id)
    WHERE parent_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_agreement_signed_document_agreement_fk
    ON agreement_signed_document (agreement_id, tenant_id);

CREATE INDEX IF NOT EXISTS idx_contract_run_queue_contract_fk
    ON contract_run_queue (contract_id, tenant_id);

CREATE INDEX IF NOT EXISTS idx_contract_run_queue_tenant_id_fk
    ON contract_run_queue (tenant_id);

CREATE INDEX IF NOT EXISTS idx_verification_schedule_contract_fk
    ON verification_schedule (contract_id, tenant_id)
    WHERE contract_id IS NOT NULL;
