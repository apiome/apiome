/**
 * `POST /portal/auth/session` — exchange a magic-link token for a reader session, PCX-1.1 (#5889).
 *
 * Posted by the **Continue** button on `/portal/auth/exchange`. On success the session token goes into
 * the `HttpOnly` reader cookie (it never reaches page scripts) and the reader is sent to where the link
 * asked to land. On a refusal the reader is sent to `/portal/auth/error`, which names the reason —
 * expired, already used, or not valid — rather than silently landing on a public page.
 *
 * Only a same-origin post is accepted, so another site cannot sign a visitor in as someone else.
 */

import { NextResponse, type NextRequest } from 'next/server';

import { exchangeToken } from '../../../../../lib/portal/api';
import {
  encodeReaderCookie,
  isSameOriginPost,
  isTenantSlug,
  READER_SESSION_COOKIE,
  readerCookieOptions,
  safeReturnTo,
} from '../../../../../lib/portal/session';
import { publicOrigin } from '../../../../../lib/publicUrl';
import { serverRestBase } from '../../../../../lib/rest/restFetch';
import { seeOther } from '../../seeOther';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function POST(request: NextRequest): Promise<NextResponse> {
  if (!isSameOriginPost(request.headers.get('origin'), publicOrigin(request))) {
    return new NextResponse('Forbidden', { status: 403 });
  }
  const form = await request.formData();
  const tenant = String(form.get('tenant') ?? '');
  const token = String(form.get('token') ?? '');
  if (!isTenantSlug(tenant) || !token) {
    return seeOther('/portal/auth/error?reason=invalid');
  }

  const outcome = await exchangeToken(serverRestBase(), tenant, token, request.headers.get('user-agent'));
  if (!outcome.ok) {
    return seeOther(`/portal/auth/error?tenant=${tenant}&reason=${outcome.reason}`);
  }

  const response = seeOther(safeReturnTo(outcome.grant.return_to, `/tenant/${tenant}`));
  response.cookies.set(
    READER_SESSION_COOKIE,
    encodeReaderCookie(tenant, outcome.grant.session_token),
    readerCookieOptions(
      process.env.NEXT_PUBLIC_BASE_PATH,
      new Date(outcome.grant.expires_at),
      process.env.NODE_ENV === 'production',
    ),
  );
  return response;
}
