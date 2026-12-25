/**
 * The invalid-index pre-flight (RDB-30, #7799).
 *
 * A `CREATE INDEX CONCURRENTLY` that fails or is cancelled leaves an index of that name behind,
 * marked INVALID: PostgreSQL maintains it but never reads it. A migration's `CREATE INDEX IF NOT
 * EXISTS` then finds the name, skips the build, and goes on to drop the index it replaces, so
 * queries are left with neither. `migrate` therefore refuses to start while such an index exists.
 */

import type pg from "pg";

import { CliError } from "./errors.js";

/** An index PostgreSQL marks INVALID. */
export type InvalidIndex = {
  /** Bare name, e.g. `idx_versions_x`. */
  name: string;
  /** Schema-qualified name, quoted where needed, ready for SQL. */
  qualified: string;
  /** Schema-qualified name of its table, quoted where needed. */
  table: string;
};

/** What a failed `REINDEX … CONCURRENTLY` leaves beside the real index: a copy to drop. */
const REINDEX_LEFTOVER = /_cc(?:new|old)\d*$/;

/**
 * The INVALID indexes of one schema.
 *
 * @param client - Open connection.
 * @param schema - Schema to look in.
 * @returns The indexes, by name; empty when the schema does not exist.
 */
export async function findInvalidIndexes(client: pg.Client, schema: string): Promise<InvalidIndex[]> {
  const res = await client.query<InvalidIndex>(
    `SELECT i.relname AS name,
            format('%I.%I', n.nspname, i.relname) AS qualified,
            format('%I.%I', tn.nspname, t.relname) AS "table"
       FROM pg_index x
       JOIN pg_class i ON i.oid = x.indexrelid
       JOIN pg_namespace n ON n.oid = i.relnamespace
       JOIN pg_class t ON t.oid = x.indrelid
       JOIN pg_namespace tn ON tn.oid = t.relnamespace
      WHERE NOT x.indisvalid AND n.nspname = $1
      ORDER BY i.relname`,
    [schema],
  );
  return res.rows;
}

/**
 * The error that stops `migrate`, with the statement that repairs each index. An index is rebuilt
 * rather than dropped, because the migration that defines it may already be recorded as applied
 * and would not create it again; only the copies a failed REINDEX left are dropped.
 *
 * @param indexes - The invalid indexes (at least one).
 * @returns A CliError (exit 1).
 */
export function invalidIndexError(indexes: readonly InvalidIndex[]): CliError {
  const names = indexes.map((index) => `${index.qualified} on ${index.table}`).join(", ");
  const repairs = indexes.map((index) =>
    REINDEX_LEFTOVER.test(index.name)
      ? `  DROP INDEX CONCURRENTLY ${index.qualified};`
      : `  REINDEX INDEX CONCURRENTLY ${index.qualified};`,
  );
  return new CliError(`Refusing to migrate: ${indexes.length} invalid index(es): ${names}.`, {
    hint:
      "A concurrent index build failed or is still running (see pg_stat_progress_create_index; let it finish). " +
      "A migration would keep the unusable index and could drop the one it replaces. " +
      "Repair each one, outside a transaction, then run migrate again:\n" +
      repairs.join("\n"),
    exitCode: 1,
  });
}
