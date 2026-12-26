/**
 * `POST /api/client-errors` — write a screen's failure to the server's log (RCU-16, #7820).
 *
 * An error thrown in the browser is otherwise seen by nobody but its reader. The error pages post
 * it here and show the id this answers with, so that id finds the log line. (An error thrown on
 * the server is already logged by Next, with its `digest` as the id.)
 *
 * Only a signed-in user or a signed-in administrator may write to the log, a limited number of
 * times a minute. The line is one JSON value, so a report cannot forge a second line.
 */

import { randomUUID } from 'node:crypto';
import { NextRequest, NextResponse } from 'next/server';
import { checkRequestBudget } from '@lib/auth/login-rate-limit';
import { getAuthSession } from '@lib/auth/server-session';
import { clipClientErrorReport } from '@lib/client-error-report';
import { jsonBodyOr400 } from '@lib/json-body';
import { isAdminAuthenticated } from '@/app/utils/adminAuth';

export const dynamic = 'force-dynamic';

/** Reports one person may send a minute. A screen that fails in a loop must not fill the log. */
const REPORTS_PER_MINUTE = 20;

/**
 * Who is reporting.
 *
 * @returns The user's id, `admin` for the admin console, or `null` when signed out.
 */
async function resolveReporter(): Promise<string | null> {
  const session = await getAuthSession();
  if (session?.user?.user_id) return `user:${session.user.user_id}`;
  return (await isAdminAuthenticated()) ? 'admin' : null;
}

/**
 * Log one failure.
 *
 * @param request JSON body: a `ClientErrorReport`.
 * @returns 201 `{ success: true, id }` once logged; 401 signed out; 429 over the limit; 400 for a
 *   body that is not a JSON object.
 */
export async function POST(request: NextRequest) {
  const reporter = await resolveReporter();
  if (!reporter) {
    return NextResponse.json({ success: false, error: 'Unauthorized' }, { status: 401 });
  }

  const budget = checkRequestBudget(`client-errors:${reporter}`, REPORTS_PER_MINUTE);
  if (!budget.allowed) {
    return NextResponse.json(
      { success: false, error: 'Too many error reports; try again shortly' },
      { status: 429, headers: { 'Retry-After': String(Math.ceil(budget.retryAfterMs / 1000)) } },
    );
  }

  const body = await jsonBodyOr400(request);
  if (body instanceof NextResponse) return body;

  const id = randomUUID();
  console.error('[client-error]', JSON.stringify({ id, reporter, ...clipClientErrorReport(body) }));
  return NextResponse.json({ success: true, id }, { status: 201 });
}
