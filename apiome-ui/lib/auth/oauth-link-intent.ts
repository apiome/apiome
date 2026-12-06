/**
 * OAuth account-link intent cookie (OLO-2.4; hardened in RCU-18, #7822).
 *
 * When a signed-in user clicks "Link {provider}" in the linked-accounts panel, the link route
 * (`POST /api/auth/link/[provider]`) writes a one-shot `oauth_link_intent` cookie carrying
 * `{ provider, userId, timestamp }`. The OAuth callback then reads it here to distinguish an explicit
 * *link* action from an ordinary sign-in, so the resolved identity is bound to the already-signed-in
 * user rather than starting a fresh session.
 *
 * **The cookie is an intent flag, never the proof of who to link to (#7822).** A browser can set any
 * cookie it likes, so the link target is always the user of the *current session* in the callback:
 *
 * - the cookie is signed with the Better Auth secret (`<json>.<HMAC>`, the same format Better Auth
 *   uses for its own signed cookies), and an unsigned or forged cookie is ignored;
 * - the callback must carry a signed-in session, and its user must be the cookie's `userId` —
 *   otherwise the link is refused and the round-trip is treated as an ordinary sign-in.
 *
 * The cookie is single-use and short-lived: reading it deletes it, and an intent older than the TTL is
 * ignored. Everything fails soft — a missing/corrupt/forged cookie or an unavailable cookie store
 * yields `null` (no link), never an error.
 *
 * The Better Auth OAuth provider set consumes this from `better-auth-oauth-providers.ts`
 * (`resolveLinkIntentUserId` → {@link resolveSessionLinkTarget}).
 */

import { constantTimeEqual, makeSignature } from 'better-auth/crypto';

/** Cookie name carrying the one-shot link intent. */
export const OAUTH_LINK_INTENT_COOKIE = 'oauth_link_intent';

/** Link intents older than this (ms) are treated as expired. */
export const LINK_INTENT_TTL_MS = 600000;

/** The decoded link-intent payload written by the "Link {provider}" action. */
export interface OAuthLinkIntent {
  /** Provider slug the user chose to link (e.g. `github`). */
  provider: string;
  /** The signed-in user who started the link; must match the callback's session user. */
  userId: string;
  /** Epoch ms the intent was written; used to expire stale intents. */
  timestamp: number;
}

/**
 * Serialize and sign a link intent for the `oauth_link_intent` cookie.
 *
 * @param intent The intent to write.
 * @param secret The Better Auth signing secret.
 * @returns The cookie value, `<json>.<base64 HMAC-SHA256>`.
 */
export async function signLinkIntent(intent: OAuthLinkIntent, secret: string): Promise<string> {
  const payload = JSON.stringify(intent);
  return `${payload}.${await makeSignature(payload, secret)}`;
}

/**
 * Verify a signed `oauth_link_intent` cookie value and decode it.
 *
 * Checks the HMAC in constant time, then the payload's shape. Expiry is checked separately by
 * {@link checkLinkingIntent}.
 *
 * @param raw The cookie value as read from the jar.
 * @param secret The Better Auth signing secret.
 * @returns The decoded intent, or `null` when the value is unsigned, forged, or malformed.
 */
export async function verifyLinkIntent(raw: string, secret: string): Promise<OAuthLinkIntent | null> {
  const signatureStart = raw.lastIndexOf('.');
  if (signatureStart < 1) return null;
  const payload = raw.substring(0, signatureStart);
  const signature = raw.substring(signatureStart + 1);
  const expected = await makeSignature(payload, secret);
  if (!constantTimeEqual(signature, expected)) return null;

  try {
    const intent = JSON.parse(payload) as Partial<OAuthLinkIntent> | null;
    if (
      intent &&
      typeof intent.provider === 'string' &&
      typeof intent.userId === 'string' &&
      intent.userId !== '' &&
      typeof intent.timestamp === 'number'
    ) {
      return { provider: intent.provider, userId: intent.userId, timestamp: intent.timestamp };
    }
  } catch {
    // Malformed payload under a valid signature — treat as no intent.
  }
  return null;
}

/**
 * Resolve the Better Auth signing secret (lazy import keeps this module's static graph small).
 *
 * @returns The secret, or `undefined` when unset.
 */
async function readSecret(): Promise<string | undefined> {
  const { resolveBetterAuthSecret } = await import('./better-auth-session');
  return resolveBetterAuthSecret();
}

/**
 * Read (and consume) the one-shot `oauth_link_intent` cookie.
 *
 * The cookie is deleted whenever it is present, whether or not it verifies. Without a signing secret
 * no intent is ever honoured.
 *
 * @param secret The signing secret; defaults to `BETTER_AUTH_SECRET`.
 * @returns The verified, non-expired intent, or `null` when there is none (or on any error).
 */
export const checkLinkingIntent = async (secret?: string): Promise<OAuthLinkIntent | null> => {
  try {
    const { cookies } = await import('next/headers');
    const cookieStore = await cookies();
    const linkIntent = cookieStore.get(OAUTH_LINK_INTENT_COOKIE);
    if (!linkIntent || !linkIntent.value) return null;

    cookieStore.delete(OAUTH_LINK_INTENT_COOKIE);
    const key = secret ?? (await readSecret());
    if (!key) return null;

    const intent = await verifyLinkIntent(linkIntent.value, key);
    if (intent && Date.now() - intent.timestamp < LINK_INTENT_TTL_MS) {
      return intent;
    }
  } catch {
    // Cookie store unavailable; treat as no intent.
  }

  return null;
};

/** Injectable readers for {@link resolveSessionLinkTarget} (tests pass fakes). */
export interface LinkTargetDeps {
  /** Reads and consumes the verified link intent; defaults to {@link checkLinkingIntent}. */
  readIntent?: () => Promise<OAuthLinkIntent | null>;
  /** Reads the current session's user id; defaults to `getAuthSession().user.user_id`. */
  readSessionUserId?: () => Promise<string | null>;
}

/**
 * Read the signed-in user's id from the current request's session.
 *
 * @returns The session user id, or `null` when signed out or on any error.
 */
async function readSessionUserIdFromRequest(): Promise<string | null> {
  try {
    const { getAuthSession } = await import('./server-session');
    const session = await getAuthSession();
    const userId = (session?.user as { user_id?: unknown } | undefined)?.user_id;
    return typeof userId === 'string' && userId !== '' ? userId : null;
  } catch {
    return null;
  }
}

/**
 * Decide which user an OAuth callback for `provider` should link the new identity to.
 *
 * The link target is the **session** user, never the cookie's claim: the cookie only says "this
 * round-trip is a link". A link happens only when all of these hold —
 *
 * 1. a verified, unexpired intent exists for this `provider`;
 * 2. the callback carries a signed-in session;
 * 3. the session user is the user who started the link (`intent.userId`).
 *
 * @param provider The provider slug reported by the callback.
 * @param deps Injectable readers.
 * @returns The session user id to link to, or `null` (an ordinary sign-in).
 */
export async function resolveSessionLinkTarget(
  provider: string,
  deps: LinkTargetDeps = {}
): Promise<string | null> {
  const readIntent = deps.readIntent ?? (() => checkLinkingIntent());
  const readSessionUserId = deps.readSessionUserId ?? readSessionUserIdFromRequest;

  const intent = await readIntent();
  if (!intent || intent.provider !== provider) return null;

  const sessionUserId = await readSessionUserId();
  if (!sessionUserId || sessionUserId !== intent.userId) return null;

  return sessionUserId;
}
