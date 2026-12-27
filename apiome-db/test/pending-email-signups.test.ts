/**
 * RCU-24 (#7828): an e-mail sign-up waits in `email_verification_token` and creates no account.
 *
 * V515 lets a link have no `user_id` when it carries the address and password of the sign-up instead.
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
  runCliJson,
  SCHEMA_TEST_URL,
  withDatabase,
  type ScratchDatabase,
} from "./support/scratch-database.js";

const MIGRATION = path.join(PACKAGE_ROOT, "scripts", "V515__pending_email_signups_7828.sql");
/** Shaped like a bcrypt hash, of no password. */
const HASH = `$2b$10$${"x".repeat(53)}`;

describe.skipIf(!SCHEMA_TEST_URL)("pending e-mail sign-ups on a migrated database (RCU-24)", () => {
  let db: ScratchDatabase;

  beforeAll(async () => {
    db = await createScratchDatabase(SCHEMA_TEST_URL, "rcu24");
    await runCliJson(["migrate", "--database-url", db.url]);
  }, 600_000);

  afterAll(async () => {
    await db?.drop();
  });

  /** Insert a link; `token` makes its hash unique, `expires` is an interval from now. */
  const insertLink = (
    client: pg.Client,
    token: string,
    link: { userId?: string; email?: string; hash?: string; expires?: string },
  ) =>
    client.query(
      `INSERT INTO apiome.email_verification_token
         (user_id, pending_email, pending_password_hash, token_hash, created_at, expires_at)
       VALUES ($1, $2, $3, md5($4) || md5($4), now() - interval '60 days', now() + $5::interval)`,
      [link.userId ?? null, link.email ?? null, link.hash ?? null, token, link.expires ?? "1 day"],
    );

  it("stores a sign-up without an account, but never a link that belongs to nobody", async () => {
    await withDatabase(db.url, async (client) => {
      await insertLink(client, "pending", { email: "ada.rcu24@example.com", hash: HASH });
      const users = await client.query("SELECT 1 FROM apiome.users WHERE email = 'ada.rcu24@example.com'");
      expect(users.rowCount).toBe(0);

      for (const link of [{}, { email: "ada.rcu24@example.com" }, { hash: HASH }]) {
        await expect(insertLink(client, "nobody", link)).rejects.toThrow("email_verification_token_owner_ck");
      }
    });
  }, 60_000);

  it("expires an unconfirmed sign-up with its link", async () => {
    await withDatabase(db.url, async (client) => {
      await insertLink(client, "late", { email: "late.rcu24@example.com", hash: HASH, expires: "-30 days" });
      await client.query("SELECT apiome.purge_email_verification_tokens(7, 1000)");
      const left = await client.query(
        "SELECT pending_email FROM apiome.email_verification_token WHERE pending_email LIKE '%.rcu24@example.com'",
      );
      expect(left.rows).toEqual([{ pending_email: "ada.rcu24@example.com" }]);
    });
  }, 60_000);

  it("can run twice, and keeps the links of existing accounts", async () => {
    const sql = await fs.readFile(MIGRATION, "utf8");
    await withDatabase(db.url, async (client) => {
      const user = await client.query<{ id: string }>(
        "INSERT INTO apiome.users (name, email, password, verified) VALUES ('Eve', 'eve.rcu24@example.com', 'x', false) RETURNING id",
      );
      await insertLink(client, "account", { userId: user.rows[0]!.id });
      await client.query(sql);
      const link = await client.query("SELECT 1 FROM apiome.email_verification_token WHERE user_id = $1", [
        user.rows[0]!.id,
      ]);
      expect(link.rowCount).toBe(1);
    });
  }, 60_000);
});
