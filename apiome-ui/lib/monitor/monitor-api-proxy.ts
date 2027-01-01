/**
 * The monitor site's way to the monitor API (OPS-1.8, #8179).
 *
 * The Operations page cannot call apiome-rest itself: it is another origin, and the signed
 * `monitor_session` cookie lives on the UI's host. So the page asks `GET /api/monitor/batch`, and
 * that route forwards here to `GET /v1/monitor/batch` (OPS-1.6, #8177) with the session in the
 * `X-Monitor-Session` header. apiome-rest verifies it again; this forwarder adds no authority.
 *
 * Only what the monitor API reads is passed on: panel names, a named range or a start and an end,
 * and whether to compare. A panel is a name, never a query, here as there.
 *
 * It never throws: an apiome-rest that cannot be reached is a `502` with a body the page shows.
 *
 * Server-only: import from API routes, never from a client component.
 */
import { REST_API_BASE_URL } from '../rest-auth';
import { MONITOR_SESSION_HEADER } from '../auth/monitor-session';

/** The most panels one request may name: the monitor API's own limit. */
export const MAX_BATCH_PANELS = 40;

/** How long one request may take: the monitor API answers within twice its own query limit. */
export const MONITOR_PROXY_TIMEOUT_MS = 20_000;

/** What a panel's name looks like; anything else is not passed on. */
const PANEL_NAME = /^[a-z0-9_]{1,64}$/;

/** The ranges the monitor API names. */
const RANGE_NAME = /^[0-9]{1,3}[hd]$/;

/** A zoomed range's start or end: an ISO 8601 time. */
const MOMENT = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,3})?Z$/;

/** What is sent back to the page. */
export interface MonitorProxyResult {
  /** The status to answer with: apiome-rest's, `400` for a request not worth sending, or `502`. */
  status: number;
  /** The JSON body to answer with. */
  body: unknown;
}

/**
 * The query to send to the monitor API, built from what the page asked for.
 *
 * @param asked The page's query.
 * @returns The query to forward, or `null` when it names no panel, too many, or a time or range
 *   that is not one.
 */
export function monitorBatchQuery(asked: URLSearchParams): URLSearchParams | null {
  const panels = [...new Set(asked.getAll('panel'))];
  if (panels.length === 0 || panels.length > MAX_BATCH_PANELS) return null;
  if (!panels.every((name) => PANEL_NAME.test(name))) return null;
  const query = new URLSearchParams();
  panels.forEach((name) => query.append('panel', name));

  const range = asked.get('range');
  const start = asked.get('start');
  const end = asked.get('end');
  if (start !== null || end !== null) {
    if (range !== null || start === null || end === null) return null;
    if (!MOMENT.test(start) || !MOMENT.test(end)) return null;
    query.set('start', start);
    query.set('end', end);
  } else if (range !== null) {
    if (!RANGE_NAME.test(range)) return null;
    query.set('range', range);
  }
  if (asked.get('compare') === 'true') query.set('compare', 'true');
  return query;
}

/**
 * Ask the monitor API for the panels in view.
 *
 * @param asked The page's query (`panel` repeated, `range` or `start` and `end`, `compare`).
 * @param monitorSessionToken The verified `monitor_session` token to present.
 * @param fetchImpl Fetch implementation (injectable for tests).
 * @returns apiome-rest's status and body; `400` for a query not worth sending; `502` when
 *   apiome-rest did not answer.
 */
export async function forwardMonitorBatch(
  asked: URLSearchParams,
  monitorSessionToken: string,
  fetchImpl: typeof fetch = fetch
): Promise<MonitorProxyResult> {
  const query = monitorBatchQuery(asked);
  if (!query) {
    return { status: 400, body: { error: 'bad_request', message: 'Name 1 to 40 panels and a time range.' } };
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), MONITOR_PROXY_TIMEOUT_MS);
  try {
    const response = await fetchImpl(`${REST_API_BASE_URL}/monitor/batch?${query.toString()}`, {
      method: 'GET',
      cache: 'no-store',
      headers: { [MONITOR_SESSION_HEADER]: monitorSessionToken },
      signal: controller.signal,
    });
    const body: unknown = await response.json().catch(() => null);
    if (body === null) {
      return { status: 502, body: { error: 'rest_unreachable', message: 'apiome-rest did not answer.' } };
    }
    return { status: response.status, body };
  } catch {
    return { status: 502, body: { error: 'rest_unreachable', message: 'apiome-rest did not answer.' } };
  } finally {
    clearTimeout(timer);
  }
}
