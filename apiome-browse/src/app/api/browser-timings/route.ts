/**
 * `POST /api/browser-timings`: how long a page of Browse took to load, and to react to a click, as a visitor's
 * browser measured it (OPS-1.15, #8188).
 *
 * Public, for Browse's own pages only: a request another site sent is a `403`. What is accepted, the limit and
 * what is passed on to REST: `lib/browserTimings/endpoint.ts`.
 */

import { REPORTS_PER_MINUTE, answerBrowserTimings } from '../../../../lib/browserTimings/endpoint';
import { BROWSE_PAGES } from '../../../../lib/browserTimings/routes';
import { VisitorLimiter } from '../../../../lib/http/visitorLimit';
import { serverRestBase } from '../../../../lib/rest/restFetch';
import { isSameOriginRequest } from '../../../../lib/tryit/relayGuard';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

/** Reports per minute from one address. */
const limiter = new VisitorLimiter(REPORTS_PER_MINUTE);

/**
 * Count one page view's timings.
 *
 * @param request - JSON body: a page template and one or both timings.
 * @returns `403` for a request from another site; otherwise see `answerBrowserTimings`.
 */
export async function POST(request: Request): Promise<Response> {
  if (!isSameOriginRequest(request.headers)) return new Response(null, { status: 403 });
  return answerBrowserTimings(request, {
    app: 'browse',
    routes: BROWSE_PAGES,
    restBase: serverRestBase(),
    overLimit: (headers) => {
      const decision = limiter.take(headers);
      return decision.allowed ? null : decision.retryAfterSeconds;
    },
  });
}
