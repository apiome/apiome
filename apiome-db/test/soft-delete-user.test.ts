/**
 * RDB-7 (#7776): deleting a user releases everything that could sign in or block a new sign-up.
 *
 * Before the fix a deleted user kept a verified phone number, whichever way it was deleted, and
 * `apiome-db users delete` also kept the e-mail, accounts, provider identities and sessions. Now
 * `apiome.soft_delete_user(uuid)` (V512) does every step, for the CLI and for apiome-ui.
 *
 * Two layers:
 *   1. The command against a recording fake client.
 *   2. The CLI and V512 against a migrated scratch database (needs `APIOME_DB_SCHEMA_TEST_URL`;
 *      skipped without it).
 */

import fs from "node:fs/promises";
import path from "node:path";

import type pg from "pg";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { deleteUser } from "../src/commands/users.js";
import {
  createScratchDatabase,
  PACKAGE_ROOT,
  runCli,
  runCliJson,
  SCHEMA_TEST_URL,
  withDatabase,
  type ScratchDatabase,
} from "./support/scratch-database.js";

const MIGRATION = path.join(PACKAGE_ROOT, "scripts", "V512__soft_delete_user_7776.sql");
const USER_ID = "11111111-1111-4111-8111-111111111111";

describe("users delete (fake client)", () => {
  beforeEach(() => {
    vi.spyOn(process.stdout, "write").mockImplementation(() => true);
    vi.spyOn(process.stderr, "write").mockImplementation(() => true);
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  /** A client that finds the user and answers `soft_delete_user` with `deleted`. */
  function fakeClient(deleted: boolean): { client: pg.Client; calls: { sql: string; params: unknown[] }[] } {
    const calls: { sql: string; params: unknown[] }[] = [];
    const query = async (sql: string, params: unknown[] = []) => {
      calls.push({ sql, params });
      if (/soft_delete_user/.test(sql)) return { rows: [{ deleted }], rowCount: 1 };
      return { rows: [{ id: USER_ID, email: "ada@example.com", name: "Ada" }], rowCount: 1 };
    };
    return { client: { query } as unknown as pg.Client, calls };
  }

  it("soft-deletes through apiome.soft_delete_user, not its own UPDATE", async () => {
    const { client, calls } = fakeClient(true);
    await deleteUser(client, "ada@example.com", { hard: false, yes: true }, { json: true });
    expect(calls.find((c) => /soft_delete_user/.test(c.sql))?.params).toEqual([USER_ID]);
    expect(calls.some((c) => /(UPDATE|DELETE FROM) apiome\.users/.test(c.sql))).toBe(false);
    expect(calls.at(-1)!.sql).toBe("COMMIT");
  });

  it("fails and records nothing when someone else deleted the user meanwhile", async () => {
    const { client, calls } = fakeClient(false);
    await expect(
      deleteUser(client, "ada@example.com", { hard: false, yes: true }, { json: true }),
    ).rejects.toThrow("User not found: ada@example.com");
    expect(calls.some((c) => /access_audit/.test(c.sql))).toBe(false);
    expect(calls.at(-1)!.sql).toBe("ROLLBACK");
  });
});

describe.skipIf(!SCHEMA_TEST_URL)("deleting a user on a migrated database (RDB-7)", () => {
  let db: ScratchDatabase;

  beforeAll(async () => {
    db = await createScratchDatabase(SCHEMA_TEST_URL, "rdb7");
    await runCliJson(["migrate", "--database-url", db.url]);
  }, 600_000);

  afterAll(async () => {
    await db?.drop();
  });

  /**
   * Insert a user holding one of everything a deletion releases.
   *
   * @param client - an open connection.
   * @param email - the user's address; also makes the other values unique.
   * @param phone - the user's verified phone number.
   * @returns the user's id.
   */
  async function insertFullUser(client: pg.Client, email: string, phone: string): Promise<string> {
    const res = await client.query<{ id: string }>(
      `INSERT INTO apiome.users
         (name, email, password, verified, enabled, "phoneNumber", "phoneNumberVerified", two_factor_otp_channel)
       VALUES ('Ada', $1, 'x', true, true, $2, true, 'sms') RETURNING id`,
      [email, phone],
    );
    const id = res.rows[0]!.id;
    await client.query(
      `INSERT INTO apiome.session ("id", "userId", "token", "expiresAt")
       VALUES ($1, $2, $1, CURRENT_TIMESTAMP + interval '1 day')`,
      [`s-${email}`, id],
    );
    await client.query(
      `INSERT INTO apiome.account ("id", "userId", "accountId", "providerId") VALUES ($1, $2, $1, 'github')`,
      [`a-${email}`, id],
    );
    await client.query(
      `INSERT INTO apiome.external_auth_providers (user_id, provider, provider_user_id) VALUES ($1, 'github', $2)`,
      [id, `p-${email}`],
    );
    await client.query(
      `INSERT INTO apiome.email_verification_token (user_id, token_hash, expires_at)
       VALUES ($1, md5($2) || md5($2), CURRENT_TIMESTAMP + interval '1 day')`,
      [id, email],
    );
    return id;
  }

  /** The user's row, and how many sign-in rows it still has. */
  async function stateOf(client: pg.Client, id: string): Promise<Record<string, unknown>> {
    const res = await client.query<Record<string, unknown>>(
      `SELECT u.deleted_at IS NOT NULL AS deleted, u.enabled, u.email, u.deleted_email,
              u."phoneNumber" AS phone, u."phoneNumberVerified" AS phone_verified,
              u.two_factor_otp_channel AS channel,
              ((SELECT count(*) FROM apiome.session s WHERE s."userId" = u.id)
             + (SELECT count(*) FROM apiome.account a WHERE a."userId" = u.id)
             + (SELECT count(*) FROM apiome.external_auth_providers p WHERE p.user_id = u.id)
             + (SELECT count(*) FROM apiome.email_verification_token t WHERE t.user_id = u.id))::int AS sign_in_rows
         FROM apiome.users u WHERE u.id = $1`,
      [id],
    );
    return res.rows[0]!;
  }

  /** What `stateOf` returns for a user whose identities are all released. */
  const released = (id: string, email: string) => ({
    deleted: true,
    enabled: false,
    email: `deleted+${id}@deleted.invalid`,
    deleted_email: email,
    phone: null,
    phone_verified: false,
    channel: "email",
    sign_in_rows: 0,
  });

  it("users delete releases every identity, so the same person can sign up again", async () => {
    const email = "ada.rdb7@example.com";
    const phone = "+15550007776";
    await withDatabase(db.url, async (client) => {
      const id = await insertFullUser(client, email, phone);
      const run = await runCli(["users", "delete", email, "--yes", "--database-url", db.url]);
      expect(run.code, run.stderr).toBe(0);
      expect(await stateOf(client, id)).toEqual(released(id, email));

      const again = await insertFullUser(client, email, phone);
      expect(again).not.toBe(id);
    });
  }, 60_000);

  it("soft_delete_user leaves other users alone and answers false for an unknown or deleted user", async () => {
    await withDatabase(db.url, async (client) => {
      const id = await insertFullUser(client, "one.rdb7@example.com", "+15550000001");
      const other = await insertFullUser(client, "two.rdb7@example.com", "+15550000002");
      const softDelete = async (userId: string) =>
        (await client.query<{ ok: boolean }>("SELECT apiome.soft_delete_user($1) AS ok", [userId])).rows[0]!.ok;

      expect(await softDelete(id)).toBe(true);
      const after = await stateOf(client, id);
      expect(after).toEqual(released(id, "one.rdb7@example.com"));
      // A second call must not replace the kept address with the placeholder.
      expect(await softDelete(id)).toBe(false);
      expect(await stateOf(client, id)).toEqual(after);
      expect(await softDelete(USER_ID)).toBe(false);
      expect(await stateOf(client, other)).toMatchObject({
        deleted: false,
        email: "two.rdb7@example.com",
        phone: "+15550000002",
        sign_in_rows: 4,
      });
    });
  }, 60_000);

  it("V512 releases users deleted before it, keeps disabled users' identities, and can run twice", async () => {
    const sql = await fs.readFile(MIGRATION, "utf8");
    await withDatabase(db.url, async (client) => {
      // Deleted by the old CLI: only stamped.
      const byCli = await insertFullUser(client, "cli.rdb7@example.com", "+15550000003");
      await client.query("UPDATE apiome.users SET deleted_at = now(), enabled = false WHERE id = $1", [byCli]);
      // Deleted in the admin console: e-mail released, phone number kept.
      const byConsole = await insertFullUser(client, "console.rdb7@example.com", "+15550000004");
      await client.query(
        `UPDATE apiome.users SET deleted_at = now(), enabled = false, deleted_email = email,
                email = 'deleted+' || id::text || '@deleted.invalid' WHERE id = $1`,
        [byConsole],
      );
      const disabled = await insertFullUser(client, "disabled.rdb7@example.com", "+15550000005");
      await client.query("UPDATE apiome.users SET enabled = false WHERE id = $1", [disabled]);

      for (let run = 0; run < 2; run += 1) {
        await client.query(sql);
        expect(await stateOf(client, byCli)).toEqual(released(byCli, "cli.rdb7@example.com"));
        expect(await stateOf(client, byConsole)).toEqual(released(byConsole, "console.rdb7@example.com"));
      }
      expect(await stateOf(client, disabled)).toMatchObject({
        deleted: false,
        email: "disabled.rdb7@example.com",
        phone: "+15550000005",
      });
    });
  }, 60_000);
});
