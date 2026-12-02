-- Every contract run of a workspace — SCT-6.5 (#7407).
--
-- The Contracts **Runs** page lists every run of the workspace, newest first, across contracts, with
-- filters for contract, project, version, verdict, trigger and date. apiome-rest serves it from
-- `GET /v1/tenants/{t}/contracts/runs` (`app.contract_run_store.list_workspace_runs`), paged by
-- `(started_at, id)` keys. Two changes:
--
--   1. `idx_contract_run_workspace` — the tenant's runs by start time, so a page is an index range
--      scan at 100,000 runs whatever the filters (they are applied to the rows the range reads).
--   2. `runs` becomes a reserved contract handle: `…/contracts/runs` is now a route name, so a contract
--      may not take it (as `check`, `check-trace` and `settings`). The old slug check is replaced by a
--      named one. It is added NOT VALID: a workspace that already has a contract called `runs` keeps
--      it (its page still opens by id), while no new one can be made.
--
-- Online: one index on a young table; the constraint is not validated against existing rows.
--
-- Rollback notes:
--   DROP INDEX IF EXISTS apiome.idx_contract_run_workspace;
--   ALTER TABLE apiome.contract DROP CONSTRAINT IF EXISTS contract_slug_reserved_check;
--   ALTER TABLE apiome.contract ADD CONSTRAINT contract_slug_check1
--       CHECK (slug NOT IN ('check', 'check-trace', 'settings'));

SET search_path TO apiome, public;

CREATE INDEX IF NOT EXISTS idx_contract_run_workspace
    ON contract_run (tenant_id, started_at DESC, id DESC);

DO $$
DECLARE
    old_check TEXT;
BEGIN
    FOR old_check IN
        SELECT con.conname
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
        WHERE nsp.nspname = 'apiome'
          AND rel.relname = 'contract'
          AND con.contype = 'c'
          AND con.conname <> 'contract_slug_reserved_check'
          AND pg_get_constraintdef(con.oid) LIKE '%check-trace%'
    LOOP
        EXECUTE format('ALTER TABLE apiome.contract DROP CONSTRAINT %I', old_check);
    END LOOP;
END
$$;

ALTER TABLE contract DROP CONSTRAINT IF EXISTS contract_slug_reserved_check;
ALTER TABLE contract
    ADD CONSTRAINT contract_slug_reserved_check
    CHECK (slug NOT IN ('check', 'check-trace', 'settings', 'runs')) NOT VALID;

COMMENT ON INDEX idx_contract_run_workspace IS
    'Every run of a workspace, newest first: the Contracts Runs page (SCT-6.5, #7407)';
COMMENT ON CONSTRAINT contract_slug_reserved_check ON contract IS
    'Handles that are route names under /contracts (check, check-trace, settings, runs) cannot name a contract';
