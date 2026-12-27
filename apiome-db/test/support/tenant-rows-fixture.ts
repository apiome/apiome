/**
 * One row in every table that holds a workspace's data, made from the catalog (RDB-13, #7782).
 *
 * A hand-written fixture would miss the next table somebody adds. This one reads the columns and
 * foreign keys, so a new table is in the test the day its migration lands.
 *
 * It needs a scratch database: CHECK constraints are dropped (their rules cannot be guessed), and rows
 * are inserted with `session_replication_role = replica`, which turns triggers and foreign keys off.
 * Both are about writing the rows. The code under test then runs with every trigger and key on.
 */

import crypto from "node:crypto";

import type pg from "pg";

/** A column to fill. */
type Column = { table: string; name: string; type: string; needed: boolean; label: string | null };

/** A foreign key: `columns` of `table` reference `parentColumns` of `parent`. */
type Key = { table: string; columns: string[]; parent: string; parentColumns: string[] };

/** The rows made for one workspace: table → column → SQL literal. */
export type TenantRows = Map<string, Map<string, string>>;

const COLUMNS_SQL = `
  SELECT format('%I.%I', n.nspname, c.relname) AS table, quote_ident(a.attname) AS name,
         format_type(a.atttypid, a.atttypmod) AS type,
         a.attnotnull AND NOT a.atthasdef AND a.attidentity = '' AS needed,
         (SELECT e.enumlabel FROM pg_enum e WHERE e.enumtypid = a.atttypid ORDER BY e.enumsortorder LIMIT 1) AS label
    FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE n.nspname = 'apiome' AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped AND a.attgenerated = ''
   ORDER BY 1, a.attnum`;

const KEYS_SQL = `
  SELECT format('%I.%I', cn.nspname, cc.relname) AS table, format('%I.%I', pn.nspname, pc.relname) AS parent,
         ARRAY(SELECT quote_ident(a.attname) FROM unnest(k.conkey) WITH ORDINALITY u(num, ord)
                 JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = u.num ORDER BY u.ord) AS columns,
         ARRAY(SELECT quote_ident(a.attname) FROM unnest(k.confkey) WITH ORDINALITY u(num, ord)
                 JOIN pg_attribute a ON a.attrelid = k.confrelid AND a.attnum = u.num ORDER BY u.ord) AS "parentColumns"
    FROM pg_constraint k
    JOIN pg_class cc ON cc.oid = k.conrelid JOIN pg_namespace cn ON cn.oid = cc.relnamespace
    JOIN pg_class pc ON pc.oid = k.confrelid JOIN pg_namespace pn ON pn.oid = pc.relnamespace
   WHERE k.contype = 'f' AND cn.nspname = 'apiome'
   ORDER BY k.conname`;

/** Drop every CHECK constraint of the schema. Only ever on a scratch database. */
export async function dropCheckConstraints(client: pg.Client): Promise<void> {
  const checks = await client.query<{ sql: string }>(
    `SELECT format('ALTER TABLE %s DROP CONSTRAINT %I', conrelid::regclass, conname) AS sql
       FROM pg_constraint WHERE contype = 'c' AND connamespace = 'apiome'::regnamespace`,
  );
  for (const { sql } of checks.rows) await client.query(sql);
}

/** A value for the column that no other row has (an enum's first label), as a SQL literal. */
function distinctValue({ type, label }: Column): string {
  if (label !== null) return `'${label}'::${type}`;
  const hex = crypto.randomBytes(16).toString("hex");
  const vector = /^(?:\w+\.)?vector\((\d+)\)$/.exec(type);
  if (vector) return `'[${Array(Number(vector[1])).fill("0.1").join(",")}]'::${type}`;
  if (type.endsWith("[]")) return `'{}'::${type}`;
  if (type === "uuid") return `'${crypto.randomUUID()}'::uuid`;
  if (type === "boolean") return "true";
  if (/^(numeric|real|double)/.test(type)) return "0.5"; // fits any precision; never part of a key
  if (/^(smallint|integer|bigint)/.test(type)) return String(crypto.randomInt(1, 30_000));
  if (/^(timestamp|date)/.test(type)) return `'2026-01-01 00:00:${crypto.randomInt(10, 60)}+00'::${type}`;
  if (type.startsWith("time")) return `'12:00'::${type}`;
  if (type === "interval") return "'1 day'::interval";
  if (/^jsonb?$/.test(type)) return `'{}'::${type}`;
  if (type === "bytea") return `'\\x${hex}'::bytea`;
  if (type === "inet" || type === "cidr") return `'10.0.0.1'::${type}`;
  if (type === "tsvector") return "''::tsvector";
  const length = /\((\d+)\)$/.exec(type);
  return `'${hex.slice(0, length ? Number(length[1]) : 32)}'::${type}`;
}

