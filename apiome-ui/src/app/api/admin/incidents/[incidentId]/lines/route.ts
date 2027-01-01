/**
 * Writes an incident's three lines from the admin console (OPS-1.17, #8190).
 *
 * `PUT /api/admin/incidents/{incidentId}/lines` forwards to apiome-rest's
 * `PUT /v1/admin/incidents/{incidentId}/lines` with the verified `admin_session`. The monitor site
 * has no such route: it only shows the lines.
 *
 * Same-origin only: this changes what everyone reads on the strength of a cookie.
 */
import { NextRequest, NextResponse } from 'next/server';
import { proxyWriteIncidentLines } from '@lib/auth/admin-incidents-proxy';
import { isSameOriginRequest } from '@lib/auth/same-origin';
import { requireAdminSession } from '../../../signup-policy/admin-session-gate';

export async function PUT(request: NextRequest, { params }: { params: Promise<{ incidentId: string }> }) {
  if (!isSameOriginRequest(request.headers)) {
    return NextResponse.json({ error: 'forbidden', message: 'Forbidden' }, { status: 403 });
  }
  const session = await requireAdminSession();
  if ('response' in session) return session.response;

  const lines: unknown = await request.json().catch(() => null);
  const { incidentId } = await params;
  const result = await proxyWriteIncidentLines(session.token, incidentId, lines);
  return NextResponse.json(result.body, { status: result.status });
}
