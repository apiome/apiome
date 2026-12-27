/**
 * Load shedding for the Browse site (DBP-1.27, #7210).
 *
 * Runs before every page and route handler. While the database pool is saturated, or a connection
 * failure was seen in the last few seconds, the request is answered `503` with `Retry-After`
 * instead of being rendered: a crawler backs off and retries, where a page rendered without its
 * data used to answer `404` and be dropped from the index. The decision is
 * `lib/db/availability.ts`; this file only turns it into a response.
 *
 * It also answers `429` for a search page whose visitor has no search left (REL-9, #8097): a page cannot set
 * a status itself. The page does the counting (`searchPageLimiter` in `lib/http/visitorLimit.ts`).
 *
 * Static assets are not matched — they need no database.
 */

import { NextResponse, type NextRequest } from 'next/server';
import { shedReason } from '../lib/db/availability';
import { RETRY_AFTER_SECONDS } from '../lib/db/errors';
import { searchPageLimiter, tooManyRequestsHeaders } from '../lib/http/visitorLimit';

/**
 * Refuse the request when the database cannot take it, or its visitor has searched too often.
 *
 * @param request - The request.
 * @returns A `503` or `429` response, or nothing to let the request through.
 */
export function proxy(request: NextRequest): NextResponse | undefined {
  const reason = shedReason();
  if (!reason) return refuseSearch(request);
  return new NextResponse('The API Library is temporarily unavailable. Try again shortly.', {
    status: 503,
    headers: {
      'Content-Type': 'text/plain; charset=utf-8',
      'Retry-After': String(RETRY_AFTER_SECONDS),
      'Cache-Control': 'no-store',
      'X-Apiome-Shed': reason,
    },
  });
}

/**
 * Refuse a search page when its visitor's address is over the limit.
 *
 * @param request - The request.
 * @returns A `429` response, or nothing for another page or a visitor within the limit.
 */
function refuseSearch(request: NextRequest): NextResponse | undefined {
  if (request.nextUrl.pathname !== '/search') return undefined;
  const decision = searchPageLimiter().peek(request.headers);
  if (decision.allowed) return undefined;
  return new NextResponse(
    'Too many searches from your address. This one did not run. Wait a moment, then reload the page.',
    {
      status: 429,
      headers: {
        'Content-Type': 'text/plain; charset=utf-8',
        ...tooManyRequestsHeaders(decision.retryAfterSeconds),
      },
    }
  );
}

export const config = {
  matcher: ['/((?!_next/static|_next/image|favicon.ico|.*\\.(?:png|svg|ico|jpg|jpeg|gif|webp|woff2?|css|js|map)$).*)'],
};