/**
 * Insert one row into every given table for one new workspace. Foreign keys point at the
 * workspace's own rows, or at a user or licence made for it.
 *
 * @param client - a connection to a scratch database, as a superuser.
 * @param tables - the tables to fill, `apiome.tenants` included.
 * @returns what was inserted, tables only referenced (`apiome.users`, …) included.
 */
export async function insertTenantRows(client: pg.Client, tables: string[]): Promise<TenantRows> {
  const columns = (await client.query<Column>(COLUMNS_SQL)).rows;
  const keys = (await client.query<Key>(KEYS_SQL)).rows;
  const byTable = new Map<string, Column[]>();
  for (const column of columns) byTable.set(column.table, [...(byTable.get(column.table) ?? []), column]);

  const rows: TenantRows = new Map();
  const wanted = new Set(tables);

  /** The value of one column; a referencing column takes its parent's. */
  const valueOf = (table: string, name: string, path: string[] = []): string => {
    const row = rows.get(table) ?? new Map<string, string>();
    rows.set(table, row);
    const known = row.get(name);
    if (known !== undefined) return known;
    const here = `${table}.${name}`;
    const column = byTable.get(table)!.find((c) => c.name === name)!;
    const key = keys.find((k) => k.table === table && k.columns.includes(name) && k.parent !== table);
    const value =
      key && !path.includes(here)
        ? valueOf(key.parent, key.parentColumns[key.columns.indexOf(name)]!, [...path, here])
        : distinctValue(column);
    row.set(name, value);
    return value;
  };

  const referencing = new Set(keys.flatMap((k) => k.columns.map((column) => `${k.table}.${column}`)));
  const done = new Set<string>();
  const queue = [...wanted];
  // Tables only referenced (users, licenses) join the queue when a value of theirs is asked for.
  while (queue.length > 0) {
    const table = queue.shift()!;
    if (done.has(table)) continue;
    done.add(table);
    for (const column of byTable.get(table)!) {
      if (column.needed || referencing.has(`${table}.${column.name}`)) valueOf(table, column.name);
    }
    for (const other of rows.keys()) if (!done.has(other)) queue.push(other);
  }

  await client.query("BEGIN");
  await client.query("SET LOCAL session_replication_role = replica");
  for (const [table, row] of rows) {
    if (table === "apiome.tenants") row.set("deleted_at", "now()");
    await client
      .query(`INSERT INTO ${table} (${[...row.keys()].join(", ")}) VALUES (${[...row.values()].join(", ")})`)
      .catch(async (err: Error) => {
        await client.query("ROLLBACK");
        throw new Error(`cannot make a row for ${table}: ${err.message}`);
      });
  }
  await client.query("COMMIT");
  return rows;
}

/** Of the rows made by {@link insertTenantRows}, the tables that still hold theirs. */
export async function tablesStillHolding(client: pg.Client, rows: TenantRows): Promise<string[]> {
  const primary = await client.query<{ table: string; columns: string[] }>(
    `SELECT format('%I.%I', n.nspname, c.relname) AS table,
            ARRAY(SELECT quote_ident(a.attname) FROM pg_attribute a
                   WHERE a.attrelid = c.oid AND a.attnum = ANY (k.conkey)) AS columns
       FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace
      WHERE k.contype = 'p' AND n.nspname = 'apiome'`,
  );
  const keyOf = new Map(primary.rows.map((r) => [r.table, r.columns]));
  const holding: string[] = [];
  for (const [table, row] of rows) {
    const named = (keyOf.get(table) ?? []).filter((column) => row.has(column));
    const columns = named.length > 0 ? named : [...row.keys()].filter((column) => column !== "deleted_at");
    const where = columns.map((column) => `${column} = ${row.get(column)}`).join(" AND ");
    if ((await client.query(`SELECT 1 FROM ${table} WHERE ${where}`)).rowCount) holding.push(table);
  }
  return holding.sort();
}
