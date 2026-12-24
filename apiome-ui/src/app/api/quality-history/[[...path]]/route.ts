/**
 * API proxy for the server-side quality history — QOT-1.1 (#7923).
 *
 * Forwards `/api/quality-history/…` to apiome-rest's quality history routes for the session's
 * tenant (see `@lib/quality-history-proxy` for the path map). The history is recorded on the
 * server each time an API is scored, so everyone in the workspace reads the same one.
 */

import { NextRequest, NextResponse } from 'next/server';

import { getAuthenticatedTenantContext, proxyRestGet, proxyRestPost } from '@lib/primitives-api-proxy';
import { qualityHistoryRestPath } from '@lib/quality-history-proxy';

export const dynamic = 'force-dynamic';

type RouteCtx = { params: Promise<{ path?: string[] }> };

/**
 * Forward one request.
 *
 * @param request The incoming request.
 * @param segments The path after `/api/quality-history`.
 * @param method `GET` or `POST`.
 * @returns `{success: true, data}` with REST's status, or `{success: false, error}`.
 */
async function forward(request: NextRequest, segments: string[] | undefined, method: 'GET' | 'POST') {
  try {
    const ctx = await getAuthenticatedTenantContext();
    if (!ctx.ok) {
      return NextResponse.json({ success: false, error: ctx.error }, { status: ctx.status });
    }
    const path = qualityHistoryRestPath(method, segments, ctx.tenantSlug, request.nextUrl.searchParams);
    if (!path) {
      return NextResponse.json({ success: false, error: 'Not found' }, { status: 404 });
    }
    let body: unknown;
    if (method === 'POST') {
      const text = await request.text();
      body = text ? JSON.parse(text) : {};
    }
    const result = method === 'GET' ? await proxyRestGet(ctx.user, path) : await proxyRestPost(ctx.user, path, body);
    if (result.error) {
      return NextResponse.json({ success: false, error: result.error }, { status: result.status || 500 });
    }
    return NextResponse.json({ success: true, data: result.data }, { status: result.status || 200 });
  } catch (error) {
    const message = error instanceof Error ? error.message : 'Internal server error';
    return NextResponse.json({ success: false, error: message }, { status: 500 });
  }
}

export async function GET(request: NextRequest, ctx: RouteCtx) {
  const { path } = await ctx.params;
  return forward(request, path, 'GET');
}

export async function POST(request: NextRequest, ctx: RouteCtx) {
  const { path } = await ctx.params;
  return forward(request, path, 'POST');
}
