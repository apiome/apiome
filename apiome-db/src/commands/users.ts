import type pg from "pg";

import { appendCliAudit } from "../audit.js";
import { CliError } from "../errors.js";
import { isUniqueViolation, resolveUser, withTransaction } from "../db.js";
import { note, printRecord, printRows, type OutputMode } from "../output.js";
import { hashPassword } from "../secrets.js";
import { countUserReferences } from "../user-references.js";
import { confirmDestructive, isValidEmail, normalizeEmail } from "../util.js";
import { grantFreeTierEntitlement, revokeUserSessions, upsertCredentialAccount } from "./user-credentials.js";

export type PasswordInput = { plaintext: string; generated: boolean };

export type CreateUserInput = {
  name: string;
  email: string;
  password: PasswordInput;
  verified: boolean;
  enabled: boolean;
};

/**
 * Create a user who can sign in with the given password.
 *
 * One transaction writes the `users` row, the Better Auth credential `account` row that sign-in
 * reads (RDB-6, #7775) and the Free-plan `user_entitlements` row self sign-up gives every user.
 * The generated password, if any, is printed only after the commit.
 *
 * @param client - an open connection.
 * @param input - the user's name, email, password and flags.
 * @param mode - output mode.
 * @throws CliError on an invalid email or an email already in use.
 */
export async function createUser(
  client: pg.Client,
  input: CreateUserInput,
  mode: OutputMode,
): Promise<void> {
  if (!isValidEmail(input.email)) {
    throw new CliError(`Invalid email: ${input.email}`);
  }
  const email = normalizeEmail(input.email);
  const passwordHash = await hashPassword(input.password.plaintext);
  let row: Record<string, unknown>;
  try {
    row = await withTransaction(client, async (tx) => {
      const res = await tx.query(
        `INSERT INTO apiome.users (name, email, password, verified, enabled)
         VALUES ($1, $2, $3, $4, $5)
         RETURNING id, name, email, verified, enabled, created_at`,
        [input.name, email, passwordHash, input.verified, input.enabled],
      );
      const created = res.rows[0] as Record<string, unknown> & { id: string };
      await upsertCredentialAccount(tx, {
        userId: created.id,
        passwordHash,
        email,
        verified: input.verified,
      });
      await grantFreeTierEntitlement(tx, created.id);
      await appendCliAudit(tx, {
        tenantId: null,
        action: "cli.user.created",
        target: email,
        detail: { user_id: created.id, verified: input.verified, enabled: input.enabled },
      });
      return created;
    });
  } catch (err) {
    if (isUniqueViolation(err)) {
      throw new CliError(`A user with email ${input.email} already exists.`);
    }
    throw err;
  }
  if (input.password.generated) {
    note("Generated password (store it now — it is not recoverable):");
    process.stdout.write(`${input.password.plaintext}\n`);
  }
  printRecord(mode, row);
}

export async function listUsers(
  client: pg.Client,
  opts: { all: boolean },
  mode: OutputMode,
): Promise<void> {
  const where = opts.all ? "" : "WHERE deleted_at IS NULL";
  const res = await client.query(
    `SELECT id, email, name, verified, enabled, created_at, deleted_at
     FROM apiome.users ${where}
     ORDER BY created_at`,
  );
  printRows(mode, res.rows as Record<string, unknown>[], [
    { key: "id", label: "ID" },
    { key: "email", label: "Email" },
    { key: "name", label: "Name" },
    { key: "verified", label: "Verified" },
    { key: "enabled", label: "Enabled" },
    { key: "created_at", label: "Created" },
  ]);
}

/**
 * Replace a user's password (break-glass reset).
 *
 * One transaction writes the new hash to `users.password` and to the Better Auth credential
 * `account` row sign-in reads (creating the row if the user has none), then ends every session the
 * user holds, so the old password stops working and nobody stays signed in on it (RDB-6, #7775).
 *
 * @param client - an open connection.
 * @param ref - the user's email or id.
 * @param password - the new password.
 * @param mode - output mode.
 * @throws CliError when the user is not found.
 */
