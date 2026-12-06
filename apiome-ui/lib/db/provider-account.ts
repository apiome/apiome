/**
 * Better Auth `account` rows for provider identities (#7823).
 *
 * The account-resolution engine binds a provider identity to a user in
 * `apiome.external_auth_providers` and decides every sign-in from that binding. Better Auth, which
 * creates the session once the engine admits, looks the identity up in its own `apiome.account`
 * table by `(providerId, accountId)`. When no row is there it falls back to a lookup **by e-mail**,
 * and may link the identity to whichever user holds that address. A binding with no matching
 * `account` row is therefore an account-takeover path, so the two tables must agree:
 *
 *   - {@link syncProviderAccountRow} — make the row for an identity point at the user the engine
 *     bound it to. Run when an identity is linked and on every admitted provider sign-in (which also
 *     repairs bindings made before this module existed).
 *   - {@link deleteProviderAccountRow} — remove the row when the identity is unlinked, inside the
 *     unlink's transaction.
 *
 * The binding in `external_auth_providers` is the source of truth. A row that disagrees with it —
 * the identity's row owned by another user, or another row for this provider owned by this user —
 * is stale (left by an earlier unlink) and removed. The credential row (`providerId='credential'`,
 * `credential-account.ts`) is never touched.
 *
 * No `'use server'` directive: an internal DB utility, not a server action.
 */

import { LINKABLE_PROVIDERS } from '../auth/account-resolution';

// `lib/db/db` is CommonJS (`module.exports = pool`); pulled in with require like every other consumer.
// eslint-disable-next-line @typescript-eslint/no-require-imports
const connectionPool = require('./db');
// eslint-disable-next-line @typescript-eslint/no-require-imports
const crypto = require('crypto');

/** The minimal query surface of a pool or a checked-out client. */
export interface Queryable {
  query: (text: string, values?: unknown[]) => Promise<{ rowCount?: number | null; rows: Record<string, unknown>[] }>;
}

/**
 * Make `apiome.account` hold exactly one row for `(provider, providerUserId)`, owned by `userId`.
 *
 * Removes stale rows first (the identity's row owned by someone else; this user's row for the same
 * provider under another account id), then inserts the row, or keeps it when it already points at
 * `userId`. Never throws.
 *
 * @param userId The user the engine bound the identity to.
 * @param provider The provider slug; only OAuth providers in `LINKABLE_PROVIDERS` are written.
 * @param providerUserId The provider's stable account id (`external_auth_providers.provider_user_id`).
 * @param db The pool or client to run on (injectable for tests); defaults to the shared pool.
 * @returns True when the row now points at `userId`; false for an unsupported provider, a missing
 *   argument, a database error, or a concurrent write that left the row with another user.
 */
export async function syncProviderAccountRow(
  userId: string,
  provider: string,
  providerUserId: string,
  db: Queryable = connectionPool
): Promise<boolean> {
  if (!userId || !providerUserId || !LINKABLE_PROVIDERS.has(provider)) return false;
  try {
    await db.query(
      `DELETE FROM apiome.account
        WHERE "providerId" = $1
          AND (("accountId" = $2 AND "userId" <> $3) OR ("userId" = $3 AND "accountId" <> $2))`,
      [provider, providerUserId, userId]
    );
    const written = await db.query(
      `INSERT INTO apiome.account ("id", "userId", "accountId", "providerId", "createdAt", "updatedAt")
       VALUES ($1, $2, $3, $4, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
       ON CONFLICT ("providerId", "accountId")
       DO UPDATE SET "updatedAt" = CURRENT_TIMESTAMP
         WHERE apiome.account."userId" = EXCLUDED."userId"
       RETURNING "userId"`,
      [crypto.randomUUID(), userId, providerUserId, provider]
    );
    return (written.rowCount ?? 0) === 1 && written.rows[0]?.userId === userId;
  } catch (error) {
    console.error(
      `[provider-account] Failed to sync the ${provider} account row:`,
      error instanceof Error ? error.message : error
    );
    return false;
  }
}

/**
 * Remove the `apiome.account` row of an identity being unlinked from `userId`.
 *
 * Runs on the caller's client so it commits or rolls back with the unlink. Errors propagate, so a
 * failed delete rolls the unlink back rather than leaving the row behind.
 *
 * @param client The unlink transaction's client.
 * @param userId The user the identity is being unlinked from.
 * @param provider The provider slug.
 * @param providerUserId The provider's stable account id.
 * @returns Resolves when the row (if any) is gone.
 */
export async function deleteProviderAccountRow(
  client: Queryable,
  userId: string,
  provider: string,
  providerUserId: string
): Promise<void> {
  if (!userId || !provider || !providerUserId || provider === 'credential') return;
  await client.query(
    `DELETE FROM apiome.account WHERE "providerId" = $1 AND "accountId" = $2 AND "userId" = $3`,
    [provider, providerUserId, userId]
  );
}
