/**
 * The monitor site is read-only (OPS-1.26, #8383; owner, 2026-12-30).
 *
 * `src/middleware.ts` asks {@link refuseMonitorWrite} about every request. A request that would
 * change something is refused (`405`) before its route or server action runs when:
 *
 * - it carries a `monitor_session` cookie, wherever it goes: with a monitor session, nothing is
 *   changed, in the monitor site or anywhere else in the app; or
 * - it goes under `/api/monitor`, with or without a session;
 *
 * unless it is one of {@link MONITOR_WRITE_ROUTES}: signing in and signing out of the monitor site.
 * (With the site off, the routes themselves answer 404.) `tests/api/monitor-routes.test.ts` lists
 * the route files under `src/app/api/monitor` and fails when one exports a write.
 *
 * Someone signed in to the monitor site in a browser signs out of it before changing anything else
 * in that browser.
 *
 * Pure: it reads the method, the path and whether the cookie is there, never its value, the body
 * or the settings. Edge-safe.
 */

/** Prefix of the monitor site's API. */
export const MONITOR_API_PREFIX = '/api/monitor';

/** The monitor session's cookie (`lib/auth/monitor-session.ts` sets it). */
export const MONITOR_SESSION_COOKIE_NAME = 'monitor_session';

/** The only writes {@link refuseMonitorWrite} lets through: sign-in (`POST`) and sign-out (`DELETE`). */
export const MONITOR_WRITE_ROUTES: ReadonlyArray<{ method: string; path: string }> = [
  { method: 'POST', path: '/api/monitor/auth' },
  { method: 'DELETE', path: '/api/monitor/auth' },
];

/** Methods that change nothing. */
const SAFE_METHODS: ReadonlySet<string> = new Set(['GET', 'HEAD', 'OPTIONS']);

/** Why a monitor request was refused. */
export interface MonitorRefusal {
  status: 405;
  body: { error: string };
}

/**
 * Whether a request must be refused by the monitor site's read-only rule.
 *
 * @param method The HTTP method.
 * @param pathname The request path.
 * @param hasMonitorSession Whether the request carries a `monitor_session` cookie.
 * @returns The refusal (405 for a write other than sign-in or sign-out, made with a monitor
 *   session or under `/api/monitor`), or `null` to let the request through.
 */
export function refuseMonitorWrite(
  method: string,
  pathname: string,
  hasMonitorSession = false
): MonitorRefusal | null {
  const verb = method.toUpperCase();
  if (SAFE_METHODS.has(verb)) {
    return null;
  }
  const path = pathname.replace(/\/+$/, '') || '/';
  if (MONITOR_WRITE_ROUTES.some((route) => route.method === verb && route.path === path)) {
    return null;
  }
  const onMonitorApi = path === MONITOR_API_PREFIX || path.startsWith(`${MONITOR_API_PREFIX}/`);
  if (!onMonitorApi && !hasMonitorSession) {
    return null;
  }
  return {
    status: 405,
    body: {
      error: onMonitorApi
        ? 'The monitor site is read-only.'
        : 'The monitor site is read-only. Sign out of the monitor site to change anything here.',
    },
  };
}
