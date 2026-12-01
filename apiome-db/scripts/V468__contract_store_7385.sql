-- Saved contracts: contract, case and binding model — SCT-3.1 (#7385).
--
-- A Contracts check (SCT-2.5) stores nothing, so it cannot be repeated when the spec changes. This
-- migration lets a workspace keep the exchanges it relies on, name them, and say which project and
-- which versions they must hold against. Three tables:
--
--   contract          — a saved contract: handle, name, description, the project it is bound to,
--                       its version policy, the check profile and reading mode, ignore rules, an
--                       optional owner team and consumer (CTG-4.1 registry), labels, soft delete.
--   contract_case     — the contract's current cases, in order: name, exchange (SCT-1.3), what it
--                       expects, an operation hint, tags, enabled, and what redaction removed.
--   contract_revision — a write-once snapshot of the cases with its content hash, author and
--                       message, so a run (SCT-3.3) always names the exact cases it used.
--
-- Rules kept by the database:
--
--   1. **Nothing crosses a tenant.** Every table carries `tenant_id`, and every reference to a
--      tenant-owned row is composite with it: the project `(project_id, tenant_id)`, the owner team
--      `(owner_team_id, tenant_id)`, the consumer `(consumer_id, tenant_id)`, and a case or a revision
--      its contract `(contract_id, tenant_id)`. A contract of one tenant cannot be bound to a project
--      of another, and a case cannot be filed under another tenant's contract.
--   2. **A handle is taken only while it is live.** `slug` is unique per tenant among live contracts
--      (a partial unique index, as PFX-1.11 does it), so a deleted `checkout` can be saved again.
--      `check`, `check-trace` and `settings` are reserved: they are routes beside `/contracts/{slug}`.
--   3. **Deleting a project nulls nothing.** The binding has no ON DELETE action, so a permanent
--      project delete is refused while a contract is bound to it (`DELETE /projects/{id}?permanent`
--      answers 409 `delete_blocked`, naming `contract`). The app's delete is a `deleted_at` stamp,
--      which leaves the binding as it is: the contract is kept and reads *project deleted*.
--   4. **Soft delete as PFX-1.11.** A delete stamps `deleted_at` (who, why); the cases and revisions
--      stay, and a restore brings the contract back with all of them.
--   5. **At most 500 cases.** A case's `position` is 0–499 and unique per contract, so a contract
--      cannot hold more (the unique key is deferrable, so a reorder can swap positions in one
--      transaction).
--   6. **Revisions are write-once.** A trigger refuses every UPDATE of `contract_revision` except the
--      database's own `author_id` → NULL when that user is deleted. A revision's `number` is unique
--      per contract and counts up from 1.
--
-- Shapes the database checks: the version policy (`pinned:<version>` | `latest-published` |
-- `every-version`), the profile and mode vocabularies of the check engine (SCT-2.4), JSON kinds and
-- list sizes. The body limit (2 MiB) and the exchange format are checked by apiome-rest's
-- `app.contract_store` before anything is written, after redaction (SCT-3.7).
--
-- Online: three new tables; `teams` gains a unique index on `(id, tenant_id)` (built in place — the
-- table is small). No change to an existing row.
--
-- Rollback notes (reverse carefully in shared environments; saved contracts are lost):
--   DROP TABLE IF EXISTS apiome.contract_revision, apiome.contract_case, apiome.contract;
--   DROP FUNCTION IF EXISTS apiome.contract_revision_write_once();
--   ALTER TABLE apiome.teams DROP CONSTRAINT IF EXISTS teams_id_tenant_key;

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- 0. The composite key the owner-team binding references (rule 1)
-- ---------------------------------------------------------------------------------------------------
-- `projects_id_tenant_key` and `consumer_id_tenant_key` exist since V432.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'teams_id_tenant_key' AND conrelid = 'apiome.teams'::regclass
    ) THEN
        ALTER TABLE apiome.teams ADD CONSTRAINT teams_id_tenant_key UNIQUE (id, tenant_id);
    END IF;
END;
$$;

