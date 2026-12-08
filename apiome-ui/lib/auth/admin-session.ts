/**
 * Signed super-admin session tokens (OLO-8.1, #4967).
 *
 * The `/admin` portal previously gated on an *unsigned* cookie
 * (`base64("admin:" + Date.now())`) that anyone could hand-forge. Because the
 * portal is where OAuth **client secrets** are edited, that is unacceptable.
 *
 * This module replaces it with an HMAC-SHA256-signed token carrying an
 * issued-at (`iat`) and expiry (`exp`). The signature is verified with a
 * constant-time comparison and the expiry is enforced on every read, so a
 * cookie that was not minted by this server (or has expired) is rejected.
 *
 * Signing key resolution, in order:
 *   1. `ADMIN_SESSION_SECRET` — the dedicated, recommended secret.
 *   2. A value derived from `ADMIN_PASSWORD` — the admin login already requires
 *      this secret, so deployments that have not yet set a dedicated secret keep
 *      working (rotating the password also invalidates outstanding sessions).
 *
 * With neither configured there is no key, so sessions can be neither minted nor
 * verified: the portal fails closed rather than falling back to an unsigned token.
 *
 * Revocation (RCU-8, #7812): every token carries a random `jti`. Signing out writes that id to
 * `apiome.admin_session_revocations` ({@link revokeAdminSessionToken}), and
 * {@link verifyAdminSessionToken} refuses a token whose id is there, so a copied cookie stops working
 * at sign-out instead of living out its 8 hours. Tokens minted before the `jti` (version 1) are
 * refused: they could never be revoked.
 */
import { createHmac, randomUUID, timingSafeEqual } from 'crypto';
import { isAdminSessionRevoked, revokeAdminSession } from './admin-session-revocations';

/** Session lifetime: 8 hours, matching the historical admin cookie timeout. */
export const ADMIN_SESSION_MAX_AGE_MS = 8 * 60 * 60 * 1000;

/**
 * Payload version, so the format can evolve without silently accepting old shapes. Version 2 added
 * the `jti` (RCU-8, #7812); version 1 tokens are refused.
 */
const ADMIN_SESSION_VERSION = 2;

/** Fixed subject claim; the admin portal has exactly one principal. */
const ADMIN_SESSION_SUBJECT = 'admin';

/** Shape of the JSON payload carried (base64url-encoded) in the token. */
interface AdminSessionPayload {
  /** Payload format version. */
  v: number;
  /** Subject — always {@link ADMIN_SESSION_SUBJECT}. */
  sub: string;
  /** Token id (a random UUID), the key a sign-out revokes. */
  jti: string;
  /** Issued-at, epoch milliseconds. */
  iat: number;
  /** Expiry, epoch milliseconds. */
  exp: number;
}

/**
 * Resolve the HMAC signing key, or `null` when no secret is configured.
 *
 * Prefers the dedicated `ADMIN_SESSION_SECRET`; otherwise derives a stable key
 * from `ADMIN_PASSWORD` so existing deployments keep working without a new env
 * var. Returns `null` when neither is set, which makes the portal fail closed.
 *
 * @returns The signing key string, or `null` if none is available.
 */
function resolveSigningKey(): string | null {
  const dedicated = process.env.ADMIN_SESSION_SECRET?.trim();
  if (dedicated) {
    return dedicated;
  }

  const password = process.env.ADMIN_PASSWORD?.trim();
  if (password) {
    // Namespace the derived key so it can never collide with a raw password
    // used elsewhere, and so its purpose is self-documenting.
    return `apiome-admin-session:${password}`;
  }

  return null;
}

/** Base64url-encode a UTF-8 string (no padding), for URL/cookie-safe tokens. */
function base64UrlEncode(input: string): string {
  return Buffer.from(input, 'utf8').toString('base64url');
}

/** Compute the base64url HMAC-SHA256 signature of `payload` under `key`. */
function sign(payload: string, key: string): string {
  return createHmac('sha256', key).update(payload).digest('base64url');
}

/**
 * Compare two signatures in constant time, guarding against length mismatches
 * (which `timingSafeEqual` throws on) and non-ASCII input.
 *
 * @param a First signature.
 * @param b Second signature.
 * @returns Whether the signatures are byte-for-byte equal.
 */
function signaturesMatch(a: string, b: string): boolean {
  const bufA = Buffer.from(a);
  const bufB = Buffer.from(b);
  if (bufA.length !== bufB.length) {
    return false;
  }
  return timingSafeEqual(bufA, bufB);
}

