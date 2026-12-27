/**
 * Browse's public address — RCB-9 (#7588).
 *
 * `BROWSE_PUBLIC_URL` (origin plus base path, for example `https://apis.example.com/browse`) is the
 * one source of every absolute Browse URL and of the origin the portal accepts posts from. The
 * request is not: its `Host` is whatever the client sent, and behind a proxy it can be an internal
 * address. Only outside production, when the variable is unset, is the request's own address used.
 *
 * The variable is read when it is needed, on the server, so changing it takes a restart, not a build.
 */

import { basePath, requestOrigin, type OriginHeaders } from './basePath';

/** The environment variables this module reads. */
type Env = Record<string, string | undefined>;

/** The part of a request the development fallback reads. */
export interface AddressedRequest {
  /** The request's URL. A page has none. */
  url?: string;
  /** The request's headers. */
  headers: OriginHeaders;
}

/**
 * The configured public address.
 *
 * @param env - The environment to read; defaults to `process.env`.
 * @returns `BROWSE_PUBLIC_URL` as a URL, or `undefined` when it is unset or not a plain `http(s)`
 *   address (one with credentials, a query or a fragment is refused).
 */
export function configuredPublicUrl(env: Env = process.env): URL | undefined {
  const raw = env.BROWSE_PUBLIC_URL?.trim();
  if (!raw) return undefined;
  try {
    const url = new URL(raw);
    const plain = !url.username && !url.password && !url.search && !url.hash;
    return plain && (url.protocol === 'https:' || url.protocol === 'http:') ? url : undefined;
  } catch {
    return undefined;
  }
}

/**
 * The origin visitors reach Browse at.
 *
 * @param request - The request being answered; read only by the development fallback.
 * @param env - The environment to read; defaults to `process.env`.
 * @returns For example `https://apis.example.com`, or `undefined` when it is not known: in
 *   production, whenever `BROWSE_PUBLIC_URL` is not usable.
 */
export function publicOrigin(request: AddressedRequest, env: Env = process.env): string | undefined {
  const configured = configuredPublicUrl(env);
  if (configured) return configured.origin;
  if (env.NODE_ENV === 'production') return undefined;
  return requestOrigin(request.headers)?.origin ?? (request.url ? new URL(request.url).origin : undefined);
}

/**
 * The root every absolute Browse URL starts with: the public origin plus the base path.
 *
 * @param request - The request being answered; read only by the development fallback.
 * @param env - The environment to read; defaults to `process.env`.
 * @returns For example `https://apis.example.com/browse`, without a trailing slash, or `undefined`
 *   in production when `BROWSE_PUBLIC_URL` is not usable.
 */
export function siteRoot(request: AddressedRequest, env: Env = process.env): string | undefined {
  const configured = configuredPublicUrl(env);
  if (configured) return `${configured.origin}${configured.pathname.replace(/\/+$/, '')}`;
  const origin = publicOrigin(request, env);
  return origin && `${origin}${basePath()}`;
}

/**
 * Log one error when a production server starts without a usable `BROWSE_PUBLIC_URL`, or with one
 * whose path is not the base path the site was built with.
 *
 * @param env - The environment to read; defaults to `process.env`.
 */
export function reportPublicUrlProblem(env: Env = process.env): void {
  const configured = configuredPublicUrl(env);
  if (!configured) {
    console.error(
      '[apiome-browse] BROWSE_PUBLIC_URL is not set to an http(s) address. Portal sign-in, sign-out and ' +
        'feedback are refused, and feeds and agent manifests have no absolute links, until it is ' +
        '(see "Public address" in apiome-browse/README.md).'
    );
    return;
  }
  const path = configured.pathname.replace(/\/+$/, '');
  if (path !== basePath()) {
    console.error(
      `[apiome-browse] BROWSE_PUBLIC_URL has the path "${path || '/'}", but this build is served under ` +
        `"${basePath() || '/'}" (NEXT_PUBLIC_BASE_PATH). Links in feeds and agent manifests may not work.`
    );
  }
}
