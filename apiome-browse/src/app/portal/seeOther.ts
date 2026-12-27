/**
 * The redirect the portal's POST handlers answer with — RCB-9 (#7588).
 *
 * `Location` is relative, so the browser stays on the address it is using whatever host the server
 * sees. `NextResponse.redirect` needs an absolute URL, which would name the server's own host.
 */

import { NextResponse } from 'next/server';

import { withBasePath } from '../../../lib/basePath';

/**
 * Redirect (303, so the browser follows with a GET) to a Browse path under the base path.
 *
 * @param path - The destination path without the base path, with an optional query string.
 * @returns The redirect response.
 */
export function seeOther(path: string): NextResponse {
  // Parsed against a placeholder host to percent-encode it and resolve any `..`; only the path is kept.
  const url = new URL(withBasePath(path), 'http://browse.invalid');
  // `/..//evil.example` resolves to `//evil.example`, which a browser reads as another host.
  const pathname = url.pathname.replace(/^\/+/, '/');
  return new NextResponse(null, { status: 303, headers: { Location: `${pathname}${url.search}${url.hash}` } });
}
