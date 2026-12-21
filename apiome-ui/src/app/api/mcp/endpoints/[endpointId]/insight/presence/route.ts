/**
 * MCP endpoint capability presence matrix — proxies to apiome-rest
 * GET /v1/mcp/{slug}/endpoints/{id}/insight/presence (RCU-50, #7854).
 *
 * Returns the Insight tab's "Lifespan & presence" grid computed server-side: snapshot `columns`
 * (oldest first), capability `rows` (kind + name) whose `cells` are `added` / `present` /
 * `modified` / `absent`, and `truncated` when older snapshots fall outside the window. It replaces
 * the tab fetching every snapshot's full detail (up to 200 concurrent requests). `limit` is
 * forwarded when given (an integer; the upstream bounds-checks it). A never-discovered endpoint
 * yields an empty grid (a 200), and a cross-tenant endpoint the upstream 404 unchanged.
 */

import { NextResponse } from 'next/server';
import { getAuthenticatedTenantContext, proxyRestGet } from '@lib/primitives-api-proxy';

export const dynamic = 'force-dynamic';

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export async function GET(
  request: Request,
  { params }: { params: Promise<{ endpointId: string }> },
) {
  const { endpointId } = await params;
  if (!endpointId || !UUID_RE.test(endpointId)) {
    return NextResponse.json({ success: false, error: 'Invalid endpoint id' }, { status: 400 });
  }

  const limit = new URL(request.url).searchParams.get('limit');
  if (limit !== null && !/^\d+$/.test(limit)) {
    return NextResponse.json({ success: false, error: 'Invalid limit' }, { status: 400 });
  }

  const ctx = await getAuthenticatedTenantContext();
  if (!ctx.ok) {
    return NextResponse.json({ success: false, error: ctx.error }, { status: ctx.status });
  }

  const suffix = limit !== null ? `?limit=${limit}` : '';
  const { data, error, status } = await proxyRestGet(
    ctx.user,
    `/mcp/${encodeURIComponent(ctx.tenantSlug)}/endpoints/${encodeURIComponent(endpointId)}/insight/presence${suffix}`,
  );
  if (error) {
    return NextResponse.json({ success: false, error }, { status: status >= 400 ? status : 502 });
  }
  return NextResponse.json(data, { status: status || 200 });
}
