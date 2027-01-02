/**
 * `POST /api/browser-timings`: how long a page of the web app took to load, and to react to a click, as a
 * visitor's browser measured it (OPS-1.15, #8188).
 *
 * Public: the sign-in page reports too, and the request carries no cookie. `src/middleware.ts` refuses one that
 * this app's own pages did not send. What is accepted, the limit and what is passed on to REST:
 * `lib/browser-timings/endpoint.ts`.
 */

import { resolveClientIp } from '@lib/auth/client-ip';
import { checkRequestBudget } from '@lib/auth/login-rate-limit';
import { REPORTS_PER_MINUTE, answerBrowserTimings } from '@lib/browser-timings/endpoint';
import { UI_PAGES } from '@lib/browser-timings/routes';
import { getRestApiBaseUrl } from '@lib/rest-auth';

export const dynamic = 'force-dynamic';

/** Milliseconds of the limit's window. */
const MINUTE_MS = 60_000;

/**
 * Count one page view's timings.
 *
 * @param request - JSON body: a page template and one or both timings.
 * @returns See `answerBrowserTimings`.
 */
export async function POST(request: Request): Promise<Response> {
  return answerBrowserTimings(request, {
    app: 'ui',
    routes: UI_PAGES,
    restBase: getRestApiBaseUrl(),
    overLimit: (headers) => {
      const budget = checkRequestBudget(`browser-timings:${resolveClientIp(headers)}`, REPORTS_PER_MINUTE, MINUTE_MS);
      return budget.allowed ? null : Math.ceil(budget.retryAfterMs / 1000);
    },
  });
}
