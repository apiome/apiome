/**
 * Database calls for email sign-up verification (SGN-1.1, #5650; table V313).
 *
 * A sign-up for a new address is only a row of `email_verification_token` until its link is opened
 * (#7828, V515): no `users` row exists, so nobody can hold an address they do not read the mail of.
 *
 * Deliberately **not** a `'use server'` module: these functions take user ids and token hashes
 * the caller has already authorised, so they must never become client-callable server actions.
 * They are reached only through `lib/auth/email-signup-actions.ts`, which validates its input.
 */

import crypto from 'crypto';

import {
  classifyVerificationToken,
  type VerificationTokenState,
} from '../auth/email-signup';
import { insertFreeTierEntitlements } from './plan-entitlements';
import { rollbackWith, withTransaction, type TransactionClient } from './with-transaction';

// `lib/db/db` is a CommonJS module (`module.exports = pool`), like every other lib/db consumer.
// eslint-disable-next-line @typescript-eslint/no-require-imports
const connectionPool = require('./db');
// eslint-disable-next-line @typescript-eslint/no-require-imports
const bcrypt = require('bcrypt');

/** The Better Auth provider id of the email-and-password login (`lib/db/credential-account.ts`). */
const CREDENTIAL_PROVIDER_ID = 'credential';

/**
 * What a sign-up submitted with its link: the password (as a bcrypt hash) and display name.
 *
 * A link is bound to the sign-up that produced it. Opening it asks for that password, and on a match
 * the hash becomes the account's credential — so a link sent because someone *else* signed up with
 * your address cannot leave their password on your account (pre-hijacking, RC6 security review).
 */
export interface PendingSignup {
  /** bcrypt hash of the submitted password. */
  passwordHash: string;
  /** The submitted display name. */
  name: string;
}

/**
 * Whose sign-up a link confirms: an unverified account that exists already, or — for a new address —
 * the canonical (trimmed, lowercased) address the account will be created with.
 */
export type SignupOwner = { userId: string } | { email: string };

/**
 * The SQL condition that selects an owner's links, with the owner as `$1`.
 *
 * @param owner Whose links.
 * @returns The condition and the value of `$1`.
 */
function ownedBy(owner: SignupOwner): { condition: string; value: string } {
  return 'userId' in owner
    ? { condition: 'user_id = $1', value: owner.userId }
    : { condition: 'user_id IS NULL AND pending_email = $1', value: owner.email };
}

/** The facts about an existing account the sign-up flow needs. */
export interface SignupAccount {
  id: string;
  name: string;
  email: string;
  verified: boolean;
  enabled: boolean;
}

/**
 * The live (not soft-deleted) account holding a canonical email, if any.
 *
 * Matches case-insensitively, as every other email lookup does (V180 canonical storage).
 *
 * @param canonicalEmail Trimmed, lowercased address.
 * @returns The account, or `null`.
 */
export async function findSignupAccount(canonicalEmail: string): Promise<SignupAccount | null> {
  const result = await connectionPool.query(
    `SELECT id, name, email, verified, enabled
       FROM apiome.users
      WHERE lower(email) = $1 AND deleted_at IS NULL
      LIMIT 1`,
    [canonicalEmail]
  );
  if (!result.rowCount) return null;
  const row = result.rows[0];
  return {
    id: row.id,
    name: row.name,
    email: row.email,
    verified: Boolean(row.verified),
    enabled: Boolean(row.enabled),
  };
}

/**
 * Store a new verification token for a sign-up, retiring its owner's unused ones.
 *
 * One transaction, so an owner never has two live links: the newest email is the one that works.
 *
 * @param owner The unverified account, or the address of a sign-up that has none yet.
 * @param tokenHash From `generateVerificationToken`.
 * @param expiresAt When the link stops working.
 * @param pending The password and name submitted with this sign-up; omitted only for a link to an
 *   existing account issued without one (it then falls back to the stored password when redeemed).
 */
export async function issueVerificationToken(
  owner: SignupOwner,
  tokenHash: string,
  expiresAt: Date,
  pending: PendingSignup | null = null
): Promise<void> {
  const { condition, value } = ownedBy(owner);
  await withTransaction(async (client) => {
    await client.query(
      `DELETE FROM apiome.email_verification_token WHERE ${condition} AND used_at IS NULL`,
      [value]
    );
    await client.query(
      `INSERT INTO apiome.email_verification_token
         (user_id, pending_email, token_hash, expires_at, pending_password_hash, pending_name)
       VALUES ($1, $2, $3, $4, $5, $6)`,
      [
        'userId' in owner ? owner.userId : null,
        'email' in owner ? owner.email : null,
        tokenHash,
        expiresAt,
        pending?.passwordHash ?? null,
        pending?.name ?? null,
      ]
    );
  });
}

