/**
 * Server-side revocation list for admin console sessions (RCU-8, #7812).
 *
 * An `admin_session` token is otherwise stateless: signing out only deletes the cookie. Each token
 * carries a `jti`; {@link revokeAdminSession} writes it to `apiome.admin_session_revocations` (V494)
 * on sign-out, and {@link isAdminSessionRevoked} is checked on every verification. apiome-rest reads
 * the same table (`app/admin_session.py`), so a copied token sent as `X-Admin-Session` is refused
 * there too.
 *
 * Rows live until the token would have expired anyway; each sign-out deletes the expired ones, so the
 * table only holds the sessions signed out in the last 8 hours.
 */

// `lib/db/db` is CommonJS (`module.exports = pool`); pulled in with require like every other consumer.
// eslint-disable-next-line @typescript-eslint/no-require-imports
const connectionPool = require('../db/db');

/**
 * Whether the session with this token id was signed out.
 *
 * @param jti The token id (`jti` claim) of a token whose signature already verified.
 * @returns `true` when a revocation row exists. Throws when the database cannot be read; callers
 *   treat that as "refuse" (fail closed).
 */
export async function isAdminSessionRevoked(jti: string): Promise<boolean> {
  const result = await connectionPool.query(
    'SELECT 1 FROM apiome.admin_session_revocations WHERE jti = $1 LIMIT 1',
    [jti]
  );
  return (result?.rows?.length ?? 0) > 0;
}

/**
 * Record a signed-out session so its token is refused until it expires, and drop expired rows.
 *
 * Idempotent: signing the same session out twice keeps one row.
 *
 * @param jti The token id (`jti` claim) of the session being signed out.
 * @param expiresAtMs The token's own expiry, epoch milliseconds (its `exp` claim).
 * @returns Promise resolving once the row is written. Throws on a database error.
 */
export async function revokeAdminSession(jti: string, expiresAtMs: number): Promise<void> {
  await connectionPool.query(
    `INSERT INTO apiome.admin_session_revocations (jti, expires_at)
     VALUES ($1, to_timestamp($2::double precision / 1000))
     ON CONFLICT (jti) DO NOTHING`,
    [jti, expiresAtMs]
  );
  await connectionPool.query(
    'DELETE FROM apiome.admin_session_revocations WHERE expires_at < now()'
  );
}
