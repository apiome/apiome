/**
 * REL-19 (#8109): `backup keys` and the full restore drill say which encryption keys the database's
 * rows need and whether the settings hold them, and the list of those keys cannot fall behind.
 *
 * The sealed values come from the services' own code (`fixtures/sealed-values.json`, and the vectors
 * apiome-rest and apiome-ui share), so these tests fail if this package reads a format differently.
 * `database-lifecycle.test.ts` runs the same check against a migrated PostgreSQL.
 */

import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

import {
  checkEncryptionKeys,
  describeKeyStatus,
  encryptionKeyChecks,
  KEY_SETTINGS,
  UNVERSIONED,
} from "../src/backup/encryption-keys.js";
import { PACKAGE_ROOT } from "./support/scratch-database.js";

const REPO_ROOT = path.resolve(PACKAGE_ROOT, "..");

/** Read a file of the repository. */
function read(relative: string): string {
  return fs.readFileSync(path.join(REPO_ROOT, relative), "utf8");
}

const sealed = JSON.parse(read("apiome-db/test/fixtures/sealed-values.json"));
const tokens = JSON.parse(read("apiome-rest/tests/fixtures/linked_account_token_vectors.json"));

/** The base64 test key the fixtures were sealed with. */
function testKey(n: number): string {
  return crypto.createHash("sha256").update(`apiome-db-test-key-${n}`).digest("base64");
}

type Row = { version: string; value: Buffer | string };

/**
 * A connection to a database holding only the given sealed values.
 *
 * @param columns - `table.column` → its rows. Columns not named do not exist, as in an old backup.
 */
function fakeDatabase(columns: Record<string, Row[]>): Parameters<typeof checkEncryptionKeys>[0] {
  const query = async (text: string, params?: unknown[]) => {
    if (/information_schema/.test(text)) return { rows: Object.keys(columns).map((name) => ({ name })) };
    const name = Object.keys(columns).find((key) => {
      const [table, column] = key.split(".");
      return text.includes(`apiome."${table}" WHERE "${column}" IS NOT NULL`);
    });
    if (!name) throw new Error(`unexpected query: ${text}`);
    const rows = columns[name]!;
    if (!/GROUP BY/.test(text)) return { rows: rows.filter((row) => row.version === params?.[0]) };
    const versions = [...new Set(rows.map((row) => row.version))].sort();
    return {
      rows: versions.map((version) => ({
        version,
        count: String(rows.filter((row) => row.version === version).length),
      })),
    };
  };
  return { query } as unknown as Parameters<typeof checkEncryptionKeys>[0];
}

/** One row of every format, with the settings that open them. */
const EVERY_FORMAT = {
  "mcp_endpoint_credentials.encrypted_payload": [
    { version: "2", value: Buffer.from(sealed.envelope.base64, "base64") },
  ],
  "auth_provider_config.client_secret_encrypted": [
    { version: "default", value: Buffer.from(sealed.authConfig.base64, "base64") },
  ],
  "external_auth_providers.access_token": [...tokens.python, ...tokens.typescript].map((vector) => ({
    version: String(vector.key_version),
    value: vector.sealed as string,
  })),
  "push_webhook_subscriptions.signing_secret_encrypted": [
    { version: UNVERSIONED, value: Buffer.from(sealed.fernet.base64, "base64") },
  ],
  "two_factor.secret": [
    { version: UNVERSIONED, value: sealed.betterAuth.bare as string },
    { version: "2", value: sealed.betterAuth.version2 as string },
  ],
  "usage_consumer_binding.value_hmac": [{ version: "1", value: "ab".repeat(32) }],
};
const EVERY_KEY = {
  APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS: JSON.stringify({ "1": testKey(1), "2": testKey(2) }),
  AUTH_CONFIG_ENC_KEY: testKey(1),
  APIOME_LINKED_ACCOUNT_TOKEN_ENCRYPTION_KEYS: JSON.stringify(tokens.keys),
  APIOME_WEBHOOK_SIGNING_SECRET_ENCRYPTION_KEY: testKey(1).replaceAll("+", "-").replaceAll("/", "_"),
  BETTER_AUTH_SECRET: "apiome-db-test-secret-1",
  BETTER_AUTH_SECRETS: "2:apiome-db-test-secret-2",
};

