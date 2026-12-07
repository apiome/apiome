import crypto from "node:crypto";

import { Readable } from "node:stream";

import { describe, expect, it } from "vitest";

import {
  ARTIFACT_HEADER_BYTES,
  FRAME_BYTES,
  KEY_BYTES,
  artifactSalt,
  createArtifactCipher,
  createArtifactDecipher,
  decryptArtifact,
  deriveKey,
  encryptArtifact,
  isEncryptedArtifact,
  normalizeKey,
} from "../src/backup/crypto.js";
import { CliError } from "../src/errors.js";

const key = crypto.randomBytes(KEY_BYTES);

describe("encrypt/decrypt round-trip", () => {
  it("recovers the original plaintext", () => {
    const plaintext = Buffer.from("the source of truth must be recoverable", "utf8");
    const artifact = encryptArtifact(plaintext, key);
    expect(isEncryptedArtifact(artifact)).toBe(true);
    expect(artifact.equals(plaintext)).toBe(false); // actually encrypted
    expect(decryptArtifact(artifact, key)).toEqual(plaintext);
  });

  it("uses a fresh IV so identical plaintext encrypts differently", () => {
    const plaintext = Buffer.from("same input", "utf8");
    const a = encryptArtifact(plaintext, key);
    const b = encryptArtifact(plaintext, key);
    expect(a.equals(b)).toBe(false);
    expect(decryptArtifact(a, key)).toEqual(plaintext);
    expect(decryptArtifact(b, key)).toEqual(plaintext);
  });

  it("handles empty plaintext", () => {
    const artifact = encryptArtifact(Buffer.alloc(0), key);
    expect(decryptArtifact(artifact, key)).toEqual(Buffer.alloc(0));
  });
});

describe("authentication", () => {
  it("rejects the wrong key", () => {
    const artifact = encryptArtifact(Buffer.from("secret"), key);
    const wrong = crypto.randomBytes(KEY_BYTES);
    expect(() => decryptArtifact(artifact, wrong)).toThrow(CliError);
  });

  it("detects tampering with the ciphertext", () => {
    const artifact = encryptArtifact(Buffer.from("secret payload"), key);
    artifact[artifact.length - 1] ^= 0xff; // flip a ciphertext bit
    expect(() => decryptArtifact(artifact, key)).toThrow(/decryption failed/i);
  });

  it("rejects buffers without the magic header", () => {
    expect(isEncryptedArtifact(Buffer.from("not a backup"))).toBe(false);
    expect(() => decryptArtifact(Buffer.from("not a backup"), key)).toThrow(/not an apiome backup/i);
  });
});

describe("normalizeKey", () => {
  it("accepts raw 32-byte buffers", () => {
    expect(normalizeKey(key)).toEqual(key);
  });

  it("accepts 64-char hex (with trailing whitespace)", () => {
    const hex = key.toString("hex");
    expect(normalizeKey(`${hex}\n`)).toEqual(key);
  });

  it("accepts base64 of a 32-byte key", () => {
    expect(normalizeKey(key.toString("base64"))).toEqual(key);
  });

  it("rejects keys of the wrong size", () => {
    expect(() => normalizeKey("deadbeef")).toThrow(CliError);
    expect(() => normalizeKey(crypto.randomBytes(16))).toThrow(CliError);
  });
});

describe("deriveKey", () => {
  it("is deterministic for a passphrase + salt and yields a 32-byte key", () => {
    const salt = Buffer.from("0123456789abcdef");
    const k1 = deriveKey("correct horse battery staple", salt);
    const k2 = deriveKey("correct horse battery staple", salt);
    expect(k1).toEqual(k2);
    expect(k1.length).toBe(KEY_BYTES);
  });

  it("changes with the salt", () => {
    const a = deriveKey("pw", Buffer.from("0123456789abcdef"));
    const b = deriveKey("pw", Buffer.from("fedcba9876543210"));
    expect(a.equals(b)).toBe(false);
  });

  it("can round-trip a passphrase-derived key via the artifact salt", () => {
    const k = deriveKey("pw", crypto.randomBytes(16));
    const artifact = encryptArtifact(Buffer.from("hello"), k);
    expect(artifactSalt(artifact).length).toBe(16);
    expect(decryptArtifact(artifact, k).toString()).toBe("hello");
  });
});

// ─────────────────────── streamed format (version 2, #7773) ───────────────────────

/** Read a stream to a buffer. */
async function drain(stream: Readable): Promise<Buffer> {
  const chunks: Buffer[] = [];
  for await (const chunk of stream) chunks.push(Buffer.from(chunk as Buffer));
  return Buffer.concat(chunks);
}

/** Encrypt `plaintext` through the streaming cipher, fed in `pieces`-byte writes. */
async function seal(plaintext: Buffer, k: Buffer, pieces = 64 * 1024): Promise<Buffer> {
  const parts: Buffer[] = [];
  for (let i = 0; i < plaintext.length; i += pieces) parts.push(plaintext.subarray(i, i + pieces));
  return drain(Readable.from(parts).pipe(createArtifactCipher(k)));
}

