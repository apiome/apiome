/**
 * The keys that encrypt what is inside the database, and whether the current settings hold the ones
 * its rows need (REL-19 / #8109).
 *
 * A full backup brings the ciphertext back; the keys live only in the services' environment. This
 * module is the list of those settings (`KEY_SETTINGS`), the columns each one seals, and a check
 * (`checkEncryptionKeys`) that `backup keys` and the full restore drill run.
 *
 * Holding a key of the right version is not enough: a new server's `.env` may hold a freshly
 * generated key under the same version. So the check opens a few rows with each key. It reports
 * settings, versions and row counts, and never a key or a decrypted value.
 *
 * The formats are those of the services that write the rows:
 *   - envelope    — `apiome-rest/src/app/envelope_crypto.py` and `auth_provider_secret_crypto.py`
 *   - token       — the same envelope as text, `enc:v1:<version>:<base64>` (`linked_account_token_crypto.py`)
 *   - fernet      — `apiome-rest/src/app/push_webhook_crypto.py` (one key, no version)
 *   - better-auth — Better Auth's `symmetricEncrypt`: hex, or `$ba$<version>$<hex>`
 *   - hmac        — a keyed hash (`consumer_binding.py`): nothing to open, only the version is checked
 */

import crypto from "node:crypto";

import { xchacha20poly1305 } from "@noble/ciphers/chacha.js";
import type pg from "pg";

import type { VerificationCheck } from "./verify.js";

/** The query surface the check needs (narrow, so tests can fake it). */
type Queryable = Pick<pg.Client, "query">;

/** The key version reported for a key that has none. */
export const UNVERSIONED = "unversioned";

/** Rows opened per column and key version. One that opens is enough. */
const SAMPLE_ROWS = 20;

/** A column of schema `apiome` that holds values sealed with a setting's keys. */
export type SealedColumn = {
  table: string;
  column: string;
  /** Extra SQL condition: rows that are deleted or expired need no key. */
  where?: string;
} & (
  | { format: "envelope"; versionColumn: string; magic: string }
  | { format: "token"; magic: string }
  | { format: "fernet" }
  | { format: "better-auth" }
  | { format: "hmac"; versionColumn: string }
);

/** The keys a setting holds: version → key material as configured. */
type KeyMap = Map<string, Buffer | string>;

/** One setting that a restored database needs. */
export type KeySetting = {
  /** The environment variable operators know it by. */
  setting: string;
  /** Read the keys it holds; throws a secret-free `Error` when the value is malformed. */
  read: (env: NodeJS.ProcessEnv) => KeyMap;
  columns: SealedColumn[];
};

// ─────────────────────────────── settings ───────────────────────────────

/** The first of several environment variables that is set to something, trimmed. */
function firstSet(env: NodeJS.ProcessEnv, ...names: string[]): string | undefined {
  for (const name of names) {
    const value = env[name]?.trim();
    if (value) return value;
  }
  return undefined;
}

/** Decode a base64 (or URL-safe base64) 32-byte key; the error names the version, never the value. */
function decodeKey(value: unknown, version: string): Buffer {
  const key = typeof value === "string" ? Buffer.from(value.trim(), "base64") : Buffer.alloc(0);
  if (key.length !== 32) throw new Error(`the key of version ${version} is not 32 bytes of base64`);
  return key;
}

/** Parse a `{"<version>": "<base64 key>"}` object, or null when the text is not a JSON object. */
function parseKeyObject(raw: string): KeyMap | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return null;
  return new Map(Object.entries(parsed).map(([version, key]) => [version, decodeKey(key, version)]));
}

/** Reader for a `…_ENCRYPTION_KEYS` setting (a JSON key map). */
function keyMapReader(setting: string): KeySetting["read"] {
  return (env) => {
    const raw = firstSet(env, setting);
    if (!raw) return new Map();
    const keys = parseKeyObject(raw);
    if (!keys) throw new Error('it is not a JSON object like {"1": "<base64 key>"}');
    return keys;
  };
}