/**
 * The pending sign-up of an owner's newest link, if any — what a resend carries forward, since the
 * resend form never sees the password.
 *
 * @param owner The unverified account, or the address of a sign-up that has none yet.
 * @returns The newest link's pending password and name, or `null` when no link carries one.
 */
export async function findPendingSignup(owner: SignupOwner): Promise<PendingSignup | null> {
  const { condition, value } = ownedBy(owner);
  const result = await connectionPool.query(
    `SELECT pending_password_hash, pending_name
       FROM apiome.email_verification_token
      WHERE ${condition} AND pending_password_hash IS NOT NULL
      ORDER BY created_at DESC
      LIMIT 1`,
    [value]
  );
  if (!result.rowCount) return null;
  const row = result.rows[0];
  return { passwordHash: row.pending_password_hash, name: row.pending_name ?? '' };
}

/** What redeeming a link did. */
export interface RedeemResult {
  /**
   * The link's state; `password-mismatch` when the password is not the one this sign-up set, and
   * `signup-closed` when the sign-up policy no longer admits the address.
   */
  state: VerificationTokenState | 'password-mismatch' | 'signup-closed';
  /** The verified user, only when `state` is `valid`. */
  userId: string | null;
}

/**
 * Find or create the account of a sign-up that had none when its link was sent.
 *
 * The address may have got an account since, for example through a provider sign-in. A confirmed or
 * disabled one is left alone; an unverified one is confirmed by this link.
 *
 * @param client The redemption's transaction.
 * @param email The sign-up's canonical address.
 * @param pending The sign-up's password hash and name.
 * @param admits Whether the sign-up policy lets this address have a new account.
 * @returns The account to confirm, or the state to refuse the link with.
 */
async function accountForPendingSignup(
  client: TransactionClient,
  email: string,
  pending: PendingSignup,
  admits: (email: string) => boolean
): Promise<{ userId: string } | { refused: RedeemResult['state'] }> {
  const existing = await client.query(
    `SELECT id, verified, enabled FROM apiome.users WHERE lower(email) = $1 AND deleted_at IS NULL LIMIT 1`,
    [email]
  );
  if (existing.rowCount) {
    const account = existing.rows[0];
    if (!account.enabled) return { refused: 'invalid' };
    return account.verified ? { refused: 'used' } : { userId: account.id };
  }
  if (!admits(email)) return { refused: 'signup-closed' };
  const created = await client.query(
    `INSERT INTO apiome.users (name, email, password, verified, enabled)
     VALUES ($1, $2, $3, TRUE, TRUE)
     RETURNING id`,
    [pending.name, email, pending.passwordHash]
  );
  const userId: string = created.rows[0].id;
  await insertFreeTierEntitlements(userId, client);
  return { userId };
}

/**
 * Redeem a verification link: check the password, then create or verify the account, atomically.
 *
 * The link proves the person reads the address's mail; the password proves they made *this*
 * sign-up. On a match, in one transaction:
 *
 * - the account is created when the sign-up has none yet (#7828);
 * - the link is marked used and the account verified;
 * - the link's password hash becomes the account's only credential — `users.password` **and** the
 *   Better Auth `account` row — and its name the account's name, replacing whatever an earlier,
 *   unconfirmed sign-up for the address stored there;
 * - the user's other unused links are deleted and every session is revoked.
 *
 * A wrong password leaves everything as it was (the link stays usable). The row is locked
 * (`FOR UPDATE`) so two simultaneous clicks cannot both succeed. A disabled or soft-deleted account
 * is treated as an invalid link, never verified. A link issued before V318 carries no pending hash
 * and is checked against the stored password instead.
 *
 * @param tokenHash Hash of the token from the link.
 * @param password The password the person entered.
 * @param admits Whether the sign-up policy lets an address have a new account. Asked only when this
 *   link would create one.
 * @param now Current time; injectable for tests.
 * @returns The link's state and, when valid, the user it verified.
 */
