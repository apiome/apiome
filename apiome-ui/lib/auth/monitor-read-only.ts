/**
 * The monitor site is read-only (OPS-1.26, #8383; owner, 2026-12-30).
 *
 * `src/middleware.ts` asks {@link refuseMonitorWrite} about every `/api/*` request. A request under
 * `/api/monitor` that would change something is refused (`405`) before its route runs, unless it is
 * one of {@link MONITOR_WRITE_ROUTES}: signing in and signing out. (With the site off, the routes
 * themselves answer 404.) `tests/api/monitor-routes.test.ts` lists
 * the route files under `src/app/api/monitor` and fails when one exports a write.
 *
 * Pure: it reads the method and the path, never the body or the settings. Edge-safe.
 */

/** Prefix of the monitor site's API. */
export const MONITOR_API_PREFIX = '/api/monitor';

/** The only writes under {@link MONITOR_API_PREFIX}: sign-in (`POST`) and sign-out (`DELETE`). */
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
 * Whether a request under `/api/monitor` must be refused.
 *
 * @param method The HTTP method.
 * @param pathname The request path.
 * @returns The refusal (405 for a write other than sign-in or sign-out), or
 *   `null` to let the request through. Paths outside `/api/monitor` are never refused here.
 */
export function refuseMonitorWrite(
  method: string,
  pathname: string
): MonitorRefusal | null {
  const path = pathname.replace(/\/+$/, '');
  if (path !== MONITOR_API_PREFIX && !path.startsWith(`${MONITOR_API_PREFIX}/`)) {
    return null;
  }
  const verb = method.toUpperCase();
  if (SAFE_METHODS.has(verb)) {
    return null;
  }
  if (MONITOR_WRITE_ROUTES.some((route) => route.method === verb && route.path === path)) {
    return null;
  }
  return { status: 405, body: { error: 'The monitor site is read-only.' } };
}
