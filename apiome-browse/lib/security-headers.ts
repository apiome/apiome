/**
 * Security response headers for every apiome-browse page and route (RCB-10, #7589).
 *
 * This module is the single source of truth: `next.config.ts` hands {@link securityHeaderRules}
 * to Next's `headers()`, and `src/proxy.ts` sends {@link reportOnlyPolicyHeader}. It mirrors apiome-ui's `lib/security-headers.ts` (RCU-15, #7819), with a
 * policy fitted to the public site: no third-party scripts, and the browser talks only to this site,
 * the REST API (portal sign-in, search, exports) and the mock server.
 *
 * What is sent, and why:
 * - `Content-Security-Policy: frame-ancestors 'none'` and `X-Frame-Options: DENY` — no other site
 *   may frame Browse, so the Try It credential fields and the portal sign-in cannot be clickjacked.
 *   Enforced now: browsers ignore `frame-ancestors` in a report-only policy.
 * - `Content-Security-Policy-Report-Only` — the full policy ({@link reportOnlyContentSecurityPolicy}).
 *   Browsers report violations in the console without blocking anything; once a release runs clean
 *   it is moved to the enforced header.
 * - `Strict-Transport-Security`, `X-Content-Type-Options: nosniff`,
 *   `Referrer-Policy: strict-origin-when-cross-origin` and a restrictive `Permissions-Policy`.
 *
 * Next writes the result of `headers()` into the build (`routes-manifest.json`), so nothing in it may
 * depend on the deployment. The report-only policy names the REST and mock origins, so the proxy sends it
 * and reads them from the environment **when the site runs** (RCB-29, #7608).
 */

/** One response header, in the shape Next's `headers()` takes. */
export type SecurityHeader = { key: string; value: string };

/** One `headers()` rule: a path pattern and the headers sent on it. */
export type SecurityHeaderRule = { source: string; headers: SecurityHeader[] };

/** The environment variables the policy reads. */
export type SecurityHeaderEnv = {
  /** The browser-facing REST root, e.g. `https://api.example.com/v1`. */
  NEXT_PUBLIC_REST_API_BASE_URL?: string;
  /** The browser-facing mock server, e.g. `https://mock.example.com`. */
  APIOME_MOCK_PUBLIC_BASE_URL?: string;
  /** Extra `connect-src` sources, separated by spaces or commas. */
  BROWSE_CSP_CONNECT_SRC?: string;
  /** `development` under `next dev`, `production` under `next start`. */
  NODE_ENV?: string;
};

/** Options for building the headers. */
export type SecurityHeaderOptions = {
  /**
   * `true` under `next dev`: the report-only policy then also allows `'unsafe-eval'` and
   * WebSocket connections, which React Refresh and HMR need, so the console stays quiet in dev.
   */
  dev?: boolean;
  /**
   * Origins the browser may connect to besides this site (`connect-src`). Build them with
   * {@link connectSources}. Defaults to the local REST API and mock server.
   */
  connectSrc?: string[];
};

/** Path pattern for every route, `/` included. */
export const SECURITY_HEADERS_SOURCE = '/:path*';

/** HSTS: two years, all subdomains. Browsers ignore it on plain-HTTP (local) responses. */
export const STRICT_TRANSPORT_SECURITY = 'max-age=63072000; includeSubDomains';

/** The REST root a development site uses when `NEXT_PUBLIC_REST_API_BASE_URL` is unset. */
export const DEFAULT_REST_API_BASE_URL = 'http://localhost:8000/v1';

/** The mock server a development site uses when `APIOME_MOCK_PUBLIC_BASE_URL` is unset. */
export const DEFAULT_MOCK_PUBLIC_BASE_URL = 'http://localhost:8775';

/** Browser features the site never uses, each switched off for every origin. */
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

/**
 * The origin (`scheme://host[:port]`) of a URL, for a CSP source list.
 *
 * @param url An absolute `http:` or `https:` URL, possibly with a path.
 * @returns The origin, or `null` when the value is empty, not a URL, or not HTTP(S).
 */
export function urlOrigin(url: string | undefined): string | null {
  const trimmed = url?.trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null;
    return parsed.origin;
  } catch {
    return null;
  }
}

