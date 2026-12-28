/**
 * The rows sign-in reads, written alongside `apiome.users` by the admin CLI (RDB-6, #7775).
 *
 * Better Auth's email/password sign-in reads the bcrypt hash off the `apiome.account` row with
 * `providerId = 'credential'` (V199 / V200, docs/BETTER_AUTH_MIGRATION.md §2.3), not off
 * `users.password`. A user the CLI creates or re-passwords must therefore get that row too, in the
 * same transaction, or the printed password is rejected at sign-in (and, on a reset, the old one
 * keeps working). These helpers mirror the shapes the dev seed (`seed/dev/008`, `009`) and
 * apiome-ui (`lib/db/credential-account.ts`, `lib/db/oauth-signup.ts`) already write.
 *
 * Every helper takes the caller's client and runs one statement; the caller owns the transaction.
 */

import crypto from "node:crypto";

import type pg from "pg";

/** The literal `providerId` Better Auth uses for the email/password account row. */
export const CREDENTIAL_PROVIDER_ID = "credential";

/** What the credential account row is built from. */
export type CredentialAccountInput = {
  /** The user's id (UUID); also the row's `accountId` — a credential account is self-owned. */
  userId: string;
  /** The bcrypt hash just written to `users.password` (copied verbatim, never re-hashed). */
  passwordHash: string;
  /** The user's email, stored as `provider_email`. */
  email: string;
  /** Whether the email is verified, stored as `email_verified`. */
  verified: boolean;
};

/**
 * Insert the user's credential account row, or replace the hash on the one already there.
 *
 * Keyed on `("providerId", "accountId")` (unique since V199), so there is at most one credential
 * row per user and a repeated call converges on the latest hash.
 *
 * @param client - the connection (inside the caller's transaction).
 * @param input - the user, the hash and the email facts to store.
 * @returns nothing; throws on a database error so the caller's transaction rolls back.
 */
export async function upsertCredentialAccount(
  client: pg.Client,
  input: CredentialAccountInput,
): Promise<void> {
  await client.query(
    `INSERT INTO apiome.account (
       "id", "userId", "accountId", "providerId", "password",
       "createdAt", "updatedAt", provider_email, email_verified
     )
     VALUES ($1, $2, $3, $4, $5, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, $6, $7)
     ON CONFLICT ("providerId", "accountId")
     DO UPDATE SET "password" = EXCLUDED."password", "updatedAt" = CURRENT_TIMESTAMP`,
    [
      crypto.randomUUID(),
      input.userId,
      input.userId,
      CREDENTIAL_PROVIDER_ID,
      input.passwordHash,
      input.email,
      input.verified,
    ],
  );
}

/**
 * End every Better Auth session the user holds, so a password reset signs them out everywhere.
 *
 * @param client - the connection (inside the caller's transaction).
 * @param userId - the user's id (UUID).
 * @returns how many sessions were removed.
 */
export async function revokeUserSessions(client: pg.Client, userId: string): Promise<number> {
  const res = await client.query('DELETE FROM apiome.session WHERE "userId" = $1', [userId]);
  return res.rowCount ?? 0;
}

/**
 * Give the user the Free plan (1 workspace, 5 projects, 5 API Library items, unlimited versions; #8116,
 * #8118), as self sign-up does (`insertFreeTierEntitlements`, apiome-ui/lib/db/plan-entitlements.ts). A user who already holds an entitlement keeps it.
 *
 * @param client - the connection (inside the caller's transaction).
 * @param userId - the user's id (UUID).
 * @returns `true` when a row was inserted; `false` when the user already had one or the catalog
 *   has no Free license.
 */
export async function grantFreeTierEntitlement(client: pg.Client, userId: string): Promise<boolean> {
  const res = await client.query(
    `INSERT INTO apiome.user_entitlements (user_id, plan_code, max_tenants, max_projects, max_library_items, max_versions, license_id)
     SELECT $1, l.license_type, 1, 5, 5, -1, l.id
     FROM apiome.licenses l
     WHERE l.name = 'Free' AND l.license_type = 'free'
     LIMIT 1
     ON CONFLICT (user_id) DO NOTHING`,
    [userId],
  );
  return (res.rowCount ?? 0) > 0;
}
