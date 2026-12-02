-- Contracts settings: workspace defaults, ignore rules and publish-gate policy — SCT-6.8 (#7410).
--
-- `contract_settings` (V469, V472) held the run retention and the agents switch. The settings page
-- adds what a workspace repeats on every contract:
--
--   default_profile — the strictness a new contract and the Check page start with.
--   default_mode    — how responses are read (provider / consumer) for the same.
--   ignore_rules    — findings every contract and check skips. A JSON array of rules as the check
--                     engine reads them (`code`, `pointer`, `operation`, a required `reason`, an
--                     optional `expires`); the application validates each rule.
--   gate_policy     — what the Publish dialog does with failing bound contracts (SCT-7.1):
--                     off (no card), warn (card, publishing allowed — the default) or block.
--
-- Online: four columns with constant defaults; no row is rewritten.
--
-- Rollback notes:
--   ALTER TABLE apiome.contract_settings
--     DROP COLUMN IF EXISTS default_profile, DROP COLUMN IF EXISTS default_mode,
--     DROP COLUMN IF EXISTS ignore_rules, DROP COLUMN IF EXISTS gate_policy;

SET search_path TO apiome, public;

ALTER TABLE contract_settings
    ADD COLUMN IF NOT EXISTS default_profile TEXT NOT NULL DEFAULT 'balanced'
        CONSTRAINT contract_settings_default_profile_check CHECK (default_profile IN ('strict', 'balanced', 'lenient')),
    ADD COLUMN IF NOT EXISTS default_mode TEXT NOT NULL DEFAULT 'provider'
        CONSTRAINT contract_settings_default_mode_check CHECK (default_mode IN ('provider', 'consumer')),
    ADD COLUMN IF NOT EXISTS ignore_rules JSONB NOT NULL DEFAULT '[]'::jsonb
        CONSTRAINT contract_settings_ignore_rules_check CHECK (jsonb_typeof(ignore_rules) = 'array'),
    ADD COLUMN IF NOT EXISTS gate_policy TEXT NOT NULL DEFAULT 'warn'
        CONSTRAINT contract_settings_gate_policy_check CHECK (gate_policy IN ('off', 'warn', 'block'));

COMMENT ON COLUMN contract_settings.default_profile IS 'Strictness a new contract and the Check page start with.';
COMMENT ON COLUMN contract_settings.default_mode IS 'Reading mode (provider / consumer) a new contract and the Check page start with.';
COMMENT ON COLUMN contract_settings.ignore_rules IS 'Workspace-wide ignore rules applied to every contract run (reason required, validated by the application).';
COMMENT ON COLUMN contract_settings.gate_policy IS 'Publish-gate policy for failing bound contracts: off, warn (default) or block (SCT-7.1).';
