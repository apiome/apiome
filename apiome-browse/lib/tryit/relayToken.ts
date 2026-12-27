/**
 * The Try It page token — RCB-3 (#7582).
 *
 * The version page mints a token when it renders, and the Try It panel sends it to the relay in
 * the {@link RELAY_TOKEN_HEADER} header. The relay accepts a request only with a token for the
 * same version that has not expired. A caller therefore has to load the version's page (a
 * published, public version) before it can relay anything for it, and a token is useless for
 * any other version.
 *
 * Format: `v1.<expires>.<signature>` — `expires` in epoch seconds, `signature` the base64url
 * HMAC-SHA256 of the version's slugs and the expiry, keyed by `BROWSE_TRY_IT_TOKEN_SECRET`.
 *
 * When that variable is unset, each Browse process makes up a random key when it starts. That
 * works for a single process; with several behind a load balancer, a token minted by one is
 * refused by the others, so set the same secret on all of them. Server-only (`node:crypto`).
 */

import { createHmac, randomBytes, timingSafeEqual } from 'node:crypto';

// The header name lives in the browser-safe module, so the panel can import it without crypto.
export { RELAY_TOKEN_HEADER } from './relayGuard';

/** How long a token is valid after the page rendered, in milliseconds (two hours). */
export const RELAY_TOKEN_TTL_MS = 2 * 60 * 60 * 1000;

/** Shortest secret accepted from the environment, in characters. */
export const MIN_SECRET_LENGTH = 32;

/** The version a token is bound to — the relay envelope's `context`. */
export interface RelayTokenContext {
  tenantSlug: string;
  projectSlug: string;
  versionSlug: string;
}

/** The result of checking a token. */
export type RelayTokenCheck = 'valid' | 'missing' | 'expired' | 'invalid';

/** Options of {@link mintRelayToken} and {@link verifyRelayToken}; injectable for tests. */
export interface RelayTokenOptions {
  /** The signing key; defaults to {@link relayTokenSecret}. */
  secret?: string;
  /** Clock in epoch milliseconds; defaults to `Date.now`. */
  now?: () => number;
  /** Lifetime for minting, in milliseconds; defaults to {@link RELAY_TOKEN_TTL_MS}. */
  ttlMs?: number;
}

/** Where the made-up key lives: Next bundles the page and the relay route apart, and both need the same one (#8098). */
const PROCESS_SECRET_KEY = '__apiomeBrowseTryItSecret';

/**
 * The signing key: `BROWSE_TRY_IT_TOKEN_SECRET` when it is at least {@link MIN_SECRET_LENGTH}
 * characters, otherwise a random key made once per process (with one warning in the log).
 *
 * @returns The key.
 */
export function relayTokenSecret(): string {
  const configured = process.env.BROWSE_TRY_IT_TOKEN_SECRET;
  if (configured && configured.length >= MIN_SECRET_LENGTH) return configured;
  const holder = globalThis as unknown as Record<string, string | undefined>;
  const existing = holder[PROCESS_SECRET_KEY];
  if (existing) return existing;
  console.warn(
    '[try-it] BROWSE_TRY_IT_TOKEN_SECRET is unset or shorter than 32 characters; using a ' +
      'per-process key. Set it when more than one Browse process serves the site.'
  );
  return (holder[PROCESS_SECRET_KEY] = randomBytes(32).toString('base64url'));
}

/** The signature of a context and expiry. */
function sign(context: RelayTokenContext, expiresSeconds: number, secret: string): Buffer {
  return createHmac('sha256', secret)
    .update(
      ['v1', context.tenantSlug, context.projectSlug, context.versionSlug, String(expiresSeconds)].join(
        '\n'
      )
    )
    .digest();
}

/**
 * Mint a token for one version.
 *
 * @param context - The version's slugs, exactly as the Try It panel will send them.
 * @param options - See {@link RelayTokenOptions}.
 * @returns The token.
 */
export function mintRelayToken(context: RelayTokenContext, options: RelayTokenOptions = {}): string {
  const now = (options.now ?? Date.now)();
  const expires = Math.floor((now + (options.ttlMs ?? RELAY_TOKEN_TTL_MS)) / 1000);
  const signature = sign(context, expires, options.secret ?? relayTokenSecret());
  return `v1.${expires}.${signature.toString('base64url')}`;
}

/**
 * Check a token against the version a relay request names.
 *
 * @param token - The header's value, or null when absent.
 * @param context - The version the request names.
 * @param options - See {@link RelayTokenOptions} (`ttlMs` is not used).
 * @returns `valid`; `missing` without a token; `expired` for a genuine token past its expiry;
 *   `invalid` for anything else (malformed, another version, another key).
 */
export function verifyRelayToken(
  token: string | null,
  context: RelayTokenContext,
  options: RelayTokenOptions = {}
): RelayTokenCheck {
  if (!token) return 'missing';
  const match = /^v1\.(\d{1,12})\.([A-Za-z0-9_-]{43})$/.exec(token.trim());
  if (!match) return 'invalid';
  const expires = Number(match[1]);
  const given = Buffer.from(match[2], 'base64url');
  const expected = sign(context, expires, options.secret ?? relayTokenSecret());
  if (given.length !== expected.length || !timingSafeEqual(given, expected)) return 'invalid';
  const nowSeconds = (options.now ?? Date.now)() / 1000;
  return nowSeconds < expires ? 'valid' : 'expired';
}
