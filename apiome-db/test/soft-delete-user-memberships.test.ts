/**
 * RCU-4 (#7808): deleting a user removes their memberships and license, and never leaves a live
 * workspace without an administrator.
 *
 * V512's `apiome.soft_delete_user` released what signs a person in, but kept their `tenant_users`,
 * `tenant_administrators`, `tenant_user_roles` and `user_entitlements` rows. V516 removes them, and
 * refuses to delete the only administrator of a workspace that is not deleted.
 *
 * Runs against a migrated scratch database (needs `APIOME_DB_SCHEMA_TEST_URL`; skipped without it).
 */

import fs from "node:fs/promises";
import path from "node:path";

import type pg from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

import {
  createScratchDatabase,
  PACKAGE_ROOT,
  runCli,
  runCliJson,
  SCHEMA_TEST_URL,
  withDatabase,
  type ScratchDatabase,
} from "./support/scratch-database.js";

const MIGRATION = path.join(PACKAGE_ROOT, "scripts", "V516__soft_delete_user_memberships_7808.sql");

describe.skipIf(!SCHEMA_TEST_URL)("memberships of a deleted user on a migrated database (RCU-4)", () => {
  let db: ScratchDatabase;

  beforeAll(async () => {
    db = await createScratchDatabase(SCHEMA_TEST_URL, "rcu4");
    await runCliJson(["migrate", "--database-url", db.url]);
  }, 600_000);

  afterAll(async () => {
    await db?.drop();
  });

  /** Insert a user with a license; `key` makes the address unique. Returns the id. */
  async function insertUser(client: pg.Client, key: string): Promise<string> {
    const res = await client.query<{ id: string }>(
      `INSERT INTO apiome.users (name, email, password, verified, enabled)
       VALUES ($1::text, $1::text || '.rcu4@example.com', 'x', true, true) RETURNING id`,
      [key],
    );
    const id = res.rows[0]!.id;
    await client.query("INSERT INTO apiome.user_entitlements (user_id) VALUES ($1)", [id]);
    return id;
  }

  /**
   * Insert a workspace whose administrators are also members with the Owner role.
   *
   * @param client - an open connection.
   * @param slug - the workspace's slug; its name is the slug in capitals.
   * @param admins - the administrators' ids.
   * @param members - ids of members with the Viewer role.
   * @returns the workspace's id.
   */
  async function insertTenant(
    client: pg.Client,
    slug: string,
    admins: string[],
    members: string[] = [],
  ): Promise<string> {
    const res = await client.query<{ id: string }>(
      "INSERT INTO apiome.tenants (name, slug, enabled) VALUES (upper($1::text), $1::text, true) RETURNING id",
      [slug],
    );
    const id = res.rows[0]!.id;
    await client.query("SELECT apiome.seed_builtin_roles($1)", [id]);
    for (const [role, users] of [["owner", admins], ["viewer", members]] as const) {
      for (const user of users) {
        await client.query("INSERT INTO apiome.tenant_users (tenant_id, user_id) VALUES ($1, $2)", [id, user]);
        await client.query(
          `INSERT INTO apiome.tenant_user_roles (tenant_id, user_id, role_id)
           SELECT $1, $2, r.id FROM apiome.roles r WHERE r.tenant_id = $1 AND r.slug = $3`,
          [id, user, role],
        );
      }
    }
    for (const user of admins) {
      await client.query("INSERT INTO apiome.tenant_administrators (tenant_id, user_id) VALUES ($1, $2)", [id, user]);
    }
    return id;
  }

  /** Whether the user is deleted, and how many rows of each kind they still have. */
  async function stateOf(client: pg.Client, id: string): Promise<Record<string, unknown>> {
    const res = await client.query<Record<string, unknown>>(
      `SELECT u.deleted_at IS NOT NULL AS deleted,
              (SELECT count(*) FROM apiome.tenant_users x WHERE x.user_id = u.id)::int AS members,
              (SELECT count(*) FROM apiome.tenant_administrators x WHERE x.user_id = u.id)::int AS admins,
              (SELECT count(*) FROM apiome.tenant_user_roles x WHERE x.user_id = u.id)::int AS roles,
              (SELECT count(*) FROM apiome.user_entitlements x WHERE x.user_id = u.id)::int AS licenses
         FROM apiome.users u WHERE u.id = $1`,
      [id],
    );
    return res.rows[0]!;
  }

  const GONE = { deleted: true, members: 0, admins: 0, roles: 0, licenses: 0 };

  /** Delete through the shared function; resolves to its answer. */
  const softDelete = async (client: pg.Client, id: string) =>
    (await client.query<{ ok: boolean }>("SELECT apiome.soft_delete_user($1) AS ok", [id])).rows[0]!.ok;

  it("removes every membership, administrator, role and license row, and only that user's", async () => {
    await withDatabase(db.url, async (client) => {
      const ada = await insertUser(client, "ada");
      const bob = await insertUser(client, "bob");
      await insertTenant(client, "shared", [ada, bob]);
      await insertTenant(client, "bobs", [bob], [ada]);

      expect(await softDelete(client, ada)).toBe(true);
      expect(await stateOf(client, ada)).toEqual(GONE);
      expect(await stateOf(client, bob)).toEqual({ deleted: false, members: 2, admins: 2, roles: 2, licenses: 1 });
    });
  }, 60_000);

  it("refuses the only administrator of a live workspace and changes nothing", async () => {
    await withDatabase(db.url, async (client) => {
      const cleo = await insertUser(client, "cleo");
      const dan = await insertUser(client, "dan");
      const tenant = await insertTenant(client, "cleos", [cleo], [dan]);
      const before = await stateOf(client, cleo);

      await expect(softDelete(client, cleo)).rejects.toMatchObject({
        code: "55000",
        message: expect.stringContaining("only administrator of CLEOS (cleos)"),
      });
      expect(await stateOf(client, cleo)).toEqual(before);

      const run = await runCli(["users", "delete", "cleo.rcu4@example.com", "--yes", "--database-url", db.url]);
      expect(run.code).not.toBe(0);
      expect(run.stderr).toContain("only administrator of CLEOS (cleos)");
      expect(await stateOf(client, cleo)).toEqual(before);

      // Handed over: now the delete goes through, and the workspace keeps its new administrator.
      await client.query("INSERT INTO apiome.tenant_administrators (tenant_id, user_id) VALUES ($1, $2)", [tenant, dan]);
      expect(await softDelete(client, cleo)).toBe(true);
      expect(await stateOf(client, cleo)).toEqual(GONE);
      await expect(softDelete(client, dan)).rejects.toThrow("only administrator of CLEOS (cleos)");
    });
  }, 60_000);

  it("does not count a deleted co-administrator, and ignores a deleted workspace", async () => {
    await withDatabase(db.url, async (client) => {
      const eve = await insertUser(client, "eve");
      const old = await insertUser(client, "old");
      const tenant = await insertTenant(client, "eves", [eve, old]);
      await client.query("UPDATE apiome.users SET deleted_at = now(), enabled = false WHERE id = $1", [old]);
      await expect(softDelete(client, eve)).rejects.toThrow("only administrator of EVES (eves)");

      await client.query("UPDATE apiome.tenants SET deleted_at = now(), enabled = false WHERE id = $1", [tenant]);
      expect(await softDelete(client, eve)).toBe(true);
      expect(await stateOf(client, eve)).toEqual(GONE);
    });
  }, 60_000);

  it("two administrators deleted at the same time cannot both go", async () => {
    await withDatabase(db.url, async (one) => {
      const fay = await insertUser(one, "fay");
      const gus = await insertUser(one, "gus");
      await insertTenant(one, "duo", [fay, gus]);
      await withDatabase(db.url, async (two) => {
        await one.query("BEGIN");
        expect(await softDelete(one, fay)).toBe(true);
        const second = softDelete(two, gus).then(
          () => "deleted",
          (error: Error) => error.message,
        );
        // The second delete waits for the workspace's lock, not for a lucky order.
        const first = await Promise.race([second, new Promise((resolve) => setTimeout(resolve, 500, "waiting"))]);
        expect(first).toBe("waiting");
        await one.query("COMMIT");
        expect(await second).toContain("only administrator of DUO (duo)");
      });
      expect(await stateOf(one, gus)).toMatchObject({ deleted: false, admins: 1 });
    });
  }, 60_000);

  it("V516 removes the rows of users deleted before it, keeps disabled users', and can run twice", async () => {
    const sql = await fs.readFile(MIGRATION, "utf8");
    await withDatabase(db.url, async (client) => {
      const hal = await insertUser(client, "hal");
      const ida = await insertUser(client, "ida");
      await insertTenant(client, "past", [hal, ida]);
      await client.query("UPDATE apiome.users SET deleted_at = now(), enabled = false WHERE id = $1", [hal]);
      await client.query("UPDATE apiome.users SET enabled = false WHERE id = $1", [ida]);
      for (let run = 0; run < 2; run += 1) {
        await client.query(sql);
        expect(await stateOf(client, hal)).toEqual(GONE);
      }
      expect(await stateOf(client, ida)).toEqual({ deleted: false, members: 1, admins: 1, roles: 1, licenses: 1 });
    });
  }, 60_000);
});