/** Decrypt an artifact through the streaming decipher, fed in `pieces`-byte writes. */
async function open(artifact: Buffer, k: Buffer, pieces = 50_000): Promise<Buffer> {
  const decipher = createArtifactDecipher(artifact.subarray(0, ARTIFACT_HEADER_BYTES), k);
  const parts: Buffer[] = [];
  for (let i = ARTIFACT_HEADER_BYTES; i < artifact.length; i += pieces) {
    parts.push(artifact.subarray(i, i + pieces));
  }
  return drain(Readable.from(parts).pipe(decipher));
}

/** Byte offsets of each frame (length word start) in a version-2 artifact. */
function frameOffsets(artifact: Buffer): { start: number; end: number }[] {
  const frames: { start: number; end: number }[] = [];
  let at = ARTIFACT_HEADER_BYTES;
  while (at < artifact.length) {
    const size = artifact.readUInt32BE(at) & 0x7fffffff;
    frames.push({ start: at, end: at + 4 + size + 16 });
    at += 4 + size + 16;
  }
  return frames;
}

describe("streamed artifacts (format 2)", () => {
  it.each([
    ["empty", 0],
    ["smaller than a frame", 1234],
    ["exactly one frame", FRAME_BYTES],
    ["one byte over a frame", FRAME_BYTES + 1],
    ["several frames", 3 * FRAME_BYTES + 777],
  ])("round-trips a body that is %s", async (_label, size) => {
    const plaintext = crypto.randomBytes(size);
    const artifact = await seal(plaintext, key);
    expect(isEncryptedArtifact(artifact)).toBe(true);
    expect(artifact[8]).toBe(2);
    expect((await open(artifact, key)).equals(plaintext)).toBe(true);
    // The whole-buffer reader (logical backups) reads the same format.
    expect(decryptArtifact(artifact, key).equals(plaintext)).toBe(true);
  });

  it("splits the body into frames of at most FRAME_BYTES", async () => {
    const artifact = await seal(crypto.randomBytes(2 * FRAME_BYTES + 5), key);
    const sizes = frameOffsets(artifact).map((f) => f.end - f.start - 20);
    expect(sizes).toEqual([FRAME_BYTES, FRAME_BYTES, 5]);
  });

  it("fails with the wrong key before releasing any plaintext", async () => {
    const artifact = await seal(crypto.randomBytes(FRAME_BYTES + 10), key);
    const decipher = createArtifactDecipher(
      artifact.subarray(0, ARTIFACT_HEADER_BYTES),
      crypto.randomBytes(KEY_BYTES),
    );
    let released = 0;
    decipher.on("data", (chunk: Buffer) => {
      released += chunk.length;
    });
    const failed = new Promise<Error>((resolve) => decipher.once("error", resolve));
    decipher.end(artifact.subarray(ARTIFACT_HEADER_BYTES));
    expect((await failed).message).toMatch(/decryption failed/i);
    expect(released).toBe(0);
  });

  it("detects a truncated artifact (the last frame is missing)", async () => {
    const artifact = await seal(crypto.randomBytes(2 * FRAME_BYTES + 5), key);
    const frames = frameOffsets(artifact);
    const cut = artifact.subarray(0, frames[1]!.end); // two whole frames, no final one
    await expect(open(cut, key)).rejects.toThrow(/decryption failed/i);
    expect(() => decryptArtifact(cut, key)).toThrow(CliError);
  });

  it("detects frames that were swapped", async () => {
    const artifact = await seal(crypto.randomBytes(2 * FRAME_BYTES + 5), key);
    const [a, b, c] = frameOffsets(artifact) as [
      { start: number; end: number },
      { start: number; end: number },
      { start: number; end: number },
    ];
    const swapped = Buffer.concat([
      artifact.subarray(0, a.start),
      artifact.subarray(b.start, b.end),
      artifact.subarray(a.start, a.end),
      artifact.subarray(c.start),
    ]);
    await expect(open(swapped, key)).rejects.toThrow(/decryption failed/i);
  });

  it("detects a flipped bit and bytes added after the last frame", async () => {
    const artifact = await seal(crypto.randomBytes(5000), key);
    const flipped = Buffer.from(artifact);
    flipped[ARTIFACT_HEADER_BYTES + 100] = (flipped[ARTIFACT_HEADER_BYTES + 100] as number) ^ 0x01;
    await expect(open(flipped, key)).rejects.toThrow(/decryption failed/i);
    await expect(open(Buffer.concat([artifact, Buffer.from("x")]), key)).rejects.toThrow(
      /decryption failed/i,
    );
  });

  it("uses a fresh nonce for every artifact", async () => {
    const plaintext = Buffer.from("same input");
    expect((await seal(plaintext, key)).equals(await seal(plaintext, key))).toBe(false);
  });
});
