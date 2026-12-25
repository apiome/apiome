/**
 * The audit trail of the admin CLI (RDB-11, #7780).
 *
 * Every command that changes a user, a tenant, a membership or an API key appends one row to
 * `apiome.access_audit` in the transaction that makes the change, so neither exists without the
 * other. The CLI signs in with database credentials, not as a person, so `actor_id` is NULL and the
 * actions are named `cli.*`.
 *
 * The ledger is hash-chained per tenant (V120). A row must hash exactly like the ones apiome-rest
 * writes (`Database._append_access_audit`, apiome-rest/src/app/database.py), or a check of the
 * chain would report the CLI's rows as tampered with.
 */

import crypto from "node:crypto";

import type pg from "pg";

/** `actor_label` of every row the CLI writes. */
export const CLI_ACTOR_LABEL = "apiome-db CLI";

/** `source` of every row the CLI writes. */
export const CLI_AUDIT_SOURCE = "cli";

/** Longest `target` the column holds (V120: VARCHAR(512)). */
const TARGET_LIMIT = 512;

/** What a CLI command did. */
export type CliAction =
  | "cli.user.created"
  | "cli.user.password_reset"
  | "cli.user.deleted"
  | "cli.tenant.created"
  | "cli.tenant.deleted"
  | "cli.tenant.sample_provisioned"
  | "cli.member.added"
  | "cli.member.removed"
  | "cli.member.admin_granted"
  | "cli.member.admin_revoked"
  | "cli.api_key.created"
  | "cli.api_key.revoked";

/** A JSON value an audit row's `detail` may hold. Numbers must be integers (see `canonicalJson`). */
export type AuditValue =
  | string
  | number
  | boolean
  | null
  | AuditValue[]
  | { [key: string]: AuditValue };

/** One audit row to append. */
export type CliAuditEntry = {
  /**
   * The tenant whose chain the row extends, or null for the tenant-less chain: changes to user
   * accounts, and a tenant's hard delete (its own rows are deleted with it).
   */
  tenantId: string | null;
  action: CliAction;
  /** What was changed: an email, a tenant slug or a key name. */
  target: string;
  /** Structured context. Never a password, a key or a hash. */
  detail: { [key: string]: AuditValue };
};

/**
 * Serialize a value the way Python's `json.dumps(value, sort_keys=True)` does: sorted keys, `", "`
 * and `": "` separators, and everything outside printable ASCII escaped. The entry hash covers this
 * text, so it has to match apiome-rest's byte for byte. Integers only: the two languages print
 * other numbers differently.
 *
 * @param value - the value to serialize.
 * @returns its canonical JSON text.
 */
export function canonicalJson(value: AuditValue): string {
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(", ")}]`;
  if (value !== null && typeof value === "object") {
    const members = Object.keys(value)
      .sort()
      .map((key) => `${canonicalJson(key)}: ${canonicalJson(value[key] as AuditValue)}`);
    return `{${members.join(", ")}}`;
  }
  return JSON.stringify(value).replace(
    /[\u007f-\uffff]/g,
    (char) => `\\u${char.charCodeAt(0).toString(16).padStart(4, "0")}`,
  );
}

/**
 * Append one hash-chained row to `apiome.access_audit`. Runs in the caller's transaction and throws
 * on failure, so a change that cannot be recorded is not made.
 *
 * `created_at` is the clock, not the transaction's start (the column default): the chain is read in
 * `created_at` order, and one command can append several rows in one transaction.
 *
 * @param tx - the connection, inside the transaction that makes the change.
 * @param entry - what to record.
 */
export async function appendCliAudit(tx: pg.Client, entry: CliAuditEntry): Promise<void> {
  const { tenantId, action } = entry;
  const target = entry.target.slice(0, TARGET_LIMIT);
  const detail = canonicalJson(entry.detail);
  // Two forms rather than `IS NOT DISTINCT FROM`, which no index can serve.
  const head = await tx.query<{ entry_hash: string | null }>(
    `SELECT entry_hash FROM apiome.access_audit
      WHERE ${tenantId === null ? "tenant_id IS NULL" : "tenant_id = $1"}
      ORDER BY created_at DESC, id DESC LIMIT 1`,
    tenantId === null ? [] : [tenantId],
  );
  const prevHash = head.rows[0]?.entry_hash ?? null;
  const payload = [prevHash ?? "", tenantId ?? "", CLI_ACTOR_LABEL, action, target, detail].join("|");
  const entryHash = crypto.createHash("sha256").update(payload, "utf8").digest("hex");
  await tx.query(
    `INSERT INTO apiome.access_audit
       (tenant_id, actor_id, actor_label, action, target, source, detail, prev_hash, entry_hash, created_at)
     VALUES ($1, NULL, $2, $3, $4, $5, $6::jsonb, $7, $8, clock_timestamp())`,
    [tenantId, CLI_ACTOR_LABEL, action, target, CLI_AUDIT_SOURCE, detail, prevHash, entryHash],
  );
}
