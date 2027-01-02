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
 * A request that goes through gets the report-only content security policy (RCB-29, #7608). It names the REST
 * and mock origins, which are known when the server runs; the headers in `next.config.ts` are fixed when
 * the site is built.
 *
 * It also gets the share of page views that report their timings (OPS-1.15, #8188;
 * `lib/browserTimings/report.ts`), in a `Server-Timing` header: cached pages cannot know the setting.
 *
 * Static assets are not matched — they need no database. Nor are the probes `/livez` and `/readyz` (RCB-44,
 * #7623): a `503` from here would restart a healthy container.
 */

import { NextResponse, type NextRequest } from 'next/server';
import { sampleRate, serverTimingHeader } from '../lib/browserTimings/report';
import { shedReason } from '../lib/db/availability';
import { RETRY_AFTER_SECONDS } from '../lib/db/errors';
import { searchPageLimiter, tooManyRequestsHeaders } from '../lib/http/visitorLimit';
import { reportOnlyPolicyHeader } from '../lib/security-headers';

/**
 * Refuse the request when the database cannot take it, or its visitor has searched too often.
 *
 * @param request - The request.
 * @returns A `503` or `429` response, or one that lets the request through with the policy header.
 */
export function proxy(request: NextRequest): NextResponse {
  const reason = shedReason();
  if (!reason) return refuseSearch(request) ?? letThrough();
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
 * Let the request through, and send the report-only policy and the sampling rate with its answer.
 *
 * @returns The response Next continues with.
 */
function letThrough(): NextResponse {
  const { key, value } = reportOnlyPolicyHeader(process.env);
  const timings = serverTimingHeader(sampleRate(process.env));
  return NextResponse.next({ headers: { [key]: value, ...(timings && { 'Server-Timing': timings }) } });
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
  matcher: ['/((?!livez$|readyz$|_next/static|_next/image|favicon.ico|.*\\.(?:png|svg|ico|jpg|jpeg|gif|webp|woff2?|css|js|map)$).*)'],
};
