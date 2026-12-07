/**
 * Crash-safe backup writes (RDB-4 / #7773): nothing appears under its final name until it is
 * complete, and a failed write leaves the previous file untouched.
 */

import crypto from "node:crypto";
import { mkdtemp, readFile, readdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { Readable } from "node:stream";

import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { KEY_BYTES, decryptArtifact } from "../src/backup/crypto.js";
import { sha256 } from "../src/backup/manifest.js";
import { copyArtifactAtomic, writeArtifactAtomic, writeFileAtomic } from "../src/backup/store.js";

let dir: string;
let other: string;

beforeEach(async () => {
  dir = await mkdtemp(path.join(tmpdir(), "apiome-store-"));
  other = await mkdtemp(path.join(tmpdir(), "apiome-store-off-"));
});
afterEach(async () => {
  await rm(dir, { recursive: true, force: true });
  await rm(other, { recursive: true, force: true });
});

/** A stream that yields `good` and then fails. */
function failingAfter(good: Buffer): Readable {
  return Readable.from(
    (async function* () {
      yield good;
      throw new Error("source broke");
    })(),
  );
}

describe("writeArtifactAtomic", () => {
  it("writes the body and reports the size and SHA-256 of what is on disk", async () => {
    const body = crypto.randomBytes(300_000);
    const written = await writeArtifactAtomic(dir, "a.dump", Readable.from([body]), null);
    const onDisk = await readFile(path.join(dir, "a.dump"));
    expect(onDisk.equals(body)).toBe(true);
    expect(written).toEqual({ sizeBytes: body.length, sha256: sha256(body) });
    expect(await readdir(dir)).toEqual(["a.dump"]); // no .partial left behind
  });

  it("encrypts as a stream when a key is given", async () => {
    const key = crypto.randomBytes(KEY_BYTES);
    const body = crypto.randomBytes(100_000);
    const written = await writeArtifactAtomic(dir, "a.dump.enc", Readable.from([body]), key);
    const onDisk = await readFile(path.join(dir, "a.dump.enc"));
    expect(written.sha256).toBe(sha256(onDisk));
    expect(written.sizeBytes).toBe(onDisk.length);
    expect(decryptArtifact(onDisk, key).equals(body)).toBe(true);
  });

  it("leaves the existing file untouched, and no partial file, when the body fails", async () => {
    await writeFile(path.join(dir, "a.dump"), "yesterday's good backup");
    await expect(
      writeArtifactAtomic(dir, "a.dump", failingAfter(Buffer.from("half")), null),
    ).rejects.toThrow(/source broke/);
    expect(await readFile(path.join(dir, "a.dump"), "utf8")).toBe("yesterday's good backup");
    expect(await readdir(dir)).toEqual(["a.dump"]);
  });

  it("does not keep a body whose producer failed after the last byte", async () => {
    await writeFile(path.join(dir, "a.dump"), "good");
    await expect(
      writeArtifactAtomic(dir, "a.dump", Readable.from([Buffer.from("looks complete")]), null, async () => {
        throw new Error("pg_dump failed");
      }),
    ).rejects.toThrow(/pg_dump failed/);
    expect(await readFile(path.join(dir, "a.dump"), "utf8")).toBe("good");
    expect(await readdir(dir)).toEqual(["a.dump"]);
  });

  it("overwrites a partial file left by a killed run", async () => {
    await writeFile(path.join(dir, "a.dump.partial"), "x".repeat(5000));
    await writeArtifactAtomic(dir, "a.dump", Readable.from([Buffer.from("new")]), null);
    expect(await readFile(path.join(dir, "a.dump"), "utf8")).toBe("new");
    expect(await readdir(dir)).toEqual(["a.dump"]);
  });
});

describe("copyArtifactAtomic", () => {
  it("copies an artifact and checks the copy", async () => {
    const body = crypto.randomBytes(200_000);
    const written = await writeArtifactAtomic(dir, "a.dump", Readable.from([body]), null);
    await copyArtifactAtomic(dir, other, "a.dump", written);
    expect((await readFile(path.join(other, "a.dump"))).equals(body)).toBe(true);
    expect(await readdir(other)).toEqual(["a.dump"]);
  });

  it("removes a copy whose bytes differ from the backup", async () => {
    await writeFile(path.join(dir, "a.dump"), "changed after it was written");
    await expect(
      copyArtifactAtomic(dir, other, "a.dump", { sizeBytes: 3, sha256: sha256(Buffer.from("abc")) }),
    ).rejects.toThrow(/does not match/);
    expect(await readdir(other)).toEqual([]);
  });
});

describe("writeFileAtomic", () => {
  it("replaces a file in one step and leaves no temp file", async () => {
    const file = path.join(dir, "x.manifest.json");
    await writeFileAtomic(file, "one");
    await writeFileAtomic(file, "two");
    expect(await readFile(file, "utf8")).toBe("two");
    expect(await readdir(dir)).toEqual(["x.manifest.json"]);
  });
});
