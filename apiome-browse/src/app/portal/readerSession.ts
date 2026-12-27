/**
 * Server-side reader session read — PCX-1.1 (#5889).
 *
 * `GET /api/portal/reader` calls {@link getReaderSession} for the pages that show who is signed in; the
 * pages themselves are cached and must not (RCB-30, #7609): reading a cookie makes a page dynamic. It reads the
 * `HttpOnly` cookie (so it only works in Server Components and route handlers) and asks apiome-rest
 * whether the session is still live — revocation takes effect on the next page load, because nothing
 * here is cached beyond the request.
 */

import { cookies } from 'next/headers';

import { fetchReader, type ReaderProfile } from '../../../lib/portal/api';
import { parseReaderCookie, READER_SESSION_COOKIE } from '../../../lib/portal/session';
import { serverRestBase } from '../../../lib/rest/restFetch';

/** A live reader session. */
export interface ReaderSession {
  /** The tenant the session is bound to. */
  tenantSlug: string;
  /** The reader, as `GET …/auth/me` returns them. */
  reader: ReaderProfile;
}

/**
 * Read the signed-in reader, if any.
 *
 * @param tenantSlug - When given, only a session for this tenant counts — a reader signed in to one
 *   portal is not signed in to another.
 * Nothing is kept between requests.
 *
 * @returns The live session, or null when there is none, it belongs to another tenant, or apiome-rest
 *   no longer accepts it or does not answer in time.
 */
export async function getReaderSession(tenantSlug?: string): Promise<ReaderSession | null> {
  const store = await cookies();
  const parsed = parseReaderCookie(store.get(READER_SESSION_COOKIE)?.value);
  if (!parsed || (tenantSlug && parsed.tenantSlug !== tenantSlug)) return null;
  const reader = await fetchReader(serverRestBase(), parsed.tenantSlug, parsed.token);
  return reader ? { tenantSlug: parsed.tenantSlug, reader } : null;
}

/**
 * Prefix a Browse path with `NEXT_PUBLIC_BASE_PATH` for a plain HTML `<form action>`, which (unlike
 * `<Link>` and the router) Next does not prefix itself. Re-exported from the shared helper
 * (`lib/basePath.ts`, RCB-13 #7592) so existing imports keep working.
 */
export { withBasePath } from '../../../lib/basePath';