-- ---------------------------------------------------------------------------------------------------
-- 1. contract — a saved contract and its binding
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS contract (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,

    -- Rule 2. The handle URLs, contract files and CI jobs name; not editable.
    slug VARCHAR(128) NOT NULL
        CONSTRAINT contract_slug_shape_check
            CHECK (slug ~ '^[a-z0-9]([a-z0-9-]{0,126}[a-z0-9])?$')
        CONSTRAINT contract_slug_reserved_check
            CHECK (slug NOT IN ('check', 'check-trace', 'settings')),
    name VARCHAR(255) NOT NULL
        CONSTRAINT contract_name_not_blank_check CHECK (btrim(name) <> ''),
    description TEXT
        CONSTRAINT contract_description_length_check
            CHECK (description IS NULL OR length(description) <= 5000),

    -- Rule 3. The project whose versions the cases must hold against.
    project_id UUID NOT NULL,
    -- Which versions: the one named (a version label or a revision id), the latest published one,
    -- or every version, drafts included.
    version_policy VARCHAR(300) NOT NULL DEFAULT 'latest-published'
        CONSTRAINT contract_version_policy_check
            CHECK (version_policy IN ('latest-published', 'every-version')
                   OR version_policy ~ '^pinned:[^[:space:][:cntrl:]]([^[:cntrl:]]{0,253}[^[:space:][:cntrl:]])?$'),

    -- The check engine's strictness profile and reading mode (SCT-2.4, SCT-2.3).
    profile VARCHAR(16) NOT NULL DEFAULT 'balanced'
        CONSTRAINT contract_profile_check CHECK (profile IN ('strict', 'balanced', 'lenient')),
    mode VARCHAR(16) NOT NULL DEFAULT 'provider'
        CONSTRAINT contract_mode_check CHECK (mode IN ('provider', 'consumer')),
    -- Ignore rules as the check request takes them: `code`, `pointer`, `operation`, `reason`,
    -- `expires` (validated by apiome-rest's `app.contract_check_policy.parse_ignore_rules`).
    ignore_rules JSONB NOT NULL DEFAULT '[]'::jsonb
        CONSTRAINT contract_ignore_rules_check
            CHECK (jsonb_typeof(ignore_rules) = 'array' AND jsonb_array_length(ignore_rules) <= 500),

    -- Optional: the team that owns the contract, and the consumer (CTG-4.1) whose use it records.
    owner_team_id UUID,
    consumer_id UUID,

    labels TEXT[] NOT NULL DEFAULT '{}'
        CONSTRAINT contract_labels_check CHECK (cardinality(labels) <= 50),

    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_by UUID REFERENCES users(id) ON DELETE SET NULL,
    -- Email or key name at the time, kept after the user row is gone.
    created_by_label TEXT,
    updated_by_label TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    -- Rule 4.
    deleted_at TIMESTAMP WITH TIME ZONE,
    deleted_by UUID REFERENCES users(id) ON DELETE SET NULL,
    deleted_by_label TEXT,
    delete_reason TEXT
        CONSTRAINT contract_delete_reason_check
            CHECK (delete_reason IS NULL OR (deleted_at IS NOT NULL AND length(delete_reason) <= 500)),

    -- Referenced by cases and revisions (rule 1), and by runs later (SCT-3.3).
    CONSTRAINT contract_id_tenant_key UNIQUE (id, tenant_id),
    -- Rule 3: no ON DELETE action — a permanent project delete is refused, never silently nulled.
    CONSTRAINT contract_project_fk
        FOREIGN KEY (project_id, tenant_id)
        REFERENCES projects (id, tenant_id),
    -- `SET NULL (column)` clears the optional binding only; without the column list the delete would
    -- try to null `tenant_id` as well.
    CONSTRAINT contract_owner_team_fk
        FOREIGN KEY (owner_team_id, tenant_id)
        REFERENCES teams (id, tenant_id) ON DELETE SET NULL (owner_team_id),
    CONSTRAINT contract_consumer_fk
        FOREIGN KEY (consumer_id, tenant_id)
        REFERENCES consumer (id, tenant_id) ON DELETE SET NULL (consumer_id)
);

-- Rule 2: the handle is unique among live contracts only.
CREATE UNIQUE INDEX IF NOT EXISTS contract_tenant_slug_live_key
    ON contract (tenant_id, slug)
    WHERE deleted_at IS NULL;
-- The referential checks of the tenant and project keys (leading columns match as a set), and
-- "which contracts are bound to this project".
CREATE INDEX IF NOT EXISTS idx_contract_project
    ON contract (tenant_id, project_id);
CREATE INDEX IF NOT EXISTS idx_contract_owner_team
    ON contract (owner_team_id, tenant_id)
    WHERE owner_team_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_contract_consumer
    ON contract (consumer_id, tenant_id)
    WHERE consumer_id IS NOT NULL;
-- The deleted view and the restore lookup, newest first.
CREATE INDEX IF NOT EXISTS idx_contract_deleted
    ON contract (tenant_id, deleted_at DESC)
    WHERE deleted_at IS NOT NULL;

COMMENT ON TABLE contract IS
    'A saved contract: cases a project''s versions must hold against, with its version policy (SCT-3.1, #7385)';
COMMENT ON COLUMN contract.slug IS 'Stable handle (lowercase, hyphenated); unique per tenant among live contracts; never renamed';
COMMENT ON COLUMN contract.project_id IS 'The bound project; kept when the project is soft-deleted (the contract reads "project deleted"); a permanent project delete is refused';
COMMENT ON COLUMN contract.version_policy IS 'pinned:<version label or revision id> | latest-published | every-version';
COMMENT ON COLUMN contract.profile IS 'Check strictness profile (SCT-2.4): strict | balanced | lenient';
COMMENT ON COLUMN contract.mode IS 'How responses are read (SCT-2.3): provider | consumer';
COMMENT ON COLUMN contract.ignore_rules IS 'Ignore rules as the check request takes them (code, pointer, operation, reason, expires)';
COMMENT ON COLUMN contract.owner_team_id IS 'Optional owner team; cleared when the team row is removed';
COMMENT ON COLUMN contract.consumer_id IS 'Optional consumer (CTG-4.1 registry) whose use the contract records; cleared when the consumer row is removed';
COMMENT ON COLUMN contract.deleted_at IS 'Soft-delete stamp (PFX-1.11 style); cases and revisions stay and come back on restore';

-- ---------------------------------------------------------------------------------------------------
-- 2. contract_case — the current cases, in order
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS contract_case (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    contract_id UUID NOT NULL,

    -- Rule 5. 0-based order of the case in its contract.
    position INTEGER NOT NULL
        CONSTRAINT contract_case_position_check CHECK (position BETWEEN 0 AND 499),
    name VARCHAR(255) NOT NULL
        CONSTRAINT contract_case_name_not_blank_check CHECK (btrim(name) <> ''),
    -- The SCT-1.3 exchange (`protocol`, `request`, `response`), redacted (SCT-3.7). Its `name`,
    -- `expect` and `operation` live in the columns beside it.
    exchange JSONB NOT NULL
        CONSTRAINT contract_case_exchange_check CHECK (jsonb_typeof(exchange) = 'object'),
    expect VARCHAR(8) NOT NULL DEFAULT 'valid'
        CONSTRAINT contract_case_expect_check CHECK (expect IN ('valid', 'invalid')),
    -- `{"operationId": …}` or `{"method": …, "path": …}`: which operation the case is meant for.
    operation_hint JSONB
        CONSTRAINT contract_case_operation_hint_check
            CHECK (operation_hint IS NULL OR jsonb_typeof(operation_hint) = 'object'),
    tags TEXT[] NOT NULL DEFAULT '{}'
        CONSTRAINT contract_case_tags_check CHECK (cardinality(tags) <= 50),
    enabled BOOLEAN NOT NULL DEFAULT true,
    -- JSON pointers into the exchange whose values redaction replaced (SCT-3.7).
    redactions JSONB NOT NULL DEFAULT '[]'::jsonb
        CONSTRAINT contract_case_redactions_check CHECK (jsonb_typeof(redactions) = 'array'),

    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT contract_case_position_key UNIQUE (contract_id, position) DEFERRABLE INITIALLY DEFERRED,
    CONSTRAINT contract_case_contract_fk
        FOREIGN KEY (contract_id, tenant_id)
        REFERENCES contract (id, tenant_id) ON DELETE CASCADE
);

-- The referential checks of the tenant and contract keys.
CREATE INDEX IF NOT EXISTS idx_contract_case_contract
    ON contract_case (tenant_id, contract_id);

COMMENT ON TABLE contract_case IS
    'The current cases of a saved contract, in order; at most 500 (SCT-3.1, #7385)';
COMMENT ON COLUMN contract_case.position IS '0-based order in the contract; 0-499 and unique per contract (at most 500 cases)';
COMMENT ON COLUMN contract_case.exchange IS 'The SCT-1.3 exchange (protocol, request, response) after redaction (SCT-3.7)';
COMMENT ON COLUMN contract_case.expect IS 'valid: the payload must fit the spec; invalid: the spec must reject it';
COMMENT ON COLUMN contract_case.operation_hint IS 'Optional operation the case is meant for: {operationId} or {method, path}';
COMMENT ON COLUMN contract_case.redactions IS 'JSON pointers into the exchange whose values redaction replaced';

-- ---------------------------------------------------------------------------------------------------
-- 3. contract_revision — write-once snapshots of the cases
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS contract_revision (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    contract_id UUID NOT NULL,

    -- Rule 6. 1, 2, 3… per contract.
    number INTEGER NOT NULL
        CONSTRAINT contract_revision_number_check CHECK (number >= 1),
    -- The cases exactly as they were: an array of {name, exchange, expect, operation, tags,
    -- enabled, redactions}, in order.
    cases JSONB NOT NULL
        CONSTRAINT contract_revision_cases_check
            CHECK (jsonb_typeof(cases) = 'array' AND jsonb_array_length(cases) <= 500),
    case_count INTEGER NOT NULL
        CONSTRAINT contract_revision_case_count_check CHECK (case_count BETWEEN 0 AND 500),
    -- SHA-256 of the canonical JSON of `cases` (apiome-rest `app.contract_store.cases_hash`).
    content_hash CHAR(64) NOT NULL
        CONSTRAINT contract_revision_content_hash_check CHECK (content_hash ~ '^[0-9a-f]{64}$'),

    author_id UUID REFERENCES users(id) ON DELETE SET NULL,
    author_label TEXT,
    message TEXT
        CONSTRAINT contract_revision_message_check CHECK (message IS NULL OR length(message) <= 1000),
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT contract_revision_number_key UNIQUE (contract_id, number),
    -- Referenced by runs later (SCT-3.3).
    CONSTRAINT contract_revision_id_tenant_key UNIQUE (id, tenant_id),
    CONSTRAINT contract_revision_contract_fk
        FOREIGN KEY (contract_id, tenant_id)
        REFERENCES contract (id, tenant_id) ON DELETE CASCADE
);

-- The referential checks of the tenant and contract keys ("a contract's revisions" uses the number key).
CREATE INDEX IF NOT EXISTS idx_contract_revision_contract
    ON contract_revision (tenant_id, contract_id);

COMMENT ON TABLE contract_revision IS
    'Write-once snapshot of a contract''s cases, so a run names the exact cases it used (SCT-3.1, #7385)';
COMMENT ON COLUMN contract_revision.number IS '1-based revision number, unique per contract';
COMMENT ON COLUMN contract_revision.content_hash IS 'SHA-256 (hex) of the canonical JSON of cases';
COMMENT ON COLUMN contract_revision.author_label IS 'Who saved it, as text, kept after the user row is gone';

-- Rule 6.
CREATE OR REPLACE FUNCTION apiome.contract_revision_write_once()
RETURNS trigger AS $$
BEGIN
    -- The one change allowed is the database's own: author_id → NULL when the user is deleted.
    IF NEW.author_id IS NULL
       AND (to_jsonb(NEW) - 'author_id') = (to_jsonb(OLD) - 'author_id') THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'contract_revision rows are write-once (revision % of contract %)',
        OLD.number, OLD.contract_id
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

COMMENT ON FUNCTION apiome.contract_revision_write_once() IS
    'Refuses every UPDATE of contract_revision except author_id being nulled by a user delete (SCT-3.1, #7385)';

DROP TRIGGER IF EXISTS trg_contract_revision_write_once ON apiome.contract_revision;
CREATE TRIGGER trg_contract_revision_write_once
    BEFORE UPDATE ON apiome.contract_revision
    FOR EACH ROW
    EXECUTE FUNCTION apiome.contract_revision_write_once();
