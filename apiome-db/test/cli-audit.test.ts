/**
 * RDB-11 (#7780): every admin command that changes something writes an `access_audit` row in the
 * transaction that makes the change. These tests run the commands against a recording fake client;
 * `admin-cli-database.test.ts` runs them against PostgreSQL.
 */

import crypto from "node:crypto";

import type pg from "pg";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { appendCliAudit, canonicalJson, CLI_ACTOR_LABEL } from "../src/audit.js";
import { createApiKey, revokeApiKey } from "../src/commands/apikeys.js";
import {
  addUserToTenant,
  createTenantWithCreator,
  deleteTenant,
  provisionSample,
  removeUserFromTenant,
} from "../src/commands/tenants.js";
import { createUser, deleteUser, setUserPassword } from "../src/commands/users.js";

const USER_ID = "11111111-1111-4111-8111-111111111111";
const TENANT_ID = "22222222-2222-4222-8222-222222222222";
const MODE = { json: true };
const PASSWORD = { plaintext: "s3cret-pass", generated: false };

type Call = { sql: string; params: unknown[] };

/**
 * A `pg.Client` stand-in that records statements and answers the ones the commands read.
 *
 * @param answer - overrides the default answer for a statement; may throw.
 */
function fakeClient(answer?: (sql: string) => { rows: unknown[]; rowCount: number } | undefined): {
  client: pg.Client;
  calls: Call[];
} {
  const calls: Call[] = [];
  const query = async (sql: string, params: unknown[] = []) => {
    calls.push({ sql, params });
    const given = answer?.(sql);
    if (given) return given;
    if (/SELECT entry_hash/.test(sql)) return { rows: [{ entry_hash: "a".repeat(64) }], rowCount: 1 };
    if (/FROM apiome\.users WHERE/.test(sql)) {
      return { rows: [{ id: USER_ID, email: "ada@example.com", name: "Ada" }], rowCount: 1 };
    }
    if (/FROM apiome\.tenants WHERE/.test(sql) && /SELECT id, slug/.test(sql)) {
      return { rows: [{ id: TENANT_ID, slug: "acme-corp", name: "Acme", deleted: true }], rowCount: 1 };
    }
    if (/FROM apiome\.api_keys WHERE/.test(sql) && /^\s*SELECT/.test(sql)) {
      return { rows: [{ id: "k1", name: "ci", key_prefix: "sk_abcd12345...", tenant_id: TENANT_ID }], rowCount: 1 };
    }
    if (/FROM pg_constraint|FROM apiome\.tenant_purge_steps/.test(sql)) return { rows: [], rowCount: 0 };
    if (/purge_tenant\(/.test(sql)) return { rows: [{ purged: true }], rowCount: 1 };
    if (/provision_sample_project/.test(sql)) return { rows: [{ project_id: "p1" }], rowCount: 1 };
    if (/soft_delete_user/.test(sql)) return { rows: [{ deleted: true }], rowCount: 1 };
    if (/INSERT INTO apiome\.tenants/.test(sql)) return { rows: [{ id: TENANT_ID, slug: params[1] }], rowCount: 1 };
    if (/INSERT INTO apiome\.users/.test(sql)) return { rows: [{ id: USER_ID }], rowCount: 1 };
    if (/INSERT INTO apiome\.api_keys/.test(sql)) return { rows: [{ id: "k1", scopes: ["*"] }], rowCount: 1 };
    return { rows: [{ id: "x" }], rowCount: 1 };
  };
  return { client: { query } as unknown as pg.Client, calls };
}

const AUDIT = /INSERT INTO apiome\.access_audit/;

/** The audit rows written, as the columns the assertions need. */
function auditRows(calls: Call[]): { tenantId: unknown; action: unknown; target: unknown; detail: Record<string, unknown> }[] {
  return calls
    .filter((c) => AUDIT.test(c.sql))
    .map(({ params }) => ({
      tenantId: params[0],
      action: params[2],
      target: params[3],
      detail: JSON.parse(String(params[5])) as Record<string, unknown>,
    }));
}

beforeEach(() => {
  vi.spyOn(process.stdout, "write").mockImplementation(() => true);
  vi.spyOn(process.stderr, "write").mockImplementation(() => true);
});
afterEach(() => {
  vi.restoreAllMocks();
});

describe("canonicalJson", () => {
  it("prints what Python's json.dumps(value, sort_keys=True) prints", () => {
    // The expected text is Python's own output for the same value.
    expect(canonicalJson({ b: [1, true, null], a: { z: "é😀\u007f", y: 'q"\\\n\u0001' } })).toBe(
      '{"a": {"y": "q\\"\\\\\\n\\u0001", "z": "\\u00e9\\ud83d\\ude00\\u007f"}, "b": [1, true, null]}',
    );
    expect(canonicalJson({})).toBe("{}");
    expect(canonicalJson([])).toBe("[]");
  });
});

describe("appendCliAudit", () => {
  it("links to the chain head and hashes the row as apiome-rest does", async () => {
    const { client, calls } = fakeClient();
    await appendCliAudit(client, {
      tenantId: TENANT_ID,
      action: "cli.api_key.created",
      target: "ci",
      detail: { scopes: ["*"], key_id: "k1" },
    });
    expect(calls[0]!.sql).toContain("WHERE tenant_id = $1");
    const [tenantId, label, action, target, source, detail, prev, hash] = calls[1]!.params;
    expect([tenantId, label, action, target, source]).toEqual([TENANT_ID, CLI_ACTOR_LABEL, "cli.api_key.created", "ci", "cli"]);
    expect(prev).toBe("a".repeat(64));
    const payload = `${"a".repeat(64)}|${TENANT_ID}|apiome-db CLI|cli.api_key.created|ci|{"key_id": "k1", "scopes": ["*"]}`;
    expect(detail).toBe('{"key_id": "k1", "scopes": ["*"]}');
    expect(hash).toBe(crypto.createHash("sha256").update(payload).digest("hex"));
    expect(calls[1]!.sql).toMatch(/VALUES \(\$1, NULL,/); // actor_id
  });

  it("starts the tenant-less chain without a previous hash", async () => {
    const { client, calls } = fakeClient((sql) => (/SELECT entry_hash/.test(sql) ? { rows: [], rowCount: 0 } : undefined));
    await appendCliAudit(client, { tenantId: null, action: "cli.user.created", target: "a@b.c", detail: {} });
    expect(calls[0]!.sql).toContain("tenant_id IS NULL");
    expect(calls[0]!.params).toEqual([]);
    expect(calls[1]!.params[6]).toBeNull();
  });
});

const tenant = { name: "Acme Corp", slug: "acme-corp", enabled: true };

/** Every command that changes something: how to run it, and the rows it must write. */
const MUTATIONS: {
  name: string;
  run: (client: pg.Client) => Promise<void>;
  rows: { tenantId: string | null; action: string; target: string }[];
}[] = [
  {
    name: "users create",
    run: (c) => createUser(c, { name: "Ada", email: "Ada@Example.com", password: PASSWORD, verified: true, enabled: true }, MODE),
    rows: [{ tenantId: null, action: "cli.user.created", target: "ada@example.com" }],
  },
  {
    name: "users set-password",
    run: (c) => setUserPassword(c, "ada@example.com", PASSWORD, MODE),
    rows: [{ tenantId: null, action: "cli.user.password_reset", target: "ada@example.com" }],
  },
  {
    name: "users delete",
    run: (c) => deleteUser(c, "ada@example.com", { hard: false, yes: true }, MODE),
    rows: [{ tenantId: null, action: "cli.user.deleted", target: "ada@example.com" }],
  },
  {
    name: "tenants create --sample-creator",
    run: (c) => createTenantWithCreator(c, tenant, "ada@example.com", MODE),
    rows: [
      { tenantId: TENANT_ID, action: "cli.tenant.created", target: "acme-corp" },
      { tenantId: TENANT_ID, action: "cli.member.added", target: "ada@example.com" },
      { tenantId: TENANT_ID, action: "cli.tenant.sample_provisioned", target: "acme-corp" },
    ],
  },
  {
    name: "tenants delete",
    run: (c) => deleteTenant(c, "acme-corp", { hard: false, yes: true }, MODE),
    rows: [{ tenantId: TENANT_ID, action: "cli.tenant.deleted", target: "acme-corp" }],
  },
  {
    name: "tenants delete --hard",
    run: (c) => deleteTenant(c, "acme-corp", { hard: true, yes: false, confirmSlug: "acme-corp" }, MODE),
    rows: [{ tenantId: null, action: "cli.tenant.deleted", target: "acme-corp" }],
  },
  {
    name: "tenants add-user",
    run: (c) => addUserToTenant(c, "acme-corp", "ada@example.com", { admin: true }, MODE),
    rows: [{ tenantId: TENANT_ID, action: "cli.member.added", target: "ada@example.com" }],
  },
  {
    name: "tenants remove-user",
    run: (c) => removeUserFromTenant(c, "acme-corp", "ada@example.com", { adminOnly: false, yes: true }, MODE),
    rows: [{ tenantId: TENANT_ID, action: "cli.member.removed", target: "ada@example.com" }],
  },
  {
    name: "tenants remove-user --admin-only",
    run: (c) => removeUserFromTenant(c, "acme-corp", "ada@example.com", { adminOnly: true, yes: true }, MODE),
    rows: [{ tenantId: TENANT_ID, action: "cli.member.admin_revoked", target: "ada@example.com" }],
  },
  {
    name: "tenants provision-sample",
    run: (c) => provisionSample(c, "acme-corp", "ada@example.com", MODE),
    rows: [{ tenantId: TENANT_ID, action: "cli.tenant.sample_provisioned", target: "acme-corp" }],
  },
  {
    name: "api-keys create",
    run: (c) => createApiKey(c, { tenantRef: "acme-corp", name: "ci" }, MODE),
    rows: [{ tenantId: TENANT_ID, action: "cli.api_key.created", target: "ci" }],
  },
  {
    name: "api-keys revoke",
    run: (c) => revokeApiKey(c, "sk_abcd12345...", { hard: false, yes: true }, MODE),
    rows: [{ tenantId: TENANT_ID, action: "cli.api_key.revoked", target: "ci" }],
  },
];

describe("admin commands write their audit row in the same transaction", () => {
  it.each(MUTATIONS)("$name", async ({ run, rows }) => {
    const { client, calls } = fakeClient();
    await run(client);
    expect(auditRows(calls).map(({ tenantId, action, target }) => ({ tenantId, action, target }))).toEqual(rows);

    // One transaction, and every write (the audit rows among them) is inside it.
    // (`tenants delete --hard` first reads the purge's plan in a transaction it rolls back.)
    const begins = calls.flatMap((c, i) =>
      /^BEGIN$/.test(c.sql) && calls.slice(i).find((d) => /^(COMMIT|ROLLBACK)$/.test(d.sql))?.sql === "COMMIT" ? [i] : [],
    );
    const commits = calls.flatMap((c, i) => (/^COMMIT$/.test(c.sql) ? [i] : []));
    expect([begins.length, commits.length]).toEqual([1, 1]);
    calls.forEach((call, i) => {
      if (!/^\s*(INSERT|UPDATE|DELETE)|provision_sample_project|soft_delete_user|purge_tenant\(/.test(call.sql)) return;
      if (i < begins[0]! && calls.slice(i).find((d) => /^(COMMIT|ROLLBACK)$/.test(d.sql))?.sql === "ROLLBACK") return;
      expect(i, call.sql).toBeGreaterThan(begins[0]!);
      expect(i, call.sql).toBeLessThan(commits[0]!);
    });
  });

  it.each(MUTATIONS)("$name: rolls back and prints nothing when the audit row cannot be written", async ({ run }) => {
    const { client, calls } = fakeClient((sql) => {
      if (AUDIT.test(sql)) throw new Error("audit failed");
      return undefined;
    });
    await expect(run(client)).rejects.toThrow("audit failed");
    expect(calls.some((c) => c.sql === "COMMIT")).toBe(false);
    expect(calls.at(-1)!.sql).toBe("ROLLBACK");
    expect(process.stdout.write).not.toHaveBeenCalled();
  });

  it("records a * key's scopes and prefix, never the key", async () => {
    const { client, calls } = fakeClient();
    await createApiKey(client, { tenantRef: "acme-corp", name: "ci" }, MODE);
    const key = String(vi.mocked(process.stdout.write).mock.calls[0]![0]).trim();
    expect(key).toMatch(/^sk_/);
    const [row] = auditRows(calls);
    expect(row!.detail.scopes).toEqual(["*"]);
    expect(JSON.stringify(row)).not.toContain(key);
  });

  it("records nothing when nothing changed", async () => {
    const unchanged = (sql: string) =>
      /tenant_users|tenant_administrators/.test(sql)
        ? { rows: [], rowCount: 0 }
        : /provision_sample_project/.test(sql)
          ? { rows: [{ project_id: null }], rowCount: 1 }
          : undefined;
    const { client, calls } = fakeClient(unchanged);
    await addUserToTenant(client, "acme-corp", "ada@example.com", { admin: true }, MODE);
    await removeUserFromTenant(client, "acme-corp", "ada@example.com", { adminOnly: false, yes: true }, MODE);
    await provisionSample(client, "acme-corp", "ada@example.com", MODE);
    expect(auditRows(calls)).toEqual([]);
  });

  it("api-keys create falls back for an older schema inside the same transaction", async () => {
    const { client, calls } = fakeClient((sql) => {
      if (/INSERT INTO apiome\.api_keys/.test(sql)) {
        if (/scopes/.test(sql)) {
          throw Object.assign(new Error('column "scopes" does not exist'), { code: "42703" });
        }
        return { rows: [{ id: "k1" }], rowCount: 1 };
      }
      return undefined;
    });
    await createApiKey(client, { tenantRef: "acme-corp", name: "ci", scopes: "lint:read" }, MODE);
    const failed = calls.findIndex((c) => /api_keys/.test(c.sql) && /scopes/.test(c.sql));
    expect(calls[failed + 1]!.sql).toMatch(/^ROLLBACK TO SAVEPOINT/);
    expect(calls.at(-1)!.sql).toBe("COMMIT");
    expect(auditRows(calls)[0]!.detail.scopes).toEqual(["*"]); // the key really has full access
  });
});
