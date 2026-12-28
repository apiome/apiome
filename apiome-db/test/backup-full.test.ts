/**
 * RDB-3 (#7772): encrypted full backups can be decrypted, are restore-tested by the drill, and the
 * drill can fail.
 *
 * Before the fix: no command decrypted a `full-….dump.enc`; `backup drill` refused full backups;
 * the drill's RTO was taken from a `now` captured before it ran (always 0s), and it "verified" by
 * counting the rows it had just inserted. These tests pin the new behavior with fakes for
 * PostgreSQL and `pg_restore`; the nightly `apiome-db-backup-drill.yml` workflow runs the real thing.
 */

import crypto from "node:crypto";
import { chmod, mkdir, mkdtemp, readFile, readdir, rm, stat, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { Readable } from "node:stream";

import { afterEach, beforeEach, describe, expect, it } from "vitest";

import {
  ARTIFACT_HEADER_BYTES,
  KEY_BYTES,
  FRAME_BYTES,
  createArtifactDecipher,
  encryptArtifact,
} from "../src/backup/crypto.js";
import {
  pgDumpInvocation,
  runDrill,
  serializeDataset,
  writeBackup,
  type LogicalDataset,
} from "../src/backup/engine.js";
import {
  assertSafeScratchDatabase,
  captureFullBackup,
  connectionForDatabase,
  decryptBackupToFile,
  defaultScratchDatabase,
  openPgDump,
  pgRestoreInvocation,
  runFullDrill,
  type FullDrillDeps,
  type Queryable,
} from "../src/backup/full.js";
import {
  buildManifest,
  parseManifest,
  serializeManifest,
  sha256,
  type BackupManifest,
} from "../src/backup/manifest.js";
import {
  compareSchemaHistory,
  compareTableCounts,
  summarizeSchemaHistory,
} from "../src/backup/verify.js";
import { CliError } from "../src/errors.js";

let dir: string;

beforeEach(async () => {
  dir = await mkdtemp(path.join(tmpdir(), "apiome-full-"));
});
afterEach(async () => {
  await rm(dir, { recursive: true, force: true });
});

/** A clock that advances `stepMs` every time it is read. */
function steppingClock(start: string, stepMs: number): () => Date {
  let t = Date.parse(start);
  return () => {
    const d = new Date(t);
    t += stepMs;
    return d;
  };
}

/** Read a stream to a buffer. */
async function drain(stream: Readable): Promise<Buffer> {
  const chunks: Buffer[] = [];
  for await (const chunk of stream) chunks.push(Buffer.from(chunk as Buffer));
  return Buffer.concat(chunks);
}

const HISTORY = summarizeSchemaHistory([
  { installedRank: 1, version: "1", checksum: 11, success: true },
  { installedRank: 2, version: "2", checksum: 22, success: true },
]);
const COUNTS = { "apiome.projects": 3, "public.flyway_schema_history": 2 };

/** Write a full backup (a fake archive body) with counts + history in its manifest. */
async function writeFullBackup(
  key: Buffer | null,
  extra: { tableCounts?: Record<string, number>; schemaHistory?: typeof HISTORY | null } = {},
): Promise<{ manifest: BackupManifest; body: Buffer }> {
  const body = crypto.randomBytes(200_000); // larger than one stream chunk
  const manifest = await writeBackup({
    dir,
    id: "full-20261205T020000Z",
    kind: "full",
    createdAt: "2026-12-05T02:00:00.000Z",
    rpoMarker: "2026-12-05T02:00:00.000Z",
    body,
    key,
    tableCounts: "tableCounts" in extra ? extra.tableCounts : COUNTS,
    schemaHistory: "schemaHistory" in extra ? extra.schemaHistory : HISTORY,
    extension: ".dump",
  });
  return { manifest, body };
}

// ─────────────────────────────── crypto ───────────────────────────────

describe("createArtifactDecipher", () => {
  it("decrypts encryptArtifact (format 1) output as a stream", async () => {
    const key = crypto.randomBytes(KEY_BYTES);
    const plaintext = crypto.randomBytes(5000);
    const artifact = encryptArtifact(plaintext, key);
    const decipher = createArtifactDecipher(artifact.subarray(0, ARTIFACT_HEADER_BYTES), key);
    decipher.end(artifact.subarray(ARTIFACT_HEADER_BYTES));
    expect((await drain(decipher)).equals(plaintext)).toBe(true);
  });

  it("rejects a buffer that is not an apiome artifact", () => {
    expect(() =>
      createArtifactDecipher(Buffer.alloc(ARTIFACT_HEADER_BYTES), crypto.randomBytes(KEY_BYTES)),
    ).toThrow(CliError);
  });
});

// ─────────────────────────────── pg_dump ──────────────────────────────

/** Put a fake `pg_dump` shell script first on PATH for the duration of `fn`. */
async function withFakePgDump<T>(script: string, fn: () => Promise<T>): Promise<T> {
  const bin = path.join(dir, "bin");
  await mkdir(bin, { recursive: true });
  await writeFile(path.join(bin, "pg_dump"), `#!/bin/sh\n${script}\n`);
  await chmod(path.join(bin, "pg_dump"), 0o755);
  const before = process.env.PATH;
  process.env.PATH = `${bin}:${before ?? ""}`;
  try {
    return await fn();
  } finally {
    process.env.PATH = before;
  }
}

describe("openPgDump (#7773)", () => {
  it("streams a dump far larger than a pipe buffer without holding it", async () => {
    // 8 MiB of output: the dump arrives in many chunks, none of them the whole dump.
    const total = 8 * 1024 * 1024;
    await withFakePgDump(`head -c ${total} /dev/zero`, async () => {
      const dump = openPgDump({ databaseUrl: "postgresql://u:p@h:5/db" });
      let bytes = 0;
      let largest = 0;
      for await (const chunk of dump.stream) {
        bytes += (chunk as Buffer).length;
        largest = Math.max(largest, (chunk as Buffer).length);
      }
      await dump.done();
      expect(bytes).toBe(total);
      expect(largest).toBeLessThan(total / 4);
    });
  });

  it("reports a pg_dump that printed part of a dump and then failed", async () => {
    await withFakePgDump(`printf 'half'; echo 'connection lost' >&2; exit 1`, async () => {
      const dump = openPgDump({ databaseUrl: "postgresql://u:p@h:5/db" });
      expect((await drain(dump.stream)).toString()).toBe("half"); // the stream itself ends normally
      await expect(dump.done()).rejects.toThrow(/pg_dump failed: connection lost/);
    });
  });

  it("lets a pg_dump that exits a moment after closing its output finish", async () => {
    // stdout is closed first, the exit code comes later (a slow wrapper such as `docker exec`).
    await withFakePgDump(`printf 'dump'; exec 1>&-; sleep 0.3; exit 0`, async () => {
      const dump = openPgDump({ databaseUrl: "postgresql://u:p@h:5/db" });
      expect((await drain(dump.stream)).toString()).toBe("dump");
      await expect(dump.done()).resolves.toBeUndefined();
    });
  });

  it("stops pg_dump when the reader gives up early", async () => {
    await withFakePgDump(`printf 'start'; exec sleep 30`, async () => {
      const dump = openPgDump({ databaseUrl: "postgresql://u:p@h:5/db" });
      await new Promise((resolve) => dump.stream.once("data", resolve));
      dump.stream.destroy();
      await expect(dump.done()).rejects.toThrow(/pg_dump failed \(killed by SIGTERM\)/);
    });
  });

  it("says so when pg_dump is not installed", async () => {
    const before = process.env.PATH;
    process.env.PATH = path.join(dir, "empty-bin");
    try {
      const dump = openPgDump({ databaseUrl: "postgresql://u:p@h:5/db" });
      await drain(dump.stream);
      await expect(dump.done()).rejects.toThrow(/pg_dump was not found on PATH/);
    } finally {
      process.env.PATH = before;
    }
  });
});

// ─────────────────────── backups in the older format ───────────────────

describe("backups written before the streamed format (#7773)", () => {
  it("still decrypt to the exact archive", async () => {
    const key = crypto.randomBytes(KEY_BYTES);
    const body = crypto.randomBytes(150_000);
    const artifact = encryptArtifact(body, key); // format 1: one GCM stream, tag in the header
    const manifest = buildManifest({
      id: "full-20261101T020000Z",
      kind: "full",
      createdAt: "2026-11-01T02:00:00.000Z",
      artifact: "full-20261101T020000Z.dump.enc",
      sizeBytes: artifact.length,
      sha256: sha256(artifact),
      encrypted: true,
    });
    await writeFile(path.join(dir, manifest.artifact), artifact);
    const dest = path.join(dir, "old.dump");

    await decryptBackupToFile(dir, manifest, key, dest);
    expect((await readFile(dest)).equals(body)).toBe(true);
    await expect(
      decryptBackupToFile(dir, manifest, crypto.randomBytes(KEY_BYTES), path.join(dir, "bad.dump")),
    ).rejects.toThrow(/decryption failed/i);
  });
});

describe("a full backup larger than one frame", () => {
  it("is written in the chunked format and decrypts to the same bytes", async () => {
    const key = crypto.randomBytes(KEY_BYTES);
    const body = crypto.randomBytes(2 * FRAME_BYTES + 12_345);
    const manifest = await writeBackup({
      dir,
      id: "full-20261206T020000Z",
      kind: "full",
      createdAt: "2026-12-06T02:00:00.000Z",
      body: Readable.from([body.subarray(0, 700_000), body.subarray(700_000)]),
      key,
      extension: ".dump",
    });
    const onDisk = await readFile(path.join(dir, manifest.artifact));
    expect(onDisk[8]).toBe(2); // format version byte
    expect(manifest.sizeBytes).toBe(onDisk.length);
    expect(manifest.sha256).toBe(sha256(onDisk));

    const dest = path.join(dir, "big.dump");
    await decryptBackupToFile(dir, manifest, key, dest);
    expect((await readFile(dest)).equals(body)).toBe(true);
  });
});

// ─────────────────────────────── decrypt ──────────────────────────────

describe("decryptBackupToFile", () => {
  it("writes the exact pg_dump archive with mode 0600 and leaves no temp file", async () => {
    const key = crypto.randomBytes(KEY_BYTES);
    const { manifest, body } = await writeFullBackup(key);
    const dest = path.join(dir, "restore.dump");

    const result = await decryptBackupToFile(dir, manifest, key, dest);

    expect(result).toMatchObject({ path: dest, bytes: body.length, decrypted: true });
    expect((await readFile(dest)).equals(body)).toBe(true);
    expect((await stat(dest)).mode & 0o777).toBe(0o600);
    expect((await readdir(dir)).filter((n) => n.endsWith(".tmp"))).toEqual([]);
  });

  it("fails on the wrong key and writes nothing", async () => {
    const { manifest } = await writeFullBackup(crypto.randomBytes(KEY_BYTES));
    const dest = path.join(dir, "restore.dump");

    await expect(
      decryptBackupToFile(dir, manifest, crypto.randomBytes(KEY_BYTES), dest),
    ).rejects.toThrow(/decryption failed/);
    await expect(stat(dest)).rejects.toThrow();
    expect((await readdir(dir)).filter((n) => n.endsWith(".tmp"))).toEqual([]);
  });

  it("checks the SHA-256 before decrypting", async () => {
    const key = crypto.randomBytes(KEY_BYTES);
    const { manifest } = await writeFullBackup(key);
    const artifactPath = path.join(dir, manifest.artifact);
    const bytes = await readFile(artifactPath);
    bytes[bytes.length - 1] ^= 0xff;
    await writeFile(artifactPath, bytes);

    await expect(
      decryptBackupToFile(dir, manifest, key, path.join(dir, "restore.dump")),
    ).rejects.toThrow(/SHA-256/);
  });

  it("requires a key for an encrypted backup", async () => {
    const { manifest } = await writeFullBackup(crypto.randomBytes(KEY_BYTES));
    await expect(
      decryptBackupToFile(dir, manifest, null, path.join(dir, "restore.dump")),
    ).rejects.toThrow(/encryption key is required/);
  });

  it("refuses to overwrite an existing file", async () => {
    const key = crypto.randomBytes(KEY_BYTES);
    const { manifest } = await writeFullBackup(key);
    const dest = path.join(dir, "existing.dump");
    await writeFile(dest, "keep me");

    await expect(decryptBackupToFile(dir, manifest, key, dest)).rejects.toThrow(/overwrite/);
    expect(await readFile(dest, "utf8")).toBe("keep me");
  });

  it("copies an unencrypted backup after its checksum", async () => {
    const { manifest, body } = await writeFullBackup(null);
    const dest = path.join(dir, "plain.dump");
    const result = await decryptBackupToFile(dir, manifest, null, dest);
    expect(result.decrypted).toBe(false);
    expect((await readFile(dest)).equals(body)).toBe(true);
  });
});

// ─────────────────────────────── verify ───────────────────────────────

describe("compareTableCounts", () => {
  it("passes when every table matches", () => {
    const checks = compareTableCounts(COUNTS, { ...COUNTS });
    expect(checks).toHaveLength(1);
    expect(checks[0]).toMatchObject({ name: "table counts", ok: true });
  });

  it("names each table that differs, is missing, or was never recorded", () => {
    const checks = compareTableCounts(COUNTS, {
      "apiome.projects": 2,
      "apiome.extra": 1,
    });
    expect(checks[0]?.ok).toBe(false);
    expect(checks.slice(1)).toEqual([
      { name: "table apiome.extra", expected: "absent", actual: 1, ok: false },
      { name: "table apiome.projects", expected: 3, actual: 2, ok: false },
      { name: "table public.flyway_schema_history", expected: 2, actual: "missing", ok: false },
    ]);
  });

  it("fails when the manifest recorded no counts", () => {
    const checks = compareTableCounts({}, COUNTS);
    expect(checks).toEqual([expect.objectContaining({ name: "table counts", ok: false })]);
  });
});

describe("summarizeSchemaHistory / compareSchemaHistory", () => {
  it("reports the newest successful version regardless of input order", () => {
    const summary = summarizeSchemaHistory([
      { installedRank: 3, version: "3", checksum: 33, success: false },
      { installedRank: 1, version: "1", checksum: 11, success: true },
      { installedRank: 2, version: "2", checksum: 22, success: true },
    ]);
    expect(summary).toMatchObject({ rows: 3, latestVersion: "2" });
  });

  it("fails when a checksum differs", () => {
    const other = summarizeSchemaHistory([
      { installedRank: 1, version: "1", checksum: 11, success: true },
      { installedRank: 2, version: "2", checksum: 99, success: true },
    ]);
    expect(compareSchemaHistory(HISTORY, HISTORY).ok).toBe(true);
    expect(compareSchemaHistory(HISTORY, other).ok).toBe(false);
  });

  it("fails when the manifest has no history", () => {
    expect(compareSchemaHistory(null, HISTORY).ok).toBe(false);
  });
});

describe("manifest schemaHistory", () => {
  it("round-trips, and reads as null in older manifests", async () => {
    const { manifest } = await writeFullBackup(null);
    expect(parseManifest(serializeManifest(manifest)).schemaHistory).toEqual(HISTORY);
    const { schemaHistory: _drop, ...older } = manifest;
    expect(parseManifest(JSON.stringify(older)).schemaHistory).toBeNull();
  });
});

// ─────────────────────────────── capture ──────────────────────────────

/** A fake connection answering the catalog / count / history queries a capture or drill runs. */
function fakeDatabase(
  counts: Record<string, number>,
  history: { installed_rank: number; version: string; checksum: number; success: boolean }[],
  opts: { currentDatabase?: string; failCreate?: boolean } = {},
): Queryable & { sql: string[] } {
  const sql: string[] = [];
  const query = async (text: string) => {
    sql.push(text.trim().replace(/\s+/g, " "));
    if (/pg_export_snapshot/.test(text)) return { rows: [{ snapshot: "00000003-0000001B-1" }] };
    if (/current_database\(\)/.test(text)) return { rows: [{ name: opts.currentDatabase ?? "apiome" }] };
    if (/^CREATE DATABASE/.test(text) && opts.failCreate) throw new Error('database "x" already exists');
    if (/FROM pg_class c/.test(text)) {
      return {
        rows: Object.keys(counts).map((k) => {
          const [schema, name] = k.split(".");
          return { schema, name };
        }),
      };
    }
    const count = /^SELECT count\(\*\)::text AS count FROM "([^"]+)"\."([^"]+)"/.exec(text);
    if (count) return { rows: [{ count: String(counts[`${count[1]}.${count[2]}`]) }] };
    if (/to_regclass/.test(text)) return { rows: [{ reg: "flyway_schema_history" }] };
    if (/FROM "public"\."flyway_schema_history"/.test(text)) return { rows: history };
    return { rows: [] };
  };
  return { query: query as unknown as Queryable["query"], sql };
}

const HISTORY_ROWS = [
  { installed_rank: 1, version: "1", checksum: 11, success: true },
  { installed_rank: 2, version: "2", checksum: 22, success: true },
];

describe("captureFullBackup", () => {
  it("dumps from the same exported snapshot it counts in", async () => {
    const db = fakeDatabase(COUNTS, HISTORY_ROWS);
    const snapshots: string[] = [];
    let sunkWhileOpen = false;
    const capture = await captureFullBackup(
      db,
      {},
      async (dump) => {
        sunkWhileOpen = db.sql.at(-1) !== "COMMIT"; // written inside the snapshot transaction
        const body = await drain(dump.stream);
        await dump.done();
        return body.toString("utf8");
      },
      (_conn, format, snapshot) => {
        expect(format).toBe("custom");
        snapshots.push(String(snapshot));
        return { stream: Readable.from([Buffer.from("archive")]), done: async () => undefined };
      },
    );

    expect(sunkWhileOpen).toBe(true);
    expect(capture.written).toBe("archive");
    expect(db.sql[0]).toBe("BEGIN ISOLATION LEVEL REPEATABLE READ, READ ONLY");
    expect(db.sql.at(-1)).toBe("COMMIT");
    expect(snapshots).toEqual(["00000003-0000001B-1"]);
    expect(capture.tableCounts).toEqual(COUNTS);
    expect(capture.schemaHistory).toEqual(HISTORY);
  });

  it("rolls back when pg_dump fails", async () => {
    const db = fakeDatabase(COUNTS, HISTORY_ROWS);
    await expect(
      captureFullBackup(
        db,
        {},
        async (dump) => {
          await drain(dump.stream);
          await dump.done();
        },
        () => ({
          stream: Readable.from([Buffer.from("half a dump")]),
          done: async () => {
            throw new CliError("pg_dump failed.");
          },
        }),
      ),
    ).rejects.toThrow(/pg_dump failed/);
    expect(db.sql.at(-1)).toBe("ROLLBACK");
  });
});

// ──────────────────────────── invocations ─────────────────────────────

describe("pg_dump / pg_restore invocations", () => {
  it("keeps owners and grants in a full (custom) archive and passes the snapshot", () => {
    const { args } = pgDumpInvocation({ databaseUrl: "postgresql://u:p@h:5/db" }, "custom", "snap-1");
    expect(args).not.toContain("--no-owner");
    expect(args).not.toContain("--no-privileges");
    expect(args).toContain("--snapshot=snap-1");
  });

  it("strips owners and grants from a plain-format dump", () => {
    const { args } = pgDumpInvocation({ databaseUrl: "postgresql://u:p@h:5/db" }, "plain");
    expect(args).toEqual(expect.arrayContaining(["--no-owner", "--no-privileges"]));
  });

  it("restores from stdin into the scratch database, stopping at the first error", () => {
    const conn = connectionForDatabase({ databaseUrl: "postgresql://u:p@h:5/apiome" }, "dr_drill_x");
    expect(conn.databaseUrl).toBe("postgresql://u:p@h:5/dr_drill_x");
    expect(pgRestoreInvocation(conn).args).toEqual([
      "--no-owner",
      "--no-privileges",
      "--exit-on-error",
      "--dbname=postgresql://u:p@h:5/dr_drill_x",
    ]);
  });

  it("points discrete connection flags at the scratch database, ignoring a URL in env", () => {
    const saved = process.env.APIOME_DB_URL;
    delete process.env.APIOME_DB_URL;
    const savedDb = process.env.DATABASE_URL;
    delete process.env.DATABASE_URL;
    try {
      const conn = connectionForDatabase({ host: "db", port: "5433", user: "ops", database: "apiome" }, "dr_x");
      process.env.APIOME_DB_URL = "postgresql://elsewhere/live";
      const { args } = pgRestoreInvocation(conn);
      expect(args).toContain("--dbname=dr_x");
      expect(args).toContain("--host=db");
    } finally {
      if (saved === undefined) delete process.env.APIOME_DB_URL;
      else process.env.APIOME_DB_URL = saved;
      if (savedDb !== undefined) process.env.DATABASE_URL = savedDb;
    }
  });

  it("validates scratch database names", () => {
    expect(() => assertSafeScratchDatabase("dr_drill_full_1")).not.toThrow();
    for (const bad of ["apiome", "postgres", "template1", 'x"; DROP', "Upper"]) {
      expect(() => assertSafeScratchDatabase(bad)).toThrow(CliError);
    }
    expect(defaultScratchDatabase("full-20261205T020000Z")).toBe("dr_drill_full_20261205t020000z");
  });
});

// ──────────────────────────────── drills ──────────────────────────────

/** Fake full-drill I/O: capture the archive pg_restore receives, answer the scratch queries. */
function fakeFullDeps(
  counts: Record<string, number>,
  history = HISTORY_ROWS,
  restoreError?: Error,
): FullDrillDeps & { restored: Buffer[] } {
  const restored: Buffer[] = [];
  return {
    restored,
    restore: async (archive) => {
      restored.push(await drain(archive));
      if (restoreError) throw restoreError;
    },
    withConnection: async (_conn, fn) => fn(fakeDatabase(counts, history)),
  };
}

describe("runFullDrill", () => {
  it("restores the decrypted archive, verifies it against the manifest, and drops the scratch database", async () => {
    const key = crypto.randomBytes(KEY_BYTES);
    const { manifest, body } = await writeFullBackup(key);
    const live = fakeDatabase({}, []);
    const deps = fakeFullDeps(COUNTS);

    const outcome = await runFullDrill(
      live,
      {
        dir,
        manifest,
        key,
        conn: { databaseUrl: "postgresql://u:p@h:5/apiome" },
        scratchDatabase: "dr_drill_test",
        clock: steppingClock("2026-12-05T03:00:00Z", 5 * 60_000),
      },
      deps,
    );

    expect(deps.restored[0]?.equals(body)).toBe(true);
    expect(outcome.checks.every((c) => c.ok)).toBe(true);
    expect(outcome.summary).toMatchObject({ verified: true, result: "pass", rtoSeconds: 300 });
    expect(outcome.rowsRestored).toBe(5);
    expect(live.sql).toContain('CREATE DATABASE "dr_drill_test"');
    expect(live.sql.at(-1)).toBe('DROP DATABASE IF EXISTS "dr_drill_test" WITH (FORCE)');
  });

  it("fails when a restored table's row count differs from the manifest", async () => {
    const key = crypto.randomBytes(KEY_BYTES);
    const { manifest } = await writeFullBackup(key);
    const outcome = await runFullDrill(
      fakeDatabase({}, []),
      { dir, manifest, key, conn: {}, scratchDatabase: "dr_drill_test" },
      fakeFullDeps({ ...COUNTS, "apiome.projects": 1 }),
    );
    expect(outcome.summary.result).toBe("fail");
    expect(outcome.checks).toContainEqual({
      name: "table apiome.projects",
      expected: 3,
      actual: 1,
      ok: false,
    });
  });

  it("fails, naming the key version, when a key the restored rows need is missing (#8109)", async () => {
    const key = crypto.randomBytes(KEY_BYTES);
    const { manifest } = await writeFullBackup(key);
    const deps = fakeFullDeps(COUNTS);
    const base = fakeDatabase(COUNTS, HISTORY_ROWS);
    const query = async (text: string) => {
      if (/information_schema\.columns/.test(text)) return { rows: [{ name: "pact_secret.secret_ciphertext" }] };
      if (/"pact_secret"/.test(text)) return { rows: [{ version: "3", count: "4" }] };
      return base.query(text);
    };
    deps.withConnection = async (_conn, fn) => fn({ query } as unknown as Queryable);

    const live = fakeDatabase({}, []);
    const outcome = await runFullDrill(
      live,
      { dir, manifest, key, conn: {}, scratchDatabase: "dr_drill_test", env: {} },
      deps,
    );
    expect(outcome.summary.result).toBe("fail");
    expect(outcome.checks.filter((c) => !c.ok)).toEqual([
      { name: "encryption keys", expected: "1 needed", actual: "0 held", ok: false },
      {
        name: "encryption key APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS version 3",
        expected: "opens 4 stored value(s)",
        actual: "missing from the settings",
        ok: false,
      },
    ]);
    expect(live.sql.at(-1)).toMatch(/^DROP DATABASE IF EXISTS "dr_drill_test"/);
  });

  it("fails when the restored migration history differs", async () => {
    const key = crypto.randomBytes(KEY_BYTES);
    const { manifest } = await writeFullBackup(key);
    const outcome = await runFullDrill(
      fakeDatabase({}, []),
      { dir, manifest, key, conn: {}, scratchDatabase: "dr_drill_test" },
      fakeFullDeps(COUNTS, [HISTORY_ROWS[0]!]),
    );
    expect(outcome.summary.result).toBe("fail");
    expect(outcome.checks[0]).toMatchObject({ name: "schema history", ok: false });
  });

  it("fails a full backup taken before counts were recorded", async () => {
    const { manifest } = await writeFullBackup(null, { tableCounts: undefined, schemaHistory: null });
    const outcome = await runFullDrill(
      fakeDatabase({}, []),
      { dir, manifest, key: null, conn: {}, scratchDatabase: "dr_drill_test" },
      fakeFullDeps(COUNTS),
    );
    expect(outcome.summary.result).toBe("fail");
  });

  it("grades a failed pg_restore as fail and still drops the scratch database", async () => {
    const { manifest } = await writeFullBackup(null);
    const live = fakeDatabase({}, []);
    const outcome = await runFullDrill(
      live,
      { dir, manifest, key: null, conn: {}, scratchDatabase: "dr_drill_test" },
      fakeFullDeps(COUNTS, HISTORY_ROWS, new CliError("pg_restore failed (exit 1): boom")),
    );
    expect(outcome.summary.result).toBe("fail");
    expect(outcome.checks).toEqual([
      expect.objectContaining({ name: "restore", ok: false, actual: expect.stringMatching(/boom/) }),
    ]);
    expect(live.sql.at(-1)).toMatch(/^DROP DATABASE IF EXISTS "dr_drill_test"/);
  });

  it("rejects a wrong key before creating anything", async () => {
    const { manifest } = await writeFullBackup(crypto.randomBytes(KEY_BYTES));
    const live = fakeDatabase({}, []);
    const deps = fakeFullDeps(COUNTS);
    await expect(
      runFullDrill(
        live,
        { dir, manifest, key: crypto.randomBytes(KEY_BYTES), conn: {}, scratchDatabase: "dr_drill_test" },
        deps,
      ),
    ).rejects.toThrow(/decryption failed/);
    expect(live.sql.some((s) => s.startsWith("CREATE DATABASE"))).toBe(false);
    expect(deps.restored).toEqual([]);
  });

  it("never drops a database it could not create", async () => {
    const { manifest } = await writeFullBackup(null);
    const live = fakeDatabase({}, [], { failCreate: true });
    await expect(
      runFullDrill(live, { dir, manifest, key: null, conn: {}, scratchDatabase: "dr_drill_test" }, fakeFullDeps(COUNTS)),
    ).rejects.toThrow(/Could not create scratch database/);
    expect(live.sql.some((s) => s.startsWith("DROP DATABASE"))).toBe(false);
  });

  it("refuses to use the connected database as the scratch one", async () => {
    const { manifest } = await writeFullBackup(null);
    await expect(
      runFullDrill(
        fakeDatabase({}, [], { currentDatabase: "dr_drill_live" }),
        { dir, manifest, key: null, conn: {}, scratchDatabase: "dr_drill_live" },
        fakeFullDeps(COUNTS),
      ),
    ).rejects.toThrow(/connected database/);
  });
});

/** A fake connection for the logical sandbox restore: remembers how many records were inserted. */
function fakeSandboxClient(opts: { loseRows?: number } = {}) {
  let inserted = 0;
  return {
    query: async (text: string, params?: unknown[]) => {
      // Inserts are batched: the first parameter is the array of record ids in the batch.
      if (/^INSERT INTO/.test(text.trim())) inserted += (params?.[0] as unknown[]).length;
      if (/count\(\*\)/.test(text)) {
        return { rows: [{ count: String(inserted - (opts.loseRows ?? 0)) }] };
      }
      return { rows: [] };
    },
  } as unknown as Parameters<typeof runDrill>[0];
}

async function writeLogicalBackup(tableCounts: Record<string, number>): Promise<BackupManifest> {
  const dataset: LogicalDataset = {
    scope: {
      kind: "tenant",
      tenantId: "00000000-0000-0000-0000-000000000001",
      tenantLabel: "acme",
      projectId: null,
      projectLabel: null,
    },
    exportedAt: "2026-12-05T09:00:00.000Z",
    classSchemas: [{ id: "cs1" }],
    events: [
      { recordId: "r1", recordSequence: 1, action: "created", data: { a: 1 }, createdAt: "2026-12-05T08:00:00.000Z" },
      { recordId: "r2", recordSequence: 1, action: "created", data: { b: 2 }, createdAt: "2026-12-05T08:30:00.000Z" },
    ],
    snapshots: [{ record_id: "r1" }, { record_id: "r2" }],
  };
  return writeBackup({
    dir,
    id: "tenant-acme-20261205T090000Z",
    kind: "tenant",
    tenant: "acme",
    createdAt: "2026-12-05T09:00:00.000Z",
    rpoMarker: "2026-12-05T08:30:00.000Z",
    body: serializeDataset(dataset),
    key: null,
    tableCounts,
    extension: ".json",
  });
}

const LOGICAL_COUNTS = { class_schema: 1, data_record: 2, data_snapshot: 2 };

describe("runDrill (logical)", () => {
  it("measures RTO from before the load to after verification", async () => {
    const manifest = await writeLogicalBackup(LOGICAL_COUNTS);
    const result = await runDrill(fakeSandboxClient(), {
      dir,
      manifest,
      key: null,
      sandboxSchema: "dr_drill_t",
      scratchDatabase: "unused",
      conn: {},
      asOf: null,
      // The restore "takes" 45 minutes: a 30-minute target must not pass.
      clock: steppingClock("2026-12-05T09:30:00Z", 45 * 60_000),
      rtoTargetSeconds: 30 * 60,
    });
    expect(result.summary.rtoSeconds).toBe(45 * 60);
    expect(result.summary.result).toBe("warn");
    expect(result.summary.verified).toBe(true);
  });

  it("fails when the dataset does not match the manifest's table counts", async () => {
    const manifest = await writeLogicalBackup({ ...LOGICAL_COUNTS, data_record: 5 });
    const result = await runDrill(fakeSandboxClient(), {
      dir,
      manifest,
      key: null,
      sandboxSchema: "dr_drill_t",
      scratchDatabase: "unused",
      conn: {},
      asOf: null,
    });
    expect(result.summary.result).toBe("fail");
    expect(result.checks).toContainEqual({ name: "table data_record", expected: 5, actual: 2, ok: false });
  });

  it("fails when the sandbox holds fewer records than were restored", async () => {
    const manifest = await writeLogicalBackup(LOGICAL_COUNTS);
    const result = await runDrill(fakeSandboxClient({ loseRows: 1 }), {
      dir,
      manifest,
      key: null,
      sandboxSchema: "dr_drill_t",
      scratchDatabase: "unused",
      conn: {},
      asOf: null,
    });
    expect(result.summary.result).toBe("fail");
    expect(result.checks.at(-1)).toMatchObject({ name: "sandbox records", ok: false });
  });
});
