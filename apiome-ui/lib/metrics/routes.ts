/**
 * apiome-ui's `route` label for the request metrics (OPS-1.3, #8174; `http-metrics.ts`).
 *
 * A few fixed names, never the path: `/_next` (scripts, styles, images), `/api/auth` (sign-in and
 * sessions), `/api` (every other server route), or `page`.
 *
 * Server-only.
 */

import { routeLabeler } from './http-metrics';

/** apiome-ui's route names, most specific first. */
export const UI_ROUTE_PREFIXES = ['/_next', '/api/auth', '/api'] as const;

/** A request URL's `route` label in apiome-ui. */
export const uiRouteLabel = routeLabeler({ prefixes: UI_ROUTE_PREFIXES });
