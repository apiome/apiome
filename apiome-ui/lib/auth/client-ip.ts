/**
 * Best-effort client IP resolution for rate-limit keys (OLO-7.1, #4223; RCU-8, #7812).
 *
 * Next.js route handlers run behind the platform proxy, so the socket peer is the
 * proxy itself and the forwarded headers are the only per-client signal available.
 *
 * Which `x-forwarded-for` entry: a proxy that appends writes the address it saw at the
 * **right**, after whatever the client sent; the left-most entries are whatever the client
 * typed. So the address is counted from the right: with `APIOME_TRUSTED_PROXY_HOPS` proxies
 * (default 1) in front of the app, the client is the entry that many places from the end.
 * Reading the first entry (the old behaviour) let a caller pick its own rate-limit key by
 * sending a new `X-Forwarded-For` value with each request (RCU-8).
 *
 * Fallbacks: `x-real-ip`, then `'unknown'` (a direct local connection), where every caller
 * shares one bucket — a coarse global throttle rather than no throttle.
 *
 * Note: with no proxy in front at all, every header is client-suppliable, so these keys
 * raise brute-force cost rather than form a security boundary; pair them with per-account
 * keys and global budgets (the credentials and admin sign-in forms both do).
 */

/** Proxies assumed in front of the app when `APIOME_TRUSTED_PROXY_HOPS` is unset or invalid. */
export const DEFAULT_TRUSTED_PROXY_HOPS = 1;

/**
 * Header containers this helper accepts: a WHATWG `Headers` (route handlers) or a
 * plain header object (NextAuth's `authorize(credentials, req)` request shape).
 */
export type HeaderLookup =
  | { get(name: string): string | null }
  | Record<string, string | string[] | undefined>;

/**
 * Read a header value from either supported container shape. A multi-value header (an array in
 * the plain-object shape) is joined with commas, as Node does for `x-forwarded-for`, so the
 * right-most entry is still the one the nearest proxy added.
 */
function readHeader(headers: HeaderLookup, name: string): string | null {
  if (typeof (headers as { get?: unknown }).get === 'function') {
    return (headers as { get(name: string): string | null }).get(name);
  }
  const value = (headers as Record<string, string | string[] | undefined>)[name];
  if (Array.isArray(value)) {
    return value.length > 0 ? value.join(', ') : null;
  }
  return value ?? null;
}

/**
 * Number of trusted proxies that append to `x-forwarded-for` in front of the app.
 *
 * @returns `APIOME_TRUSTED_PROXY_HOPS` when it is a whole number of at least 1, else
 *   {@link DEFAULT_TRUSTED_PROXY_HOPS}.
 */
export function trustedProxyHops(): number {
  const raw = process.env.APIOME_TRUSTED_PROXY_HOPS?.trim();
  if (!raw || !/^\d+$/.test(raw)) {
    return DEFAULT_TRUSTED_PROXY_HOPS;
  }
  const hops = Number(raw);
  return hops >= 1 ? hops : DEFAULT_TRUSTED_PROXY_HOPS;
}

/**
 * Resolve the caller's IP for use in a rate-limit key.
 *
 * @param headers Request headers (`Headers` instance or plain object; case-sensitive
 *   lower-case names are expected for the plain-object shape, which is how both
 *   Next.js and Node deliver them).
 * @returns The `x-forwarded-for` entry {@link trustedProxyHops} places from the right (the
 *   left-most entry when the header is shorter than that), else `x-real-ip`, else `'unknown'`.
 */
export function resolveClientIp(headers: HeaderLookup | null | undefined): string {
  if (!headers) {
    return 'unknown';
  }
  const hops = (readHeader(headers, 'x-forwarded-for') ?? '')
    .split(',')
    .map((hop) => hop.trim())
    .filter(Boolean);
  if (hops.length > 0) {
    return hops[Math.max(0, hops.length - trustedProxyHops())];
  }
  const realIp = readHeader(headers, 'x-real-ip')?.trim();
  return realIp || 'unknown';
}
