/**
 * What still refers to a user (RDB-13, #7782). An account that anything refers to is never
 * hard-deleted: its row is what says who did it.
 *
 * The account's own rows do not count: those that cascade from `apiome.users`, such as sessions,
 * sign-ins, memberships and preferences. Being a tenant's administrator does count.
 */

import type pg from "pg";

import type { TableRows } from "./tenant-rows.js";

/** Every column that references `apiome.users(id)` and does not cascade, and the administrators. */
const REFERENCES_SQL = `
  SELECT format('%I.%I', n.nspname, c.relname) AS table,
         string_agg(format('%I = $1', a.attname), ' OR ' ORDER BY a.attname) AS condition
    FROM pg_constraint k
    JOIN pg_class c ON c.oid = k.conrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1]
   WHERE k.contype = 'f' AND k.confrelid = 'apiome.users'::regclass AND NOT c.relispartition
     AND (k.confdeltype <> 'c' OR k.conrelid = 'apiome.tenant_administrators'::regclass)
   GROUP BY n.nspname, c.relname
   ORDER BY 1`;

/**
 * Count the rows that refer to a user, one statement per table.
 *
 * @param client - an open connection with no transaction in progress.
 * @param userId - the user's id.
 * @returns the tables that hold such rows, most rows first; empty when the account owns nothing.
 */
export async function countUserReferences(client: pg.Client, userId: string): Promise<TableRows[]> {
  const references = await client.query<{ table: string; condition: string }>(REFERENCES_SQL);
  const tables: TableRows[] = [];
  for (const { table, condition } of references.rows) {
    const res = await client.query<{ count: string }>(
      `SELECT count(*)::text AS count FROM ${table} WHERE ${condition}`,
      [userId],
    );
    const rows = Number(res.rows[0]?.count ?? "0");
    if (rows > 0) tables.push({ table, rows });
  }
  return tables.sort((a, b) => b.rows - a.rows || a.table.localeCompare(b.table));
}
