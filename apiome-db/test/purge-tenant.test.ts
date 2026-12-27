/**
 * RDB-13 (#7782), migration V514: a deleted workspace can be erased, whatever it holds, and a deleted
 * user does not take evidence along.
 *
 * On a scratch database of its own (the purge commits, and the fixture drops CHECK constraints), when
 * `APIOME_DB_SCHEMA_TEST_URL` is set:
 *   - a workspace with one row in every workspace-scoped table is purged, another one keeps every row;
 *   - the purge goes in bounded steps, can be interrupted, refuses a live workspace, stops a restore;
 *   - what is due, and when;
 *   - every table with a `tenant_id` is purged with its workspace or listed here with a reason;
 *   - probe consents survive their approver.
 */

import type pg from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import pgModule from "pg";

import { createScratchDatabase, runCli, SCHEMA_TEST_URL, type ScratchDatabase } from "./support/scratch-database.js";
import { dropCheckConstraints, insertTenantRows, tablesStillHolding, type TenantRows } from "./support/tenant-rows-fixture.js";

/** Tables with a `tenant_id` that a purge leaves alone, and why. */
const OUTLIVES_THE_TENANT: Record<string, string> = {
  "apiome.document_lifecycle_events": "audit of the document store; written after the workspace is gone",
  "apiome.document_objects": "index of stored files; the document lifecycle job removes a row with its file",
  "apiome.document_store_blob": "the files themselves in the database store; removed by the same job",
  "apiome.document_tenant_purges": "record that the workspace's files were deleted",
  "apiome.tenant_purges": "record of the purge",
  "apiome.tenant_purge_steps": "the purge's own plan; removed when it completes",
};

const USER = "INSERT INTO apiome.users (name, email, password) VALUES ('U', gen_random_uuid() || '@example.com', 'x') RETURNING id";

