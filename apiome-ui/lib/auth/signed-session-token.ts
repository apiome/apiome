/**
 * HMAC-SHA256 signed session tokens with a subject, a token id and an expiry (OPS-1.26, #8383).
 *
 * The shape is the admin console's (`admin-session.ts`), so apiome-rest verifies both the same way:
 *
 * - token `"<base64url(payload)>.<base64url(HMAC-SHA256(payload))>"`, base64url without padding;
 * - payload `{ "v": <version>, "sub": <subject>, "jti": <uuid>, "iat": <ms>, "exp": <ms> }`;
 * - the signature is compared in constant time before a byte of the payload is trusted, and the
 *   subject, version and expiry are checked on every read.
 *
 * The caller supplies the key, subject, version and lifetime, so two kinds of session (the admin
 * console's and the monitor site's) never accept each other's token: their keys and subjects differ.
 */
import { createHmac, randomUUID, timingSafeEqual } from 'crypto';

/** What makes one kind of session distinct from another. */
export interface SignedSessionKind {
  /** The fixed `sub` claim, e.g. `monitor`. A token with another subject is refused. */
  subject: string;
  /** The payload format version. A token with another version is refused. */
  version: number;
  /** Lifetime of a new token, in milliseconds. */
  maxAgeMs: number;
}

/** Claims of a verified token that callers need. */
export interface SignedSessionClaims {
  /** Token id (a random UUID): the key a sign-out records. */
  jti: string;
  /** Issued-at, epoch milliseconds. */
  iat: number;
  /** Expiry, epoch milliseconds. */
  exp: number;
}

/** Shape of a UUID, the only `jti` this module mints. */
const JTI_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * Compute the base64url HMAC-SHA256 signature of `payload` under `key`.
 *
 * @param payload The base64url payload segment.
 * @param key The signing key.
 * @returns The unpadded base64url signature.
 */
function sign(payload: string, key: string): string {
  return createHmac('sha256', key).update(payload).digest('base64url');
}

/**
 * Compare two strings in constant time; unequal lengths are simply unequal.
 *
 * @param a First value.
 * @param b Second value.
 * @returns Whether they are byte-for-byte equal.
 */
function constantTimeEqual(a: string, b: string): boolean {
  const bufA = Buffer.from(a);
  const bufB = Buffer.from(b);
  if (bufA.length !== bufB.length) {
    return false;
  }
  return timingSafeEqual(bufA, bufB);
}

/**
 * Mint a signed token of the given kind.
 *
 * @param kind The session kind (subject, version, lifetime).
 * @param key The signing key; never empty.
 * @param now Current time in epoch milliseconds (injectable for tests).
 * @returns The `"<payload>.<signature>"` token string.
 */
export function mintSignedSessionToken(
  kind: SignedSessionKind,
  key: string,
  now: number = Date.now()
): string {
  const payload = {
    v: kind.version,
    sub: kind.subject,
    jti: randomUUID(),
    iat: now,
    exp: now + kind.maxAgeMs,
  };
  const encoded = Buffer.from(JSON.stringify(payload), 'utf8').toString('base64url');
  return `${encoded}.${sign(encoded, key)}`;
}

/**
 * Check a token's signature, shape, subject, version and expiry.
 *
 * @param kind The session kind the token must be.
 * @param key The signing key, or `null` when none is configured (every token is then refused).
 * @param token The raw cookie or header value, or `undefined`/`null` when absent.
 * @param now Current time in epoch milliseconds (injectable for tests).
 * @returns The token's claims when it is valid and unexpired; otherwise `null`.
 */
export function readSignedSessionClaims(
  kind: SignedSessionKind,
  key: string | null,
  token: string | undefined | null,
  now: number = Date.now()
): SignedSessionClaims | null {
  if (!token || !key) {
    return null;
  }

  const dot = token.indexOf('.');
  if (dot <= 0 || dot === token.length - 1) {
    return null;
  }
  const encoded = token.slice(0, dot);
  const signature = token.slice(dot + 1);
  if (!constantTimeEqual(signature, sign(encoded, key))) {
    return null;
  }

  let payload: Record<string, unknown>;
  try {
    payload = JSON.parse(Buffer.from(encoded, 'base64url').toString('utf8'));
  } catch {
    return null;
  }
  if (
    !payload ||
    typeof payload !== 'object' ||
    payload.v !== kind.version ||
    payload.sub !== kind.subject ||
    typeof payload.jti !== 'string' ||
    !JTI_PATTERN.test(payload.jti) ||
    !Number.isInteger(payload.iat) ||
    !Number.isInteger(payload.exp)
  ) {
    return null;
  }

  const claims = { jti: payload.jti, iat: payload.iat as number, exp: payload.exp as number };
  return claims.exp > now ? claims : null;
}
