import crypto from "node:crypto";
import { mkdtemp, readFile, readdir, rm, truncate, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";

import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { KEY_BYTES } from "../src/backup/crypto.js";
import {
  assertSafeSandboxName,
  drillRecordFileName,
  listBackups,
  loadDataset,
  pgDumpInvocation,
  pruneBackups,
  readBackupDir,
  restoreToSandbox,
  RESTORE_BATCH_ROWS,
  serializeDataset,
  writeBackup,
  writeDrillRecord,
  type DrillResult,
  type LogicalDataset,
  type ResolvedScope,
} from "../src/backup/engine.js";
import { CliError } from "../src/errors.js";

let dir: string;
let offsite: string;

beforeEach(async () => {
  dir = await mkdtemp(path.join(tmpdir(), "apiome-bkp-"));
  offsite = await mkdtemp(path.join(tmpdir(), "apiome-off-"));
});
afterEach(async () => {
  await rm(dir, { recursive: true, force: true });
  await rm(offsite, { recursive: true, force: true });
});

const scope: ResolvedScope = {
  kind: "tenant",
  tenantId: "00000000-0000-0000-0000-000000000001",
  tenantLabel: "acme",
  projectId: null,
  projectLabel: null,
};

function sampleDataset(): LogicalDataset {
  return {
    scope,
    exportedAt: "2026-06-23T09:47:30.000Z",
    classSchemas: [{ id: "cs1" }],
    events: [
      {
        recordId: "r1",
        recordSequence: 1,
        action: "created",
        data: { hello: "world" },
        createdAt: "2026-06-23T09:40:00.000Z",
      },
    ],
    snapshots: [{ record_id: "r1" }],
  };
}

describe("writeBackup + listBackups + loadDataset (encrypted)", () => {
  it("writes an encrypted artifact + manifest, mirrors off-site, and round-trips", async () => {
    const key = crypto.randomBytes(KEY_BYTES);
    const manifest = await writeBackup({
      dir,
      offsiteDir: offsite,
      id: "tenant-acme-20260623T094730Z",
      kind: "tenant",
      tenant: "acme",
      createdAt: "2026-06-23T09:47:30.000Z",
      rpoMarker: "2026-06-23T09:40:00.000Z",
      body: serializeDataset(sampleDataset()),
      key,
      tableCounts: { data_record: 1 },
      extension: ".json",
    });

    expect(manifest.encrypted).toBe(true);
    expect(manifest.artifact).toMatch(/\.json\.enc$/);

    // Both primary and off-site got the artifact + manifest.
    for (const d of [dir, offsite]) {
      const files = await readdir(d);
      expect(files).toContain(manifest.artifact);
      expect(files).toContain("tenant-acme-20260623T094730Z.manifest.json");
    }

    // Artifact is not plaintext on disk.
    const onDisk = await readFile(path.join(dir, manifest.artifact));
    expect(onDisk.includes(Buffer.from("hello"))).toBe(false);

    const [listed] = await listBackups(dir);
    expect(listed?.id).toBe(manifest.id);

    const dataset = await loadDataset(dir, manifest, key);
    expect(dataset.events[0]?.data).toEqual({ hello: "world" });
  });

  it("loadDataset fails on the wrong key", async () => {
    const key = crypto.randomBytes(KEY_BYTES);
    const manifest = await writeBackup({
      dir,
      id: "tenant-acme-x",
      kind: "tenant",
      tenant: "acme",
      createdAt: "2026-06-23T09:47:30.000Z",
      body: serializeDataset(sampleDataset()),
      key,
      extension: ".json",
    });
    await expect(loadDataset(dir, manifest, crypto.randomBytes(KEY_BYTES))).rejects.toThrow(CliError);
  });

  it("loadDataset requires a key for encrypted backups", async () => {
    const manifest = await writeBackup({
      dir,
      id: "tenant-acme-y",
      kind: "tenant",
      tenant: "acme",
      createdAt: "2026-06-23T09:47:30.000Z",
      body: serializeDataset(sampleDataset()),
      key: crypto.randomBytes(KEY_BYTES),
      extension: ".json",
    });
    await expect(loadDataset(dir, manifest, null)).rejects.toThrow(/encrypted/i);
  });

  it("detects integrity tampering via the manifest checksum", async () => {
    const manifest = await writeBackup({
      dir,
      id: "tenant-acme-z",
      kind: "tenant",
      tenant: "acme",
      createdAt: "2026-06-23T09:47:30.000Z",
      body: serializeDataset(sampleDataset()),
      key: null,
      extension: ".json",
    });
    // Corrupt the artifact on disk after the manifest was written.
    await writeBackupRaw(path.join(dir, manifest.artifact), "tampered");
    await expect(loadDataset(dir, manifest, null)).rejects.toThrow(/integrity/i);
  });
});

async function writeBackupRaw(file: string, contents: string): Promise<void> {
  const { writeFile } = await import("node:fs/promises");
  await writeFile(file, contents);
}

describe("writeBackup (unencrypted)", () => {
  it("stores plaintext and round-trips without a key", async () => {
    const manifest = await writeBackup({
      dir,
      id: "plain",
      kind: "tenant",
      tenant: "acme",
      createdAt: "2026-06-23T09:47:30.000Z",
      body: serializeDataset(sampleDataset()),
      key: null,
      extension: ".json",
    });
    expect(manifest.encrypted).toBe(false);
    expect(manifest.artifact).toBe("plain.json");
    const dataset = await loadDataset(dir, manifest, null);
    expect(dataset.events).toHaveLength(1);
  });
});

describe("listBackups", () => {
  it("returns [] for a missing directory", async () => {
    expect(await listBackups(path.join(dir, "does-not-exist"))).toEqual([]);
  });

  it("skips a truncated manifest with a warning instead of failing (#7773)", async () => {
    await mkBackup("good", "tenant", 1);
    const bad = await mkBackup("cut", "tenant", 2);
    // A crash half-way through a manifest write (writes were not atomic before the fix).
    await truncate(path.join(dir, `${bad.id}.manifest.json`), 40);
    await writeFile(path.join(dir, "empty.manifest.json"), "");

    const warnings: string[] = [];
    const listed = await listBackups(dir, (m) => warnings.push(m));
    expect(listed.map((b) => b.id)).toEqual(["good"]);
    expect(warnings).toHaveLength(2);
    expect(warnings[0]).toMatch(/skipping unreadable backup manifest .*cut\.manifest\.json/);

    const { unreadable } = await readBackupDir(dir);
    expect(unreadable.map((u) => u.file)).toEqual(["cut.manifest.json", "empty.manifest.json"]);
  });

  it("ignores partial artifacts and temp manifests", async () => {
    await mkBackup("good", "tenant", 1);
    await writeFile(path.join(dir, "next.dump.enc.partial"), "half");
    await writeFile(path.join(dir, ".next.manifest.json.abc123.tmp"), "{");
    const warnings: string[] = [];
    expect((await listBackups(dir, (m) => warnings.push(m))).map((b) => b.id)).toEqual(["good"]);
    expect(warnings).toEqual([]);
  });
});

const NOW = new Date("2026-06-23T00:00:00Z");

/** Write a small backup of `kind` created `daysAgo` before NOW (in `into`, default the primary dir). */
function mkBackup(id: string, kind: "full" | "tenant", daysAgo: number, into: string = dir) {
  return writeBackup({
    dir: into,
    id,
    kind,
    tenant: kind === "tenant" ? "acme" : null,
    createdAt: new Date(NOW.getTime() - daysAgo * 86400_000).toISOString(),
    body: kind === "full" ? Buffer.from(`archive ${id}`) : serializeDataset(sampleDataset()),
    key: null,
    extension: kind === "full" ? ".dump" : ".json",
  });
}

describe("pruneBackups", () => {
  it("removes artifacts + manifests for expired backups only", async () => {
    await mkBackup("recent", "tenant", 1);
    await mkBackup("old", "tenant", 90);

    const result = await pruneBackups(dir, { keepDays: 30, keepLast: 0 }, NOW);
    expect(result.pruned).toEqual(["old"]);
    expect(result.kept).toBe(1);

    const remaining = await readdir(dir);
    expect(remaining).toContain("recent.json");
    expect(remaining).not.toContain("old.json");
    expect(remaining).not.toContain("old.manifest.json");
  });

  it("keeps the last full when newer tenant backups fill keepLast (#7773)", async () => {
    await mkBackup("full-40d", "full", 40);
    for (let day = 1; day <= 8; day++) await mkBackup(`tenant-${day}d`, "tenant", day);

    // On main, one pool: the full was 9th newest and older than 30 days, so it was deleted.
    const result = await pruneBackups(dir, { keepDays: 30, keepLast: 7 }, NOW);
    expect(result.pruned).toEqual([]);
    expect(await readdir(dir)).toContain("full-40d.dump");
  });

  it("keeps the newest full that verifies even when the policy would delete it", async () => {
    await mkBackup("full-60d", "full", 60);
    await mkBackup("full-50d", "full", 50);
    const newest = await mkBackup("full-40d", "full", 40);
    await writeFile(path.join(dir, newest.artifact), "damaged"); // newest full no longer verifies

    const result = await pruneBackups(dir, { keepDays: 30, keepLast: 0 }, NOW);
    expect(result.protectedFull).toBe("full-50d");
    expect(result.pruned).toEqual(["full-40d", "full-60d"]);
    expect(result.kept).toBe(1);
    expect((await readdir(dir)).sort()).toEqual(["full-50d.dump", "full-50d.manifest.json"]);
  });

  it("does not read artifacts when no full is about to be deleted", async () => {
    const full = await mkBackup("full-1d", "full", 1);
    await writeFile(path.join(dir, full.artifact), "damaged");
    await mkBackup("tenant-90d", "tenant", 90);
    const result = await pruneBackups(dir, { keepDays: 30, keepLast: 0 }, NOW);
    expect(result.pruned).toEqual(["tenant-90d"]);
    expect(result.protectedFull).toBeNull();
  });

  it("prunes around an unreadable manifest and leaves its files alone", async () => {
    await mkBackup("old", "tenant", 90);
    await mkBackup("cut", "tenant", 95);
    await truncate(path.join(dir, "cut.manifest.json"), 10);
    const warnings: string[] = [];
    const result = await pruneBackups(dir, { keepDays: 30, keepLast: 0 }, NOW, (m) => warnings.push(m));
    expect(result.pruned).toEqual(["old"]);
    expect(warnings).toHaveLength(1);
    expect((await readdir(dir)).sort()).toEqual(["cut.json", "cut.manifest.json"]);
  });

  it("prunes an off-site directory under its own policy", async () => {
    await writeBackup({
      dir,
      offsiteDir: offsite,
      id: "full-60d",
      kind: "full",
      createdAt: new Date(NOW.getTime() - 60 * 86400_000).toISOString(),
      body: Buffer.from("archive"),
      key: null,
      extension: ".dump",
    });
    await mkBackup("full-1d", "full", 1);
    await mkBackup("full-1d", "full", 1, offsite);

    // Primary: 30 days. Off-site: 90 days, so the 60-day copy survives there.
    expect((await pruneBackups(dir, { keepDays: 30, keepLast: 0 }, NOW)).pruned).toEqual(["full-60d"]);
    expect((await pruneBackups(offsite, { keepDays: 90, keepLast: 0 }, NOW)).pruned).toEqual([]);
    expect(await readdir(offsite)).toContain("full-60d.dump");
    expect((await pruneBackups(offsite, { keepDays: 45, keepLast: 0 }, NOW)).pruned).toEqual(["full-60d"]);
  });
});

describe("writeBackup is atomic (#7773)", () => {
  it("mirrors off-site and writes no partial or temp files", async () => {
    await mkBackup("a", "full", 1);
    const m = await writeBackup({
      dir,
      offsiteDir: offsite,
      id: "b",
      kind: "full",
      createdAt: NOW.toISOString(),
      body: Buffer.from("archive b"),
      key: crypto.randomBytes(KEY_BYTES),
      extension: ".dump",
    });
    expect((await readdir(offsite)).sort()).toEqual(["b.dump.enc", "b.manifest.json"]);
    expect((await readFile(path.join(offsite, m.artifact))).equals(await readFile(path.join(dir, m.artifact)))).toBe(true);
    expect((await readdir(dir)).filter((n) => n.endsWith(".partial") || n.endsWith(".tmp"))).toEqual([]);
  });
});

describe("restoreToSandbox batches its inserts (#7773)", () => {
  it("sends one INSERT per batch of records, not one per record", async () => {
    const total = RESTORE_BATCH_ROWS * 2 + 5;
    const dataset: LogicalDataset = {
      ...sampleDataset(),
      events: Array.from({ length: total }, (_, i) => ({
        recordId: `00000000-0000-0000-0000-${String(i).padStart(12, "0")}`,
        recordSequence: 1,
        action: "created" as const,
        data: { n: i },
        createdAt: "2026-06-23T09:40:00.000Z",
      })),
    };
    const inserts: unknown[][] = [];
    const client = {
      query: async (text: string, params?: unknown[]) => {
        if (/^INSERT INTO/.test(text.trim())) inserts.push(params as unknown[]);
        return { rows: [] };
      },
    } as unknown as Parameters<typeof restoreToSandbox>[0];

    const result = await restoreToSandbox(client, "dr_sandbox", dataset, null);
    expect(result.recordsRestored).toBe(total);
    expect(inserts).toHaveLength(3); // on main: one round trip per record (2005)
    expect(inserts.map((p) => (p[0] as unknown[]).length)).toEqual([RESTORE_BATCH_ROWS, RESTORE_BATCH_ROWS, 5]);
    // Every column array lines up with the ids, and the JSON travels as text.
    const last = inserts[2] as [string[], string[], number[], unknown[]];
    expect(last.map((column) => column.length)).toEqual([5, 5, 5, 5]);
    expect(JSON.parse(last[1][4] as string)).toEqual({ n: total - 1 });
  });
});

describe("assertSafeSandboxName", () => {
  it("accepts safe lowercase identifiers", () => {
    expect(() => assertSafeSandboxName("dr_drill_1")).not.toThrow();
  });
  it("rejects injection-prone or live-schema names", () => {
    expect(() => assertSafeSandboxName("apiome")).toThrow(CliError);
    expect(() => assertSafeSandboxName("public")).toThrow(CliError);
    expect(() => assertSafeSandboxName("DROP TABLE")).toThrow(CliError);
    expect(() => assertSafeSandboxName('a"b')).toThrow(CliError);
    expect(() => assertSafeSandboxName("1leading")).toThrow(CliError);
  });
});

describe("pgDumpInvocation", () => {
  it("uses a connection string when provided", () => {
    const { args } = pgDumpInvocation({ databaseUrl: "postgresql://u:p@h:5/db" });
    expect(args).toContain("--format=custom");
    expect(args).toContain("--dbname=postgresql://u:p@h:5/db");
  });

  it("builds discrete flags and passes the password via PGPASSWORD env", () => {
    // Discrete flags only apply when no connection URL is set (see apiome-db README).
    // Self-hosted CI runners often export DATABASE_URL; isolate so this path is exercised.
    const savedUrl = process.env.DATABASE_URL;
    const savedApiomeUrl = process.env.APIOME_DB_URL;
    delete process.env.DATABASE_URL;
    delete process.env.APIOME_DB_URL;
    try {
      const { args, env } = pgDumpInvocation({
        host: "db.example",
        port: "5433",
        user: "ops",
        password: "secret",
        database: "apiome",
      });
      expect(args).toContain("--host=db.example");
      expect(args).toContain("--port=5433");
      expect(args).toContain("--username=ops");
      expect(args).toContain("--dbname=apiome");
      expect(env.PGPASSWORD).toBe("secret");
      // Password is never placed in the visible argv.
      expect(args.join(" ")).not.toContain("secret");
    } finally {
      if (savedUrl === undefined) delete process.env.DATABASE_URL;
      else process.env.DATABASE_URL = savedUrl;
      if (savedApiomeUrl === undefined) delete process.env.APIOME_DB_URL;
      else process.env.APIOME_DB_URL = savedApiomeUrl;
    }
  });
});

describe("duration and drill record (#8176)", () => {
  it("a backup's manifest records how long it took", async () => {
    const manifest = await writeBackup({
      dir,
      id: "timed",
      kind: "tenant",
      tenant: "acme",
      createdAt: new Date(Date.now() - 5000).toISOString(),
      body: serializeDataset(sampleDataset()),
      key: null,
      extension: ".json",
    });
    expect(manifest.durationSeconds).toBeGreaterThanOrEqual(4);
    expect(manifest.durationSeconds).toBeLessThan(60);
  });

  it("a drill leaves a record next to the manifest, and listBackups still reads only manifests", async () => {
    const drill = { backupId: "b1", kind: "full", summary: { result: "pass" } } as unknown as DrillResult;
    await writeDrillRecord(dir, drill, new Date("2026-12-30T10:00:00.000Z"));
    const record = JSON.parse(await readFile(path.join(dir, drillRecordFileName("b1")), "utf8"));
    expect(record).toEqual({
      backupId: "b1",
      kind: "full",
      practisedAt: "2026-12-30T10:00:00.000Z",
      result: "pass",
    });
    expect(await listBackups(dir)).toEqual([]);
  });
});