/** `AUTH_CONFIG_ENC_KEY`: a JSON key map, or one bare key under the active id (default `default`). */
function readAuthConfigKeys(env: NodeJS.ProcessEnv): KeyMap {
  const raw = firstSet(env, "APIOME_AUTH_CONFIG_ENC_KEY", "AUTH_CONFIG_ENC_KEY");
  if (!raw) return new Map();
  const keys = parseKeyObject(raw);
  if (keys) return keys;
  const id =
    firstSet(env, "APIOME_AUTH_CONFIG_ENC_ACTIVE_KEY_ID", "AUTH_CONFIG_ENC_ACTIVE_KEY_ID") ?? "default";
  return new Map([[id, decodeKey(raw, id)]]);
}

/** `BETTER_AUTH_SECRET`, and the versions of `BETTER_AUTH_SECRETS` (`2:new,1:old`) when it is set. */
function readBetterAuthSecrets(env: NodeJS.ProcessEnv): KeyMap {
  const keys: KeyMap = new Map();
  const single = firstSet(env, "BETTER_AUTH_SECRET");
  if (single) keys.set(UNVERSIONED, single);
  for (const entry of firstSet(env, "BETTER_AUTH_SECRETS")?.split(",") ?? []) {
    const match = /^\s*(\d+):(.*)$/s.exec(entry);
    const secret = match?.[2]?.trim();
    if (!match || !secret) throw new Error("BETTER_AUTH_SECRETS is not a list like 2:<new>,1:<old>");
    keys.set(String(Number(match[1])), secret);
  }
  return keys;
}

/** The webhook key: one Fernet key without a version. */
function readFernetKey(env: NodeJS.ProcessEnv): KeyMap {
  const raw = firstSet(env, "APIOME_WEBHOOK_SIGNING_SECRET_ENCRYPTION_KEY");
  return raw ? new Map([[UNVERSIONED, decodeKey(raw, UNVERSIONED)]]) : new Map();
}

/** An envelope column whose key version is in `key_version`, unless named. */
function envelope(
  table: string,
  column: string,
  magic: string,
  versionColumn = "key_version",
): SealedColumn {
  return { format: "envelope", table, column, versionColumn, magic };
}

/**
 * Every setting that seals something in the database, and what it seals. A new `*_ENCRYPTION_KEYS`
 * setting or a new sealed column belongs here and in `docs/runbooks/BACKUP_AND_DR.md` §3.6;
 * `test/encryption-keys.test.ts` fails until it is.
 *
 * Left out on purpose: values that live for an hour or less (`oauth_signup_pending`), and Better
 * Auth's own copies of provider tokens in `account`, which nothing reads and each sign-in rewrites.
 */
