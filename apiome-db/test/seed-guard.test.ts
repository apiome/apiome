/**
 * `seed` must not be pointable at a real database (RDB-5 / #7774): it names its target and asks,
 * and refuses a database that holds data that is not seed data.
 */

import { readFile } from "node:fs/promises";

import type pg from "pg";
import { describe, expect, it } from "vitest";

import { runSeed } from "../src/commands/migrate.js";
import {
  SCALE_PROJECT_IDS_SQL,
  SCRATCH_DATABASE_FLAG,
  SEED_USER_IDS,
  assertDevSeedTarget,
  assertScaleSeedTarget,
  describeTarget,
} from "../src/seed-guard.js";

const SEED_DIR = new URL("../seed/dev", import.meta.url).pathname;
const MODE = { json: false } as unknown as Parameters<typeof runSeed>[2];

/** A fake connection that answers the guard queries with `others` and records every statement. */
function fakeClient(others: number, where: { host?: string; port?: number; database?: string } = {}) {
  const sql: string[] = [];
  const client = {
    host: where.host ?? "db.prod.example",
    port: where.port ?? 5432,
    database: where.database ?? "apiome",
    query: async (text: string) => {
      sql.push(text.trim().replace(/\s+/g, " "));
      if (/count\(\*\)::text AS others/.test(text)) return { rows: [{ others: String(others) }] };
      return { rows: [], rowCount: 0 };
    },
  };
  return { client: client as unknown as pg.Client, sql };
}

describe("SEED_USER_IDS", () => {
  it("lists exactly the users the dev seed files insert", async () => {
    const ids = new Set<string>();
    for (const file of ["001_user.sql", "007_multitenant.sql"]) {
      const sql = await readFile(`${SEED_DIR}/${file}`, "utf8");
      const insert = /INSERT INTO apiome\.users[\s\S]*?ON CONFLICT/.exec(sql)?.[0] ?? "";
      for (const m of insert.matchAll(/'([0-9a-f]{8}-[0-9a-f-]{27})'/g)) ids.add(m[1] as string);
    }
    expect([...ids].sort()).toEqual([...SEED_USER_IDS].sort());
  });
});

describe("describeTarget", () => {
  it("names host, port and database", () => {
    expect(describeTarget({ host: "db.prod.example", port: 5432, database: "apiome" })).toBe(
      "db.prod.example:5432/apiome",
    );
  });
});

describe("assertDevSeedTarget", () => {
  it("passes a database with only the fixtures (and the migration's administrator)", async () => {
    await expect(assertDevSeedTarget(fakeClient(0).client, "t")).resolves.toBeUndefined();
  });

  it("refuses a database with other users, naming the target and the flag", async () => {
    await expect(assertDevSeedTarget(fakeClient(3).client, "db.prod.example:5432/apiome")).rejects.toThrow(
      /Refusing to load dev seed data into db\.prod\.example:5432\/apiome: it has 3 user\(s\)/,
    );
    await expect(assertDevSeedTarget(fakeClient(1).client, "t")).rejects.toMatchObject({
      hint: expect.stringContaining(SCRATCH_DATABASE_FLAG),
      exitCode: 2,
    });
  });
});

describe("assertScaleSeedTarget", () => {
  it("passes a database with only scale tenants", async () => {
    await expect(assertScaleSeedTarget(fakeClient(0).client, "t")).resolves.toBeUndefined();
  });

  it("refuses a database with other tenants", async () => {
    await expect(assertScaleSeedTarget(fakeClient(2).client, "h:5432/db")).rejects.toThrow(
      /Refusing to build the scale database in h:5432\/db: it has 2 tenant\(s\)/,
    );
  });
});

describe("runSeed (#7774)", () => {
  it("refuses the dev profile on a database with real users, before writing anything", async () => {
    const { client, sql } = fakeClient(5);
    await expect(runSeed(client, { seedDir: SEED_DIR, yes: true }, MODE)).rejects.toThrow(/not seed fixtures/);
    expect(sql.some((s) => /^(BEGIN|INSERT)/.test(s))).toBe(false);
  });

  it("refuses the scale profile on a database with real tenants", async () => {
    const { client, sql } = fakeClient(1);
    await expect(runSeed(client, { profile: "scale", yes: true }, MODE)).rejects.toThrow(/not scale-… tenants/);
    expect(sql.some((s) => /^(BEGIN|INSERT|UPDATE)/.test(s))).toBe(false);
  });

  it("refuses to run without --yes when there is no terminal, writing nothing", async () => {
    const { client, sql } = fakeClient(0);
    await expect(runSeed(client, { seedDir: SEED_DIR }, MODE)).rejects.toThrow(
      /Refusing destructive action without confirmation: Load dev seed data \(published credentials\) into db\.prod\.example:5432\/apiome\?/,
    );
    expect(sql.some((s) => /^BEGIN/.test(s))).toBe(false);
  });

  it("applies the dev seed with --yes on a clean database", async () => {
    const { client, sql } = fakeClient(0);
    await runSeed(client, { seedDir: SEED_DIR, yes: true }, { json: true } as never);
    expect(sql[0]).toMatch(/count\(\*\)::text AS others FROM apiome\.users/);
    expect(sql).toContain("BEGIN");
    expect(sql).toContain("COMMIT");
  });

  it("waives the data check, but not the confirmation, with the scratch-database flag", async () => {
    const waived = fakeClient(9);
    await expect(runSeed(waived.client, { seedDir: SEED_DIR, scratchDatabase: true }, MODE)).rejects.toThrow(
      /without confirmation/,
    );
    expect(waived.sql.some((s) => /others/.test(s))).toBe(false);

    const ok = fakeClient(9);
    await runSeed(ok.client, { seedDir: SEED_DIR, scratchDatabase: true, yes: true }, { json: true } as never);
    expect(ok.sql).toContain("COMMIT");
  });

  it("does not check or ask on a dry run", async () => {
    const { client, sql } = fakeClient(9);
    await runSeed(client, { seedDir: SEED_DIR, dryRun: true }, { json: true } as never);
    expect(sql).toEqual([]);
  });

  it("still refuses NODE_ENV=production without --force, and unknown profiles", async () => {
    const before = process.env.NODE_ENV;
    process.env.NODE_ENV = "production";
    try {
      await expect(runSeed(fakeClient(0).client, { yes: true }, MODE)).rejects.toThrow(/NODE_ENV=production/);
    } finally {
      process.env.NODE_ENV = before;
    }
    await expect(runSeed(fakeClient(0).client, { profile: "x", yes: true }, MODE)).rejects.toThrow(/Unknown seed profile/);
  });
});

describe("SCALE_PROJECT_IDS_SQL", () => {
  it("selects only the projects of scale-… tenants", () => {
    expect(SCALE_PROJECT_IDS_SQL).toContain("JOIN apiome.tenants t ON t.id = p.tenant_id");
    expect(SCALE_PROJECT_IDS_SQL).toContain("t.slug LIKE 'scale-%'");
  });
});
