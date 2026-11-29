-- Foreign-key index coverage for the pact tables (DBP-1.12, #7195 gate).
--
-- Three foreign keys had no index their referential check could use:
--   * pact_provider_state_override (state_id, tenant_id) -> pact_provider_state
--   * pacticipant_label (pacticipant_id, tenant_id) -> pacticipant
--   * pacticipant (tenant_id) -> tenants (the tenant/slug unique index is partial)
-- The user references (created_by, updated_by, deleted_by) are allowlisted, as elsewhere.
--
-- Rollback notes:
--   DROP INDEX IF EXISTS apiome.idx_pact_provider_state_override_state_fk;
--   DROP INDEX IF EXISTS apiome.idx_pacticipant_label_pacticipant_fk;
--   DROP INDEX IF EXISTS apiome.idx_pacticipant_tenant_id_fk;

SET search_path TO apiome, public;

CREATE INDEX IF NOT EXISTS idx_pact_provider_state_override_state_fk
    ON pact_provider_state_override (state_id, tenant_id);

CREATE INDEX IF NOT EXISTS idx_pacticipant_label_pacticipant_fk
    ON pacticipant_label (pacticipant_id, tenant_id);

CREATE INDEX IF NOT EXISTS idx_pacticipant_tenant_id_fk
    ON pacticipant (tenant_id);