/**
 * Whether a value from `BROWSE_CSP_CONNECT_SRC` is safe to put in the policy. A `;` or a quote
 * would end the directive or add a keyword (`'unsafe-inline'`), so only host sources pass: letters,
 * digits and `* . : / - [ ]` (an origin, a scheme such as `wss:`, a `*.` wildcard host, a port).
 *
 * @param source One space- or comma-separated item.
 * @returns `true` when the item may be added to `connect-src`.
 */
export function isSafeCspSource(source: string): boolean {
  return /^[a-z0-9*.:/\-[\]]+$/i.test(source);
}

/**
 * The sources the browser may connect to besides this site: the REST API's origin, the mock
 * server's origin and any extra sources in `BROWSE_CSP_CONNECT_SRC`, each once, in that order.
 * An extra source that is not a plain host source is dropped. In production an unset URL adds nothing:
 * a visitor has no use for `localhost`.
 *
 * @param env The environment (normally `process.env`), read when the site runs.
 * @returns The `connect-src` sources, without `'self'`.
 */
export function connectSources(env: SecurityHeaderEnv): string[] {
  const production = env.NODE_ENV === 'production';
  const sources = [
    urlOrigin(env.NEXT_PUBLIC_REST_API_BASE_URL || (production ? '' : DEFAULT_REST_API_BASE_URL)),
    urlOrigin(env.APIOME_MOCK_PUBLIC_BASE_URL || (production ? '' : DEFAULT_MOCK_PUBLIC_BASE_URL)),
    ...(env.BROWSE_CSP_CONNECT_SRC ?? '').split(/[\s,]+/).filter((s) => s && isSafeCspSource(s)),
  ].filter((s): s is string => Boolean(s));
  return [...new Set(sources)];
}

/**
 * Build the full Content-Security-Policy, sent report-only for now.
 *
 * Monaco is served from this site (`lib/monaco/selfHostedMonaco.ts`), so no script, style, font or
 * worker comes from a CDN. `'unsafe-inline'` stays for scripts and styles: Next inlines its
 * bootstrap scripts, and Monaco and React set inline styles.
 *
 * @param options `dev` adds what `next dev` needs (`'unsafe-eval'`, `ws:`); `connectSrc` lists
 *   the REST and mock origins.
 * @returns The policy, directives joined with `; `.
 */
export function reportOnlyContentSecurityPolicy(options: SecurityHeaderOptions = {}): string {
  const dev = options.dev === true;
  const remote = options.connectSrc ?? connectSources({});
  const scriptSrc = ["'self'", "'unsafe-inline'"];
  if (dev) scriptSrc.push("'unsafe-eval'");
  const connectSrc = ["'self'", ...remote];
  if (dev) connectSrc.push('ws:', 'wss:');
  return [
    "default-src 'self'",
    `script-src ${scriptSrc.join(' ')}`,
    "style-src 'self' 'unsafe-inline'",
    // Pact and MCP badges are images on the REST origin, which is plain HTTP in local setups.
    `img-src ${["'self'", 'data:', 'blob:', 'https:', ...remote].join(' ')}`,
    "font-src 'self' data:",
    `connect-src ${connectSrc.join(' ')}`,
    "worker-src 'self' blob:",
    "frame-src 'none'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join('; ');
}

/**
 * The report-only policy of this deployment, for `src/proxy.ts` to send.
 *
 * @param env The environment (normally `process.env`), read when the site runs.
 * @returns The `Content-Security-Policy-Report-Only` header.
 */
export function reportOnlyPolicyHeader(env: SecurityHeaderEnv): SecurityHeader {
  const options = { dev: env.NODE_ENV === 'development', connectSrc: connectSources(env) };
  return { key: 'Content-Security-Policy-Report-Only', value: reportOnlyContentSecurityPolicy(options) };
}

/**
 * The security headers that are the same for every deployment, sent on every page and route.
 *
 * @returns The headers, in the order they are sent.
 */
export function securityHeaders(): SecurityHeader[] {
  return [
    { key: 'Content-Security-Policy', value: "frame-ancestors 'none'" },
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
 * @returns One rule covering every route.
 */
export function securityHeaderRules(): SecurityHeaderRule[] {
  return [{ source: SECURITY_HEADERS_SOURCE, headers: securityHeaders() }];
}
