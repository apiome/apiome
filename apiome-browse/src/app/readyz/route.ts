/**
 * `GET /readyz` — readiness probe (RCB-44, #7623): whether a page asked for now would be rendered.
 *
 * It gives the decision `src/proxy.ts` refuses pages with (`lib/db/availability.ts`): the connection
 * pool's gauges and the last connection failure. It runs no statement, so it answers at once when the
 * pool is full, and a probe never takes a connection from a visitor.
 */

import { shedReason } from '../../../lib/db/availability';
import { RETRY_AFTER_SECONDS } from '../../../lib/db/errors';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

/**
 * @returns `200` with `{ status: 'ready' }`, or `503` with `{ status: 'not_ready', reason }` while pages are
 *   refused. Never cached.
 */
export function GET(): Response {
  const reason = shedReason();
  if (!reason) return Response.json({ status: 'ready' }, { headers: { 'Cache-Control': 'no-store' } });
  return Response.json(
    { status: 'not_ready', reason },
    { status: 503, headers: { 'Cache-Control': 'no-store', 'Retry-After': String(RETRY_AFTER_SECONDS) } }
  );
}