export async function setUserPassword(
  client: pg.Client,
  ref: string,
  password: PasswordInput,
  mode: OutputMode,
): Promise<void> {
  const user = await resolveUser(client, ref);
  const passwordHash = await hashPassword(password.plaintext);
  const sessionsRevoked = await withTransaction(client, async (tx) => {
    const res = await tx.query<{ email: string; verified: boolean | null }>(
      `UPDATE apiome.users SET password = $1, updated_at = CURRENT_TIMESTAMP
       WHERE id = $2
       RETURNING email, verified`,
      [passwordHash, user.id],
    );
    const updated = res.rows[0];
    await upsertCredentialAccount(tx, {
      userId: user.id,
      passwordHash,
      email: updated?.email ?? user.email,
      verified: Boolean(updated?.verified),
    });
    const revoked = await revokeUserSessions(tx, user.id);
    await appendCliAudit(tx, {
      tenantId: null,
      action: "cli.user.password_reset",
      target: user.email,
      detail: { user_id: user.id, sessions_revoked: revoked },
    });
    return revoked;
  });
  if (password.generated) {
    note("Generated password (store it now — it is not recoverable):");
    process.stdout.write(`${password.plaintext}\n`);
  }
  printRecord(mode, { id: user.id, email: user.email, updated: true, sessions_revoked: sessionsRevoked });
}

/**
 * Delete a user.
 *
 * Without `hard` the row stays, marked deleted, and `apiome.soft_delete_user` (V516, shared with
 * apiome-ui) releases its email address, phone number and sign-ins and ends its sessions, so the
 * person can sign up again (RDB-7, #7776). It also removes the user's tenant memberships and license,
 * and refuses the only administrator of a live tenant (RCU-4, #7808). There is no way back: a new
 * sign-up is a new account.
 *
 * `hard` is only for an account nothing refers to (RDB-13, #7782): one that created, changed or
 * administers something keeps its row, so that the record still says who it was.
 *
 * @param client - an open connection.
 * @param ref - the user's email or id.
 * @param opts - `hard` removes the row; `yes` skips the confirmation.
 * @param mode - output mode.
 * @throws CliError when there is no such live user, or `hard` names an account that owns something;
 *   the database's error when the user is the only administrator of a live tenant.
 */
export async function deleteUser(
  client: pg.Client,
  ref: string,
  opts: { hard: boolean; yes: boolean },
  mode: OutputMode,
): Promise<void> {
  const user = await resolveUser(client, ref);
  if (opts.hard) {
    const references = await countUserReferences(client, user.id);
    if (references.length > 0) {
      const list = references.map((r) => `${r.table} (${r.rows})`).join(", ");
      throw new CliError(`User ${user.email} cannot be hard-deleted: rows refer to the account in ${list}.`, {
        hint: "Delete the user without --hard: that releases the email address, phone number and sign-ins, and keeps the row.",
      });
    }
  }
  const action = opts.hard
    ? "HARD-DELETE (permanent)"
    : "Soft-delete (releases the email address, phone number and sign-ins; removes tenant memberships and license)";
  const ok = await confirmDestructive(`${action} user ${user.email} (${user.id})?`, opts.yes);
  if (!ok) {
    note("Aborted.");
    return;
  }
  const deleted = opts.hard ? "hard" : "soft";
  await withTransaction(client, async (tx) => {
    if (opts.hard) {
      await tx.query("DELETE FROM apiome.users WHERE id = $1", [user.id]);
    } else {
      const res = await tx.query<{ deleted: boolean }>(
        "SELECT apiome.soft_delete_user($1) AS deleted",
        [user.id],
      );
      // Someone else deleted the user after it was looked up.
      if (!res.rows[0]?.deleted) throw new CliError(`User not found: ${ref}`);
    }
    await appendCliAudit(tx, {
      tenantId: null,
      action: "cli.user.deleted",
      target: user.email,
      detail: { user_id: user.id, mode: deleted },
    });
  });
  printRecord(mode, { id: user.id, email: user.email, deleted });
}
