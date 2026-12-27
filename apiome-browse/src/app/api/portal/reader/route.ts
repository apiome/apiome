/**
 * `GET /api/portal/reader?tenant=<slug>` — who is signed in to a portal, for the page's own scripts
 * (RCB-30, #7609).
 *
 * Public pages are cached and the same for everybody, so they cannot say who is signed in, and the
 * session cookie is `HttpOnly`, so the browser cannot either. The parts of a page that depend on the
 * reader ask here after it loads. The answer is never cached.
 */

import { NextResponse, type NextRequest } from 'next/server';

import { isTenantSlug } from '../../../../../lib/portal/session';
import { getReaderSession } from '../../../portal/readerSession';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

/**
 * @param request - The request; `tenant` names the portal.
 * @returns `{ email }`: the reader's address, or null when nobody is signed in to that portal.
 */
export async function GET(request: NextRequest): Promise<NextResponse> {
  const tenant = request.nextUrl.searchParams.get('tenant');
  const session = isTenantSlug(tenant) ? await getReaderSession(tenant) : null;
  return NextResponse.json(
    { email: session?.reader.email ?? null },
    { headers: { 'Cache-Control': 'private, no-store' } }
  );
}
