/**
 * OPS-1.4 (#8175), migration V523: the role the metrics exporter reads PostgreSQL with, and the queries it
 * runs (deploy/metrics/postgres-queries.yml).
 *
 * Here: what the script and the query file promise, and, on a database migrated to the current head
 * (`APIOME_DB_SCHEMA_TEST_URL`; skipped without it), that the role reads no customer's row, that every query
 * runs as the role, and that no value reaches a statement's name.
 */

import fs from "node:fs";

import pg from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

const SQL = fs.readFileSync(new URL("../scripts/V523__metrics_role_8175.sql", import.meta.url), "utf8");
const CODE = SQL.replace(/--[^\n]*/g, "");
const QUERY_FILE = fs.readFileSync(new URL("../../deploy/metrics/postgres-queries.yml", import.meta.url), "utf8");
const SCHEMA_TEST_URL = process.env.APIOME_DB_SCHEMA_TEST_URL?.trim() ?? "";
const ROLE = "apiome_metrics";

/** One query of the exporter's file: its text and the columns it publishes. */
interface Query {
  sql: string;
  columns: string[];
}

/** The query file by name. It has one shape: `name:`, `query: |` indented by four, then the columns. */
function queries(): Map<string, Query> {
  const found = new Map<string, Query>();
  for (const block of QUERY_FILE.split(/^(?=[a-z_]+:\n)/m).slice(1)) {
    const name = block.slice(0, block.indexOf(":"));
    const sql = /^ {2}query: \|\n((?: {4}.*\n)+)/m.exec(block)?.[1] ?? "";
    const columns = [...block.matchAll(/^ {4}- ([a-z_]+):$/gm)].map((match) => match[1]);
    found.set(name, { sql, columns });
  }
  return found;
}

describe("V523: the script", () => {
  it("creates the role without a password or the right to sign in", () => {
    expect(CODE).toMatch(/CREATE ROLE apiome_metrics NOLOGIN/);
    expect(CODE).not.toMatch(/password/i);
  });

  it("grants pg_monitor and nothing else", () => {
    expect(CODE.match(/\bGRANT\s[^;]*;/g)?.[0]).toBe("GRANT pg_monitor TO apiome_metrics;");
    expect(CODE).not.toMatch(/GRANT[^;]*\bON\b|ALTER DEFAULT PRIVILEGES|pg_read_all_data/i);
  });
});

