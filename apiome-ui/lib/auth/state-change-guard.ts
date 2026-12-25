/**
 * The one check every state-changing `/api/*` request passes before its route runs — RCU-23 (#7827).
 *
 * In production the session cookie is scoped to the parent domain, so a page on any sibling subdomain
 * is same-site and `SameSite=Lax` does not stop its POST from carrying the cookie. `src/middleware.ts`
 * therefore asks {@link refuseStateChange} about every request, and it refuses a write that
 *
 * - was not sent by a page of this app's own origin (`403`, see {@link isSameOriginRequest}), or
 * - carries a body that is not declared as JSON (`415`): the proxies forward bodies to apiome-rest as
 *   `application/json`, so what a plain HTML form can send must not reach them.
 *
 * Pure: it reads the method, the path and the headers, never the body.
 */

import { isSameOriginRequest, type OriginCheckHeaders } from '@lib/auth/same-origin';

/** Why a request was refused: the HTTP status and the body to answer with. */
export interface StateChangeRefusal {
  status: 403 | 415;
  body: { success: false; error: string; code: 'cross-site-request' | 'json-required'; detail: string };
}

/** The methods that change nothing. Browsers send no `Origin` on a same-origin GET. */
const SAFE_METHODS: ReadonlySet<string> = new Set(['GET', 'HEAD', 'OPTIONS']);

/** Where Better Auth's catch-all route lives. */
const AUTH_PREFIX = '/api/auth/';

/**
 * This app's own routes under `/api/auth/`. Everything else there is Better Auth's, which checks the
 * origin itself and must accept posts from other sites (Sign in with Apple, SAML responses).
 */
export const APP_AUTH_ROUTES: readonly string[] = ['/api/auth/link', '/api/auth/signup-intent'];

/** The uploads whose body is a file, not JSON. */
const FILE_UPLOADS: ReadonlyArray<{ method: string; path: RegExp }> = [
  // The members CSV import (multipart).
  { method: 'POST', path: /^\/api\/access\/members\/import$/ },
  // A contract file: YAML, JSON or a zip, as the browser typed it.
  { method: 'PUT', path: /^\/api\/contracts\/[^/]+\/file$/ },
];

/** Matches `application/json`, with or without parameters. */
const JSON_TYPE = /^application\/json\s*(;|$)/i;

/**
 * Is the path one of Better Auth's own endpoints?
 *
 * @param pathname - The request path.
 * @returns True under `/api/auth/`, except for {@link APP_AUTH_ROUTES}.
 */
function isBetterAuthRoute(pathname: string): boolean {
  if (!pathname.startsWith(AUTH_PREFIX)) return false;
  return !APP_AUTH_ROUTES.some((route) => pathname === route || pathname.startsWith(`${route}/`));
}

/**
 * Does the request carry a body that is not declared as JSON?
 *
 * @param headers - The request's headers.
 * @returns True for any other `Content-Type`, and for a body without one. A write without a body is fine.
 */
function hasUndeclaredJsonBody(headers: OriginCheckHeaders): boolean {
  const type = headers.get('content-type');
  if (type) return !JSON_TYPE.test(type.trim());
  return Number(headers.get('content-length') ?? 0) > 0 || headers.get('transfer-encoding') !== null;
}

/**
 * Refuse a state-changing API request that the app's own pages did not make, or whose body is not JSON.
 *
 * @param method - The HTTP method.
 * @param pathname - The request path, e.g. `/api/connectors`.
 * @param headers - The request's headers.
 * @returns The refusal, or `null` when the request may go on to its route.
 */
export function refuseStateChange(
  method: string,
  pathname: string,
  headers: OriginCheckHeaders,
): StateChangeRefusal | null {
  const verb = method.toUpperCase();
  if (SAFE_METHODS.has(verb) || !pathname.startsWith('/api/') || isBetterAuthRoute(pathname)) return null;
  if (!isSameOriginRequest(headers)) {
    return {
      status: 403,
      body: {
        success: false,
        error: 'Forbidden',
        code: 'cross-site-request',
        detail: 'The Origin header does not name the host this request was sent to.',
      },
    };
  }
  const isUpload = FILE_UPLOADS.some((upload) => upload.method === verb && upload.path.test(pathname));
  if (!isUpload && hasUndeclaredJsonBody(headers)) {
    return {
      status: 415,
      body: {
        success: false,
        error: 'Unsupported media type',
        code: 'json-required',
        detail: 'Send the body as application/json.',
      },
    };
  }
  return null;
}
