/**
 * Crash-safe writes for backup files (RDB-4 / #7773).
 *
 * A backup file is never written under its final name. The bytes go to a sibling temp file, are
 * flushed to disk (`fsync`), and only then renamed into place, so a reader sees either the previous
 * complete file or the new complete file — never a partial one — and a failed write leaves whatever
 * was there before untouched.
 *
 *   - writeArtifactAtomic — stream a backup body (optionally through the artifact cipher) into
 *                           `<name>.partial`, hashing as it goes; rename on success.
 *   - copyArtifactAtomic  — stream an existing artifact into another directory the same way and
 *                           check the copy's SHA-256 (the off-site mirror).
 *   - writeFileAtomic     — write a small file (a manifest) through a temp file.
 *
 * Nothing here holds a whole backup in memory.
 */

import crypto from "node:crypto";
import { createReadStream, createWriteStream } from "node:fs";
import fs from "node:fs/promises";
import path from "node:path";
import { Transform, type Readable } from "node:stream";
import { pipeline } from "node:stream/promises";

import { CliError } from "../errors.js";
import { createArtifactCipher } from "./crypto.js";

/** Suffix of an artifact that is still being written (ignored by every reader). */
export const PARTIAL_SUFFIX = ".partial";

/** What was written: the size and SHA-256 of the bytes on disk. */
export type WrittenArtifact = {
  /** Bytes on disk (the encrypted size when a key was given). */
  sizeBytes: number;
  /** Hex SHA-256 of the bytes on disk. */
  sha256: string;
};

/** A pass-through stream that hashes and counts what flows through it. */
function meter(): { stream: Transform; result: () => WrittenArtifact } {
  const hash = crypto.createHash("sha256");
  let sizeBytes = 0;
  const stream = new Transform({
    transform(chunk: Buffer, _encoding, callback) {
      hash.update(chunk);
      sizeBytes += chunk.length;
      callback(null, chunk);
    },
  });
  return { stream, result: () => ({ sizeBytes, sha256: hash.digest("hex") }) };
}

/** Flush a directory entry (a rename) to disk. Skipped where directories cannot be opened. */
async function syncDir(dir: string): Promise<void> {
  let handle: fs.FileHandle | null = null;
  try {
    handle = await fs.open(dir, "r");
    await handle.sync();
  } catch {
    // Not supported on every platform / filesystem; the file itself is already synced.
  } finally {
    await handle?.close().catch(() => undefined);
  }
}

/**
 * Pipe `stages` into `temp`, fsync it, and rename it to `target`. On any failure the temp file is
 * removed and `target` is left exactly as it was.
 *
 * @param settle - awaited after the last byte is written and before the rename; a rejection
 *   aborts the write.
 */
async function pipeToFileAtomic(
  stages: (Readable | Transform)[],
  temp: string,
  target: string,
  settle?: () => Promise<void>,
): Promise<void> {
  // "w": a `.partial` left behind by a killed run is simply overwritten.
  const handle = await fs.open(temp, "w");
  try {
    const out = createWriteStream("", { fd: handle.fd, autoClose: false });
    await pipeline([...stages, out] as unknown as [Readable, ...Transform[], NodeJS.WritableStream]);
    if (settle) await settle();
    await handle.sync();
    await handle.close();
  } catch (err) {
    for (const stage of stages) stage.destroy();
    await handle.close().catch(() => undefined);
    await fs.rm(temp, { force: true });
    throw err;
  }
  await fs.rename(temp, target);
  await syncDir(path.dirname(target));
}

/**
 * Stream a backup body to `dir/name`, encrypting it when `key` is given.
 *
 * @param dir - the directory to write into (must exist).
 * @param name - the artifact's final file name.
 * @param body - the plaintext, as a stream.
 * @param key - the 32-byte data key, or null to write the body as is.
 * @param settle - awaited after the body has been fully written and before the rename; a rejection
 *   aborts the write. Used to wait for the process that produced the body (a `pg_dump` that printed
 *   half a dump and then failed must not become a backup).
 * @returns the size and SHA-256 of the file written.
 */
export async function writeArtifactAtomic(
  dir: string,
  name: string,
  body: Readable,
  key: Buffer | null,
  settle?: () => Promise<void>,
): Promise<WrittenArtifact> {
  const target = path.join(dir, name);
  const temp = `${target}${PARTIAL_SUFFIX}`;
  const metered = meter();
  const stages: (Readable | Transform)[] = [body];
  if (key !== null) stages.push(createArtifactCipher(key));
  stages.push(metered.stream);

  await pipeToFileAtomic(stages, temp, target, settle);
  return metered.result();
}

/**
 * Copy the artifact `name` from `fromDir` to `toDir` through a temp file, and check the copy has
 * the SHA-256 the original was written with.
 *
 * @param expected - the size and SHA-256 recorded when the original was written.
 * @throws CliError when the copy does not match (the bad copy is removed).
 */
export async function copyArtifactAtomic(
  fromDir: string,
  toDir: string,
  name: string,
  expected: WrittenArtifact,
): Promise<void> {
  const target = path.join(toDir, name);
  const temp = `${target}${PARTIAL_SUFFIX}`;
  const metered = meter();
  await pipeToFileAtomic([createReadStream(path.join(fromDir, name)), metered.stream], temp, target);
  const copied = metered.result();
  if (copied.sha256 !== expected.sha256) {
    await fs.rm(target, { force: true });
    throw new CliError(`Off-site copy of ${name} does not match the backup (SHA-256 differs).`, {
      hint: "The backup directory or the off-site directory returned different bytes; check the storage.",
    });
  }
}

/**
 * Write a small file through a temp file in the same directory (fsync, then rename), so the file
 * is replaced in one step and is never seen half-written.
 *
 * @param file - the file to write.
 * @param contents - its full contents.
 */
export async function writeFileAtomic(file: string, contents: string | Buffer): Promise<void> {
  const dir = path.dirname(file);
  // The temp name must not end like a real backup file, or a reader could pick it up.
  const temp = path.join(dir, `.${path.basename(file)}.${crypto.randomBytes(6).toString("hex")}.tmp`);
  const handle = await fs.open(temp, "wx");
  try {
    await handle.writeFile(contents);
    await handle.sync();
    await handle.close();
  } catch (err) {
    await handle.close().catch(() => undefined);
    await fs.rm(temp, { force: true });
    throw err;
  }
  await fs.rename(temp, file);
  await syncDir(dir);
}
