/**
 * `POST /portal/sign-out` — sign the reader out, PCX-1.1 (#5889).
 *
 * Revokes the session in apiome-rest (so it is refused from the next request on, on every device that
 * holds the cookie value) and clears the cookie, then returns to the tenant's page. The cookie is
 * cleared even when apiome-rest fails or does not answer in time. Only a same-origin post is accepted.
 */

import { NextResponse, type NextRequest } from 'next/server';

import { signOutReader } from '../../../../lib/portal/api';
import {
  isSameOriginPost,
  parseReaderCookie,
  READER_SESSION_COOKIE,
  readerCookieOptions,
} from '../../../../lib/portal/session';
import { publicOrigin } from '../../../../lib/publicUrl';
import { serverRestBase } from '../../../../lib/rest/restFetch';
import { seeOther } from '../seeOther';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function POST(request: NextRequest): Promise<NextResponse> {
  if (!isSameOriginPost(request.headers.get('origin'), publicOrigin(request))) {
    return new NextResponse('Forbidden', { status: 403 });
  }
  const session = parseReaderCookie(request.cookies.get(READER_SESSION_COOKIE)?.value);
  if (session) {
    await signOutReader(serverRestBase(), session.tenantSlug, session.token);
  }

  const response = seeOther(session ? `/tenant/${session.tenantSlug}` : '/');
  response.cookies.set(
    READER_SESSION_COOKIE,
    '',
    readerCookieOptions(process.env.NEXT_PUBLIC_BASE_PATH, new Date(0), process.env.NODE_ENV === 'production'),
  );
  return response;
}
