/**
 * `GET /livez` — liveness probe (RCB-44, #7623): the process is up and answers requests.
 *
 * It never looks at the database, and `src/proxy.ts` does not run before it: restarting Browse does not
 * bring a database back. The image's `HEALTHCHECK` asks here.
 */

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

/**
 * @returns `200` with `{ status: 'alive' }`, never cached.
 */
export function GET(): Response {
  return Response.json({ status: 'alive' }, { headers: { 'Cache-Control': 'no-store' } });
}
