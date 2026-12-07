/**
 * Encryption for backup artifacts.
 *
 * Backups are encrypted at rest with AES-256-GCM (authenticated encryption: any tampering with
 * the ciphertext is detected on decrypt). The 32-byte data key is supplied by the operator via a
 * key file (`--encrypt-key-file`) or env (`APIOME_BACKUP_KEY`); we never generate or persist
 * keys ourselves. A passphrase can be turned into a key with `deriveKey` (scrypt).
 *
 * On-disk layout of an encrypted artifact. Both formats start with the same fixed header:
 *
 *   magic(8) | version(1) | salt(16) | iv(12) | authTag(16)
 *
 * - **Version 2** (written since RDB-4 / #7773) is chunked so a backup of any size is encrypted
 *   and decrypted as a stream. The header's `authTag` field is reserved (zero) and is followed by
 *   frames of up to 1 MiB of plaintext:
 *
 *     length(4, big-endian; top bit set on the last frame) | ciphertext | authTag(16)
 *
 *   Each frame is AES-256-GCM with nonce = iv[0..8) + frame number(4) and the length word as
 *   associated data. A last frame is always written (it may be empty), so a truncated artifact,
 *   a dropped or reordered frame, and trailing bytes are all detected, and only authenticated
 *   plaintext ever leaves the decipher.
 * - **Version 1** (older backups) is one GCM stream: the header's `authTag` then the ciphertext.
 *   It is still read; it is no longer written by the backup commands.
 *
 * The salt is only meaningful for passphrase-derived keys; with a raw key file it is still
 * written (random) but unused on decrypt.
 */

import crypto from "node:crypto";
import { Transform, type TransformCallback } from "node:stream";

import { CliError } from "../errors.js";

/** AES-256 key length in bytes. */
export const KEY_BYTES = 32;

const MAGIC = Buffer.from("ODBBKUP\0", "ascii"); // 8 bytes
/** The single-stream format of older backups (read only). */
const FORMAT_V1 = 1;
/** The chunked, streamable format written today. */
const FORMAT_V2 = 2;
/** Plaintext bytes per version-2 frame. */
export const FRAME_BYTES = 1024 * 1024;
/** Top bit of a frame's length word: set on the last frame. */
const FINAL_FRAME = 0x80000000;
/** Bytes of the nonce taken from the header; the remaining 4 are the frame number. */
const NONCE_PREFIX_BYTES = 8;
const SALT_BYTES = 16;
const IV_BYTES = 12; // GCM standard nonce length
const TAG_BYTES = 16;
const HEADER_BYTES = MAGIC.length + 1 + SALT_BYTES + IV_BYTES + TAG_BYTES;

/**
 * Normalize operator-supplied key material into a 32-byte key.
 *
 * Accepts either raw bytes (exactly 32) or hex/base64 text of a 32-byte key. Whitespace around
 * text keys is ignored so a key file with a trailing newline still works.
 */
export function normalizeKey(material: Buffer | string): Buffer {
  if (Buffer.isBuffer(material) && material.length === KEY_BYTES) {
    return material;
  }
  const text = (Buffer.isBuffer(material) ? material.toString("utf8") : material).trim();
  if (/^[0-9a-fA-F]{64}$/.test(text)) {
    return Buffer.from(text, "hex");
  }
  // base64 of 32 bytes is 44 chars (single '=' pad).
  if (/^[A-Za-z0-9+/]{43}=$/.test(text)) {
    const decoded = Buffer.from(text, "base64");
    if (decoded.length === KEY_BYTES) return decoded;
  }
  throw new CliError("Backup encryption key must be 32 bytes (raw, or 64-char hex, or base64).", {
    hint: "Generate one with:  openssl rand -hex 32  > backup.key",
  });
}

/** Derive a 32-byte key from a passphrase and salt using scrypt (CPU/memory-hard). */
export function deriveKey(passphrase: string, salt: Buffer): Buffer {
  return crypto.scryptSync(passphrase, salt, KEY_BYTES);
}

/** Size of the fixed header that precedes the ciphertext of an encrypted artifact. */
export const ARTIFACT_HEADER_BYTES = HEADER_BYTES;

