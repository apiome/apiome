/**
 * The server's side of a browser's report: check it, limit it, and pass it on to REST (OPS-1.15, #8188).
 *
 * The browser reports to the app it is on, so the report never leaves Apiome and needs no address of another
 * server. REST counts it (`POST /v1/internal/browser-timings`, a private path), because REST's numbers are
 * collected in every installation, and a separately hosted web app's are not.
 *
 * Nothing about the visitor is passed on: no address, no cookie, no header. The visitor's address is used
 * for the limit only, and not kept with the timings.
 */

import { readReport, sampleRate } from './report';

/** Reports one address may send a minute. 1 page view in 10 reports, so this is an office of readers. */
export const REPORTS_PER_MINUTE = 60;

/** The largest report accepted, in bytes: a template and two numbers. */
export const MAX_REPORT_BYTES = 512;

/** Milliseconds REST has to answer. */
export const RELAY_TIMEOUT_MS = 5_000;

/** What an app tells {@link answerBrowserTimings} about itself. */
export interface TimingsEndpoint {
  /** The app, as REST names it. */
  app: 'ui' | 'browse';
  /** The app's page templates. */
  routes: readonly string[];
  /** REST's root as the app's server reaches it, ending in `/v1`. */
  restBase: string;
  /** Count one report from the request's address: the seconds to wait when it is over the limit, else null. */
  overLimit: (headers: Headers) => number | null;
}

/** An answer without a body. Nobody reads it: the page is gone. */
function answer(status: number, headers: Record<string, string> = {}): Response {
  return new Response(null, { status, headers: { 'Cache-Control': 'no-store', ...headers } });
}

/**
 * Answer a browser's report.
 *
 * @param request - The browser's request.
 * @param endpoint - The app.
 * @param env - The environment ({@link sampleRate}).
 * @param fetchImpl - `fetch`, or a stand-in in tests.
 * @returns `204` once counted; `404` while the setting is 0; `429` over the limit, the visitor's or REST's;
 *   `411` or `413` for a body of unknown or too great length; `400` for anything but a template and the two
 *   timings; `503` when REST did not count it.
 */
export async function answerBrowserTimings(
  request: Request,
  endpoint: TimingsEndpoint,
  env: Record<string, string | undefined> = process.env,
  fetchImpl: typeof fetch = fetch
): Promise<Response> {
  if (sampleRate(env) === 0) return answer(404);
  const wait = endpoint.overLimit(request.headers);
  if (wait !== null) return answer(429, { 'Retry-After': String(wait) });

  const length = request.headers.get('content-length');
  if (length === null) return answer(411);
  if (!(Number(length) <= MAX_REPORT_BYTES)) return answer(413);
  const report = readReport(await request.json().catch(() => null), endpoint.routes);
  if (!report) return answer(400);

  try {
    const response = await fetchImpl(`${endpoint.restBase.replace(/\/+$/, '')}/internal/browser-timings`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ app: endpoint.app, ...report }),
      cache: 'no-store',
      signal: AbortSignal.timeout(RELAY_TIMEOUT_MS),
    });
    if (response.ok) return answer(204);
    if (response.status === 429) return answer(429, { 'Retry-After': response.headers.get('retry-after') ?? '60' });
  } catch {
    // REST did not answer: as below.
  }
  return answer(503);
}