describe.skipIf(SCHEMA_TEST_URL === "")("V514: purge_tenant (#7782)", () => {
  let scratch: ScratchDatabase;
  let db: pg.Client;

  /** First column of the first row. */
  const one = async <T>(sql: string, params: unknown[] = []): Promise<T> =>
    Object.values((await db.query(sql, params)).rows[0] as Record<string, T>)[0]!;

  /** A workspace deleted `days` ago; live when `null`. */
  const tenant = (days: number | null): Promise<string> =>
    one<string>(
      `INSERT INTO apiome.tenants (name, slug, deleted_at)
       VALUES ('T', 't-' || gen_random_uuid(), now() - make_interval(days => $1::int)) RETURNING id`,
      [days],
    );

  /** One step. */
  const step = (id: string, batch = 10_000): Promise<boolean> => one<boolean>("SELECT apiome.purge_tenant($1, $2)", [id, batch]);

  /** Every step; returns how many there were. */
  const purge = async (id: string, batch?: number): Promise<number> => {
    for (let calls = 1; calls < 5_000; calls += 1) if (await step(id, batch)) return calls;
    throw new Error("the purge does not end");
  };

  const exists = async (id: string): Promise<boolean> =>
    ((await db.query("SELECT 1 FROM apiome.tenants WHERE id = $1", [id])).rowCount ?? 0) > 0;

  /** The tables the plan of a workspace names. */
  const plannedTables = async (): Promise<string[]> => {
    const id = await tenant(1);
    await step(id);
    const res = await db.query<{ table_name: string }>("SELECT table_name FROM apiome.tenant_purge_steps WHERE tenant_id = $1", [id]);
    await purge(id);
    return res.rows.map((r) => r.table_name);
  };

  beforeAll(async () => {
    scratch = await createScratchDatabase(SCHEMA_TEST_URL, "purge");
    const migrated = await runCli(["migrate", "--database-url", scratch.url]);
    expect(migrated.code, migrated.stderr).toBe(0);
    db = new pgModule.Client({ connectionString: scratch.url });
    await db.connect();
  }, 300_000);
  afterAll(async () => {
    await db?.end();
    await scratch?.drop();
  }, 60_000);

  it("covers every table that has a tenant_id, or lists why not", async () => {
    const planned = new Set(await plannedTables());
    const res = await db.query<{ name: string }>(
      `SELECT format('%I.%I', n.nspname, c.relname) AS name
         FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'apiome' AND c.relkind IN ('r', 'p') AND a.attname = 'tenant_id' AND NOT a.attisdropped
        ORDER BY 1`,
    );
    const missing = res.rows.map((r) => r.name).filter((name) => !planned.has(name));
    expect(missing).toEqual(Object.keys(OUTLIVES_THE_TENANT).sort());
  }, 60_000);

  describe("a workspace with a row in every table", () => {
    let planned: string[];
    let bystander: TenantRows;
    let otherTables: string[];

    beforeAll(async () => {
      planned = await plannedTables();
      await dropCheckConstraints(db);
      bystander = await insertTenantRows(db, ["apiome.tenants", ...planned]);
      otherTables = [...bystander.keys()].filter((t) => t !== "apiome.tenants" && !planned.includes(t)).sort();
    }, 120_000);

    it("is more than a plain DELETE can remove", async () => {
      const rows = await insertTenantRows(db, ["apiome.tenants", ...planned]);
      const id = rows.get("apiome.tenants")!.get("id")!;
      await expect(db.query(`DELETE FROM apiome.tenants WHERE id = ${id}`)).rejects.toThrow(/violates .*foreign key/);
    }, 60_000);

    it.each([10_000, 7])("is gone after a purge in batches of %i, and nobody else's row is", async (batch) => {
      const rows = await insertTenantRows(db, ["apiome.tenants", ...planned]);
      expect(await tablesStillHolding(db, rows)).toEqual([...rows.keys()].sort());

      const id = await one<string>(`SELECT ${rows.get("apiome.tenants")!.get("id")!}::text`);
      const calls = await purge(id, batch);

      // Left: the user, the licence, … that the rows referred to. They are not the workspace's.
      expect(await tablesStillHolding(db, rows)).toEqual(otherTables);
      expect(await tablesStillHolding(db, bystander)).toEqual([...bystander.keys()].sort());

      const record = await one<Record<string, number>>("SELECT rows_deleted FROM apiome.tenant_purges WHERE tenant_id = $1", [id]);
      expect(Math.max(...Object.values(record))).toBe(1);
      expect(Object.keys(record).length).toBeGreaterThan(planned.length - 40); // the rest went with a parent
      expect(calls).toBeGreaterThanOrEqual(Math.ceil(planned.length / 25));
    }, 180_000);
  });

  it("refuses a live workspace and an unknown one", async () => {
    const live = await tenant(null);
    await expect(step(live)).rejects.toThrow(/is not deleted/);
    await expect(step("00000000-0000-4000-8000-00000000dead")).rejects.toThrow(/does not exist/);
    expect(await exists(live)).toBe(true);
  });

  it("deletes no more than the batch in one step, and goes on after an interruption", async () => {
    const id = await tenant(40);
    await db.query("INSERT INTO apiome.teams (tenant_id, name, slug) SELECT $1, 'Team ' || n, 'team-' || n FROM generate_series(1, 5) n", [id]);
    const teams = (): Promise<number> => one<number>("SELECT count(*)::int FROM apiome.teams WHERE tenant_id = $1", [id]);
    expect(await step(id)).toBe(false); // the plan
    expect(await teams()).toBe(5);
    const seen = new Set<number>();
    while ((await teams()) > 1) {
      await step(id, 2);
      seen.add(await teams());
    }
    expect([...seen]).toEqual([5, 3, 1]);

    // Another connection, a day later: the plan is made again, and the purge ends.
    await db.query("UPDATE apiome.tenant_purges SET planned_at = planned_at - interval '2 days' WHERE tenant_id = $1", [id]);
    await db.query("UPDATE apiome.tenant_purge_steps SET table_name = 'apiome.dropped_since' WHERE tenant_id = $1 AND table_name = 'apiome.teams'", [id]);
    await purge(id, 2);
    expect(await exists(id)).toBe(false);
    const record = await db.query("SELECT completed_at IS NOT NULL AS completed, rows_deleted FROM apiome.tenant_purges WHERE tenant_id = $1", [id]);
    expect(record.rows).toEqual([{ completed: true, rows_deleted: expect.objectContaining({ "apiome.teams": 5 }) }]);
    expect(await one<number>("SELECT count(*)::int FROM apiome.tenant_purge_steps WHERE tenant_id = $1", [id])).toBe(0);
    expect(await step(id)).toBe(true); // once more is harmless
  }, 60_000);

  it("a workspace can be restored until its purge begins", async () => {
    const id = await tenant(1);
    const restore = () => db.query("UPDATE apiome.tenants SET deleted_at = NULL WHERE id = $1", [id]);
    await restore();
    await db.query("UPDATE apiome.tenants SET deleted_at = now() WHERE id = $1", [id]);
    await step(id);
    await expect(restore()).rejects.toThrow(/its purge has begun/);
  });

  describe("tenant_purges_due", () => {
    beforeEach(async () => {
      for (const { id } of (await db.query<{ id: string }>("SELECT id FROM apiome.tenants WHERE deleted_at IS NOT NULL")).rows) await purge(id);
    }, 120_000);

    const due = async (days: number): Promise<string[]> =>
      (await db.query<{ tenant_id: string }>("SELECT tenant_id FROM apiome.tenant_purges_due($1)", [days])).rows.map((r) => r.tenant_id);

    it("names workspaces past the waiting period and purges already begun, oldest first", async () => {
      const old = await tenant(31);
      const recent = await tenant(29);
      const begun = await tenant(2);
      await tenant(null);
      await step(begun);
      expect(await due(30)).toEqual([old, begun]);
      expect(await due(10)).toEqual([old, recent, begun]);
      expect(await due(-5)).toEqual([old, recent, begun]); // never less than one day
    });

    it("waits for the files of a workspace with its own bucket", async () => {
      const id = await tenant(31);
      await db.query("SET session_replication_role = replica");
      await insertStore(id);
      await db.query("RESET session_replication_role");
      expect(await due(30)).toEqual([]);
      await db.query("INSERT INTO apiome.document_tenant_purges (tenant_id) VALUES ($1)", [id]);
      expect(await due(30)).toEqual([id]);
    });

    /** A bucket setting; the CHECK constraints are gone by now, so only NOT NULL columns matter. */
    const insertStore = async (id: string): Promise<void> => {
      const columns = await db.query<{ name: string; value: string }>(
        `SELECT quote_ident(attname) AS name,
                CASE WHEN attname = 'tenant_id' THEN quote_literal($1::text)
                     WHEN atttypid = 'uuid'::regtype THEN quote_literal(gen_random_uuid()::text)
                     ELSE quote_literal('x') END AS value
           FROM pg_attribute
          WHERE attrelid = 'apiome.tenant_document_stores'::regclass AND attnum > 0 AND NOT attisdropped
            AND attnotnull AND NOT atthasdef`,
        [id],
      );
      await db.query(
        `INSERT INTO apiome.tenant_document_stores (${columns.rows.map((c) => c.name).join(", ")})
         VALUES (${columns.rows.map((c) => c.value).join(", ")})`,
      );
    };
  });

  describe("probe consents", () => {
    /** A consent approved by a new user. */
    const consent = async (): Promise<{ id: string; user: string; email: string }> => {
      const user = await one<string>(USER);
      const workspace = await tenant(null);
      await db.query("SET session_replication_role = replica");
      const id = await one<string>(
        `INSERT INTO apiome.verification_target_probe_consents
           (tenant_id, target_id, ownership_declared, approved_by, expires_at, profiles_allowed, approved_by_label)
         VALUES ($1, gen_random_uuid(), true, $2, now() + interval '1 day', ARRAY['passive'],
                 (SELECT email FROM apiome.users WHERE id = $2)) RETURNING id`,
        [workspace, user],
      );
      await db.query("RESET session_replication_role");
      return { id, user, email: await one<string>("SELECT email FROM apiome.users WHERE id = $1", [user]) };
    };

    it.each([false, true])("keep saying who approved after the user row is gone (revoked: %s)", async (revoked) => {
      const { id, user, email } = await consent();
      if (revoked) await db.query("UPDATE apiome.verification_target_probe_consents SET revoked_at = now() WHERE id = $1", [id]);
      await db.query("DELETE FROM apiome.users WHERE id = $1", [user]);
      const row = await db.query("SELECT approved_by, approved_by_label FROM apiome.verification_target_probe_consents WHERE id = $1", [id]);
      expect(row.rows).toEqual([{ approved_by: null, approved_by_label: email }]);
    });

    it("take the label from the user, need an approver, and cannot be relabelled", async () => {
      const { id, user, email } = await consent();
      await expect(
        db.query("UPDATE apiome.verification_target_probe_consents SET approved_by_label = 'someone else' WHERE id = $1", [id]),
      ).rejects.toThrow(/may only be revoked/);
      const insert = (approver: string | null) =>
        db.query(
          `INSERT INTO apiome.verification_target_probe_consents
             (tenant_id, target_id, ownership_declared, approved_by, approved_by_label, expires_at, profiles_allowed)
           SELECT tenant_id, gen_random_uuid(), true, $2, 'forged', expires_at, profiles_allowed
             FROM apiome.verification_target_probe_consents WHERE id = $1 RETURNING approved_by_label`,
          [id, approver],
        );
      await expect(insert(null)).rejects.toThrow(/must name the user/);
      // The target does not exist, so look at the label before the key is checked.
      await db.query("BEGIN");
      await db.query("ALTER TABLE apiome.verification_target_probe_consents DROP CONSTRAINT verification_target_probe_consents_target_fk");
      expect((await insert(user)).rows).toEqual([{ approved_by_label: email }]);
      await db.query("ROLLBACK");
    });
  });
});
