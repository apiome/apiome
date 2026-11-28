-- Contracts guided set-up: a third way to the first pact — PFX-9.3 (#7321).
--
-- **Generate a pact from a mock** (`/ade/dashboard/pacts/from-mock`) records a consumer's calls to
-- the hosted mock and writes the pact from them. The **Set up contracts** page (PFX-8.20, V460)
-- offers it as the first — and default — way to the first pact, so `first_pact_path` takes a third
-- value: `mock`, beside `tests` and `spec`.
--
-- Online: one check constraint replaced. Every stored value (`tests`, `spec`, NULL) satisfies the
-- wider check, so the new one validates without rewriting a row.
--
-- Rollback notes (only while no row holds `mock`):
--   ALTER TABLE apiome.pact_setup_progress DROP CONSTRAINT pact_setup_progress_first_pact_path_check;
--   ALTER TABLE apiome.pact_setup_progress ADD CONSTRAINT pact_setup_progress_first_pact_path_check
--       CHECK (first_pact_path IS NULL OR first_pact_path IN ('tests', 'spec'));

SET search_path TO apiome, public;

ALTER TABLE pact_setup_progress
    DROP CONSTRAINT IF EXISTS pact_setup_progress_first_pact_path_check;

ALTER TABLE pact_setup_progress
    ADD CONSTRAINT pact_setup_progress_first_pact_path_check
        CHECK (first_pact_path IS NULL OR first_pact_path IN ('mock', 'tests', 'spec'));

COMMENT ON COLUMN pact_setup_progress.first_pact_path IS 'The chosen way to the first pact: mock, tests or spec';