export async function redeemVerificationToken(
  tokenHash: string,
  password: string,
  admits: (email: string) => boolean,
  now: Date = new Date()
): Promise<RedeemResult> {
  return withTransaction<RedeemResult>(async (client) => {
    const found = await client.query(
      `SELECT t.id, t.user_id, t.expires_at, t.used_at, t.pending_password_hash, t.pending_name,
              t.pending_email, u.password AS stored_password
         FROM apiome.email_verification_token t
         LEFT JOIN apiome.users u ON u.id = t.user_id
        WHERE t.token_hash = $1
          AND (t.user_id IS NULL OR (u.deleted_at IS NULL AND u.enabled))
        FOR UPDATE OF t`,
      [tokenHash]
    );
    const row = found.rowCount
      ? {
          expiresAt: new Date(found.rows[0].expires_at),
          usedAt: found.rows[0].used_at ? new Date(found.rows[0].used_at) : null,
        }
      : null;
    const state = classifyVerificationToken(row, now);
    if (state !== 'valid') {
      return rollbackWith<RedeemResult>({ state, userId: null });
    }
    const link = found.rows[0];
    const passwordHash: string | null = link.pending_password_hash ?? link.stored_password ?? null;
    const matches =
      typeof passwordHash === 'string' && passwordHash.length > 0 && (await bcrypt.compare(password, passwordHash));
    if (!matches) {
      return rollbackWith<RedeemResult>({ state: 'password-mismatch', userId: null });
    }
    const account = link.user_id
      ? { userId: link.user_id as string }
      : await accountForPendingSignup(
          client,
          link.pending_email,
          { passwordHash, name: link.pending_name ?? '' },
          admits
        );
    if ('refused' in account) {
      return rollbackWith<RedeemResult>({ state: account.refused, userId: null });
    }
    const { userId } = account;
    await client.query(
      `UPDATE apiome.email_verification_token SET used_at = $2, user_id = $3 WHERE id = $1`,
      [link.id, now, userId]
    );
    await client.query(
      `UPDATE apiome.users
          SET verified = TRUE,
              password = $2,
              name = COALESCE(NULLIF($3, ''), name),
              updated_at = CURRENT_TIMESTAMP
        WHERE id = $1`,
      [userId, passwordHash, link.pending_name ?? null]
    );
    // The Better Auth credential row is what email-and-password sign-in checks; it must hold the
    // confirmed hash, not one an earlier sign-up for this address left behind. Not best-effort: a
    // failure here rolls the whole verification back.
    await client.query(
      `INSERT INTO apiome.account ("id", "userId", "accountId", "providerId", "password", "createdAt", "updatedAt")
       VALUES ($1, $2, $3, $4, $5, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
       ON CONFLICT ("providerId", "accountId")
       DO UPDATE SET "password" = EXCLUDED."password", "updatedAt" = CURRENT_TIMESTAMP`,
      [crypto.randomUUID(), userId, userId, CREDENTIAL_PROVIDER_ID, passwordHash]
    );
    await client.query(
      `DELETE FROM apiome.email_verification_token
        WHERE (user_id = $1 OR pending_email = $2) AND used_at IS NULL`,
      [userId, link.pending_email ?? null]
    );
    await client.query(`DELETE FROM apiome.session WHERE "userId" = $1`, [userId]);
    return { state, userId };
  });
}

/**
 * Hand an unverified account to the person who proved its address through a provider (#7828).
 *
 * Whoever created the account never confirmed the address, so nothing they left may survive: in one
 * transaction the account is marked verified, its password and Better Auth credential row are
 * removed, and its sessions and sign-up links are deleted. The person signs in with the provider, and
 * can set a password of their own later.
 *
 * Only an account nobody ever signed in to is adopted. One that was in use and that an administrator
 * then marked unverified stays closed until they verify it again.
 *
 * @param userId The unverified account.
 * @returns True when adopted; false, with nothing changed, when the account is verified by now, was
 *   signed in to before, or is disabled or deleted.
 */
export async function adoptUnverifiedAccount(userId: string): Promise<boolean> {
  return withTransaction<boolean>(async (client) => {
    const adopted = await client.query(
      `UPDATE apiome.users
          SET verified = TRUE, password = '', updated_at = CURRENT_TIMESTAMP
        WHERE id = $1 AND verified IS NOT TRUE AND last_login_at IS NULL
          AND enabled AND deleted_at IS NULL`,
      [userId]
    );
    if (!adopted.rowCount) return rollbackWith(false);
    await client.query(`DELETE FROM apiome.account WHERE "userId" = $1 AND "providerId" = $2`, [
      userId,
      CREDENTIAL_PROVIDER_ID,
    ]);
    await client.query(`DELETE FROM apiome.session WHERE "userId" = $1`, [userId]);
    await client.query(`DELETE FROM apiome.email_verification_token WHERE user_id = $1`, [userId]);
    return true;
  });
}