/** True when a buffer starts with the apiome backup magic header. */
export function isEncryptedArtifact(buf: Buffer): boolean {
  return buf.length >= HEADER_BYTES && buf.subarray(0, MAGIC.length).equals(MAGIC);
}

/**
 * Encrypt `plaintext` with `key` in the older single-stream format (version 1), returning the
 * whole artifact as one buffer. A fresh random IV and salt are generated per call.
 *
 * The backup commands write version 2 through `createArtifactCipher`; this stays for small
 * in-memory uses and so the version-1 reader keeps a writer to be tested against.
 */
export function encryptArtifact(plaintext: Buffer, key: Buffer): Buffer {
  if (key.length !== KEY_BYTES) {
    throw new CliError(`Encryption key must be ${KEY_BYTES} bytes (got ${key.length}).`);
  }
  const salt = crypto.randomBytes(SALT_BYTES);
  const iv = crypto.randomBytes(IV_BYTES);
  const cipher = crypto.createCipheriv("aes-256-gcm", key, iv);
  const ciphertext = Buffer.concat([cipher.update(plaintext), cipher.final()]);
  const authTag = cipher.getAuthTag();
  return Buffer.concat([MAGIC, Buffer.from([FORMAT_V1]), salt, iv, authTag, ciphertext]);
}

/** The random salt stored in an artifact header (for passphrase-derived keys). */
export function artifactSalt(artifact: Buffer): Buffer {
  if (!isEncryptedArtifact(artifact)) {
    throw new CliError("Not an apiome backup artifact (bad header).");
  }
  const start = MAGIC.length + 1;
  return artifact.subarray(start, start + SALT_BYTES);
}

/**
 * Decrypt an artifact produced by `encryptArtifact`. Throws a friendly error when the header is
 * not ours or when authentication fails (wrong key or tampered ciphertext).
 */
export function decryptArtifact(artifact: Buffer, key: Buffer): Buffer {
  if (!isEncryptedArtifact(artifact)) {
    throw new CliError("Not an apiome backup artifact (bad header).", {
      hint: "The file is not an encrypted apiome backup, or it is corrupt.",
    });
  }
  const version = artifact[MAGIC.length];
  if (version === FORMAT_V2) {
    return decryptFrames(artifact.subarray(HEADER_BYTES), headerIv(artifact), requireKey(key));
  }
  if (version !== FORMAT_V1) {
    throw new CliError(`Unsupported backup format version ${String(version)}.`);
  }
  let offset = MAGIC.length + 1 + SALT_BYTES; // skip magic, version, salt
  const iv = artifact.subarray(offset, offset + IV_BYTES);
  offset += IV_BYTES;
  const authTag = artifact.subarray(offset, offset + TAG_BYTES);
  offset += TAG_BYTES;
  const ciphertext = artifact.subarray(offset);
  const decipher = crypto.createDecipheriv("aes-256-gcm", key, iv);
  decipher.setAuthTag(authTag);
  try {
    return Buffer.concat([decipher.update(ciphertext), decipher.final()]);
  } catch {
    throw new CliError("Backup decryption failed (wrong key or corrupt/tampered artifact).", {
      hint: "Confirm APIOME_BACKUP_KEY / --encrypt-key-file matches the key used to create it.",
    });
  }
}

// ───────────────────────────── version 2 frames ─────────────────────────────

/** Check a key is 32 bytes and return it. */
function requireKey(key: Buffer): Buffer {
  if (key.length !== KEY_BYTES) {
    throw new CliError(`Encryption key must be ${KEY_BYTES} bytes (got ${key.length}).`);
  }
  return key;
}

/** The `iv` field of an artifact header. */
function headerIv(header: Buffer): Buffer {
  const start = MAGIC.length + 1 + SALT_BYTES;
  return header.subarray(start, start + IV_BYTES);
}

/** The 12-byte nonce of frame `index`: the header iv's first 8 bytes, then the frame number. */
function frameNonce(iv: Buffer, index: number): Buffer {
  if (index > 0xffffffff) throw new CliError("Backup is too large for the artifact format.");
  const nonce = Buffer.alloc(IV_BYTES);
  iv.copy(nonce, 0, 0, NONCE_PREFIX_BYTES);
  nonce.writeUInt32BE(index, NONCE_PREFIX_BYTES);
  return nonce;
}