/**
 * Mint a signed admin session token valid for {@link ADMIN_SESSION_MAX_AGE_MS}.
 *
 * @param now Current time in epoch milliseconds (injectable for tests).
 * @returns The `"<payload>.<signature>"` token string.
 * @throws If no signing secret is configured (`ADMIN_SESSION_SECRET` /
 *   `ADMIN_PASSWORD`), so a caller can never issue an unsigned session.
 */
export function createAdminSessionToken(now: number = Date.now()): string {
  const key = resolveSigningKey();
  if (!key) {
    throw new Error(
      'Cannot create admin session: set ADMIN_SESSION_SECRET or ADMIN_PASSWORD.'
    );
  }

  const payload: AdminSessionPayload = {
    v: ADMIN_SESSION_VERSION,
    sub: ADMIN_SESSION_SUBJECT,
    jti: randomUUID(),
    iat: now,
    exp: now + ADMIN_SESSION_MAX_AGE_MS,
  };

  const encoded = base64UrlEncode(JSON.stringify(payload));
  return `${encoded}.${sign(encoded, key)}`;
}

/** Shape of a UUID, the only `jti` this module mints (and the column type that stores it). */
const JTI_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Claims of a verified token that callers need: its id and its expiry. */
export interface AdminSessionClaims {
  /** Token id; the key a sign-out revokes. */
  jti: string;
  /** Expiry, epoch milliseconds. */
  exp: number;
}

/**
 * Check a token's signature, shape and expiry, without the revocation lookup.
 *
 * @param token The raw cookie value, or `undefined`/`null` when absent.
 * @param now Current time in epoch milliseconds (injectable for tests).
 * @returns The token's `jti` and `exp` when the signature is valid, the payload is well-formed for
 *   the current version and the token has not expired; otherwise `null`.
 */
export function readAdminSessionClaims(
  token: string | undefined | null,
  now: number = Date.now()
): AdminSessionClaims | null {
  if (!token) {
    return null;
  }

  const key = resolveSigningKey();
  if (!key) {
    return null;
  }

  const dot = token.indexOf('.');
  if (dot <= 0 || dot === token.length - 1) {
    return null;
  }

  const encoded = token.slice(0, dot);
  const signature = token.slice(dot + 1);

  // Reject any tampered token before trusting a single byte of its payload.
  if (!signaturesMatch(signature, sign(encoded, key))) {
    return null;
  }

  let payload: AdminSessionPayload;
  try {
    payload = JSON.parse(Buffer.from(encoded, 'base64url').toString('utf8'));
  } catch {
    return null;
  }

  if (
    !payload ||
    typeof payload !== 'object' ||
    payload.v !== ADMIN_SESSION_VERSION ||
    payload.sub !== ADMIN_SESSION_SUBJECT ||
    typeof payload.jti !== 'string' ||
    !JTI_PATTERN.test(payload.jti) ||
    typeof payload.exp !== 'number' ||
    typeof payload.iat !== 'number'
  ) {
    return null;
  }

  return payload.exp > now ? { jti: payload.jti, exp: payload.exp } : null;
}

/**
 * Verify a signed admin session token: signature, shape and expiry, then the revocation list.
 *
 * @param token The raw cookie value, or `undefined`/`null` when absent.
 * @param now Current time in epoch milliseconds (injectable for tests).
 * @returns `true` only when {@link readAdminSessionClaims} accepts the token and its `jti` has not
 *   been signed out. A revocation lookup that fails (database down) returns `false`: fail closed.
 */
export async function verifyAdminSessionToken(
  token: string | undefined | null,
  now: number = Date.now()
): Promise<boolean> {
  const claims = readAdminSessionClaims(token, now);
  if (!claims) {
    return false;
  }
  try {
    return !(await isAdminSessionRevoked(claims.jti));
  } catch (error) {
    console.error('Admin session revocation lookup failed; refusing the session:', error);
    return false;
  }
}

/**
 * Sign a session out server-side: its `jti` goes on the revocation list until the token expires.
 *
 * A token that does not verify (absent, forged, expired) needs no revocation and is ignored.
 *
 * @param token The raw cookie value being signed out.
 * @param now Current time in epoch milliseconds (injectable for tests).
 * @returns `true` when a revocation was written, `false` when the token was not a live session.
 *   Throws when the database write fails, so the caller can report that sign-out did not complete.
 */
export async function revokeAdminSessionToken(
  token: string | undefined | null,
  now: number = Date.now()
): Promise<boolean> {
  const claims = readAdminSessionClaims(token, now);
  if (!claims) {
    return false;
  }
  await revokeAdminSession(claims.jti, claims.exp);
  return true;
}
