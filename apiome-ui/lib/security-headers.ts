/**
 * Security response headers for every apiome-ui page and API route (RCU-15, #7819).
 *
 * This module is the single source of truth: `next.config.ts` hands {@link securityHeaderRules}
 * to Next's `headers()`. The production edge proxy (`deploy/Caddyfile`) does not front apiome-ui,
 * so nothing else sets these.
 *
 * What is sent, and why:
 * - `Content-Security-Policy: frame-ancestors 'none'` and `X-Frame-Options: DENY` — no other site
 *   (and no page of this one) may frame the editor or the admin console, so destructive buttons
 *   cannot be clickjacked. Enforced now.
 * - `Content-Security-Policy-Report-Only` — the full policy ({@link reportOnlyContentSecurityPolicy}).
 *   Browsers report violations in the console without blocking anything; once a release runs
 *   clean it is moved to the enforced header.
 * - `Strict-Transport-Security`, `X-Content-Type-Options: nosniff`,
 *   `Referrer-Policy: strict-origin-when-cross-origin` and a restrictive `Permissions-Policy`.
 *
 * The test-drive viewers (`/test-drive/*`) are left out: Export studio frames them from this
 * origin, and their route handlers set their own, stricter CSP (`frame-ancestors 'self'`,
 * `connect-src 'none'`) and `Referrer-Policy: no-referrer`.
 *
 * `X-Robots-Tag` (#8244) goes on every route, the viewers included: no page of the application
 * belongs in search results. `src/app/robots.ts` asks crawlers not to fetch them at all.
 */

/** One response header, in the shape Next's `headers()` takes. */
export type SecurityHeader = { key: string; value: string };

/** One `headers()` rule: a path pattern and the headers sent on it. */
export type SecurityHeaderRule = { source: string; headers: SecurityHeader[] };

/** Options for building the headers. */
export type SecurityHeaderOptions = {
  /**
   * `true` under `next dev`: the report-only policy then also allows `'unsafe-eval'` and
   * WebSocket connections, which React Refresh and HMR need, so the console stays quiet in dev.
   */
  dev?: boolean;
};

/**
 * Path pattern for every route except the self-framed test-drive viewers (`/test-drive/...`).
 * Matches `/`, so the root page is covered.
 */
export const SECURITY_HEADERS_SOURCE = '/((?!test-drive/).*)';

/** Path pattern for every route, `/` included. */
export const ALL_ROUTES_SOURCE = '/:path*';

/** Keeps a page a crawler fetched anyway out of search results (#8244). */
export const ROBOTS_TAG = 'noindex, nofollow';

/** HSTS: two years, all subdomains. Browsers ignore it on plain-HTTP (local) responses. */
export const STRICT_TRANSPORT_SECURITY = 'max-age=63072000; includeSubDomains';

/** Browser features the app never uses, each switched off for every origin. */
export const PERMISSIONS_POLICY = [
  'accelerometer=()',
  'autoplay=()',
  'browsing-topics=()',
  'camera=()',
  'display-capture=()',
  'geolocation=()',
  'gyroscope=()',
  'magnetometer=()',
  'microphone=()',
  'midi=()',
  'payment=()',
  'usb=()',
].join(', ');

/** Third-party origins the app loads from, by purpose. */
const TURNSTILE_ORIGIN = 'https://challenges.cloudflare.com';
/** `@monaco-editor/react` loads the editor from jsDelivr unless told otherwise. */
const MONACO_CDN_ORIGIN = 'https://cdn.jsdelivr.net';

/**
 * Build the full Content-Security-Policy, sent report-only for now.
 *
 * @param options `dev` adds what `next dev` needs (`'unsafe-eval'`, `ws:`).
 * @returns The policy, directives joined with `; `.
 */
export function reportOnlyContentSecurityPolicy(options: SecurityHeaderOptions = {}): string {
  const dev = options.dev === true;
  const scriptSrc = ["'self'", "'unsafe-inline'", TURNSTILE_ORIGIN, MONACO_CDN_ORIGIN];
  if (dev) scriptSrc.push("'unsafe-eval'");
  const connectSrc = ["'self'", TURNSTILE_ORIGIN, MONACO_CDN_ORIGIN];
  if (dev) connectSrc.push('ws:', 'wss:');
  return [
    "default-src 'self'",
    `script-src ${scriptSrc.join(' ')}`,
    `style-src 'self' 'unsafe-inline' ${MONACO_CDN_ORIGIN}`,
    "img-src 'self' data: blob: https:",
    `font-src 'self' data: ${MONACO_CDN_ORIGIN}`,
    `connect-src ${connectSrc.join(' ')}`,
    "worker-src 'self' blob:",
    `frame-src 'self' ${TURNSTILE_ORIGIN}`,
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join('; ');
}

/**
 * The security headers sent on every page and API route (except `/test-drive/*`).
 *
 * @param options `dev` loosens the report-only policy for `next dev`.
 * @returns The headers, in the order they are sent.
 */
export function securityHeaders(options: SecurityHeaderOptions = {}): SecurityHeader[] {
  return [
    { key: 'Content-Security-Policy', value: "frame-ancestors 'none'" },
    { key: 'Content-Security-Policy-Report-Only', value: reportOnlyContentSecurityPolicy(options) },
    { key: 'X-Frame-Options', value: 'DENY' },
    { key: 'Strict-Transport-Security', value: STRICT_TRANSPORT_SECURITY },
    { key: 'X-Content-Type-Options', value: 'nosniff' },
    { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
    { key: 'Permissions-Policy', value: PERMISSIONS_POLICY },
  ];
}

/**
 * The rules `next.config.ts` returns from `headers()`.
 *
 * @param options `dev` loosens the report-only policy for `next dev`.
 * @returns The security headers for every route except `/test-drive/*`, and `X-Robots-Tag` for all.
 */
export function securityHeaderRules(options: SecurityHeaderOptions = {}): SecurityHeaderRule[] {
  return [
    { source: SECURITY_HEADERS_SOURCE, headers: securityHeaders(options) },
    { source: ALL_ROUTES_SOURCE, headers: [{ key: 'X-Robots-Tag', value: ROBOTS_TAG }] },
  ];
}
