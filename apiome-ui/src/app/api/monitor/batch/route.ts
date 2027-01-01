/**
 * The panels in view, for the Operations page (`GET /api/monitor/batch`, OPS-1.8, #8179).
 *
 * A read for the monitor session and for nothing else: with `MONITOR_PASSWORD` unset it is a 404,
 * without a valid `monitor_session` cookie a 401. An admin session does not open it. The answer is
 * apiome-rest's `GET /v1/monitor/batch` (`lib/monitor/monitor-api-proxy.ts`); the browser never
 * reaches apiome-rest or the metrics database itself.
 */
import { NextRequest, NextResponse } from 'next/server';
import { cookies } from 'next/headers';
import { isMonitorSiteEnabled } from '@lib/auth/monitor-config';
import { MONITOR_SESSION_COOKIE, verifyMonitorSessionToken } from '@lib/auth/monitor-session';
import { forwardMonitorBatch } from '@lib/monitor/monitor-api-proxy';

/** Read the cookie on every request: never cache an answer. */
export const dynamic = 'force-dynamic';

/**
 * Answer the panels named in the query, over its time range.
 *
 * @param request `?panel=a&panel=b`, with `range`, or `start` and `end`, and `compare=true`.
 * @returns apiome-rest's answer; 400 for a query that names no panel or no time; 401 without a
 *   monitor session; 404 while the site is off; 502 when apiome-rest did not answer.
 */
export async function GET(request: NextRequest) {
  if (!isMonitorSiteEnabled()) {
    return NextResponse.json({ error: 'Not found' }, { status: 404 });
  }
  const token = (await cookies()).get(MONITOR_SESSION_COOKIE)?.value;
  if (!token || !(await verifyMonitorSessionToken(token))) {
    return NextResponse.json({ error: 'Monitor site sign-in required.' }, { status: 401 });
  }
  const result = await forwardMonitorBatch(request.nextUrl.searchParams, token);
  return NextResponse.json(result.body, { status: result.status, headers: { 'Cache-Control': 'no-store' } });
}
