/**
 * Uniqueness on soft-delete tables (RDB-15, #7784).
 *
 * The rule (owner decision, 2026-12-05): a name is unique within its tenant or its parent, and a
 * soft-deleted entry keeps its name until it is permanently deleted or renamed. So a unique index on
 * a table with `deleted_at` must count deleted rows: it may not be partial on `deleted_at`.
 *
 * `listLiveOnlyUniqueIndexes` reads the live catalog; `test/soft-delete-unique-indexes.test.ts`
 * compares its result with `test/soft-delete-unique-index-allowlist.json`.
 */

import type pg from "pg";

/** A unique index that ignores soft-deleted rows. */
export type LiveOnlyUniqueIndex = {
  /** `table.index` — the allowlist key. */
  key: string;
  /** The index definition, as PostgreSQL prints it. */
  definition: string;
};

/**
 * List the unique indexes of the `apiome` schema whose predicate reads `deleted_at`.
 *
 * @param client - a connection to a migrated database.
 * @returns the indexes, sorted by key.
 */
export async function listLiveOnlyUniqueIndexes(client: pg.Client): Promise<LiveOnlyUniqueIndex[]> {
  const { rows } = await client.query<LiveOnlyUniqueIndex>(
    `SELECT t.relname || '.' || i.relname AS key, pg_get_indexdef(x.indexrelid) AS definition
       FROM pg_index x
       JOIN pg_class i ON i.oid = x.indexrelid
       JOIN pg_class t ON t.oid = x.indrelid
       JOIN pg_namespace n ON n.oid = t.relnamespace
      WHERE n.nspname = 'apiome'
        AND x.indisunique
        AND pg_get_expr(x.indpred, x.indrelid) ~ '\\mdeleted_at\\M'
      ORDER BY 1`,
  );
  return rows;
}
