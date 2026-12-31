/**
 * The monitor site's sign-out list (OPS-1.26, #8383).
 *
 * A `monitor_session` token is signed and carries a random `jti`. Signing out puts that `jti` on a
 * list, and a token whose `jti` is on it is refused until it would have expired anyway.
 *
 * The monitor site matters most on the day PostgreSQL is down, so the list is **not kept only in
 * PostgreSQL**. It is kept in two places:
 *
 * 1. **In this process's memory** ({@link signedOut}). Every sign-out is written here first, and
 *    every check reads here first, so a session signed out in this process is refused with or
 *    without PostgreSQL.
 * 2. **In PostgreSQL** (`apiome.monitor_session_revocations`), so the list survives a restart and
 *    apiome-rest sees it. A write that fails while PostgreSQL is down is kept and written later.
 *
 * After a restart the memory is empty. Until the list has been read from PostgreSQL once, a token
 * issued before this process started can't be checked, so it is refused (fail closed). A token
 * issued since then can be: every sign-out since the start went through this memory. So with
 * PostgreSQL down, a new sign-in works and a signed-out cookie is still refused.
 *
 * While PostgreSQL does not answer, it is not asked again for {@link DATABASE_RETRY_MS}, so each
 * check does not wait for a connection timeout.
 */

// `lib/db/db` is CommonJS (`module.exports = pool`); pulled in with require like every other consumer.
// eslint-disable-next-line @typescript-eslint/no-require-imports
const connectionPool = require('../db/db');

/** How long one PostgreSQL call may take before it counts as unreachable. */
export const DATABASE_TIMEOUT_MS = 2_000;

/** How long to leave PostgreSQL alone after it failed to answer. */
export const DATABASE_RETRY_MS = 30_000;

/** Signed-out token ids known to this process, with each token's own expiry (epoch ms). */
const signedOut = new Map<string, number>();

/** Sign-outs not yet written to PostgreSQL, with each token's expiry (epoch ms). */
const pendingWrites = new Map<string, number>();

/** State of this process's copy of the list. */
const state = {
  /** When this process started; tokens issued since can be checked from memory alone. */
  startedAt: Date.now(),
  /** Whether the whole list has been read from PostgreSQL since the start. */
  loadedFromDatabase: false,
  /** Epoch ms before which PostgreSQL is not asked again (it failed to answer). */
  databaseQuietUntil: 0,
};

/**
 * Run one PostgreSQL query, failing after {@link DATABASE_TIMEOUT_MS}.
 *
 * @param sql The statement.
 * @param params Its parameters.
 * @returns The `pg` result.
 * @throws When PostgreSQL fails or does not answer in time.
 */
async function query(sql: string, params: unknown[] = []): Promise<{ rows?: unknown[] }> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error('PostgreSQL did not answer in time')), DATABASE_TIMEOUT_MS);
  });
  try {
    return await Promise.race([connectionPool.query(sql, params), timeout]);
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Drop entries whose token has expired: an expired token is refused by its expiry anyway.
 *
 * @param now Current time, epoch ms.
 */
function forgetExpired(now: number): void {
  for (const [jti, exp] of signedOut) {
    if (exp <= now) signedOut.delete(jti);
  }
  for (const [jti, exp] of pendingWrites) {
    if (exp <= now) pendingWrites.delete(jti);
  }
}

/**
 * Talk to PostgreSQL unless it failed recently: write pending sign-outs, then run `work`.
 *
 * @param now Current time, epoch ms.
 * @param work What to do once the pending writes are in.
 * @returns `true` when PostgreSQL answered; `false` when it was skipped or failed.
 */
async function withDatabase(now: number, work: () => Promise<void>): Promise<boolean> {
  if (now < state.databaseQuietUntil) {
    return false;
  }
  try {
    for (const [jti, exp] of [...pendingWrites]) {
      await query(
        `INSERT INTO apiome.monitor_session_revocations (jti, expires_at)
         VALUES ($1, to_timestamp($2::double precision / 1000))
         ON CONFLICT (jti) DO NOTHING`,
        [jti, exp]
      );
      pendingWrites.delete(jti);
    }
    await work();
    return true;
  } catch (error) {
    state.databaseQuietUntil = now + DATABASE_RETRY_MS;
    console.warn('Monitor sign-out list: PostgreSQL did not answer; using the copy in memory.', error);
    return false;
  }
}

/**
 * Whether the monitor session with this token id was signed out.
 *
 * @param jti The token id of a token whose signature already verified.
 * @param issuedAt The token's `iat`, epoch ms.
 * @param now Current time, epoch ms (injectable for tests).
 * @returns `true` when the token was signed out, or when that can't be known (a token older than
 *   this process, before the list was read from PostgreSQL): fail closed. `false` otherwise.
 */
export async function isMonitorSessionRevoked(
  jti: string,
  issuedAt: number,
  now: number = Date.now()
): Promise<boolean> {
  forgetExpired(now);
  if (signedOut.has(jti)) {
    return true;
  }

  const answered = await withDatabase(now, async () => {
    if (!state.loadedFromDatabase) {
      const result = await query(
        `SELECT jti::text AS jti, (extract(epoch from expires_at) * 1000)::bigint AS exp
           FROM apiome.monitor_session_revocations
          WHERE expires_at > now()`
      );
      for (const row of (result?.rows ?? []) as { jti: string; exp: string | number }[]) {
        signedOut.set(row.jti, Number(row.exp));
      }
      state.loadedFromDatabase = true;
      return;
    }
    const result = await query(
      `SELECT (extract(epoch from expires_at) * 1000)::bigint AS exp
         FROM apiome.monitor_session_revocations WHERE jti = $1 LIMIT 1`,
      [jti]
    );
    const row = (result?.rows ?? [])[0] as { exp: string | number } | undefined;
    if (row) {
      signedOut.set(jti, Number(row.exp));
    }
  });

  if (signedOut.has(jti)) {
    return true;
  }
  if (answered || state.loadedFromDatabase) {
    return false;
  }
  // PostgreSQL is down and has never been read: only tokens issued since this process started
  // can be vouched for.
  return issuedAt < state.startedAt;
}

/**
 * Put a session on the sign-out list: in memory at once, and in PostgreSQL now or later.
 *
 * Idempotent. Never throws: when PostgreSQL is down the sign-out still takes effect here, and is
 * written to PostgreSQL once it answers again.
 *
 * @param jti The token id being signed out.
 * @param expiresAtMs The token's own expiry, epoch ms.
 * @param now Current time, epoch ms (injectable for tests).
 * @returns `true` when PostgreSQL has the entry too; `false` when only memory has it for now.
 */
export async function revokeMonitorSession(
  jti: string,
  expiresAtMs: number,
  now: number = Date.now()
): Promise<boolean> {
  forgetExpired(now);
  signedOut.set(jti, expiresAtMs);
  pendingWrites.set(jti, expiresAtMs);
  return withDatabase(now, async () => {
    await query('DELETE FROM apiome.monitor_session_revocations WHERE expires_at < now()');
  });
}

/**
 * Forget everything this process knows, as a restart would. For tests only.
 *
 * @param startedAt The process start time to pretend, epoch ms.
 */
export function resetMonitorRevocationsForTests(startedAt: number = Date.now()): void {
  signedOut.clear();
  pendingWrites.clear();
  state.startedAt = startedAt;
  state.loadedFromDatabase = false;
  state.databaseQuietUntil = 0;
}