describe("the exporter's queries", () => {
  it("name the metrics the monitor API reads", () => {
    const published = new Set(
      [...queries()].flatMap(([name, query]) => query.columns.map((column) => `${name}_${column}`)),
    );
    const panels = fs.readFileSync(new URL("../../apiome-rest/src/app/monitor_panels.py", import.meta.url), "utf8");
    const read = new Set([...panels.matchAll(/\bapiome_pg_[a-z_]+(?=[[{])/g)].map((match) => match[0]));
    expect(read.size).toBeGreaterThan(8);
    expect([...read].filter((name) => !published.has(name))).toEqual([]);
  });

  it("publish counters as counters, by name and by usage", () => {
    for (const [, name, usage] of QUERY_FILE.matchAll(/^ {4}- ([a-z_]+):\n {8}usage: ([A-Z]+)$/gm)) {
      expect(usage === "COUNTER", name).toBe(name.endsWith("_total"));
    }
  });
});

describe.skipIf(!SCHEMA_TEST_URL)("V523 on a migrated database", () => {
  let client: pg.Client;

  /** Run `work` as the metrics role, then become the owner again and undo it. */
  async function asRole<T>(work: () => Promise<T>): Promise<T> {
    await client.query("SAVEPOINT as_role");
    await client.query(`SET LOCAL ROLE ${ROLE}`);
    try {
      return await work();
    } finally {
      await client.query("ROLLBACK TO SAVEPOINT as_role");
    }
  }

  beforeAll(async () => {
    client = new pg.Client({ connectionString: SCHEMA_TEST_URL, application_name: "apiome-rest" });
    await client.connect();
    await client.query("BEGIN");
    // The role migrations' tests rewrite the grants of the same tables: one at a time.
    await client.query("SELECT pg_advisory_xact_lock(hashtext('apiome role grants'))");
  });

  afterAll(async () => {
    await client.query("ROLLBACK");
    await client.end();
  });

  it("gives the role no right on any table, view, sequence or function of the schema", async () => {
    const { rows } = await client.query(
      `SELECT has_schema_privilege($1, 'apiome', 'USAGE') AS usage,
              has_schema_privilege($1, 'apiome', 'CREATE') AS "create",
              (SELECT count(*)::int FROM pg_class c
                WHERE c.relnamespace = 'apiome'::regnamespace AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
                  AND (has_table_privilege($1, c.oid, 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE')
                       OR has_any_column_privilege($1, c.oid, 'SELECT, INSERT, UPDATE'))) AS tables,
              (SELECT count(*)::int FROM pg_sequences s
                WHERE s.schemaname = 'apiome'
                  AND has_sequence_privilege($1, format('%I.%I', s.schemaname, s.sequencename),
                                             'USAGE, SELECT, UPDATE')) AS sequences`,
      [ROLE],
    );
    expect(rows[0]).toEqual({ usage: false, create: false, tables: 0, sequences: 0 });
  });

  it("refuses to read a customer's rows, and shows none of their values in the planner's statistics", async () => {
    for (const table of ["users", "versions", "projects", "document_blobs", "api_keys"]) {
      const exists = await client.query("SELECT to_regclass($1) IS NOT NULL AS found", [`apiome.${table}`]);
      if (!exists.rows[0].found) continue;
      await expect(asRole(() => client.query(`SELECT * FROM apiome.${table} LIMIT 1`))).rejects.toThrow(
        /permission denied for schema apiome/,
      );
    }
    const statistics = await asRole(() =>
      client.query("SELECT count(*)::int AS n FROM pg_stats WHERE schemaname = 'apiome'"),
    );
    expect(statistics.rows[0].n).toBe(0);
  });

  it("is a member of pg_monitor only, with no attribute, and its limits are set", async () => {
    const { rows } = await client.query(
      `SELECT rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls AS elevated,
              rolconnlimit,
              ARRAY(SELECT m.roleid::regrole::text FROM pg_auth_members m WHERE m.member = r.oid) AS member_of,
              rolconfig
         FROM pg_roles r WHERE rolname = $1`,
      [ROLE],
    );
    expect(rows[0]).toEqual({
      elevated: false,
      rolconnlimit: 3,
      member_of: ["pg_monitor"],
      rolconfig: ["default_transaction_read_only=on", "lock_timeout=1s", "statement_timeout=5s"],
    });
  });

  it("can be run again, and takes back any other grant", async () => {
    await client.query("SAVEPOINT again");
    await client.query("GRANT USAGE ON SCHEMA apiome TO apiome_metrics");
    await client.query("GRANT SELECT ON apiome.users TO apiome_metrics");
    await client.query(SQL);
    const { rows } = await client.query(
      `SELECT has_schema_privilege($1, 'apiome', 'USAGE') AS usage,
              has_table_privilege($1, 'apiome.users', 'SELECT') AS users`,
      [ROLE],
    );
    expect(rows[0]).toEqual({ usage: false, users: false });
    await client.query("ROLLBACK TO SAVEPOINT again");
  });

  it("runs every query but the statements' as the role, with the columns the file names", async () => {
    const all = queries();
    expect(all.size).toBe(11);
    for (const [name, query] of all) {
      if (name === "apiome_pg_statements") continue;
      const result = await asRole(() => client.query(query.sql));
      expect(result.fields.map((field) => field.name), name).toEqual(query.columns);
      expect(result.rows.length, name).toBeGreaterThan(0);
    }
  });

  it("counts this connection under the name its service gives", async () => {
    const { rows } = await asRole(() => client.query(queries().get("apiome_pg_connections")!.sql));
    const own = rows.find((row) => row.application_name === "apiome-rest");
    expect(Number(own?.open)).toBeGreaterThanOrEqual(1);
  });

  it("reports the whole size once, however many tables there are", async () => {
    const { rows } = await asRole(() => client.query(queries().get("apiome_pg_table")!.sql));
    expect(rows.length).toBeLessThanOrEqual(41);
    expect(rows.map((row) => row.table_name)).toContain("other");
    const listed = rows.reduce((sum, row) => sum + Number(row.size_bytes), 0);
    const all = await client.query("SELECT sum(pg_total_relation_size(relid))::float8 AS n FROM pg_stat_user_tables");
    // Other tests write at the same time: the two readings are close, not equal.
    expect(Math.abs(listed - all.rows[0].n)).toBeLessThan(all.rows[0].n * 0.05);
  });

  it("leaves temporary tables out of the rows read: dropped, they would take their counts away", async () => {
    const { sql } = queries().get("apiome_pg_rows_read")!;
    await client.query("SAVEPOINT rows_read");
    await client.query("CREATE TABLE apiome.rows_read_8186 (id int)");
    await client.query("CREATE TEMP TABLE rows_read_temp (id int)");
    const counted = await asRole(() =>
      client.query(sql.replace(/SELECT[\s\S]*?FROM/, "SELECT schemaname, relname FROM")),
    );
    const names = counted.rows.map((row) => row.relname);
    expect(names).toContain("rows_read_8186");
    expect(names).not.toContain("rows_read_temp");
    await client.query("ROLLBACK TO SAVEPOINT rows_read");
  });

  it("names a statement by its verb and first table, and lets no value through", async (context) => {
    const loaded = await client.query(
      "SELECT 'pg_stat_statements' = ANY(string_to_array(replace(current_setting('shared_preload_libraries'), ' ', ''), ',')) AS yes",
    );
    if (!loaded.rows[0].yes) {
      // CI preloads it (.github/workflows/apiome-db.yml).
      expect(process.env.APIOME_DB_SCHEMA_TESTS_REQUIRED, "pg_stat_statements is not preloaded").not.toBe("1");
      context.skip();
    }
    await client.query("CREATE EXTENSION IF NOT EXISTS pg_stat_statements SCHEMA public");
    const { sql, columns } = queries().get("apiome_pg_statements")!;
    // The view is replaced by rows of our own: the real one holds whatever ran on the server.
    const samples: [string, string][] = [
      ["SELECT * FROM apiome.versions WHERE id = $1", "SELECT versions"],
      ['select a from "apiome"."projects" p join apiome.tenants t on true', "SELECT projects"],
      ["/* from hunter2 */ UPDATE apiome.job SET status = $1", "UPDATE job"],
      ["INSERT INTO apiome.users (email) VALUES ($1)", "INSERT users"],
      ["WITH due AS (SELECT id FROM apiome.job_schedule) SELECT * FROM due", "WITH job_schedule"],
      ["SELECT 'from hunter2', $1", "SELECT"],
      ["ALTER ROLE ada PASSWORD 'hunter2'", "ALTER"],
      ["COPY apiome.users FROM 'hunter2'", "COPY"],
    ];
    const values = samples.map((_, i) => `(${i + 1}::bigint, $${i + 1}::text)`).join(", ");
    const faked = sql.replace(
      "FROM pg_stat_statements",
      `FROM (SELECT id AS queryid, text AS query, 2::bigint AS calls, 1500::float8 AS total_exec_time,
                    (SELECT oid FROM pg_database WHERE datname = current_database()) AS dbid
               FROM (VALUES ${values}) AS v(id, text)) AS pg_stat_statements`,
    );
    const { rows } = await client.query(faked, samples.map(([text]) => text));
    const named = new Map(rows.map((row) => [Number(row.queryid), row]));
    expect(samples.map((_, i) => named.get(i + 1).name)).toEqual(samples.map(([, name]) => name));
    expect(JSON.stringify(rows)).not.toContain("hunter2");
    expect(named.get(1)).toMatchObject({ calls_total: 2, seconds_total: 1.5 });
    // And the real view, as the role.
    const real = await asRole(() => client.query(sql));
    expect(real.fields.map((field) => field.name)).toEqual(columns);
    expect(real.rows.length).toBeLessThanOrEqual(50);
  });
});
