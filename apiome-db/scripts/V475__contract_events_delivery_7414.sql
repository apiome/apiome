-- Contract events told to owners and webhooks — SCT-7.3 (#7414).
--
-- `contract_event` (V470) is the outbox of `contract.verdict.changed`. This migration lets the
-- consumer (apiome-rest `app.contract_events`) read it:
--
--   1. `contract.run.completed` joins the event types: one row per finished run, for push webhooks.
--   2. claimed_at / attempts — a worker claims an event for a few minutes, so replicas never handle
--      one at the same time and an event whose worker stopped is taken again (a few times at most).
--   3. Events raised before there was a consumer are marked handled: nobody is told about a verdict
--      that changed weeks before the upgrade.
--   4. `contract` joins the kinds of `unowned_findings`: a verdict change nobody owns is recorded
--      under the contract. A contract's owner is `contract.owner_team_id`, so `entity_owners` does
--      not take the kind.
--
-- Online: two columns (constant default), and two CHECK swaps on small tables.
--
-- Rollback notes:
--   DELETE FROM apiome.unowned_findings WHERE entity_kind = 'contract';  -- then restore V451's CHECK
--   DELETE FROM apiome.contract_event WHERE event_type = 'contract.run.completed';  -- then V470's CHECK
--   ALTER TABLE apiome.contract_event DROP COLUMN IF EXISTS claimed_at, DROP COLUMN IF EXISTS attempts;

SET search_path TO apiome, public;

ALTER TABLE contract_event DROP CONSTRAINT IF EXISTS contract_event_type_check;
ALTER TABLE contract_event
    ADD CONSTRAINT contract_event_type_check
        CHECK (event_type IS NOT NULL AND event_type IN ('contract.verdict.changed', 'contract.run.completed'));

ALTER TABLE contract_event
    ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMP WITH TIME ZONE,
    ADD COLUMN IF NOT EXISTS attempts SMALLINT NOT NULL DEFAULT 0
        CONSTRAINT contract_event_attempts_check CHECK (attempts >= 0);

UPDATE contract_event SET delivered_at = CURRENT_TIMESTAMP WHERE delivered_at IS NULL;

COMMENT ON TABLE contract_event IS
    'Outbox of contract events — contract.verdict.changed, contract.run.completed — for owner notifications and webhooks (SCT-3.4, #7388; SCT-7.3, #7414)';
COMMENT ON COLUMN contract_event.claimed_at IS 'When a worker last took the event; taken again after a few minutes while delivered_at is NULL';
COMMENT ON COLUMN contract_event.attempts IS 'How many times a worker took the event';

ALTER TABLE unowned_findings DROP CONSTRAINT IF EXISTS unowned_findings_kind_check;
ALTER TABLE unowned_findings
    ADD CONSTRAINT unowned_findings_kind_check
        CHECK (entity_kind IN ('project', 'catalog_item', 'mcp_endpoint', 'consumer', 'connector', 'agent', 'model',
                               'gateway_config', 'component', 'pacticipant', 'contract'));
