/**
 * What a tenant's purge deletes (RDB-11, #7780; RDB-13, #7782).
 *
 * The list of tables, and which of their rows are the tenant's, comes from the plan
 * `apiome.purge_tenant` itself works from (V514), so what is shown is what is deleted.
 */

import type pg from "pg";

/** How many of a tenant's rows one table holds. */
export type TableRows = {
  /** `schema.table`. */
  table: string;
  rows: number;
};

/** One table of the plan. */
type PlanStep = { table_name: string; row_condition: string };

/**
 * The purge's plan for a tenant, made in a transaction that is rolled back: only asking what would be
 * deleted must not begin the purge, which would end the tenant's restore window.
 *
 * @param client - an open connection with no transaction in progress.
 * @param tenantId - the id of a soft-deleted tenant.
 * @returns each table with the SQL condition that selects the tenant's rows (`$1` is the id).
 */
async function readPlan(client: pg.Client, tenantId: string): Promise<PlanStep[]> {
  await client.query("BEGIN");
  try {
    await client.query(
      `INSERT INTO apiome.tenant_purges (tenant_id, tenant_slug, tenant_deleted_at)
       SELECT id, slug, deleted_at FROM apiome.tenants WHERE id = $1
       ON CONFLICT (tenant_id) DO NOTHING`,
      [tenantId],
    );
    await client.query("SELECT apiome.plan_tenant_purge($1)", [tenantId]);
    const res = await client.query<PlanStep>(
      "SELECT table_name, row_condition FROM apiome.tenant_purge_steps WHERE tenant_id = $1 ORDER BY table_name",
      [tenantId],
    );
    return res.rows;
  } finally {
    await client.query("ROLLBACK");
  }
}

/**
 * Count the tenant's rows in every table its purge empties.
 *
 * One statement per table, outside a transaction: a single transaction would hold a lock on each of
 * the tables and their indexes at once, more than a default server's lock table has room for.
 *
 * @param client - an open connection with no transaction in progress.
 * @param tenantId - the id of a soft-deleted tenant.
 * @returns the tables that hold rows, most rows first, and how many tables were counted.
 */
export async function countTenantRows(
  client: pg.Client,
  tenantId: string,
): Promise<{ tables: TableRows[]; tablesChecked: number }> {
  const plan = await readPlan(client, tenantId);
  const tables: TableRows[] = [];
  for (const { table_name: table, row_condition: condition } of plan) {
    const res = await client.query<{ count: string }>(
      `SELECT count(*)::text AS count FROM ${table} WHERE ${condition}`,
      [tenantId],
    );
    const rows = Number(res.rows[0]?.count ?? "0");
    if (rows > 0) tables.push({ table, rows });
  }
  tables.sort((a, b) => b.rows - a.rows || a.table.localeCompare(b.table));
  return { tables, tablesChecked: plan.length };
}
