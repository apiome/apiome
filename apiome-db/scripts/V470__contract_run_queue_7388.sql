-- Contracts that re-run when the spec changes — SCT-3.4 (#7388).
--
-- A contract only run by hand finds the break after the consumer does. For contracts whose version
-- policy is `latest-published` or `every-version`, apiome-rest now queues runs itself:
--
--   * on `version.published` — a run against the new version (an after-commit job, so a tenant with
--     1,000 bound contracts never delays the publish: one INSERT … SELECT queues them all);
--   * on a draft's content-stamp change — a run against the draft, at most one per contract per
--     draft per 5 minutes, so the Publish dialog (SCT-7.1) has a fresh answer;
--   * on the contract's optional schedule — a run against its policy target, every `cadence_seconds`.
--
-- Four changes:
--
--   contract_run_queue        — the queue. One row per (contract, version, content stamp) asked for;
--                               the sweep (`app.contract_automation`) claims due rows, runs them and
--                               records what happened (`done` with the run, `skipped` with why, or
--                               `error`). Finished rows also serve the draft debounce ("when did this
--                               contract last queue a run for this draft, at which stamp?").
--   contract_event            — an outbox of `contract.verdict.changed`: a run whose verdict differs
--                               from the previous finished run for the same policy target. SCT-7.3
--                               reads it (`delivered_at` marks what it has handled).
--   contract_run.policy_target — the policy target a run answers for: `latest-published`,
--                               `pinned:<v>`, or `version:<id>` (every-version, drafts, overrides).
--   verification_schedule     — reused for contract schedules (V253): `contract_id` names the
--                               contract; `target_id` / `target_slug` (a deployment) are now set
--                               only on provider-verification schedules; exactly one of the two.
--
-- Rules kept by the database:
--
--   1. **Nothing crosses a tenant.** Every new reference is composite `(…, tenant_id)`, except the
--      queued version: `versions` carries no tenant (its tenant is its project's), as `contract_run`
--      documents.
--   2. **One pending run per (contract, version, content stamp).** A partial unique index on the
--      queue's open rows makes enqueueing idempotent (`ON CONFLICT DO NOTHING`). The (contract
--      revision, spec stamp) pair a run would check is deduplicated again when it is claimed: the
--      sweep skips a pair that already has a run (index on `contract_run (revision_id, spec_sha256)`).
--   3. **A schedule is either a deployment's or a contract's**, never both and never neither.
--
-- Online: two new tables, one nullable column, two indexes, one relaxed NOT NULL with a CHECK that
-- every existing row satisfies (all have a target). No existing row changes.
--
-- Rollback notes (reverse carefully in shared environments; contract schedules are lost):
--   DELETE FROM apiome.verification_schedule WHERE contract_id IS NOT NULL;
--   ALTER TABLE apiome.verification_schedule DROP CONSTRAINT IF EXISTS verification_schedule_subject_check,
--     DROP CONSTRAINT IF EXISTS verification_schedule_contract_fk, DROP COLUMN IF EXISTS contract_id,
--     ALTER COLUMN target_id SET NOT NULL, ALTER COLUMN target_slug SET NOT NULL;
--   DROP INDEX IF EXISTS apiome.idx_contract_run_pair, apiome.idx_contract_run_policy_target;
--   ALTER TABLE apiome.contract_run DROP COLUMN IF EXISTS policy_target;
--   DROP TABLE IF EXISTS apiome.contract_event, apiome.contract_run_queue;

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- 1. contract_run.policy_target — which policy target a run answers for
-- ---------------------------------------------------------------------------------------------------
ALTER TABLE contract_run
    ADD COLUMN IF NOT EXISTS policy_target VARCHAR(320)
        CONSTRAINT contract_run_policy_target_check
            CHECK (policy_target IS NULL OR policy_target ~ '^(latest-published|pinned:.+|version:[0-9a-f-]{36})$');

COMMENT ON COLUMN contract_run.policy_target IS
    'The policy target the run answers for: latest-published, pinned:<v> or version:<id> (SCT-3.4, #7388)';

-- The previous finished run for the same target (verdict changes), newest first.
CREATE INDEX IF NOT EXISTS idx_contract_run_policy_target
    ON contract_run (contract_id, policy_target, number DESC)
    WHERE policy_target IS NOT NULL;
-- Rule 2: has this (revision, spec stamp) pair been run already?
CREATE INDEX IF NOT EXISTS idx_contract_run_pair
    ON contract_run (revision_id, spec_sha256);

-- ---------------------------------------------------------------------------------------------------
-- 2. verification_schedule — a schedule of a deployment (V253) or of a contract
-- ---------------------------------------------------------------------------------------------------
ALTER TABLE verification_schedule
    ADD COLUMN IF NOT EXISTS contract_id UUID;
ALTER TABLE verification_schedule ALTER COLUMN target_id DROP NOT NULL;
ALTER TABLE verification_schedule ALTER COLUMN target_slug DROP NOT NULL;
ALTER TABLE verification_schedule DROP CONSTRAINT IF EXISTS verification_schedule_contract_fk;
ALTER TABLE verification_schedule
    ADD CONSTRAINT verification_schedule_contract_fk
        FOREIGN KEY (contract_id, tenant_id)
        REFERENCES contract (id, tenant_id) ON DELETE CASCADE;
-- Rule 3.
ALTER TABLE verification_schedule DROP CONSTRAINT IF EXISTS verification_schedule_subject_check;
ALTER TABLE verification_schedule
    ADD CONSTRAINT verification_schedule_subject_check
        CHECK ((target_id IS NULL) <> (contract_id IS NULL)
               AND (target_id IS NULL) = (target_slug IS NULL));

-- A contract has at most one live schedule; also the contract key's referential checks.
CREATE UNIQUE INDEX IF NOT EXISTS idx_verification_schedule_contract
    ON verification_schedule (contract_id)
    WHERE contract_id IS NOT NULL AND deleted_at IS NULL;

COMMENT ON COLUMN verification_schedule.contract_id IS
    'The saved contract this schedule runs (SCT-3.4, #7388); NULL for a provider-verification schedule';

-- ---------------------------------------------------------------------------------------------------
-- 3. contract_run_queue — runs asked for by a publish, a draft change or a schedule
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS contract_run_queue (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    contract_id UUID NOT NULL,

    -- The version to check, and its content stamp when the run was asked for. A queued run for a
    -- deleted version has nothing to check: it goes with the version.
    version_id UUID NOT NULL REFERENCES versions(id) ON DELETE CASCADE,
    version_stamp BIGINT NOT NULL,

    trigger VARCHAR(16) NOT NULL
        CONSTRAINT contract_run_queue_trigger_check
            CHECK (trigger IS NOT NULL AND trigger IN ('publish', 'schedule', 'draft-change')),
    -- The schedule that asked, for `schedule`.
    schedule_id UUID,

    state VARCHAR(16) NOT NULL DEFAULT 'queued'
        CONSTRAINT contract_run_queue_state_check
            CHECK (state IS NOT NULL AND state IN ('queued', 'running', 'done', 'skipped', 'error')),
    -- Why a row was skipped or failed (`duplicate`, `contract-deleted`, …, or the error).
    reason TEXT
        CONSTRAINT contract_run_queue_reason_check CHECK (reason IS NULL OR length(reason) <= 2000),
    -- The run it started.
    run_id UUID,

    due_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at TIMESTAMP WITH TIME ZONE,
    finished_at TIMESTAMP WITH TIME ZONE,

    CONSTRAINT contract_run_queue_id_tenant_key UNIQUE (id, tenant_id),
    CONSTRAINT contract_run_queue_contract_fk
        FOREIGN KEY (contract_id, tenant_id)
        REFERENCES contract (id, tenant_id) ON DELETE CASCADE,
    CONSTRAINT contract_run_queue_schedule_fk
        FOREIGN KEY (schedule_id, tenant_id)
        REFERENCES verification_schedule (id, tenant_id) ON DELETE SET NULL (schedule_id),
    CONSTRAINT contract_run_queue_run_fk
        FOREIGN KEY (run_id, tenant_id)
        REFERENCES contract_run (id, tenant_id) ON DELETE SET NULL (run_id)
);

-- Rule 2: one open row per (contract, version, stamp).
CREATE UNIQUE INDEX IF NOT EXISTS idx_contract_run_queue_open
    ON contract_run_queue (contract_id, version_id, version_stamp)
    WHERE state IN ('queued', 'running');
-- The sweep's claim: due rows, oldest first.
CREATE INDEX IF NOT EXISTS idx_contract_run_queue_due
    ON contract_run_queue (due_at, id)
    WHERE state = 'queued';
-- The draft debounce: the newest draft-change row of a (contract, draft).
CREATE INDEX IF NOT EXISTS idx_contract_run_queue_draft
    ON contract_run_queue (contract_id, version_id, created_at DESC)
    WHERE trigger = 'draft-change';
-- Retention of finished rows; also the tenant key's referential checks.
CREATE INDEX IF NOT EXISTS idx_contract_run_queue_finished
    ON contract_run_queue (finished_at)
    WHERE finished_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_contract_run_queue_version ON contract_run_queue (version_id);
CREATE INDEX IF NOT EXISTS idx_contract_run_queue_schedule
    ON contract_run_queue (schedule_id, tenant_id) WHERE schedule_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_contract_run_queue_run
    ON contract_run_queue (run_id, tenant_id) WHERE run_id IS NOT NULL;

COMMENT ON TABLE contract_run_queue IS
    'Contract runs asked for by a publish, a draft change or a schedule, and what became of them (SCT-3.4, #7388)';
COMMENT ON COLUMN contract_run_queue.version_stamp IS
    'versions.content_stamp when the run was asked for; one open row per (contract, version, stamp)';

-- ---------------------------------------------------------------------------------------------------
-- 4. contract_event — the contract.verdict.changed outbox
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS contract_event (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    contract_id UUID NOT NULL,
    -- The run that changed the verdict (nulled when retention removes it; the payload keeps its number).
    run_id UUID,
    event_type VARCHAR(64) NOT NULL
        CONSTRAINT contract_event_type_check
            CHECK (event_type IS NOT NULL AND event_type IN ('contract.verdict.changed')),
    payload JSONB NOT NULL DEFAULT '{}'::jsonb
        CONSTRAINT contract_event_payload_check CHECK (jsonb_typeof(payload) = 'object'),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- Set by the consumer (SCT-7.3) once it has handled the event.
    delivered_at TIMESTAMP WITH TIME ZONE,

    CONSTRAINT contract_event_id_tenant_key UNIQUE (id, tenant_id),
    CONSTRAINT contract_event_contract_fk
        FOREIGN KEY (contract_id, tenant_id)
        REFERENCES contract (id, tenant_id) ON DELETE CASCADE,
    CONSTRAINT contract_event_run_fk
        FOREIGN KEY (run_id, tenant_id)
        REFERENCES contract_run (id, tenant_id) ON DELETE SET NULL (run_id)
);

-- Undelivered events, oldest first (the consumer's read).
CREATE INDEX IF NOT EXISTS idx_contract_event_pending
    ON contract_event (created_at, id)
    WHERE delivered_at IS NULL;
-- A contract's events, newest first; also the contract key's referential checks.
CREATE INDEX IF NOT EXISTS idx_contract_event_contract
    ON contract_event (tenant_id, contract_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_contract_event_run
    ON contract_event (run_id, tenant_id) WHERE run_id IS NOT NULL;
-- Retention.
CREATE INDEX IF NOT EXISTS idx_contract_event_created ON contract_event (created_at);

COMMENT ON TABLE contract_event IS
    'Outbox of contract events — contract.verdict.changed — for notifications and webhooks (SCT-3.4, #7388; read by SCT-7.3)';