/**
 * Encrypt one frame.
 *
 * @param key - the 32-byte data key.
 * @param iv - the header iv.
 * @param index - the frame number, from 0.
 * @param plaintext - at most `FRAME_BYTES` bytes.
 * @param final - whether this is the last frame.
 * @returns length word, ciphertext and auth tag, ready to write.
 */
function sealFrame(key: Buffer, iv: Buffer, index: number, plaintext: Buffer, final: boolean): Buffer {
  const length = Buffer.alloc(4);
  length.writeUInt32BE(((final ? FINAL_FRAME : 0) | plaintext.length) >>> 0);
  const cipher = crypto.createCipheriv("aes-256-gcm", key, frameNonce(iv, index));
  cipher.setAAD(length);
  const ciphertext = Buffer.concat([cipher.update(plaintext), cipher.final()]);
  return Buffer.concat([length, ciphertext, cipher.getAuthTag()]);
}

/**
 * Decrypt and authenticate one frame.
 *
 * @param length - the frame's 4-byte length word (its associated data).
 * @param body - the frame's ciphertext followed by its 16-byte auth tag.
 * @throws CliError when the key is wrong or the frame was altered, moved or belongs elsewhere.
 */
function openFrame(key: Buffer, iv: Buffer, index: number, length: Buffer, body: Buffer): Buffer {
  const split = body.length - TAG_BYTES;
  const decipher = crypto.createDecipheriv("aes-256-gcm", key, frameNonce(iv, index));
  decipher.setAAD(length);
  decipher.setAuthTag(body.subarray(split));
  try {
    return Buffer.concat([decipher.update(body.subarray(0, split)), decipher.final()]);
  } catch {
    throw decryptionFailedError();
  }
}

/**
 * Incremental reader of version-2 frames: feed it artifact bytes (after the header) in any chunk
 * sizes; it returns the plaintext of each completed frame. `finish()` fails unless the last frame
 * was seen, which is how a truncated artifact is caught.
 */
class FrameReader {
  private pending: Buffer = Buffer.alloc(0);
  private index = 0;
  private done = false;

  constructor(
    private readonly key: Buffer,
    private readonly iv: Buffer,
  ) {}

  /** Add bytes; returns the plaintext of every frame they completed. */
  push(chunk: Buffer): Buffer[] {
    this.pending = this.pending.length === 0 ? chunk : Buffer.concat([this.pending, chunk]);
    const out: Buffer[] = [];
    for (;;) {
      if (this.done) {
        if (this.pending.length > 0) throw decryptionFailedError(); // bytes after the last frame
        return out;
      }
      if (this.pending.length < 4) return out;
      const word = this.pending.readUInt32BE(0);
      const size = word & ~FINAL_FRAME;
      if (size > FRAME_BYTES) throw decryptionFailedError();
      const end = 4 + size + TAG_BYTES;
      if (this.pending.length < end) return out;
      out.push(
        openFrame(this.key, this.iv, this.index, this.pending.subarray(0, 4), this.pending.subarray(4, end)),
      );
      this.index += 1;
      this.done = (word & FINAL_FRAME) !== 0;
      this.pending = this.pending.subarray(end);
    }
  }

  /** Call at end of input: throws when the artifact stopped before its last frame. */
  finish(): void {
    if (!this.done) throw decryptionFailedError();
  }
}

/** Decrypt a whole version-2 frame sequence held in memory. */
function decryptFrames(frames: Buffer, iv: Buffer, key: Buffer): Buffer {
  const reader = new FrameReader(key, iv);
  const plaintext = reader.push(frames);
  reader.finish();
  return Buffer.concat(plaintext);
}

/**
 * Start a streaming encryption (format version 2). Write plaintext in; the artifact — header, then
 * frames — comes out, so memory use stays at about one frame whatever the size of the backup.
 *
 * @param key - the 32-byte data key.
 * @returns a Transform stream (plaintext in, artifact bytes out).
 */