describe("checkEncryptionKeys", () => {
  it("opens what each service sealed, in every format", async () => {
    const needed = await checkEncryptionKeys(fakeDatabase(EVERY_FORMAT), EVERY_KEY);

    expect(needed.map((key) => `${key.setting} ${key.version} ${key.values} ${key.status}`)).toEqual([
      "BETTER_AUTH_SECRET 2 1 ok",
      "BETTER_AUTH_SECRET unversioned 1 ok",
      "AUTH_CONFIG_ENC_KEY default 1 ok",
      "APIOME_LINKED_ACCOUNT_TOKEN_ENCRYPTION_KEYS 1 3 ok",
      "APIOME_LINKED_ACCOUNT_TOKEN_ENCRYPTION_KEYS 2 2 ok",
      "APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS 2 1 ok",
      "APIOME_WEBHOOK_SIGNING_SECRET_ENCRYPTION_KEY unversioned 1 ok",
    ]);
    expect(encryptionKeyChecks(needed)).toEqual([
      { name: "encryption keys", expected: "7 needed", actual: "7 held", ok: true },
    ]);
  });

  it("names every key as missing when no setting is given", async () => {
    const needed = await checkEncryptionKeys(fakeDatabase(EVERY_FORMAT), {});
    expect(needed).toHaveLength(7);
    expect(needed.every((key) => key.status === "missing")).toBe(true);
  });

  it("names the version when the settings hold only another one", async () => {
    const needed = await checkEncryptionKeys(fakeDatabase(EVERY_FORMAT), {
      ...EVERY_KEY,
      APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS: JSON.stringify({ "1": testKey(1) }),
    });
    expect(encryptionKeyChecks(needed).slice(1)).toEqual([
      {
        name: "encryption key APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS version 2",
        expected: "opens 1 stored value(s)",
        actual: "missing from the settings",
        ok: false,
      },
    ]);
  });

  it("does not accept another key under the right version", async () => {
    const other = crypto.randomBytes(32).toString("base64");
    const needed = await checkEncryptionKeys(fakeDatabase(EVERY_FORMAT), {
      APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS: JSON.stringify({ "2": other }),
      AUTH_CONFIG_ENC_KEY: other,
      APIOME_LINKED_ACCOUNT_TOKEN_ENCRYPTION_KEYS: JSON.stringify({ "1": other, "2": other }),
      APIOME_WEBHOOK_SIGNING_SECRET_ENCRYPTION_KEY: other,
      BETTER_AUTH_SECRET: "another-secret",
      BETTER_AUTH_SECRETS: "2:another-secret",
    });
    expect(needed).toHaveLength(7);
    expect(needed.every((key) => key.status === "wrong")).toBe(true);
  });

  it("reads AUTH_CONFIG_ENC_KEY as a map, and a bare key under its active id", async () => {
    const database = fakeDatabase({
      "auth_provider_config.client_secret_encrypted": EVERY_FORMAT["auth_provider_config.client_secret_encrypted"],
    });
    const status = async (env: NodeJS.ProcessEnv) => (await checkEncryptionKeys(database, env))[0]?.status;
    expect(await status({ AUTH_CONFIG_ENC_KEY: JSON.stringify({ default: testKey(1) }) })).toBe("ok");
    expect(await status({ AUTH_CONFIG_ENC_KEY: testKey(1), AUTH_CONFIG_ENC_ACTIVE_KEY_ID: "2027" })).toBe("missing");
  });

  it.each([
    ["APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS", "secret-not-json"],
    ["APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS", '{"2": "secret-too-short"}'],
    ["AUTH_CONFIG_ENC_KEY", "secret-too-short"],
    ["APIOME_WEBHOOK_SIGNING_SECRET_ENCRYPTION_KEY", "secret-too-short"],
    ["BETTER_AUTH_SECRETS", "secret-without-version"],
  ])("reports a malformed %s without printing it", async (setting, value) => {
    const needed = await checkEncryptionKeys(fakeDatabase(EVERY_FORMAT), { ...EVERY_KEY, [setting]: value });
    const failed = needed.filter((key) => key.status !== "ok");
    expect(failed.length).toBeGreaterThan(0);
    expect(describeKeyStatus(failed[0]!)).toMatch(/^not readable: /);
    expect(JSON.stringify(needed)).not.toContain("secret-");
  });

  it("never returns a key", async () => {
    const needed = await checkEncryptionKeys(fakeDatabase(EVERY_FORMAT), EVERY_KEY);
    const output = JSON.stringify([needed, encryptionKeyChecks(needed)]);
    for (const secret of [testKey(1), testKey(2), ...Object.values<string>(tokens.keys), "apiome-db-test-secret"]) {
      expect(output).not.toContain(secret);
    }
  });

  it("needs no key for an empty or older database", async () => {
    expect(await checkEncryptionKeys(fakeDatabase({}), {})).toEqual([]);
    expect(await checkEncryptionKeys(fakeDatabase({ "pact_secret.secret_ciphertext": [] }), {})).toEqual([]);
  });
});

