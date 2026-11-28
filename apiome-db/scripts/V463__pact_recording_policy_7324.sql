-- Standing CI recording and the "pact got looser" policy — PFX-9.6 (#7324).
--
-- A consumer's CI runs its tests against the hosted mock with `apiome pact record --publish`
-- (PFX-9.4). Each run turns the calls into a pact; this migration stores what happens next:
--
--   * `pact_recording_setting` — per mocked version and consumer: publish only when the tests
--     passed or always, and, when the new pact asks for less than the last one (an interaction or
--     a field dropped), publish and tell the owners or hold the pact for review. It also keeps the
--     last run's outcome for the page. No row = the defaults (tests pass, publish and tell);
--   * `pact_held_pact` — a pact held for review: the document exactly as recorded (text, so
--     approving publishes the very same bytes), the version it was recorded for, what changed
--     since the previous pact, and the decision when someone approves or discards it.
--
-- Rules kept by the database:
--
--   1. **Nothing crosses a tenant.** Every row carries `tenant_id` and goes with the tenant.
--   2. **A held pact is never lost.** It stays until someone decides; deleting the mocked version
--      keeps it (the version reference is cleared, its project and label are kept as text), and a
--      decision changes its status rather than deleting it.
--   3. **Known values only.** The policy columns and a held pact's status are checked.
--
-- Online: two new tables and their indexes.
--
-- Rollback notes:
--   DROP TABLE IF EXISTS apiome.pact_held_pact;
--   DROP TABLE IF EXISTS apiome.pact_recording_setting;

SET search_path TO apiome, public;

CREATE TABLE IF NOT EXISTS pact_recording_setting (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    version_id UUID NOT NULL REFERENCES versions(id) ON DELETE CASCADE,
    -- Denormalised for reading: the mock's project and version.
    project_slug TEXT NOT NULL,
    version_label TEXT NOT NULL,

    consumer TEXT NOT NULL
        CONSTRAINT pact_recording_setting_consumer_check CHECK (length(consumer) BETWEEN 1 AND 200),

    publish_when VARCHAR(16) NOT NULL DEFAULT 'tests-pass'
        CONSTRAINT pact_recording_setting_publish_when_check CHECK (publish_when IN ('tests-pass', 'always')),
    if_looser VARCHAR(16) NOT NULL DEFAULT 'publish-notify'
        CONSTRAINT pact_recording_setting_if_looser_check CHECK (if_looser IN ('publish-notify', 'hold')),
    -- When someone saved the policy; NULL while the row only holds a run's outcome (defaults apply).
    saved_at TIMESTAMP WITH TIME ZONE,

    -- The last run: {outcome, consumer_version, branch, interactions, change, reason, held_id}.
    last_run JSONB
        CONSTRAINT pact_recording_setting_last_run_object_check
            CHECK (last_run IS NULL OR jsonb_typeof(last_run) = 'object'),
    last_run_at TIMESTAMP WITH TIME ZONE,

    updated_by UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_by_label TEXT,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT pact_recording_setting_key UNIQUE (version_id, consumer)
);

CREATE INDEX IF NOT EXISTS idx_pact_recording_setting_tenant
    ON pact_recording_setting (tenant_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_pact_recording_setting_updated_by
    ON pact_recording_setting (updated_by) WHERE updated_by IS NOT NULL;

COMMENT ON TABLE pact_recording_setting IS
    'Standing CI recording: what a recorded pact does per mocked version and consumer (PFX-9.6, #7324)';
COMMENT ON COLUMN pact_recording_setting.publish_when IS 'tests-pass: publish only when the tests passed; always: publish either way';
COMMENT ON COLUMN pact_recording_setting.if_looser IS
    'When the pact dropped an interaction or field: publish-notify (publish, tell the owners) or hold (keep it for review)';
COMMENT ON COLUMN pact_recording_setting.saved_at IS 'When the policy was saved; NULL = defaults, the row only records runs';

CREATE TABLE IF NOT EXISTS pact_held_pact (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    -- Cleared when the mocked version is deleted; the held pact stays (rule 2).
    version_id UUID REFERENCES versions(id) ON DELETE SET NULL,
    project_slug TEXT NOT NULL,
    version_label TEXT NOT NULL,

    consumer TEXT NOT NULL
        CONSTRAINT pact_held_pact_consumer_check CHECK (length(consumer) BETWEEN 1 AND 200),
    provider TEXT NOT NULL
        CONSTRAINT pact_held_pact_provider_check CHECK (length(provider) BETWEEN 1 AND 200),
    consumer_version TEXT NOT NULL
        CONSTRAINT pact_held_pact_consumer_version_check CHECK (length(consumer_version) BETWEEN 1 AND 200),
    branch TEXT,
    tags TEXT[] NOT NULL DEFAULT '{}',
    build_url TEXT,

    -- The Pact document exactly as recorded (UTF-8 JSON text, never re-serialised).
    content TEXT NOT NULL,
    sha TEXT NOT NULL
        CONSTRAINT pact_held_pact_sha_check CHECK (sha ~ '^[0-9a-f]{64}$'),
    interaction_count INTEGER NOT NULL DEFAULT 0
        CONSTRAINT pact_held_pact_interaction_count_check CHECK (interaction_count >= 0),
    -- What changed since the previous pact (the generator's diff) and which version that was.
    changes JSONB NOT NULL DEFAULT '{}'::jsonb
        CONSTRAINT pact_held_pact_changes_object_check CHECK (jsonb_typeof(changes) = 'object'),
    previous_consumer_version TEXT,

    status VARCHAR(16) NOT NULL DEFAULT 'held'
        CONSTRAINT pact_held_pact_status_check CHECK (status IN ('held', 'published', 'discarded')),

    held_by UUID REFERENCES users(id) ON DELETE SET NULL,
    held_by_label TEXT,
    held_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    decided_by UUID REFERENCES users(id) ON DELETE SET NULL,
    decided_by_label TEXT,
    decided_at TIMESTAMP WITH TIME ZONE,
    decision_note TEXT
        CONSTRAINT pact_held_pact_decision_note_check CHECK (decision_note IS NULL OR length(decision_note) <= 1000),

    CONSTRAINT pact_held_pact_decided_check CHECK ((status = 'held') = (decided_at IS NULL))
);

CREATE INDEX IF NOT EXISTS idx_pact_held_pact_tenant_status
    ON pact_held_pact (tenant_id, status, held_at DESC);
CREATE INDEX IF NOT EXISTS idx_pact_held_pact_version
    ON pact_held_pact (version_id) WHERE version_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_pact_held_pact_held_by
    ON pact_held_pact (held_by) WHERE held_by IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_pact_held_pact_decided_by
    ON pact_held_pact (decided_by) WHERE decided_by IS NOT NULL;

COMMENT ON TABLE pact_held_pact IS
    'A recorded pact that got looser and was held for review instead of published (PFX-9.6, #7324)';
COMMENT ON COLUMN pact_held_pact.content IS 'The Pact document as recorded; approving publishes exactly these bytes';
COMMENT ON COLUMN pact_held_pact.changes IS 'added / removed / changed / unchanged / looser since the previous pact';
COMMENT ON COLUMN pact_held_pact.status IS 'held until decided; published (approved) or discarded, never deleted by a decision';
