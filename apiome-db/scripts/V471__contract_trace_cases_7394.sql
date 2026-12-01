-- Workflow cases in saved contracts — SCT-4.3 (#7394).
--
-- A saved contract could hold only single exchanges. A case can now also be a **trace**: a recorded
-- run of an Arazzo workflow (`apiome.contract.trace/v1` — the workflow it ran, its inputs and its
-- calls in order), checked step by step by the trace engine (SCT-4.2).
--
-- One change:
--
--   contract_case.kind — `exchange` (every existing case) or `trace`. A trace case keeps its trace
--                        document in `exchange` (the column holds the case's payload, whichever it
--                        is), redacted step by step (SCT-3.7): its `redactions` point into the trace
--                        (`/steps/2/request/headers/0/value`). `operation_hint` is always NULL and
--                        `expect` always `valid` for a trace.
--
-- Revisions need no change: `contract_revision.cases` is a JSON snapshot, and a trace case's entry
-- carries `"kind": "trace"` (an exchange case's carries no `kind`, so the content hash of every
-- existing revision stays the same). Run records need none either: `contract_run_case.entry` holds a
-- trace case's per-step results, and its `operation` is NULL.
--
-- Online: one column with a constant default and a CHECK every existing row satisfies.
--
-- Rollback notes (trace cases are lost; delete them first):
--   DELETE FROM apiome.contract_case WHERE kind = 'trace';
--   ALTER TABLE apiome.contract_case DROP CONSTRAINT IF EXISTS contract_case_kind_check,
--     DROP CONSTRAINT IF EXISTS contract_case_trace_shape_check, DROP COLUMN IF EXISTS kind;

SET search_path TO apiome, public;

ALTER TABLE contract_case
    ADD COLUMN IF NOT EXISTS kind VARCHAR(16) NOT NULL DEFAULT 'exchange';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'contract_case_kind_check' AND conrelid = 'apiome.contract_case'::regclass) THEN
        ALTER TABLE apiome.contract_case
            ADD CONSTRAINT contract_case_kind_check CHECK (kind IN ('exchange', 'trace'));
    END IF;
    -- A trace is always a positive case with no operation hint (its steps name their operations).
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'contract_case_trace_shape_check' AND conrelid = 'apiome.contract_case'::regclass) THEN
        ALTER TABLE apiome.contract_case
            ADD CONSTRAINT contract_case_trace_shape_check
                CHECK (kind = 'exchange' OR (expect = 'valid' AND operation_hint IS NULL));
    END IF;
END
$$;

COMMENT ON COLUMN contract_case.kind IS
    'exchange: one SCT-1.3 exchange; trace: an apiome.contract.trace/v1 run of an Arazzo workflow, kept in exchange (SCT-4.3, #7394)';
COMMENT ON COLUMN contract_case.exchange IS
    'The case payload after redaction (SCT-3.7): an SCT-1.3 exchange (protocol, request, response), or a trace document for kind = trace';