describe("the list of key settings", () => {
  const listed = KEY_SETTINGS.map((entry) => entry.setting);

  it("holds every encryption key setting apiome-rest reads", () => {
    const config = read("apiome-rest/src/app/config.py");
    const settings = [...config.matchAll(/"([A-Z][A-Z0-9_]*_(?:ENCRYPTION_KEYS?|ENC_KEY))"/g)].map((m) => m[1]!);
    const names = new Set(settings.filter((name) => name !== "APIOME_AUTH_CONFIG_ENC_KEY")); // an alias
    expect(names.size).toBeGreaterThanOrEqual(8);
    expect(
      [...names].filter((name) => !listed.includes(name)),
      "add the setting to KEY_SETTINGS (src/backup/encryption-keys.ts) and to docs/runbooks/BACKUP_AND_DR.md §3.6",
    ).toEqual([]);
  });

  it("covers every binary column of a migration that is named as sealed", () => {
    const scripts = path.join(PACKAGE_ROOT, "scripts");
    const sealedName = /\b(\w*(?:encrypted|ciphertext|sealed|_enc\b)\w*)\s+BYTEA/gi;
    const found = new Set<string>();
    for (const file of fs.readdirSync(scripts).filter((name) => name.endsWith(".sql"))) {
      const sql = fs.readFileSync(path.join(scripts, file), "utf8").replace(/--.*$/gm, "");
      for (const match of sql.matchAll(sealedName)) found.add(match[1]!);
    }
    const covered = new Set(KEY_SETTINGS.flatMap((entry) => entry.columns.map((column) => column.column)));
    expect(found.size).toBeGreaterThanOrEqual(10);
    expect([...found].filter((column) => !covered.has(column))).toEqual([]);
  });

  it("is what the backup guide tells the operator to save", () => {
    const guide = read("docs/runbooks/BACKUP_AND_DR.md");
    const section = guide.slice(guide.indexOf("### 3.6 "), guide.indexOf("### 3.7 "));
    expect(listed.filter((setting) => !section.includes(`\`${setting}\``))).toEqual([]);
  });

  it("is given to the production backup container, so the drill there can check it", () => {
    const compose = read("docker-compose.prod.yml");
    const service = compose.slice(compose.indexOf("\n  backup:\n"), compose.indexOf("\nvolumes:\n"));
    const needed = [...listed, "BETTER_AUTH_SECRETS", "AUTH_CONFIG_ENC_ACTIVE_KEY_ID"];
    expect(needed.filter((setting) => !service.includes(`${setting}: \${${setting}:-}`))).toEqual([]);
  });

  it("is saved during the first setup in the deploy guide", () => {
    const guide = read("docs/runbooks/PRODUCTION_DEPLOY.md");
    const setup = guide.slice(guide.indexOf("## 3. One-time setup"), guide.indexOf("## 4. First deploy"));
    expect(setup).toMatch(/### 3\.2 Save the keys/);
    expect(setup).toContain("backup keys");
  });
});
