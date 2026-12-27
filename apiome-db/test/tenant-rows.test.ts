/** RDB-11 (#7780): how a tenant's hard delete is confirmed; RDB-13 (#7782): and carried out. */

import type pg from "pg";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { deleteTenant } from "../src/commands/tenants.js";

describe("tenants delete --hard asks for the slug", () => {
  let statements: string[];
  let stderr: string;
  let tenantDeleted: boolean;
  let ownBucket: boolean;
  /** How many calls of `purge_tenant` it takes. */
  let steps: number;
  const isTTY = process.stdin.isTTY;
  const client = {
    query: async (sql: string) => {
      statements.push(sql);
      if (/SELECT id, slug/.test(sql)) return { rows: [{ id: "t1", slug: "acme-corp", name: "Acme", deleted: tenantDeleted }] };
      if (/FROM apiome\.tenant_purge_steps/.test(sql)) {
        return {
          rows: ["apiome.projects", "apiome.empty"].map((table) => ({ table_name: table, row_condition: "tenant_id = $1" })),
        };
      }
      if (/purge_tenant\(/.test(sql)) return { rows: [{ purged: (steps -= 1) <= 0 }] };
      if (/AS waiting/.test(sql)) return { rows: [{ waiting: ownBucket }] };
      if (/count\(\*\).*FROM apiome\.projects/.test(sql)) return { rows: [{ count: "3" }] };
      return { rows: [] };
    },
  } as unknown as pg.Client;

  beforeEach(() => {
    statements = [];
    stderr = "";
    tenantDeleted = true;
    ownBucket = false;
    steps = 3;
    process.stdin.isTTY = false;
    vi.spyOn(process.stdout, "write").mockImplementation(() => true);
    vi.spyOn(process.stderr, "write").mockImplementation((chunk) => {
      stderr += String(chunk);
      return true;
    });
  });
  afterEach(() => {
    process.stdin.isTTY = isTTY;
    vi.restoreAllMocks();
  });

  /** How many purge steps ran. */
  const purgeCalls = (): number => statements.filter((s) => /purge_tenant\(/.test(s) && !/plan_/.test(s)).length;

  it("lists the rows per table and is not confirmed by --yes", async () => {
    await expect(deleteTenant(client, "acme-corp", { hard: true, yes: true }, { json: false })).rejects.toThrow(
      /without confirmation/,
    );
    expect(stderr).toMatch(/apiome\.projects {2}3/);
    expect(stderr).toContain("3 row(s) in 1 table(s); 1 other table(s) hold none.");
    expect(purgeCalls()).toBe(0);
  });

  it("refuses another slug", async () => {
    await expect(
      deleteTenant(client, "acme-corp", { hard: true, yes: true, confirmSlug: "acme" }, { json: false }),
    ).rejects.toThrow(/does not match/);
    expect(purgeCalls()).toBe(0);
  });

  it("deletes when the slug matches", async () => {
    await deleteTenant(client, "acme-corp", { hard: true, yes: false, confirmSlug: "acme-corp" }, { json: false });
    expect(purgeCalls()).toBe(3); // until it says the tenant is gone
    // The plan that was only shown is rolled back; the first step commits with its audit row.
    expect(statements.filter((s) => /^(BEGIN|COMMIT|ROLLBACK)$/.test(s))).toEqual(["BEGIN", "ROLLBACK", "BEGIN", "COMMIT"]);
  });

  it("refuses a tenant that is not soft-deleted", async () => {
    tenantDeleted = false;
    await expect(
      deleteTenant(client, "acme-corp", { hard: true, yes: true, confirmSlug: "acme-corp" }, { json: false }),
    ).rejects.toThrow(/is not deleted/);
    expect(purgeCalls()).toBe(0);
  });

  it("only begins the purge of a tenant whose own bucket still holds its files", async () => {
    ownBucket = true;
    await deleteTenant(client, "acme-corp", { hard: true, yes: false, confirmSlug: "acme-corp" }, { json: false });
    expect(purgeCalls()).toBe(1);
    expect(stderr).toContain("own bucket");
  });

  it("a soft delete still takes --yes and counts nothing", async () => {
    await deleteTenant(client, "acme-corp", { hard: false, yes: true }, { json: false });
    expect(statements.some((s) => /tenant_purge/.test(s))).toBe(false);
    expect(statements.some((s) => /SET deleted_at/.test(s))).toBe(true);
  });
});
