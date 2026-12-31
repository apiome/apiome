/**
 * Browse's `route` label for the request metrics (OPS-1.3, #8174; `httpMetrics.ts`).
 *
 * A few fixed names, never the path: `/_next` (scripts, styles, images), `/api/try-it` (the Try It relay),
 * `/api` (search and the portal's other server routes), `/monaco-editor` (the editor's files), the health
 * checks `/livez` and `/readyz`, or `page` (every catalog, API and tenant page). The base path
 * (`NEXT_PUBLIC_BASE_PATH`) is removed first.
 *
 * Server-only.
 */

import { routeLabeler } from './httpMetrics';

/** Browse's route names that cover a path and everything under it, most specific first. */
export const BROWSE_ROUTE_PREFIXES = ['/_next', '/api/try-it', '/api', '/monaco-editor'] as const;

/** Browse's route names that are one path each. */
export const BROWSE_ROUTE_PATHS = ['/livez', '/readyz'] as const;

/**
 * Browse's route labeller.
 *
 * @param basePath - The base path the site is built with.
 * @returns A function from a request URL to its `route` label.
 */
export function browseRouteLabeler(basePath: string | undefined = process.env.NEXT_PUBLIC_BASE_PATH) {
  return routeLabeler({ prefixes: BROWSE_ROUTE_PREFIXES, exact: BROWSE_ROUTE_PATHS, basePath });
}