export function createArtifactCipher(key: Buffer): Transform {
  requireKey(key);
  const iv = crypto.randomBytes(IV_BYTES);
  const header = Buffer.concat([
    MAGIC,
    Buffer.from([FORMAT_V2]),
    crypto.randomBytes(SALT_BYTES),
    iv,
    Buffer.alloc(TAG_BYTES), // reserved: each frame carries its own tag
  ]);
  let pending: Buffer = Buffer.alloc(0);
  let index = 0;
  let started = false;
  return new Transform({
    transform(chunk: Buffer, _encoding, callback: TransformCallback) {
      try {
        if (!started) {
          started = true;
          this.push(header);
        }
        pending = pending.length === 0 ? chunk : Buffer.concat([pending, chunk]);
        // Strictly more than a frame: the last frame is only known at the end of the input.
        while (pending.length > FRAME_BYTES) {
          this.push(sealFrame(key, iv, index, pending.subarray(0, FRAME_BYTES), false));
          index += 1;
          pending = pending.subarray(FRAME_BYTES);
        }
        callback();
      } catch (err) {
        callback(err as Error);
      }
    },
    flush(callback: TransformCallback) {
      try {
        if (!started) this.push(header);
        this.push(sealFrame(key, iv, index, pending, true));
        callback();
      } catch (err) {
        callback(err as Error);
      }
    },
  });
}

/**
 * Start a streaming decryption of an artifact whose header (the first `ARTIFACT_HEADER_BYTES`
 * bytes) is `header`. Write the remaining bytes of the artifact in; plaintext comes out.
 *
 * - Version 2: every frame is authenticated before its plaintext is emitted, and the stream errors
 *   (a `CliError`) on a wrong key, an altered frame or a truncated artifact.
 * - Version 1: AES-GCM authenticates only at the end, so plaintext is emitted first and the
 *   stream errors at the end when the key is wrong or the ciphertext was changed.
 *
 * Either way, callers must treat what was written as untrusted until the stream finishes without
 * error (write to a temp file and rename only on success; fail a restore that saw the error).
 *
 * @param header - the artifact's first `ARTIFACT_HEADER_BYTES` bytes.
 * @param key - the 32-byte data key the artifact was encrypted with.
 * @returns a Transform stream (ciphertext in, plaintext out).
 * @throws CliError when the header is not an apiome artifact or names an unknown format version.
 */
export function createArtifactDecipher(header: Buffer, key: Buffer): Transform {
  if (!isEncryptedArtifact(header)) {
    throw new CliError("Not an apiome backup artifact (bad header).", {
      hint: "The file is not an encrypted apiome backup, or it is corrupt.",
    });
  }
  const version = header[MAGIC.length];
  if (version !== FORMAT_V1 && version !== FORMAT_V2) {
    throw new CliError(`Unsupported backup format version ${String(version)}.`);
  }
  requireKey(key);
  const iv = Buffer.from(headerIv(header));
  if (version === FORMAT_V1) {
    const tagStart = MAGIC.length + 1 + SALT_BYTES + IV_BYTES;
    const decipher = crypto.createDecipheriv("aes-256-gcm", key, iv);
    decipher.setAuthTag(header.subarray(tagStart, tagStart + TAG_BYTES));
    return new Transform({
      transform(chunk: Buffer, _encoding, callback: TransformCallback) {
        callback(null, decipher.update(chunk));
      },
      flush(callback: TransformCallback) {
        try {
          callback(null, decipher.final());
        } catch {
          callback(decryptionFailedError());
        }
      },
    });
  }
  const reader = new FrameReader(key, iv);
  return new Transform({
    transform(chunk: Buffer, _encoding, callback: TransformCallback) {
      try {
        for (const plaintext of reader.push(chunk)) this.push(plaintext);
        callback();
      } catch (err) {
        callback(err as Error);
      }
    },
    flush(callback: TransformCallback) {
      try {
        reader.finish();
        callback();
      } catch (err) {
        callback(err as Error);
      }
    },
  });
}

/** The error raised when a streaming decryption fails authentication (wrong key or tampering). */
export function decryptionFailedError(): CliError {
  return new CliError("Backup decryption failed (wrong key or corrupt/tampered artifact).", {
    hint: "Confirm APIOME_BACKUP_KEY / --encrypt-key-file matches the key used to create it.",
  });
}