export const KEY_SETTINGS: KeySetting[] = [
  {
    setting: "BETTER_AUTH_SECRET",
    read: readBetterAuthSecrets,
    columns: [
      { format: "better-auth", table: "two_factor", column: "secret" },
      { format: "better-auth", table: "two_factor", column: "backupCodes" },
    ],
  },
  {
    setting: "AUTH_CONFIG_ENC_KEY",
    read: readAuthConfigKeys,
    columns: [
      envelope("auth_provider_config", "client_secret_encrypted", "OAPS", "enc_key_id"),
      envelope("sso_provider", "client_secret_encrypted", "OAPS", "client_secret_key_id"),
      envelope("sso_provider", "sp_private_key_encrypted", "OAPS", "sp_private_key_key_id"),
    ],
  },
  {
    setting: "APIOME_LINKED_ACCOUNT_TOKEN_ENCRYPTION_KEYS",
    read: keyMapReader("APIOME_LINKED_ACCOUNT_TOKEN_ENCRYPTION_KEYS"),
    columns: [
      { format: "token", table: "external_auth_providers", column: "access_token", magic: "OLAT" },
      { format: "token", table: "external_auth_providers", column: "refresh_token", magic: "OLAT" },
      {
        format: "hmac",
        table: "usage_consumer_binding",
        column: "value_hmac",
        versionColumn: "key_version",
        where: "deleted_at IS NULL",
      },
    ],
  },
  {
    setting: "APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS",
    read: keyMapReader("APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS"),
    columns: [
      envelope("mcp_endpoint_credentials", "encrypted_payload", "OMCV"),
      envelope("catalog_connector_credentials", "encrypted_payload", "OMCV"),
      envelope("catalog_item_refresh", "encrypted_payload", "OMCV"),
      envelope("export_storage_credentials", "encrypted_payload", "OMCV"),
      envelope("export_delivery_profiles", "sealed_secret", "OMCV", "secret_key_version"),
      envelope("slate_git_connections", "token_ciphertext", "OMCV", "token_key_version"),
      envelope("pact_webhook", "secret_ciphertext", "OPWH"),
      envelope("pact_secret", "secret_ciphertext", "OPSC"),
      envelope("pact_migration_sync", "credential_ciphertext", "OPMS"),
    ],
  },
  {
    setting: "APIOME_UPSTREAM_CREDENTIAL_ENCRYPTION_KEYS",
    read: keyMapReader("APIOME_UPSTREAM_CREDENTIAL_ENCRYPTION_KEYS"),
    columns: [envelope("upstream_credentials", "encrypted_secret", "OUCV")],
  },
  {
    setting: "APIOME_SDK_REGISTRY_CREDENTIAL_ENCRYPTION_KEYS",
    read: keyMapReader("APIOME_SDK_REGISTRY_CREDENTIAL_ENCRYPTION_KEYS"),
    columns: [envelope("sdk_registry_credentials", "encrypted_token", "OSRV")],
  },
  {
    setting: "APIOME_SLATE_CDN_CREDENTIAL_ENCRYPTION_KEYS",
    read: keyMapReader("APIOME_SLATE_CDN_CREDENTIAL_ENCRYPTION_KEYS"),
    columns: [envelope("slate_cdn_providers", "credential_ciphertext", "OSCV", "credential_key_version")],
  },
  {
    setting: "APIOME_BROKER_CREDENTIAL_ENCRYPTION_KEYS",
    read: keyMapReader("APIOME_BROKER_CREDENTIAL_ENCRYPTION_KEYS"),
    columns: [envelope("mock_broker_bindings", "credential_ciphertext", "OMBB")],
  },
  {
    setting: "APIOME_WEBHOOK_SIGNING_SECRET_ENCRYPTION_KEY",
    read: readFernetKey,
    columns: [
      {
        format: "fernet",
        table: "push_webhook_subscriptions",
        column: "signing_secret_encrypted",
        where: "deleted_at IS NULL",
      },
      { format: "fernet", table: "repository_webhook_subscription", column: "secret_enc" },
      {
        format: "fernet",
        table: "repository_webhook_subscription",
        column: "previous_secret_enc",
        where: "previous_secret_expires_at > now()",
      },
      { format: "fernet", table: "slate_git_connections", column: "webhook_secret_enc" },
    ],
  },
];

// ──────────────────────────────── opening ────────────────────────────────

const ENVELOPE_HEADER = 5; // magic (4) + format version (1)
const GCM_NONCE = 12;
const GCM_TAG = 16;
const WRAPPED_KEY = 32 + GCM_TAG;

/**
 * Whether a master key opens an envelope. Unwrapping its data key is proof: AES-GCM authenticates it.
 *
 * @param blob - `magic | format | nonce | wrapped data key | …`.
 * @param key - the 32-byte master key.
 * @param aad - the vault and version the blob is bound to.
 */
