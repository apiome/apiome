/**
 * What a tenant's hard delete takes with it (RDB-11, #7780).
 *
 * Over 400 tables hang off `apiome.tenants` through `ON DELETE CASCADE` foreign keys, directly or
 * through another table. The list is read from the catalog, so it cannot fall behind the schema.
 */

import type pg from "pg";

/** How many of a tenant's rows one table holds. */
export type TableRows = {
  /** `schema.table`. */
  table: string;
  rows: number;
};

/** One `ON DELETE CASCADE` foreign key. Identifiers are already quoted where they need it. */
export type CascadeKey = {
  /** The referencing table: its rows go when the parent's row goes. */
  child: string;
  columns: string[];
  /** The referenced table. */
  parent: string;
  parentColumns: string[];
};

const TENANTS = "apiome.tenants";

/** Every cascading foreign key of the database; a partition is covered by its partitioned table. */
const CASCADE_KEYS_SQL = `
  SELECT format('%I.%I', cn.nspname, cc.relname) AS child,
         format('%I.%I', pn.nspname, pc.relname) AS parent,
         ARRAY(SELECT quote_ident(a.attname) FROM unnest(k.conkey) WITH ORDINALITY AS u(num, ord)
                 JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = u.num
                ORDER BY u.ord) AS columns,
         ARRAY(SELECT quote_ident(a.attname) FROM unnest(k.confkey) WITH ORDINALITY AS u(num, ord)
                 JOIN pg_attribute a ON a.attrelid = k.confrelid AND a.attnum = u.num
                ORDER BY u.ord) AS "parentColumns"
    FROM pg_constraint k
    JOIN pg_class cc ON cc.oid = k.conrelid
    JOIN pg_namespace cn ON cn.oid = cc.relnamespace
    JOIN pg_class pc ON pc.oid = k.confrelid
    JOIN pg_namespace pn ON pn.oid = pc.relnamespace
   WHERE k.contype = 'f' AND k.confdeltype = 'c' AND NOT cc.relispartition
   ORDER BY 1, k.conname`;

/**
 * For every table a tenant's delete cascades to, the condition that selects the tenant's rows.
 *
 * Tables are walked outwards from `apiome.tenants`; a table's rows are those that reference a
 * selected row one step closer. A row that hangs off the tenant only by a longer path than its
 * table's shortest one is not counted.
 *
 * @param keys - the database's cascading foreign keys.
 * @returns table → SQL condition, with the tenant's id as `$1`. `apiome.tenants` is not included.
 */
export function tenantRowConditions(keys: CascadeKey[]): Map<string, string> {
  const conditions = new Map<string, string>([[TENANTS, "id = $1"]]);
  let level = new Set([TENANTS]);
  while (level.size > 0) {
    const found = new Map<string, string[]>();
    for (const key of keys) {
      if (!level.has(key.parent) || conditions.has(key.child)) continue;
      const condition =
        key.parent === TENANTS && key.parentColumns.join() === "id"
          ? `${key.columns.join()} = $1`
          : `(${key.columns.join(", ")}) IN (SELECT ${key.parentColumns.join(", ")}` +
            ` FROM ${key.parent} WHERE ${conditions.get(key.parent)})`;
      found.set(key.child, [...(found.get(key.child) ?? []), condition]);
    }
    for (const [table, parts] of found) conditions.set(table, parts.join(" OR "));
    level = new Set(found.keys());
  }
  conditions.delete(TENANTS);
  return conditions;
}

/**
 * Count the tenant's rows in every table its hard delete cascades to.
 *
 * One statement per table, outside a transaction: a single transaction would hold a lock on each of
 * the tables and their indexes at once, more than a default server's lock table has room for.
 *
 * @param client - an open connection with no transaction in progress.
 * @param tenantId - the tenant's id.
 * @returns the tables that hold rows, most rows first, and how many tables were counted.
 */
export async function countTenantRows(
  client: pg.Client,
  tenantId: string,
): Promise<{ tables: TableRows[]; tablesChecked: number }> {
  const keys = await client.query<CascadeKey>(CASCADE_KEYS_SQL);
  const conditions = tenantRowConditions(keys.rows);
  const tables: TableRows[] = [];
  for (const [table, condition] of conditions) {
    const res = await client.query<{ count: string }>(
      `SELECT count(*)::text AS count FROM ${table} WHERE ${condition}`,
      [tenantId],
    );
    const rows = Number(res.rows[0]?.count ?? "0");
    if (rows > 0) tables.push({ table, rows });
  }
  tables.sort((a, b) => b.rows - a.rows || a.table.localeCompare(b.table));
  return { tables, tablesChecked: conditions.size };
}
