/**
 * Admin incidents proxy (OPS-1.17, #8190).
 *
 * `GET /api/admin/incidents` relays the latest incidents from apiome-rest
 * (`GET /v1/admin/incidents`) to the admin console's **Incidents** page. It verifies the signed
 * `admin_session` cookie first; apiome-rest verifies the same token again.
 */
import { NextResponse } from 'next/server';
import { proxyListIncidents } from '@lib/auth/admin-incidents-proxy';
import { requireAdminSession } from '../signup-policy/admin-session-gate';

export async function GET() {
  const session = await requireAdminSession();
  if ('response' in session) return session.response;

  const result = await proxyListIncidents(session.token);
  return NextResponse.json(result.body, { status: result.status, headers: { 'Cache-Control': 'no-store' } });
}
