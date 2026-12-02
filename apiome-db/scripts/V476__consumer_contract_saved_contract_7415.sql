-- Saved contracts in the consumer registry — SCT-7.4 (#7415).
--
-- A saved contract (V468 `contract`) that names a consumer is evidence of what the consumer uses. The
-- surface its runs cover is declared in the registry (V251 `consumer_contract`) with the source
-- `contract`, next to — never instead of — the surface the consumer declared itself or published in a pact:
--
--   1. `saved_contract_id` names the saved contract a revision came from. It is set exactly when the
--      source is `contract`. The row goes with the saved contract (CASCADE): without it the revision would
--      read as something the consumer declared itself. The reference carries the tenant, so a revision
--      never names another workspace's contract.
--   2. "One current revision per consumer" becomes one current revision per consumer **and origin**: one
--      declared or published by the consumer (`saved_contract_id IS NULL`), and one per saved contract.
--      Revision numbers stay one counter per consumer.
--
-- Online: one nullable column, a CHECK swap and two small partial indexes; every existing row has no
-- saved contract, so the new constraints hold for it.
--
-- Rollback notes:
--   DELETE FROM apiome.consumer_contract WHERE source = 'contract';
--   DROP INDEX IF EXISTS apiome.idx_consumer_contract_saved_current, apiome.idx_consumer_contract_saved_fk;
--   DROP INDEX IF EXISTS apiome.idx_consumer_contract_current;
--   CREATE UNIQUE INDEX idx_consumer_contract_current ON apiome.consumer_contract (consumer_id) WHERE is_current;
--   ALTER TABLE apiome.consumer_contract DROP COLUMN IF EXISTS saved_contract_id;  -- and its constraints
--   -- and re-apply V297's source CHECK ('pact', 'manual', 'agent').

SET search_path TO apiome, public;

ALTER TABLE consumer_contract ADD COLUMN IF NOT EXISTS saved_contract_id UUID;

ALTER TABLE consumer_contract DROP CONSTRAINT IF EXISTS consumer_contract_source_check;
ALTER TABLE consumer_contract
    ADD CONSTRAINT consumer_contract_source_check
        CHECK (source IN ('pact', 'manual', 'agent', 'contract'));

ALTER TABLE consumer_contract DROP CONSTRAINT IF EXISTS consumer_contract_saved_contract_source_check;
ALTER TABLE consumer_contract
    ADD CONSTRAINT consumer_contract_saved_contract_source_check
        CHECK ((source = 'contract') = (saved_contract_id IS NOT NULL));

ALTER TABLE consumer_contract DROP CONSTRAINT IF EXISTS consumer_contract_saved_contract_fk;
ALTER TABLE consumer_contract
    ADD CONSTRAINT consumer_contract_saved_contract_fk
        FOREIGN KEY (saved_contract_id, tenant_id)
        REFERENCES contract (id, tenant_id) ON DELETE CASCADE;

-- Rule 2. The old index allowed one current revision per consumer, whatever its origin.
DROP INDEX IF EXISTS idx_consumer_contract_current;
CREATE UNIQUE INDEX IF NOT EXISTS idx_consumer_contract_current
    ON consumer_contract (consumer_id)
    WHERE is_current AND saved_contract_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_consumer_contract_saved_current
    ON consumer_contract (consumer_id, saved_contract_id)
    WHERE is_current AND saved_contract_id IS NOT NULL;

-- The referential check of the saved contract, and "the revisions this contract declared".
CREATE INDEX IF NOT EXISTS idx_consumer_contract_saved_fk
    ON consumer_contract (saved_contract_id, tenant_id)
    WHERE saved_contract_id IS NOT NULL;

COMMENT ON COLUMN consumer_contract.saved_contract_id IS
    'The saved contract (V468) whose runs declared this revision; set exactly when source is contract (SCT-7.4, #7415)';
COMMENT ON COLUMN consumer_contract.source IS
    'pact (imported or published Pact document) | manual (UI picker or equivalent API call) | agent (an agent''s toolsets) | contract (a run of a saved contract)';
COMMENT ON COLUMN consumer_contract.is_current IS
    'One current revision per consumer for what it declared or published, and one per saved contract (partial unique indexes)';
