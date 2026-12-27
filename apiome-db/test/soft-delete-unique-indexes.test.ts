/**
 * Soft-deleted entries keep their name (RDB-15, #7784).
 *
 * Three layers:
 *   1. The shape of the reviewed allowlist.
 *   2. The convention, on a migrated database: a unique index that ignores soft-deleted rows must be
 *      on the allowlist, and an allowlisted one must still exist.
 *   3. V513 itself: names used more than once before it are told apart, and a deleted entry's name is
 *      refused after it.
 *
 * Layers 2 and 3 need `APIOME_DB_SCHEMA_TEST_URL` pointing at a database migrated to the current head
 * (README.md, Tests); they are skipped without it. Layer 3 runs in transactions that are rolled back.
 */

import fs from "node:fs/promises";
import { fileURLToPath } from "node:url";

import pg from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

import { listLiveOnlyUniqueIndexes } from "../src/lib/soft-delete-unique-indexes.js";
import { SCHEMA_TEST_URL } from "./support/scratch-database.js";

const ALLOWLIST_FILE = fileURLToPath(new URL("./soft-delete-unique-index-allowlist.json", import.meta.url));
const MIGRATION_FILE = fileURLToPath(new URL("../scripts/V513__reserve_soft_deleted_names_7784.sql", import.meta.url));

type Allowlist = { description: string; reasons: Record<string, string>; indexes: Record<string, string> };

async function readAllowlist(): Promise<Allowlist> {
  return JSON.parse(await fs.readFile(ALLOWLIST_FILE, "utf8")) as Allowlist;
}

describe("soft-delete unique index allowlist", () => {
  it("gives every entry a known reason, uses every reason and keeps the keys sorted", async () => {
    const { reasons, indexes } = await readAllowlist();
    expect(Object.keys(indexes)).toEqual(Object.keys(indexes).sort());
    expect(new Set(Object.values(indexes))).toEqual(new Set(Object.keys(reasons)));
  });
});

describe.skipIf(!SCHEMA_TEST_URL)("unique indexes on soft-delete tables", () => {
  let client: pg.Client;

  beforeAll(async () => {
    client = new pg.Client({ connectionString: SCHEMA_TEST_URL });
    await client.connect();
  });

  afterAll(async () => {
    await client.end();
  });

  /** Run `work` in a transaction that is always rolled back. */
  async function rolledBack(work: () => Promise<void>): Promise<void> {
    await client.query("BEGIN");
    try {
      await work();
    } finally {
      await client.query("ROLLBACK");
    }
  }

  /** Insert a workspace and return its id. */
  async function insertTenant(slug: string): Promise<string> {
    const { rows } = await client.query<{ id: string }>(
      "INSERT INTO apiome.tenants (name, slug) VALUES ($1, $1) RETURNING id",
      [slug],
    );
    return rows[0]!.id;
  }

  /** Insert a team, deleted at `deletedAt` when given, and return its id. */
  async function insertTeam(tenantId: string, slug: string, deletedAt: string | null): Promise<string> {
    const { rows } = await client.query<{ id: string }>(
      "INSERT INTO apiome.teams (tenant_id, slug, name, deleted_at) VALUES ($1, $2, $2, $3) RETURNING id",
      [tenantId, slug, deletedAt],
    );
    return rows[0]!.id;
  }

  it("count soft-deleted rows, except the allowlisted ones", async () => {
    const found = await listLiveOnlyUniqueIndexes(client);
    const allowed = Object.keys((await readAllowlist()).indexes);
    const foundKeys = found.map((index) => index.key);

    // A new unique index must count deleted rows (no `WHERE deleted_at IS NULL`) or, with a reason,
    // have an entry in test/soft-delete-unique-index-allowlist.json.
    expect(
      found.filter((index) => !allowed.includes(index.key)).map((index) => index.definition),
      "unique indexes that let a deleted entry's name be reused",
    ).toEqual([]);
    expect(
      allowed.filter((key) => !foundKeys.includes(key)),
      "allowlist entries that no longer exist",
    ).toEqual([]);
  });

  it("refuse the name of a deleted team in its workspace, and allow it in another", async () => {
    await rolledBack(async () => {
      const tenant = await insertTenant("rdb15-reserved");
      const other = await insertTenant("rdb15-other");
      await insertTeam(tenant, "payments", "2026-01-01");
      await insertTeam(other, "payments", null);
      await expect(insertTeam(tenant, "payments", null)).rejects.toMatchObject({
        code: "23505",
        constraint: "teams_tenant_slug_key",
      });
    });
  });

  it("refuse the slug of a deleted workspace everywhere", async () => {
    await rolledBack(async () => {
      const tenant = await insertTenant("rdb15-gone");
      await client.query("UPDATE apiome.tenants SET deleted_at = now() WHERE id = $1", [tenant]);
      await expect(insertTenant("rdb15-gone")).rejects.toMatchObject({ constraint: "tenants_slug_key" });
    });
  });

  it("let a contract's schedule be created again after a delete", async () => {
    const { rows } = await client.query<{ predicate: string }>(
      `SELECT pg_get_expr(indpred, indrelid) AS predicate FROM pg_index
        WHERE indexrelid = 'apiome.verification_schedule_tenant_slug_key'::regclass`,
    );
    expect(rows[0]!.predicate).toBe("(contract_id IS NULL)");
  });

  it("V513 renames the deleted entries that share a name, and keeps the live or last-deleted one", async () => {
    const script = await fs.readFile(MIGRATION_FILE, "utf8");
    await rolledBack(async () => {
      // The state before V513: the index ignored deleted rows.
      await client.query("DROP INDEX apiome.teams_tenant_slug_key");
      const tenant = await insertTenant("rdb15-duplicates");
      const live = await insertTeam(tenant, "payments", null);
      const old = await insertTeam(tenant, "payments", "2026-01-01");
      const older = await insertTeam(tenant, "billing", "2026-01-01");
      const last = await insertTeam(tenant, "billing", "2026-02-01");
      const long = "x".repeat(128);
      await insertTeam(tenant, long, null);
      const longOld = await insertTeam(tenant, long, "2026-01-01");

      await client.query(script);

      const { rows } = await client.query<{ id: string; slug: string }>(
        "SELECT id, slug FROM apiome.teams WHERE tenant_id = $1",
        [tenant],
      );
      const slugs = new Map(rows.map((row) => [row.id, row.slug]));
      const suffix = (id: string): string => `-deleted-${id.replaceAll("-", "").slice(0, 12)}`;
      expect(slugs.get(live)).toBe("payments");
      expect(slugs.get(old)).toBe(`payments${suffix(old)}`);
      expect(slugs.get(last)).toBe("billing");
      expect(slugs.get(older)).toBe(`billing${suffix(older)}`);
      expect(slugs.get(longOld)).toBe(`${"x".repeat(99)}${suffix(longOld)}`);
      await expect(insertTeam(tenant, "billing", null)).rejects.toMatchObject({ code: "23505" });
    });
  });
});
