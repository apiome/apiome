-- Contract live runs — SCT-8.4 (#7421).
--
-- A run (V469) checks the cases a contract stores against a version. A **live run** sends each
-- case's stored request to a verification target (ECA-1.2) and checks what comes back today:
-- against the version, and against the response the case stores. `contract_run.live` says a run
-- was live and where its requests went:
--
--   {"target": {"id", "slug", "name", "environment", "protocol", "base_url"},
--    "allow_mutating": false,
--    "outcome": "could-not-connect"}          -- only when the target never answered
--
-- NULL for every other run. The target is copied, not referenced: a run reads the same after the
-- target is renamed or deleted, and no credential or policy is kept.
--
-- Rules:
--
--   1. **A live run is kept apart.** It is in the history, and never the contract's verdict for a
--      version: the status, the badge, the publish gate, the latest-verdict reads and
--      `contract.verdict.changed` skip rows with `live IS NOT NULL` (apiome-rest
--      `app.contract_run_store` and its readers). A staging outage cannot flip a version's gate.
--   2. **Immutable once finished**, like every run column: `contract_run_immutable()` compares the
--      whole row, so `live` (and its `outcome`, written with the run's end) cannot change later.
--
-- Online: one nullable column, no default, no rewrite; existing rows read NULL.
--
-- Rollback notes (live runs then read as plain runs; delete them first if that matters):
--   ALTER TABLE apiome.contract_run DROP COLUMN IF EXISTS live;

SET search_path TO apiome, public;

ALTER TABLE contract_run ADD COLUMN IF NOT EXISTS live JSONB;

ALTER TABLE contract_run DROP CONSTRAINT IF EXISTS contract_run_live_check;
ALTER TABLE contract_run
    ADD CONSTRAINT contract_run_live_check
    CHECK (live IS NULL OR COALESCE(jsonb_typeof(live->'target') = 'object', FALSE));

COMMENT ON COLUMN contract_run.live IS
    'Set for a live run (SCT-8.4, #7421): the verification target its requests were sent to, the opt-in to requests that change data, and outcome could-not-connect when the target never answered. NULL for a run that checks the stored cases. Live runs never count as a version''s verdict.';
