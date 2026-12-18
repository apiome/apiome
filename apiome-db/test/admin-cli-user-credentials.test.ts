/**
 * RDB-6 (#7775): `users create`, `users set-password` and `tenants create --sample-creator` write
 * the rows sign-in and membership actually read.
 *
 * Better Auth signs in against the `apiome.account` row with `providerId = 'credential'`, not
 * `users.password`. Before the fix the CLI wrote only `users.password`: a created user could not
 * sign in, a reset left the old password working, created users had no plan, and the sample
 * creator was not a member of the tenant.
 *
 * Two layers:
 *   1. The commands against a recording fake client: which statements run, in one transaction.
 *   2. The CLI against a migrated scratch database (needs `APIOME_DB_SCHEMA_TEST_URL`; skipped
 *      without it): the hash in the credential row verifies, sessions end, the owner is a member.
 */

import bcrypt from "bcrypt";
import type pg from "pg";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

import { CliError } from "../src/errors.js";
import { createTenantWithCreator } from "../src/commands/tenants.js";
import { createUser, setUserPassword } from "../src/commands/users.js";
import {
  createScratchDatabase,
  runCli,
  runCliJson,
  SCHEMA_TEST_URL,
  withDatabase,
  type ScratchDatabase,
} from "./support/scratch-database.js";

const USER_ID = "11111111-1111-4111-8111-111111111111";
const TENANT_ID = "22222222-2222-4222-8222-222222222222";
const MODE = { json: true };

/** One statement the fake client received. */
type Call = { sql: string; params: unknown[] };

/**
 * A `pg.Client` stand-in that records every statement and answers the few the commands read.
 *
 * @param fail - a pattern; the first statement matching it throws `failWith`.
 * @param failWith - the error thrown (defaults to a generic one).
 * @returns the client and the recorded calls.
 */
function fakeClient(fail?: RegExp, failWith: unknown = new Error("boom")): { client: pg.Client; calls: Call[] } {
  const calls: Call[] = [];
  const query = async (sql: string, params: unknown[] = []) => {
    calls.push({ sql, params });
    if (fail && fail.test(sql)) throw failWith;
    if (/INSERT INTO apiome\.users/.test(sql)) {
      return { rows: [{ id: USER_ID, name: params[0], email: params[1], verified: params[3], enabled: params[4] }], rowCount: 1 };
    }
    if (/FROM apiome\.users WHERE/.test(sql)) {
      return { rows: [{ id: USER_ID, email: "ada@example.com", name: "Ada" }], rowCount: 1 };
    }
    if (/FROM apiome\.tenants WHERE/.test(sql)) {
      return { rows: [{ id: TENANT_ID, slug: "acme-corp", name: "Acme" }], rowCount: 1 };
    }
    if (/UPDATE apiome\.users SET password/.test(sql)) {
      return { rows: [{ email: "ada@example.com", verified: true }], rowCount: 1 };
    }
    if (/DELETE FROM apiome\.session/.test(sql)) return { rows: [], rowCount: 2 };
    if (/provision_sample_project/.test(sql)) return { rows: [{ project_id: "p1" }], rowCount: 1 };
    return { rows: [{ id: "x" }], rowCount: 1 };
  };
  return { client: { query } as unknown as pg.Client, calls };
}

/** The index of the first recorded statement matching `pattern`, or -1. */
function indexOf(calls: Call[], pattern: RegExp): number {
  return calls.findIndex((c) => pattern.test(c.sql));
}

