/** RDB-11 (#7780): which rows a tenant's hard delete takes, and how it is confirmed. */

import type pg from "pg";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { deleteTenant } from "../src/commands/tenants.js";
import { tenantRowConditions, type CascadeKey } from "../src/tenant-rows.js";

/** A single-column cascading key to the parent's `id`. */
function key(child: string, column: string, parent: string): CascadeKey {
  return { child, columns: [column], parent, parentColumns: ["id"] };
}

describe("tenantRowConditions", () => {
  it("selects direct children by the tenant, and deeper tables through their parents", () => {
    const conditions = tenantRowConditions([
      key("apiome.versions", "project_id", "apiome.projects"),
      key("apiome.projects", "tenant_id", "apiome.tenants"),
      key("apiome.sessions", "user_id", "apiome.users"),
    ]);
    expect(Object.fromEntries(conditions)).toEqual({
      "apiome.projects": "tenant_id = $1",
      "apiome.versions": "(project_id) IN (SELECT id FROM apiome.projects WHERE tenant_id = $1)",
    });
  });

  it("combines several keys, keeps composite ones whole, and ends on cycles", () => {
    const conditions = tenantRowConditions([
      key("a", "tenant_id", "apiome.tenants"),
      key("a", "owner_tenant_id", "apiome.tenants"),
      { child: "b", columns: ["tenant_id", "a_id"], parent: "a", parentColumns: ["tenant_id", "id"] },
      key("a", "b_id", "b"),
      key("b", "parent_id", "b"),
    ]);
    expect(Object.fromEntries(conditions)).toEqual({
      a: "tenant_id = $1 OR owner_tenant_id = $1",
      b: "(tenant_id, a_id) IN (SELECT tenant_id, id FROM a WHERE tenant_id = $1 OR owner_tenant_id = $1)",
    });
  });
});

describe("tenants delete --hard asks for the slug", () => {
  let statements: string[];
  let stderr: string;
  const isTTY = process.stdin.isTTY;
  const client = {
    query: async (sql: string) => {
      statements.push(sql);
      if (/SELECT id, slug/.test(sql)) return { rows: [{ id: "t1", slug: "acme-corp", name: "Acme" }] };
      if (/FROM pg_constraint/.test(sql)) {
        return {
          rows: [key("apiome.projects", "tenant_id", "apiome.tenants"), key("apiome.empty", "tenant_id", "apiome.tenants")],
        };
      }
      if (/count\(\*\).*FROM apiome\.projects/.test(sql)) return { rows: [{ count: "3" }] };
      return { rows: [] };
    },
  } as unknown as pg.Client;

  beforeEach(() => {
    statements = [];
    stderr = "";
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

  /** Whether the tenant row was deleted. */
  const deleted = (): boolean => statements.some((s) => /DELETE FROM apiome\.tenants/.test(s));

  it("lists the rows per table and is not confirmed by --yes", async () => {
    await expect(deleteTenant(client, "acme-corp", { hard: true, yes: true }, { json: false })).rejects.toThrow(
      /without confirmation/,
    );
    expect(stderr).toMatch(/apiome\.projects {2}3/);
    expect(stderr).toContain("3 row(s) in 1 table(s); 1 other cascading table(s) hold none.");
    expect(deleted()).toBe(false);
  });

  it("refuses another slug", async () => {
    await expect(
      deleteTenant(client, "acme-corp", { hard: true, yes: true, confirmSlug: "acme" }, { json: false }),
    ).rejects.toThrow(/does not match/);
    expect(deleted()).toBe(false);
  });

  it("deletes when the slug matches", async () => {
    await deleteTenant(client, "acme-corp", { hard: true, yes: false, confirmSlug: "acme-corp" }, { json: false });
    expect(deleted()).toBe(true);
  });

  it("a soft delete still takes --yes and counts nothing", async () => {
    await deleteTenant(client, "acme-corp", { hard: false, yes: true }, { json: false });
    expect(statements.some((s) => /pg_constraint/.test(s))).toBe(false);
    expect(statements.some((s) => /SET deleted_at/.test(s))).toBe(true);
  });
});