function opensEnvelope(blob: Buffer, key: Buffer, magic: string, aad: string): boolean {
  if (blob.length < ENVELOPE_HEADER + GCM_NONCE + WRAPPED_KEY) return false;
  if (blob.subarray(0, 4).toString("latin1") !== magic) return false;
  const wrapped = blob.subarray(ENVELOPE_HEADER + GCM_NONCE, ENVELOPE_HEADER + GCM_NONCE + WRAPPED_KEY);
  const nonce = blob.subarray(ENVELOPE_HEADER, ENVELOPE_HEADER + GCM_NONCE);
  const decipher = crypto.createDecipheriv("aes-256-gcm", key, nonce, { authTagLength: GCM_TAG });
  decipher.setAAD(Buffer.from(aad, "utf8"));
  decipher.setAuthTag(wrapped.subarray(32));
  decipher.update(wrapped.subarray(0, 32));
  decipher.final(); // throws when the key is not the one
  return true;
}

/** Whether a Fernet key signed this token (its last 32 bytes are an HMAC under the key's first half). */
function opensFernet(token: Buffer, key: Buffer): boolean {
  const bytes = Buffer.from(token.toString("latin1"), "base64url");
  if (bytes.length <= 32) return false;
  const mac = crypto.createHmac("sha256", key.subarray(0, 16)).update(bytes.subarray(0, -32)).digest();
  return crypto.timingSafeEqual(mac, bytes.subarray(-32));
}

/** Whether a Better Auth secret opens a value (XChaCha20-Poly1305, nonce first, key = SHA-256). */
function opensBetterAuth(value: string, secret: string): boolean {
  const bytes = Buffer.from(value.slice(value.lastIndexOf("$") + 1), "hex");
  const key = crypto.createHash("sha256").update(secret).digest();
  xchacha20poly1305(key, bytes.subarray(0, 24)).decrypt(bytes.subarray(24)); // throws on a wrong key
  return true;
}

/**
 * Whether a key opens one stored value.
 *
 * @param column - where the value comes from, and so its format.
 * @param version - the key version the row names.
 * @param key - the configured key of that version.
 * @param value - the stored value (`bytea` as a Buffer, `text` as a string).
 */
function opens(column: SealedColumn, version: string, key: Buffer | string, value: Buffer | string): boolean {
  try {
    switch (column.format) {
      case "envelope": {
        // The sign-in provider vault binds the bare key id, the numbered vaults `v<version>`.
        const aad = column.magic === "OAPS" ? `OAPS:${version}` : `${column.magic}:v${version}`;
        return opensEnvelope(value as Buffer, key as Buffer, column.magic, aad);
      }
      case "token": {
        const blob = Buffer.from(String(value).split(":")[3] ?? "", "base64");
        return opensEnvelope(blob, key as Buffer, column.magic, `${column.magic}:v${version}`);
      }
      case "fernet":
        return opensFernet(value as Buffer, key as Buffer);
      case "better-auth":
        return opensBetterAuth(String(value), String(key));
      case "hmac":
        return true;
    }
  } catch {
    return false;
  }
}

// ───────────────────────────────── check ─────────────────────────────────

/** `ok`: held and opens rows. `missing`: not in the settings. `wrong`: held, but opens none of them. */
export type KeyStatus = "ok" | "missing" | "wrong";

/** One key the database's rows need. */
export type NeededKey = {
  setting: string;
  /** The key version (or id) the rows name, or `unversioned`. */
  version: string;
  /** Sealed values that need it. */
  values: number;
  /** The columns they are in, as `table.column`. */
  columns: string[];
  status: KeyStatus;
  /** Why the setting could not be read, when it is malformed. */
  problem?: string;
};