describe("admin CLI user writes (fake client)", () => {
  beforeEach(() => {
    vi.spyOn(process.stdout, "write").mockImplementation(() => true);
    vi.spyOn(process.stderr, "write").mockImplementation(() => true);
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("users create writes the user, its credential account and a Free entitlement in one transaction", async () => {
    const { client, calls } = fakeClient();
    await createUser(
      client,
      { name: "Ada", email: "Ada@Example.com", password: { plaintext: "s3cret-pass", generated: false }, verified: true, enabled: true },
      MODE,
    );

    const begin = indexOf(calls, /^BEGIN$/);
    const user = indexOf(calls, /INSERT INTO apiome\.users/);
    const account = indexOf(calls, /INSERT INTO apiome\.account/);
    const entitlement = indexOf(calls, /INSERT INTO apiome\.user_entitlements/);
    const commit = indexOf(calls, /^COMMIT$/);
    expect(begin).toBeGreaterThanOrEqual(0);
    expect(begin).toBeLessThan(user);
    expect(user).toBeLessThan(account);
    expect(account).toBeLessThan(entitlement);
    expect(entitlement).toBeLessThan(commit);

    const accountCall = calls[account]!;
    expect(accountCall.sql).toMatch(/ON CONFLICT \("providerId", "accountId"\)\s+DO UPDATE SET "password"/);
    const [, userId, accountId, providerId, hash, email, verified] = accountCall.params;
    expect(userId).toBe(USER_ID);
    expect(accountId).toBe(USER_ID);
    expect(providerId).toBe("credential");
    expect(email).toBe("ada@example.com");
    expect(verified).toBe(true);
    // The credential row carries the same bcrypt hash as users.password, and it verifies.
    expect(hash).toBe(calls[user]!.params[2]);
    expect(await bcrypt.compare("s3cret-pass", String(hash))).toBe(true);

    expect(calls[entitlement]!.sql).toMatch(/l\.name = 'Free' AND l\.license_type = 'free'/);
    expect(calls[entitlement]!.sql).toMatch(/ON CONFLICT \(user_id\) DO NOTHING/);
    expect(calls[entitlement]!.params).toEqual([USER_ID]);
  });

  it("users create rolls back and reports a taken email", async () => {
    const { client, calls } = fakeClient(/INSERT INTO apiome\.users/, { code: "23505" });
    await expect(
      createUser(
        client,
        { name: "Ada", email: "ada@example.com", password: { plaintext: "pw", generated: true }, verified: true, enabled: true },
        MODE,
      ),
    ).rejects.toThrow(CliError);
    expect(indexOf(calls, /^ROLLBACK$/)).toBeGreaterThan(0);
    expect(indexOf(calls, /^COMMIT$/)).toBe(-1);
    expect(indexOf(calls, /INSERT INTO apiome\.account/)).toBe(-1);
    // The generated password is never printed for a user that was not created.
    expect(process.stdout.write).not.toHaveBeenCalledWith("pw\n");
  });

  it("users create leaves no user behind when the credential row cannot be written", async () => {
    const { client, calls } = fakeClient(/INSERT INTO apiome\.account/);
    await expect(
      createUser(
        client,
        { name: "Ada", email: "ada@example.com", password: { plaintext: "pw", generated: false }, verified: false, enabled: true },
        MODE,
      ),
    ).rejects.toThrow("boom");
    expect(indexOf(calls, /^ROLLBACK$/)).toBeGreaterThan(indexOf(calls, /INSERT INTO apiome\.users/));
    expect(indexOf(calls, /^COMMIT$/)).toBe(-1);
  });

  it("users set-password replaces the credential hash and ends every session, in one transaction", async () => {
    const { client, calls } = fakeClient();
    await setUserPassword(client, "ada@example.com", { plaintext: "new-pass", generated: false }, MODE);

    const begin = indexOf(calls, /^BEGIN$/);
    const update = indexOf(calls, /UPDATE apiome\.users SET password/);
    const account = indexOf(calls, /INSERT INTO apiome\.account/);
    const sessions = indexOf(calls, /DELETE FROM apiome\.session WHERE "userId" = \$1/);
    const commit = indexOf(calls, /^COMMIT$/);
    expect(begin).toBeLessThan(update);
    expect(update).toBeLessThan(account);
    expect(account).toBeLessThan(sessions);
    expect(sessions).toBeLessThan(commit);

    expect(calls[account]!.sql).toMatch(/DO UPDATE SET "password" = EXCLUDED\."password"/);
    const hash = String(calls[account]!.params[4]);
    expect(hash).toBe(calls[update]!.params[0]);
    expect(await bcrypt.compare("new-pass", hash)).toBe(true);
    expect(calls[sessions]!.params).toEqual([USER_ID]);
    expect(process.stdout.write).toHaveBeenCalledWith(expect.stringContaining('"sessions_revoked": 2'));
  });

  it("users set-password rolls back when the sessions cannot be ended", async () => {
    const { client, calls } = fakeClient(/DELETE FROM apiome\.session/);
    await expect(
      setUserPassword(client, "ada@example.com", { plaintext: "new-pass", generated: false }, MODE),
    ).rejects.toThrow("boom");
    expect(indexOf(calls, /^ROLLBACK$/)).toBeGreaterThan(0);
    expect(indexOf(calls, /^COMMIT$/)).toBe(-1);
  });
});

describe("tenants create --sample-creator (fake client)", () => {
  beforeEach(() => {
    vi.spyOn(process.stdout, "write").mockImplementation(() => true);
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  const tenant = { name: "Acme Corp", slug: "acme-corp", enabled: true };

  it("makes the creator a member and an administrator before provisioning the sample", async () => {
    const { client, calls } = fakeClient();
    await createTenantWithCreator(client, tenant, "ada@example.com", MODE);

    const begin = indexOf(calls, /^BEGIN$/);
    const create = indexOf(calls, /INSERT INTO apiome\.tenants/);
    const member = indexOf(calls, /INSERT INTO apiome\.tenant_users/);
    const admin = indexOf(calls, /INSERT INTO apiome\.tenant_administrators/);
    const sample = indexOf(calls, /provision_sample_project/);
    const commit = indexOf(calls, /^COMMIT$/);
    expect(begin).toBeLessThan(create);
    expect(create).toBeLessThan(member);
    expect(member).toBeLessThan(admin);
    expect(admin).toBeLessThan(sample);
    expect(sample).toBeLessThan(commit);
    expect(calls[member]!.params).toEqual([TENANT_ID, USER_ID]);
    expect(calls[admin]!.params).toEqual([TENANT_ID, USER_ID]);
  });

  it("without a creator creates only the tenant", async () => {
    const { client, calls } = fakeClient();
    await createTenantWithCreator(client, tenant, null, MODE);
    expect(indexOf(calls, /INSERT INTO apiome\.tenants/)).toBeGreaterThanOrEqual(0);
    expect(indexOf(calls, /tenant_users|tenant_administrators|provision_sample_project/)).toBe(-1);
  });

  it("checks the creator before creating anything", async () => {
    const calls: Call[] = [];
    const client = {
      query: async (sql: string, params: unknown[] = []) => {
        calls.push({ sql, params });
        return { rows: [], rowCount: 0 };
      },
    } as unknown as pg.Client;
    await expect(createTenantWithCreator(client, tenant, "nobody@example.com", MODE)).rejects.toThrow(
      "User not found: nobody@example.com",
    );
    expect(indexOf(calls, /INSERT INTO apiome\.tenants/)).toBe(-1);
  });
});

describe.skipIf(!SCHEMA_TEST_URL)("admin CLI user writes on a migrated database (RDB-6)", () => {
  let db: ScratchDatabase;
  const EMAIL = "ada.rdb6@example.com";

  beforeAll(async () => {
    db = await createScratchDatabase(SCHEMA_TEST_URL, "rdb6");
    await runCliJson(["migrate", "--database-url", db.url]);
  }, 600_000);

  afterAll(async () => {
    await db?.drop();
  });

  /** The credential hash, entitlement plan and session count for EMAIL. */
  async function stateOf(): Promise<{ hash: string | null; plan: string | null; sessions: number }> {
    return withDatabase(db.url, async (client) => {
      const res = await client.query<{ hash: string | null; plan: string | null; sessions: string }>(
        `SELECT a."password" AS hash, e.plan_code AS plan,
                (SELECT count(*) FROM apiome.session s WHERE s."userId" = u.id) AS sessions
           FROM apiome.users u
           LEFT JOIN apiome.account a ON a."userId" = u.id AND a."providerId" = 'credential'
           LEFT JOIN apiome.user_entitlements e ON e.user_id = u.id
          WHERE u.email = $1`,
        [EMAIL],
      );
      const row = res.rows[0]!;
      return { hash: row.hash, plan: row.plan, sessions: Number(row.sessions) };
    });
  }

  // `--random-password` rather than `--password`: the program-level `--password` (the database
  // password) takes that flag first. The generated password is the first stdout line.
  let firstPassword = "";
  let secondPassword = "";

  /** Run a password-setting command and return the password it printed. */
  async function printedPassword(args: string[]): Promise<string> {
    const run = await runCli([...args, "--random-password", "--database-url", db.url]);
    expect(run.code, run.stderr).toBe(0);
    return run.stdout.split("\n")[0]!.trim();
  }

  it("users create: the printed password verifies against the credential row, and the user is on Free", async () => {
    firstPassword = await printedPassword(["users", "create", "--name", "Ada", "--email", EMAIL]);
    const state = await stateOf();
    expect(state.hash).not.toBeNull();
    expect(await bcrypt.compare(firstPassword, state.hash!)).toBe(true);
    expect(state.plan).toBe("free");
  }, 60_000);

  it("users set-password: the old password stops working and open sessions end", async () => {
    await withDatabase(db.url, (client) =>
      client.query(
        `INSERT INTO apiome.session ("id", "userId", "token", "expiresAt")
         SELECT 'rdb6-session', id, 'rdb6-token', CURRENT_TIMESTAMP + interval '1 day'
           FROM apiome.users WHERE email = $1`,
        [EMAIL],
      ),
    );
    expect((await stateOf()).sessions).toBe(1);

    secondPassword = await printedPassword(["users", "set-password", EMAIL]);
    const state = await stateOf();
    expect(await bcrypt.compare(secondPassword, state.hash!)).toBe(true);
    expect(await bcrypt.compare(firstPassword, state.hash!)).toBe(false);
    expect(state.sessions).toBe(0);
  }, 60_000);

  it("tenants create --sample-creator: the creator is a member and an administrator", async () => {
    const run = await runCli([
      "tenants", "create", "--name", "RDB Six", "--slug", "rdb-six", "--sample-creator", EMAIL, "--database-url", db.url,
    ]);
    expect(run.code, run.stderr).toBe(0);
    const roles = await withDatabase(db.url, async (client) => {
      const res = await client.query<{ member: boolean; admin: boolean }>(
        `SELECT EXISTS (SELECT 1 FROM apiome.tenant_users tu WHERE tu.tenant_id = t.id AND tu.user_id = u.id) AS member,
                EXISTS (SELECT 1 FROM apiome.tenant_administrators ta WHERE ta.tenant_id = t.id AND ta.user_id = u.id) AS admin
           FROM apiome.tenants t, apiome.users u
          WHERE t.slug = 'rdb-six' AND u.email = $1`,
        [EMAIL],
      );
      return res.rows[0]!;
    });
    expect(roles).toEqual({ member: true, admin: true });
  }, 60_000);

  it("tenants create --sample-creator with an unknown user creates no tenant", async () => {
    const run = await runCli([
      "tenants", "create", "--name", "Nobody", "--slug", "rdb-nobody", "--sample-creator", "nobody@example.com", "--database-url", db.url,
    ]);
    expect(run.code).not.toBe(0);
    const count = await withDatabase(db.url, (client) =>
      client.query("SELECT 1 FROM apiome.tenants WHERE slug = 'rdb-nobody'"),
    );
    expect(count.rowCount).toBe(0);
  }, 60_000);
});
