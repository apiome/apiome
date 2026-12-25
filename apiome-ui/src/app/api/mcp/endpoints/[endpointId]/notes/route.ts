/**
 * Cataloger notes on an MCP endpoint — proxies to apiome-rest (V2-MCP-36.3 / MCAT-22.3, #4666).
 */

import { NextRequest, NextResponse } from 'next/server';
import { jsonBodyOr400 } from '@lib/json-body';
import {
  getAuthenticatedTenantContext,
  proxyRestGet,
  proxyRestPost,
} from '@lib/primitives-api-proxy';

export const dynamic = 'force-dynamic';

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

function notesPath(ctx: { tenantSlug: string }, endpointId: string): string {
  return (
    `/mcp/${encodeURIComponent(ctx.tenantSlug)}` +
    `/endpoints/${encodeURIComponent(endpointId)}/notes`
  );
}

export async function GET(
  _request: NextRequest,
  { params }: { params: Promise<{ endpointId: string }> },
) {
  const { endpointId } = await params;
  if (!endpointId || !UUID_RE.test(endpointId)) {
    return NextResponse.json({ success: false, error: 'Invalid endpoint id' }, { status: 400 });
  }
  const ctx = await getAuthenticatedTenantContext();
  if (!ctx.ok) {
    return NextResponse.json({ success: false, error: ctx.error }, { status: ctx.status });
  }
  const { data, error, status } = await proxyRestGet(ctx.user, notesPath(ctx, endpointId));
  if (error) {
    return NextResponse.json({ success: false, error }, { status: status >= 400 ? status : 502 });
  }
  return NextResponse.json(data, { status: status || 200 });
}

export async function POST(
  request: NextRequest,
  { params }: { params: Promise<{ endpointId: string }> },
) {
  const { endpointId } = await params;
  if (!endpointId || !UUID_RE.test(endpointId)) {
    return NextResponse.json({ success: false, error: 'Invalid endpoint id' }, { status: 400 });
  }
  const ctx = await getAuthenticatedTenantContext();
  if (!ctx.ok) {
    return NextResponse.json({ success: false, error: ctx.error }, { status: ctx.status });
  }
  const body = await jsonBodyOr400(request);
  if (body instanceof NextResponse) return body;
  const { data, error, status } = await proxyRestPost(
    ctx.user,
    notesPath(ctx, endpointId),
    body,
  );
  if (error) {
    return NextResponse.json({ success: false, error }, { status: status >= 400 ? status : 502 });
  }
  return NextResponse.json(data, { status: status || 200 });
}