/** The SQL for a column's key version, its value, and the rows that are sealed. */
function columnSql(c: SealedColumn): { version: string; value: string; from: string } {
  const value = `"${c.column}"`;
  const conditions = [`${value} IS NOT NULL`];
  let version = `'${UNVERSIONED}'`;
  if (c.format === "envelope" || c.format === "hmac") version = `"${c.versionColumn}"::text`;
  if (c.format === "token") {
    version = `split_part(${value}, ':', 3)`;
    conditions.push(`${value} LIKE 'enc:v1:%'`); // anything else is plaintext from before V275
  }
  if (c.format === "better-auth") {
    version = `CASE WHEN ${value} LIKE '$ba$%' THEN split_part(${value}, '$', 3) ELSE '${UNVERSIONED}' END`;
    conditions.push(`${value} <> ''`);
  }
  if (c.where) conditions.push(`(${c.where})`);
  return { version, value, from: `apiome."${c.table}" WHERE ${conditions.join(" AND ")}` };
}

/**
 * List the keys a database's rows need, and whether the settings hold them. Read-only.
 *
 * Columns the database does not have are skipped, so a backup of an older version can be checked.
 *
 * @param client - a connection to the database to check.
 * @param env - the settings (default: this process's environment).
 * @returns one entry per setting and key version in use, in the order of `KEY_SETTINGS`.
 */
export async function checkEncryptionKeys(
  client: Queryable,
  env: NodeJS.ProcessEnv = process.env,
): Promise<NeededKey[]> {
  const present = await client.query<{ name: string }>(
    `SELECT table_name || '.' || column_name AS name
       FROM information_schema.columns WHERE table_schema = 'apiome'`,
  );
  const existing = new Set(present.rows.map((r) => r.name));
  const needed: NeededKey[] = [];

  for (const { setting, read, columns } of KEY_SETTINGS) {
    let keys: KeyMap = new Map();
    let problem: string | undefined;
    try {
      keys = read(env);
    } catch (err) {
      problem = err instanceof Error ? err.message : String(err);
    }
    const byVersion = new Map<string, NeededKey>();

    for (const column of columns) {
      const name = `${column.table}.${column.column}`;
      if (!existing.has(name)) continue;
      const sql = columnSql(column);
      const groups = await client.query<{ version: string; count: string }>(
        `SELECT ${sql.version} AS version, count(*)::text AS count FROM ${sql.from} GROUP BY 1 ORDER BY 1`,
      );
      for (const group of groups.rows) {
        const entry: NeededKey = byVersion.get(group.version) ?? {
          setting,
          version: group.version,
          values: 0,
          columns: [],
          status: keys.has(group.version) ? "ok" : "missing",
          ...(problem ? { problem } : {}),
        };
        byVersion.set(group.version, entry);
        entry.values += Number(group.count);
        entry.columns.push(name);

        const key = keys.get(group.version);
        if (key === undefined || column.format === "hmac") continue;
        const sample = await client.query<{ value: Buffer | string }>(
          `SELECT ${sql.value} AS value FROM ${sql.from} AND ${sql.version} = $1 LIMIT ${SAMPLE_ROWS}`,
          [group.version],
        );
        if (!sample.rows.some((row) => opens(column, group.version, key, row.value))) entry.status = "wrong";
      }
    }
    needed.push(...byVersion.values());
  }
  return needed;
}

/** What is wrong with a needed key, in words; names the setting's state and never its value. */
export function describeKeyStatus(key: NeededKey): string {
  if (key.status === "ok") return "held";
  if (key.status === "wrong") return "a different key is set: it opens none of the rows tried";
  return key.problem ? `not readable: ${key.problem}` : "missing from the settings";
}

/**
 * The drill's checks for the keys: one summary line, then one line per key that is not held.
 *
 * @param needed - what `checkEncryptionKeys` found in the restored database.
 */
export function encryptionKeyChecks(needed: NeededKey[]): VerificationCheck[] {
  const failed = needed.filter((key) => key.status !== "ok");
  return [
    {
      name: "encryption keys",
      expected: `${needed.length} needed`,
      actual: `${needed.length - failed.length} held`,
      ok: failed.length === 0,
    },
    ...failed.map((key) => ({
      name: `encryption key ${key.setting} version ${key.version}`,
      expected: `opens ${key.values} stored value(s)`,
      actual: describeKeyStatus(key),
      ok: false,
    })),
  ];
}
