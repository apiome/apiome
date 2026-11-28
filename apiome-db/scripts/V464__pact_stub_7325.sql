-- Serve pacts as a mock — PFX-9.7 (#7325).
--
-- A consumer team developing against the spec mock gets more than any pact guarantees, so it comes
-- to rely on fields no contract protects. A **pact stub** answers with what the selected pacts
-- promise instead: the hosted mock serves `/{tenant}/~pacts/{provider}/{name}/…` by matching each
-- request to an interaction of those pacts and answering with its example, each provider state a
-- scenario (`X-Mock-Scenario`). A request no interaction matches is answered by the spec mock of
-- `fallback_version_id`, or with a 501.
--
--   * `pact_stub` — one stub per provider and name: which pacts it serves (`sources`: the latest
--     from each consumer's main branch, whatever is deployed, or one consumer version), what
--     answers a request no interaction matches, and who saved it.
--   * `pact_stub_notify()` — the mock compiles a stub once and keeps it in memory, so serving a
--     request reads nothing from the database. These triggers tell it, on the channel
--     `apiome_pact_stub_changed` with the tenant id as payload, when anything a stub is compiled
--     from changes: a stub itself, a pact published, a version on a branch, a deployment or
--     release recorded or ended, a version or pacticipant renamed or deleted. Postgres sends one
--     notification per tenant per transaction, however many rows changed.
--
-- Rules kept by the database:
--
--   1. **Nothing crosses a tenant.** A stub carries `tenant_id` and names its provider by
--      `(id, tenant_id)`, so it cannot serve another workspace's pacts; it goes with the tenant and
--      with the provider.
--   2. **A name is a URL segment.** Lowercase letters, digits and dashes, unique per provider.
--   3. **Known values only.** `fallback` is `spec` or `not-implemented`; `sources` is a non-empty
--      JSON array of at most ten entries. Deleting the fallback version clears it (the mock then
--      answers 501 and says why); the stub stays.
--
-- Online: one new table, one function, eight small row triggers (AFTER, notify only).
--
-- Rollback notes:
--   DROP TRIGGER IF EXISTS pact_stub_notify ON apiome.pact_stub;
--   DROP TRIGGER IF EXISTS pact_stub_notify ON apiome.pact_publication;
--   DROP TRIGGER IF EXISTS pact_stub_notify ON apiome.pacticipant_branch_version;
--   DROP TRIGGER IF EXISTS pact_stub_notify ON apiome.pacticipant_version;
--   DROP TRIGGER IF EXISTS pact_stub_notify ON apiome.pacticipant;
--   DROP TRIGGER IF EXISTS pact_stub_notify ON apiome.deployed_version;
--   DROP TRIGGER IF EXISTS pact_stub_notify ON apiome.released_version;
--   DROP FUNCTION IF EXISTS apiome.pact_stub_notify();
--   DROP TABLE IF EXISTS apiome.pact_stub;

SET search_path TO apiome, public;

CREATE TABLE IF NOT EXISTS pact_stub (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    provider_id UUID NOT NULL,

    -- Rule 2: the last segment of the stub's URL.
    name VARCHAR(63) NOT NULL
        CONSTRAINT pact_stub_name_shape_check CHECK (name ~ '^[a-z0-9][a-z0-9-]{0,62}$'),

    -- [{"kind": "main"} | {"kind": "deployed", "environment": "production"|null}
    --  | {"kind": "version", "consumer": "Orders UI", "version": "3.4.0"}]
    sources JSONB NOT NULL
        CONSTRAINT pact_stub_sources_check
            CHECK (jsonb_typeof(sources) = 'array' AND jsonb_array_length(sources) BETWEEN 1 AND 10),

    fallback VARCHAR(16) NOT NULL DEFAULT 'spec'
        CONSTRAINT pact_stub_fallback_check CHECK (fallback IN ('spec', 'not-implemented')),
    -- The spec mock that answers a request no interaction matches (rule 3: cleared, never cascaded).
    fallback_version_id UUID REFERENCES versions(id) ON DELETE SET NULL,

    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_by UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_by_label TEXT,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,

    -- Rule 1.
    CONSTRAINT pact_stub_provider_fkey
        FOREIGN KEY (provider_id, tenant_id) REFERENCES pacticipant (id, tenant_id) ON DELETE CASCADE,
    CONSTRAINT pact_stub_key UNIQUE (provider_id, tenant_id, name)
);

CREATE INDEX IF NOT EXISTS idx_pact_stub_tenant
    ON pact_stub (tenant_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_pact_stub_fallback_version
    ON pact_stub (fallback_version_id) WHERE fallback_version_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_pact_stub_updated_by
    ON pact_stub (updated_by) WHERE updated_by IS NOT NULL;

COMMENT ON TABLE pact_stub IS
    'A hosted stub answering with what the selected pacts of a provider promise (PFX-9.7, #7325)';
COMMENT ON COLUMN pact_stub.sources IS 'The pacts served: main / deployed (environment) / version (consumer, version)';
COMMENT ON COLUMN pact_stub.fallback IS 'spec: answer an unmatched request from the spec mock; not-implemented: 501';
COMMENT ON COLUMN pact_stub.fallback_version_id IS 'The spec mock behind the stub; NULL when not chosen or deleted';

-- Tell the mock a stub may need compiling again. The payload is the tenant id; a row whose tenant
-- cannot be found any more (its pacticipant was deleted in the same statement) sends nothing — the
-- pacticipant's own row trigger has already sent it.
CREATE OR REPLACE FUNCTION apiome.pact_stub_notify()
RETURNS trigger AS $$
DECLARE
    changed JSONB := CASE WHEN TG_OP = 'DELETE' THEN to_jsonb(OLD) ELSE to_jsonb(NEW) END;
    tenant TEXT := changed ->> 'tenant_id';
BEGIN
    IF tenant IS NULL THEN
        SELECT p.tenant_id::text INTO tenant
        FROM apiome.pacticipant p
        WHERE p.id = COALESCE(changed ->> 'pacticipant_id', changed ->> 'provider_id')::uuid;
    END IF;
    IF tenant IS NOT NULL THEN
        PERFORM pg_notify('apiome_pact_stub_changed', tenant);
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS pact_stub_notify ON pact_stub;
CREATE TRIGGER pact_stub_notify AFTER INSERT OR UPDATE OR DELETE ON pact_stub
    FOR EACH ROW EXECUTE FUNCTION apiome.pact_stub_notify();

DROP TRIGGER IF EXISTS pact_stub_notify ON pact_publication;
CREATE TRIGGER pact_stub_notify AFTER INSERT OR UPDATE OR DELETE ON pact_publication
    FOR EACH ROW EXECUTE FUNCTION apiome.pact_stub_notify();

DROP TRIGGER IF EXISTS pact_stub_notify ON pacticipant_branch_version;
CREATE TRIGGER pact_stub_notify AFTER INSERT OR DELETE ON pacticipant_branch_version
    FOR EACH ROW EXECUTE FUNCTION apiome.pact_stub_notify();

DROP TRIGGER IF EXISTS pact_stub_notify ON pacticipant_version;
CREATE TRIGGER pact_stub_notify AFTER UPDATE OF number, deleted_at OR DELETE ON pacticipant_version
    FOR EACH ROW EXECUTE FUNCTION apiome.pact_stub_notify();

DROP TRIGGER IF EXISTS pact_stub_notify ON pacticipant;
CREATE TRIGGER pact_stub_notify AFTER UPDATE OF slug, name, main_branch, deleted_at OR DELETE ON pacticipant
    FOR EACH ROW EXECUTE FUNCTION apiome.pact_stub_notify();

DROP TRIGGER IF EXISTS pact_stub_notify ON deployed_version;
CREATE TRIGGER pact_stub_notify AFTER INSERT OR UPDATE OR DELETE ON deployed_version
    FOR EACH ROW EXECUTE FUNCTION apiome.pact_stub_notify();

DROP TRIGGER IF EXISTS pact_stub_notify ON released_version;
CREATE TRIGGER pact_stub_notify AFTER INSERT OR UPDATE OR DELETE ON released_version
    FOR EACH ROW EXECUTE FUNCTION apiome.pact_stub_notify();
