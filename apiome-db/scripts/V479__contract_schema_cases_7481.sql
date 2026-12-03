-- Schema cases in saved contracts — SCT-9.6 (#7481).
--
-- A saved contract held exchanges and workflow traces. A case can now also be a **schema case**: a
-- bare payload checked against a schema of the version (`apiome.contract.payload/v1` — the schema's
-- name or JSON Pointer, and the body), so a payload check is kept and run again when the schema changes.
--
-- Two changes, both to CHECK constraints of apiome.contract_case:
--
--   contract_case_kind_check        — `kind` is `exchange`, `trace` or `schema`.
--   contract_case_trace_shape_check — replaced by contract_case_kind_shape_check. The old rule read
--                                     "every case that is not an exchange expects `valid` and has no
--                                     operation hint", which would refuse a negative schema case. Now:
--                                     a trace expects `valid`; a trace and a schema case have no
--                                     operation hint (`operation_hint` IS NULL). A schema case may
--                                     expect `invalid`.
--
-- A schema case keeps its payload document in `exchange` (`format`, `schema`, `body`), as a trace case
-- keeps its trace there; its `redactions` point into that document (`/body/json/card/number`).
--
-- Revisions need no change: `contract_revision.cases` is a JSON snapshot and a schema case's entry
-- carries `"kind": "schema"`. An exchange case's entry still carries no `kind`, so the content hash of
-- every existing revision stays the same. Run records need none either: `contract_run_case.entry`
-- holds the schema entry (`kind: schema`, `target`), and its `operation` is NULL.
--
-- Online: every existing row satisfies both new constraints (they only widen what is allowed), so they
-- are added NOT VALID and validated in a second step that takes no long lock.
--
-- Rollback notes (schema cases are lost; delete them first):
--   DELETE FROM apiome.contract_case WHERE kind = 'schema';
--   ALTER TABLE apiome.contract_case
--     DROP CONSTRAINT IF EXISTS contract_case_kind_shape_check,
--     DROP CONSTRAINT IF EXISTS contract_case_kind_check,
--     ADD CONSTRAINT contract_case_kind_check CHECK (kind IN ('exchange', 'trace')),
--     ADD CONSTRAINT contract_case_trace_shape_check
--       CHECK (kind = 'exchange' OR (expect = 'valid' AND operation_hint IS NULL));

SET search_path TO apiome, public;

ALTER TABLE apiome.contract_case DROP CONSTRAINT IF EXISTS contract_case_kind_check;
ALTER TABLE apiome.contract_case DROP CONSTRAINT IF EXISTS contract_case_trace_shape_check;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'contract_case_kind_check' AND conrelid = 'apiome.contract_case'::regclass) THEN
        ALTER TABLE apiome.contract_case
            ADD CONSTRAINT contract_case_kind_check CHECK (kind IN ('exchange', 'trace', 'schema')) NOT VALID;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'contract_case_kind_shape_check' AND conrelid = 'apiome.contract_case'::regclass) THEN
        ALTER TABLE apiome.contract_case
            ADD CONSTRAINT contract_case_kind_shape_check
                CHECK (
                    kind = 'exchange'
                    OR (kind = 'trace' AND expect = 'valid' AND operation_hint IS NULL)
                    OR (kind = 'schema' AND operation_hint IS NULL)
                ) NOT VALID;
    END IF;
END
$$;

ALTER TABLE apiome.contract_case VALIDATE CONSTRAINT contract_case_kind_check;
ALTER TABLE apiome.contract_case VALIDATE CONSTRAINT contract_case_kind_shape_check;

COMMENT ON COLUMN contract_case.kind IS
    'exchange: one SCT-1.3 exchange; trace: an apiome.contract.trace/v1 run of an Arazzo workflow; schema: an apiome.contract.payload/v1 payload checked against a schema — both kept in exchange (SCT-4.3 #7394, SCT-9.6 #7481)';
COMMENT ON COLUMN contract_case.exchange IS
    'The case payload after redaction (SCT-3.7): an SCT-1.3 exchange (protocol, request, response), a trace document for kind = trace, or a payload document (format, schema, body) for kind = schema';
