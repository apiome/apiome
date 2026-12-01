-- Contract runs, their evidence and history — SCT-3.3 (#7387).
--
-- A saved contract (SCT-3.1) names the cases a project's versions must hold against. A run checks
-- every enabled case of one revision against one version with the check engine (SCT-EPIC-2) and
-- keeps the result, so a team can see when a contract started failing, against which version, and
-- hand the evidence to someone else. Three tables:
--
--   contract_run      — one run: the contract revision and the version it checked (with the spec's
--                       content stamp), what started it, who, the profile, mode and ignore rules it
--                       used, its state and progress, its verdict, counts and duration.
--   contract_run_case — one checked case of a run: its verdict, the operation it resolved to and
--                       its findings (the check report's entry).
--   contract_settings — a workspace's Contracts settings; for now the run retention (keep the
--                       newest N runs per contract and runs younger than D days; 200 / 180 when the
--                       workspace has no row). The settings route comes with SCT-6.8.
--
-- Rules kept by the database:
--
--   1. **Nothing crosses a tenant.** Every table carries `tenant_id`; the contract, the revision and
--      a run case's run are composite references `(…, tenant_id)`. The version is a single-column
--      reference: `versions` carries no tenant (its tenant is its project's), as
--      `provider_contract_publication.source_version_id` documents; the version's label and the
--      spec stamp are copied into the run, so a run reads the same after the version is gone.
--   2. **A run names exactly what it checked.** `revision_id` / `revision_number` and `spec_sha256`
--      (the SHA-256 of the rendered document) are required on every run.
--   3. **Runs are immutable once finished.** While `state = 'running'` the run's progress and result
--      are written; after that a trigger refuses every change except setting `gate_referenced_at`
--      (a gate that relied on the run) and the database's own nulling of `actor_id` / `version_id`
--      when that user or version is deleted. Run cases are write-once.
--   4. **Run numbers count up per contract** from 1 (`#148`), unique with the contract.
--   5. **Retention never removes what a reader relies on**: the sweep (apiome-rest
--      `app.contract_run_store.prune_contract_runs`) keeps the newest finished run per contract and
--      version and every run with `gate_referenced_at`; the indexes below serve it.
--
-- Online: three new tables; no change to an existing row.
--
-- Rollback notes (reverse carefully in shared environments; run history is lost):
--   DROP TABLE IF EXISTS apiome.contract_run_case, apiome.contract_run, apiome.contract_settings;
--   DROP FUNCTION IF EXISTS apiome.contract_run_immutable(), apiome.contract_run_case_write_once();

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- 1. contract_run — one run of a contract revision against a version
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS contract_run (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    contract_id UUID NOT NULL,

    -- Rule 4.
    number INTEGER NOT NULL
        CONSTRAINT contract_run_number_check CHECK (number >= 1),

    -- Rule 2. The cases checked.
    revision_id UUID NOT NULL,
    revision_number INTEGER NOT NULL
        CONSTRAINT contract_run_revision_number_check CHECK (revision_number >= 1),

    -- Rule 1 and 2. The version checked: kept as a reference while it exists, and as text always.
    version_id UUID REFERENCES versions(id) ON DELETE SET NULL,
    version_label TEXT,
    -- `project/{slug}/{version}` as the run resolved it.
    spec_ref VARCHAR(500) NOT NULL,
    spec_sha256 CHAR(64) NOT NULL
        CONSTRAINT contract_run_spec_sha256_check CHECK (spec_sha256 ~ '^[0-9a-f]{64}$'),

    -- What started the run, and who.
    trigger VARCHAR(16) NOT NULL DEFAULT 'manual'
        CONSTRAINT contract_run_trigger_check
            CHECK (trigger IN ('manual', 'cli', 'publish', 'schedule', 'draft-change')),
    actor_id UUID REFERENCES users(id) ON DELETE SET NULL,
    actor_label TEXT,
    message TEXT
        CONSTRAINT contract_run_message_check CHECK (message IS NULL OR length(message) <= 1000),

    -- The policy the run used (the contract's, or the run's override).
    profile VARCHAR(16) NOT NULL
        CONSTRAINT contract_run_profile_check CHECK (profile IN ('strict', 'balanced', 'lenient')),
    mode VARCHAR(16) NOT NULL
        CONSTRAINT contract_run_mode_check CHECK (mode IN ('provider', 'consumer')),
    ignore_rules JSONB NOT NULL DEFAULT '[]'::jsonb
        CONSTRAINT contract_run_ignore_rules_check
            CHECK (jsonb_typeof(ignore_rules) = 'array' AND jsonb_array_length(ignore_rules) <= 500),

    -- Rule 3. `running` while it checks (a large contract runs as a job), then `complete` or `error`.
    state VARCHAR(16) NOT NULL DEFAULT 'running'
        CONSTRAINT contract_run_state_check CHECK (state IN ('running', 'complete', 'error')),
    verdict VARCHAR(16)
        CONSTRAINT contract_run_verdict_check
            CHECK (verdict IS NULL OR verdict IN ('passed', 'failed', 'unchecked')),
    CONSTRAINT contract_run_verdict_state_check
        CHECK ((state = 'complete') = (verdict IS NOT NULL)),
    -- Counts by verdict, and `disabled` (cases kept but not checked).
    counts JSONB NOT NULL DEFAULT '{}'::jsonb
        CONSTRAINT contract_run_counts_check CHECK (jsonb_typeof(counts) = 'object'),
    -- The cases the run checks, and how many it has checked so far.
    case_count INTEGER NOT NULL
        CONSTRAINT contract_run_case_count_check CHECK (case_count BETWEEN 0 AND 500),
    cases_done INTEGER NOT NULL DEFAULT 0,
    CONSTRAINT contract_run_progress_check CHECK (cases_done BETWEEN 0 AND case_count),
    -- What went wrong, for `error`.
    error TEXT
        CONSTRAINT contract_run_error_check CHECK (error IS NULL OR length(error) <= 2000),
    -- Expired ignore rules and the coverage of the report, kept for the exports.
    report_extra JSONB NOT NULL DEFAULT '{}'::jsonb
        CONSTRAINT contract_run_report_extra_check CHECK (jsonb_typeof(report_extra) = 'object'),

    started_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TIMESTAMP WITH TIME ZONE,
    duration_ms INTEGER
        CONSTRAINT contract_run_duration_check CHECK (duration_ms IS NULL OR duration_ms >= 0),
    -- Rule 5. Set when a gate relied on this run.
    gate_referenced_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT contract_run_number_key UNIQUE (contract_id, number),
    CONSTRAINT contract_run_id_tenant_key UNIQUE (id, tenant_id),
    CONSTRAINT contract_run_contract_fk
        FOREIGN KEY (contract_id, tenant_id)
        REFERENCES contract (id, tenant_id) ON DELETE CASCADE,
    CONSTRAINT contract_run_revision_fk
        FOREIGN KEY (revision_id, tenant_id)
        REFERENCES contract_revision (id, tenant_id) ON DELETE CASCADE
);

-- A contract's history, newest first (`GET …/runs`, paged by number); also the tenant and contract
-- keys' referential checks.
CREATE INDEX IF NOT EXISTS idx_contract_run_history
    ON contract_run (tenant_id, contract_id, number DESC);
-- The latest run per version (status, retention's keep-the-latest rule) and the version key.
CREATE INDEX IF NOT EXISTS idx_contract_run_version
    ON contract_run (version_id, contract_id, number DESC)
    WHERE version_id IS NOT NULL;
-- The revision key.
CREATE INDEX IF NOT EXISTS idx_contract_run_revision
    ON contract_run (revision_id, tenant_id);
-- Runs left running by a stopped process (the sweep marks them `error`).
CREATE INDEX IF NOT EXISTS idx_contract_run_running
    ON contract_run (started_at)
    WHERE state = 'running';
-- Retention: runs past their age, oldest first.
CREATE INDEX IF NOT EXISTS idx_contract_run_created
    ON contract_run (created_at, id);

COMMENT ON TABLE contract_run IS
    'One run of a saved contract revision against a version: verdict, counts and evidence (SCT-3.3, #7387)';
COMMENT ON COLUMN contract_run.number IS '1-based run number, unique per contract (#148)';
COMMENT ON COLUMN contract_run.revision_id IS 'The contract revision whose cases were checked';
COMMENT ON COLUMN contract_run.version_id IS 'The version checked; nulled if the version row is deleted (version_label and spec_sha256 stay)';
COMMENT ON COLUMN contract_run.spec_sha256 IS 'SHA-256 of the rendered document checked against: the spec content stamp';
COMMENT ON COLUMN contract_run.trigger IS 'manual | cli | publish | schedule | draft-change';
COMMENT ON COLUMN contract_run.state IS 'running (a job, with cases_done progress) | complete | error; immutable once not running';
COMMENT ON COLUMN contract_run.gate_referenced_at IS 'Set when a gate relied on this run; retention never deletes it';

-- ---------------------------------------------------------------------------------------------------
-- 2. contract_run_case — one checked case of a run
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS contract_run_case (
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    run_id UUID NOT NULL,
    -- 0-based position among the run's checked cases.
    position INTEGER NOT NULL
        CONSTRAINT contract_run_case_position_check CHECK (position BETWEEN 0 AND 499),
    -- The case's id when the run started (case rows are rewritten on every save, so no reference).
    case_id UUID,
    name VARCHAR(255) NOT NULL,
    verdict VARCHAR(16) NOT NULL
        CONSTRAINT contract_run_case_verdict_check CHECK (verdict IN ('passed', 'failed', 'unchecked')),
    -- The resolved operation {operationId, method, path, pointer}, or NULL when unresolved.
    operation JSONB
        CONSTRAINT contract_run_case_operation_check
            CHECK (operation IS NULL OR jsonb_typeof(operation) = 'object'),
    -- The check report's entry for the case: resolution, findings, verdict reason.
    entry JSONB NOT NULL
        CONSTRAINT contract_run_case_entry_check CHECK (jsonb_typeof(entry) = 'object'),

    CONSTRAINT contract_run_case_pkey PRIMARY KEY (run_id, position),
    CONSTRAINT contract_run_case_run_fk
        FOREIGN KEY (run_id, tenant_id)
        REFERENCES contract_run (id, tenant_id) ON DELETE CASCADE
);

-- The run key's referential check (the primary key leads with run_id alone).
CREATE INDEX IF NOT EXISTS idx_contract_run_case_run
    ON contract_run_case (run_id, tenant_id);
CREATE INDEX IF NOT EXISTS idx_contract_run_case_tenant
    ON contract_run_case (tenant_id);

COMMENT ON TABLE contract_run_case IS
    'One checked case of a contract run: verdict, resolved operation and findings; write-once (SCT-3.3, #7387)';
COMMENT ON COLUMN contract_run_case.entry IS 'The check report entry (SCT-2.5) for the case';

-- ---------------------------------------------------------------------------------------------------
-- 3. contract_settings — the workspace's Contracts settings (run retention)
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS contract_settings (
    tenant_id UUID PRIMARY KEY REFERENCES tenants(id) ON DELETE CASCADE,
    -- Keep each contract's newest N runs ...
    run_keep_count INTEGER NOT NULL DEFAULT 200
        CONSTRAINT contract_settings_run_keep_count_check CHECK (run_keep_count BETWEEN 1 AND 10000),
    -- ... and every run younger than D days.
    run_keep_days INTEGER NOT NULL DEFAULT 180
        CONSTRAINT contract_settings_run_keep_days_check CHECK (run_keep_days BETWEEN 1 AND 3650),
    updated_by UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);

COMMENT ON TABLE contract_settings IS
    'A workspace''s Contracts settings; run retention defaults to 200 runs / 180 days without a row (SCT-3.3, #7387)';

-- ---------------------------------------------------------------------------------------------------
-- 4. Rule 3: immutability
-- ---------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION apiome.contract_run_immutable()
RETURNS trigger AS $$
DECLARE
    unchanged JSONB := to_jsonb(OLD) - 'gate_referenced_at' - 'actor_id' - 'version_id';
BEGIN
    IF OLD.state = 'running' THEN
        RETURN NEW;
    END IF;
    -- A gate may stamp a finished run once; the database nulls a deleted user or version.
    IF (to_jsonb(NEW) - 'gate_referenced_at' - 'actor_id' - 'version_id') = unchanged
       AND (NEW.gate_referenced_at IS NOT DISTINCT FROM OLD.gate_referenced_at OR OLD.gate_referenced_at IS NULL)
       AND (NEW.actor_id IS NOT DISTINCT FROM OLD.actor_id OR NEW.actor_id IS NULL)
       AND (NEW.version_id IS NOT DISTINCT FROM OLD.version_id OR NEW.version_id IS NULL) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'contract_run rows are immutable once finished (run % of contract %)',
        OLD.number, OLD.contract_id
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION apiome.contract_run_immutable() IS
    'Refuses changes to a finished contract_run except a gate stamp and the nulling of a deleted user or version (SCT-3.3, #7387)';

DROP TRIGGER IF EXISTS trg_contract_run_immutable ON apiome.contract_run;
CREATE TRIGGER trg_contract_run_immutable
    BEFORE UPDATE ON apiome.contract_run
    FOR EACH ROW
    EXECUTE FUNCTION apiome.contract_run_immutable();

CREATE OR REPLACE FUNCTION apiome.contract_run_case_write_once()
RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'contract_run_case rows are write-once (case % of run %)', OLD.position, OLD.run_id
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION apiome.contract_run_case_write_once() IS
    'Refuses every UPDATE of contract_run_case (SCT-3.3, #7387)';

DROP TRIGGER IF EXISTS trg_contract_run_case_write_once ON apiome.contract_run_case;
CREATE TRIGGER trg_contract_run_case_write_once
    BEFORE UPDATE ON apiome.contract_run_case
    FOR EACH ROW
    EXECUTE FUNCTION apiome.contract_run_case_write_once();
