/**
 * RDB-11 (#7780) on PostgreSQL: the data-record export is one consistent snapshot, a hard delete
 * says what it takes and wants the slug, and admin commands leave a verifiable audit trail.
 *
 * Needs `APIOME_DB_SCHEMA_TEST_URL`; skipped without it. Works on a scratch database of its own.
 */

import crypto from "node:crypto";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";

import pg from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

import { canonicalJson, type AuditValue } from "../src/audit.js";
import {
  createBackupArtifacts,
  EXPORT_BATCH_ROWS,
  loadDataset,
  resolveScope,
  restoreToSandbox,
} from "../src/backup/engine.js";
import {
  createScratchDatabase,
  runCli,
  runCliJson,
  SCHEMA_TEST_URL,
  withDatabase,
  type ScratchDatabase,
} from "./support/scratch-database.js";

describe.skipIf(!SCHEMA_TEST_URL)("admin CLI on a migrated database (RDB-11)", () => {
  let db: ScratchDatabase;
  let dir: string;

  beforeAll(async () => {
    db = await createScratchDatabase(SCHEMA_TEST_URL, "rdb11");
    dir = await mkdtemp(path.join(tmpdir(), "apiome-rdb11-"));
    await runCliJson(["migrate", "--database-url", db.url]);
    const seeded = await runCli(["seed", "--yes", "--database-url", db.url]);
    expect(seeded.code, seeded.stderr).toBe(0);
  }, 600_000);

  afterAll(async () => {
    await db?.drop();
    if (dir) await rm(dir, { recursive: true, force: true });
  });

  /** Commit `count` records (an event and a snapshot each) under one seeded class of acme-corp. */
  async function addRecords(client: pg.Client, count: number): Promise<void> {
    await client.query("BEGIN");
    await client.query(
      `WITH added AS (
         INSERT INTO apiome.data_record (record_id, class_schema_id, action, record_sequence, data, tenant_id)
         SELECT gen_random_uuid(), cs.id, 'created', 1, jsonb_build_object('n', n, 'text', 'é "q"'), cs.tenant_id
           FROM generate_series(1, $1::int) n,
                (SELECT cs.id, p.tenant_id FROM apiome.class_schema cs
                   JOIN apiome.versions v ON v.id = cs.version_id
                   JOIN apiome.projects p ON p.id = v.project_id
                   JOIN apiome.tenants t ON t.id = p.tenant_id AND t.slug = 'acme-corp'
                  ORDER BY cs.id LIMIT 1) cs
         RETURNING record_id, class_schema_id, data, tenant_id)
       INSERT INTO apiome.data_snapshot (record_id, class_schema_id, data, tenant_id)
       SELECT record_id, class_schema_id, data, tenant_id FROM added`,
      [count],
    );
    await client.query("COMMIT");
  }

  it("a data-record export is one snapshot, whatever commits while it runs", async () => {
    const total = EXPORT_BATCH_ROWS + 3; // more than one cursor batch
    await withDatabase(db.url, (writer) =>
      withDatabase(db.url, async (client) => {
        await addRecords(writer, total);
        const scope = await resolveScope(client, { tenant: "acme-corp" });

        // Another session commits a record as soon as the export has read the event log.
        const query = client.query.bind(client) as (...args: unknown[]) => Promise<unknown>;
        let interfered = false;
        (client as unknown as { query: typeof query }).query = async (...args) => {
          if (!interfered && String(args[0]).includes("apiome.data_snapshot")) {
            interfered = true;
            await addRecords(writer, 1);
          }
          return query(...args);
        };
        const manifest = await createBackupArtifacts(client, { databaseUrl: db.url }, {
          scope,
          id: "tenant-acme",
          dir,
          key: crypto.randomBytes(32),
          createdAt: new Date().toISOString(),
        });
        expect(interfered).toBe(true);
        expect(manifest.tableCounts).toMatchObject({ data_record: total, data_snapshot: total });
        expect(manifest.tableCounts.class_schema).toBeGreaterThan(0);
        expect(manifest.rpoMarker).not.toBeNull();
      }),
    );
  }, 60_000);

  it("the export reads back and replays, by tenant and by project", async () => {
    await withDatabase(db.url, async (client) => {
      const owner = await client.query<{ slug: string }>(
        `SELECT DISTINCT p.slug FROM apiome.data_record dr JOIN apiome.class_schema cs ON cs.id = dr.class_schema_id
           JOIN apiome.versions v ON v.id = cs.version_id JOIN apiome.projects p ON p.id = v.project_id`,
      );
      const slugs = await client.query<{ slug: string }>(
        `SELECT p.slug FROM apiome.projects p JOIN apiome.tenants t ON t.id = p.tenant_id AND t.slug = 'acme-corp'
          WHERE p.slug <> $1 AND p.deleted_at IS NULL LIMIT 1`,
        [owner.rows[0]!.slug],
      );
      const stored = await client.query("SELECT 1 FROM apiome.data_record");
      const expected: [string | undefined, number][] = [
        [undefined, stored.rowCount!],
        [owner.rows[0]!.slug, stored.rowCount!],
        [slugs.rows[0]!.slug, 0], // empty tables are valid JSON too
      ];
      for (const [project, count] of expected) {
        const scope = await resolveScope(client, { tenant: "acme-corp", project });
        const manifest = await createBackupArtifacts(client, { databaseUrl: db.url }, {
          scope,
          id: `export-${project ?? "tenant"}`,
          dir,
          key: null,
          createdAt: new Date().toISOString(),
        });
        const dataset = await loadDataset(dir, manifest, null);
        expect(dataset.events).toHaveLength(count);
        expect(dataset.snapshots).toHaveLength(count);
        const replay = await restoreToSandbox(client, "rdb11_replay", dataset, null);
        expect(replay.recordsRestored).toBe(count);
        const rows = await client.query<{ data: { text: string } }>("SELECT data FROM rdb11_replay.replayed_records");
        expect(rows.rowCount).toBe(count);
        if (count > 0) expect(rows.rows[0]!.data.text).toBe('é "q"');
      }
    });
  }, 60_000);

  it("a failed export leaves no artifact and a usable connection", async () => {
    await withDatabase(db.url, async (client) => {
      const scope = await resolveScope(client, { tenant: "acme-corp" });
      const query = client.query.bind(client) as (...args: unknown[]) => Promise<unknown>;
      (client as unknown as { query: typeof query }).query = async (...args) => {
        if (String(args[0]).includes("apiome.data_snapshot")) throw new Error("connection lost");
        return query(...args);
      };
      await expect(
        createBackupArtifacts(client, { databaseUrl: db.url }, {
          scope,
          id: "broken",
          dir,
          key: null,
          createdAt: new Date().toISOString(),
        }),
      ).rejects.toThrow("connection lost");
      await expect(readFile(path.join(dir, "broken.json"))).rejects.toThrow(/ENOENT/);
      await expect(client.query("CREATE TEMP TABLE writable_again (n int)")).resolves.toBeDefined();
    });
  }, 60_000);

  it("`backup create --tenant` says what is not in the export", async () => {
    const run = await runCli(["backup", "create", "--tenant", "acme-corp", "--out", dir, "--database-url", db.url]);
    expect(run.code, run.stderr).toBe(0);
    expect(run.stderr).toContain("Data-record export created");
    expect(run.stderr).toMatch(/Projects, versions, members, API keys and contracts are not in it/);
  }, 60_000);

  it("admin commands leave rows that link and hash like apiome-rest's", async () => {
    const cli = async (...args: string[]): Promise<void> => {
      const run = await runCli([...args, "--database-url", db.url]);
      expect(run.code, run.stderr).toBe(0);
    };
    await cli("users", "create", "--name", "Zoë", "--email", "zoe@example.com", "--random-password");
    await cli("users", "set-password", "zoe@example.com", "--random-password");
    await cli("tenants", "create", "--name", "Trail", "--slug", "trail", "--sample-creator", "zoe@example.com");
    await cli("api-keys", "create", "--tenant", "trail", "--name", "clé");
    await cli("tenants", "remove-user", "trail", "zoe@example.com", "--admin-only", "--yes");

    type Row = {
      tenant_id: string | null;
      actor_id: string | null;
      actor_label: string;
      action: string;
      target: string;
      detail: Record<string, AuditValue>;
      prev_hash: string | null;
      entry_hash: string;
    };
    const ledger = (where: string): Promise<Row[]> =>
      withDatabase(db.url, async (client) => {
        const res = await client.query<Row>(
          `SELECT tenant_id, actor_id, actor_label, action, target, detail, prev_hash, entry_hash
             FROM apiome.access_audit WHERE ${where} ORDER BY created_at, id`,
        );
        return res.rows;
      });
    const users = await ledger("tenant_id IS NULL");
    const trail = await ledger("tenant_id = (SELECT id FROM apiome.tenants WHERE slug = 'trail')");
    expect(users.map((r) => r.action)).toEqual(["cli.user.created", "cli.user.password_reset"]);
    expect(trail.map((r) => r.action)).toEqual([
      "cli.tenant.created",
      "cli.member.added",
      "cli.tenant.sample_provisioned",
      "cli.api_key.created",
      "cli.member.admin_revoked",
    ]);
    expect(trail[3]!.target).toBe("clé");
    expect(trail[3]!.detail.scopes).toEqual(["*"]);
    for (const chain of [users, trail]) {
      let previous: string | null = null;
      for (const row of chain) {
        expect(row.actor_id).toBeNull();
        expect(row.prev_hash).toBe(previous);
        const payload = [
          previous ?? "", row.tenant_id ?? "", row.actor_label, row.action, row.target, canonicalJson(row.detail),
        ].join("|");
        expect(row.entry_hash).toBe(crypto.createHash("sha256").update(payload).digest("hex"));
        previous = row.entry_hash;
      }
    }
  }, 120_000);

  it("tenants delete --hard lists every table's rows, wants the slug, and leaves an audit row", async () => {
    const created = await runCli(["tenants", "create", "--name", "Gone", "--slug", "gone", "--database-url", db.url]);
    expect(created.code, created.stderr).toBe(0);
    await runCli(["tenants", "add-user", "gone", "ada@example.com", "--admin", "--database-url", db.url]);

    // Only a tenant that is already soft-deleted can be purged (#7782).
    const live = await runCli(["tenants", "delete", "gone", "--hard", "--confirm-slug", "gone", "--database-url", db.url]);
    expect(live.code).not.toBe(0);
    expect(live.stderr).toContain("Tenant gone is not deleted");
    expect((await runCli(["--yes", "tenants", "delete", "gone", "--database-url", db.url])).code).toBe(0);

    const refused = await runCli(["tenants", "delete", "gone", "--hard", "--yes", "--database-url", db.url]);
    expect(refused.code).not.toBe(0);
    expect(refused.stderr).toMatch(/apiome\.tenant_users +1/);
    expect(refused.stderr).toMatch(/apiome\.access_audit +3/);
    expect(refused.stderr).toContain("--confirm-slug gone");
    await withDatabase(db.url, async (client) => {
      // Asking does not begin the purge: the tenant could still be restored.
      expect((await client.query("SELECT 1 FROM apiome.tenant_purges")).rowCount).toBe(0);
    });

    const done = await runCli(["tenants", "delete", "gone", "--hard", "--confirm-slug", "gone", "--database-url", db.url]);
    expect(done.code, done.stderr).toBe(0);
    await withDatabase(db.url, async (client) => {
      expect((await client.query("SELECT 1 FROM apiome.tenants WHERE slug = 'gone'")).rowCount).toBe(0);
      const audit = await client.query<{ detail: { mode: string; rows: Record<string, number> } }>(
        "SELECT detail FROM apiome.access_audit WHERE action = 'cli.tenant.deleted' AND target = 'gone' AND tenant_id IS NULL",
      );
      expect(audit.rows[0]!.detail.mode).toBe("hard");
      expect(audit.rows[0]!.detail.rows["apiome.tenant_users"]).toBe(1);
    });
  }, 120_000);

  it("users delete --hard refuses an account something refers to, and removes one that owns nothing", async () => {
    const owner = await runCli(["--yes", "users", "delete", "ada@example.com", "--hard", "--database-url", db.url]);
    expect(owner.code).not.toBe(0);
    expect(owner.stderr).toMatch(/cannot be hard-deleted.*apiome\.projects \(\d+\)/);
    expect(owner.stderr).toMatch(/apiome\.tenant_administrators \(\d+\)/);

    const created = await runCli([
      "users", "create", "--name", "Nobody", "--email", "nobody@example.com", "--random-password", "--database-url", db.url,
    ]);
    expect(created.code, created.stderr).toBe(0);
    const gone = await runCli(["--yes", "users", "delete", "nobody@example.com", "--hard", "--database-url", db.url]);
    expect(gone.code, gone.stderr).toBe(0);
    await withDatabase(db.url, async (client) => {
      expect((await client.query("SELECT 1 FROM apiome.users WHERE email = 'nobody@example.com'")).rowCount).toBe(0);
    });
  }, 120_000);

  it("the row list reaches tables that hang off the tenant through other tables, and all of them are purged", async () => {
    expect((await runCli(["--yes", "tenants", "delete", "acme-corp", "--database-url", db.url])).code).toBe(0);
    const run = await runCli(["tenants", "delete", "acme-corp", "--hard", "--database-url", db.url]);
    expect(run.code).not.toBe(0);
    const expected = await withDatabase(db.url, async (client) => {
      const res = await client.query<{ versions: string; schemas: string }>(
        `SELECT count(DISTINCT v.id) AS versions, count(cs.id) AS schemas
           FROM apiome.tenants t JOIN apiome.projects p ON p.tenant_id = t.id
           JOIN apiome.versions v ON v.project_id = p.id LEFT JOIN apiome.class_schema cs ON cs.version_id = v.id
          WHERE t.slug = 'acme-corp'`,
      );
      return res.rows[0]!;
    });
    expect(Number(expected.schemas)).toBeGreaterThan(0);
    expect(run.stderr).toMatch(new RegExp(`apiome\\.versions +${expected.versions}\\n`));
    expect(run.stderr).toMatch(new RegExp(`apiome\\.class_schema +${expected.schemas}\\n`));
    expect(run.stderr).toMatch(/apiome\.classes +\d+\n/); // does not cascade from its version

    const done = await runCli(["--json", "tenants", "delete", "acme-corp", "--hard", "--confirm-slug", "acme-corp", "--database-url", db.url]);
    expect(done.code, done.stderr).toBe(0);
    expect(JSON.parse(done.stdout)).toMatchObject({ slug: "acme-corp", deleted: "hard" });
    await withDatabase(db.url, async (client) => {
      const left = await client.query(
        `SELECT (SELECT count(*) FROM apiome.tenants WHERE slug = 'acme-corp')::int AS tenants,
                (SELECT count(*) FROM apiome.tenant_purges WHERE tenant_slug = 'acme-corp' AND completed_at IS NOT NULL)::int AS purges,
                (SELECT count(*) FROM apiome.users WHERE email = 'ada@example.com')::int AS owner`,
      );
      expect(left.rows).toEqual([{ tenants: 0, purges: 1, owner: 1 }]);
    });
  }, 120_000);
});
