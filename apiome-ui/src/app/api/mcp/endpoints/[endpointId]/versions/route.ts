/**
 * MCP endpoint version history — proxies to apiome-rest
 * GET /v1/mcp/{slug}/endpoints/{id}/versions (V2-MCP-24.3 / MCAT-10.3).
 *
 * Returns one page of the endpoint's version timeline newest-first (seq, date tag, score/grade,
 * and the per-direction change counts each snapshot introduced) — the data the Versions tab and
 * the Insight tab's snapshot selector render.
 *
 * The upstream pages the history (`limit`, 200 at most; `cursor`), and answers `has_more` and
 * `next_cursor`. This route forwards `limit` (an integer) and `cursor` (an opaque token) so the UI
 * can ask for older snapshots instead of the list silently stopping at 200 (RCU-50, #7854).
 */

import { NextRequest, NextResponse } from 'next/server';
import { getAuthenticatedTenantContext, proxyRestGet } from '@lib/primitives-api-proxy';

export const dynamic = 'force-dynamic';

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

/** An opaque keyset cursor: URL-safe base64 and padding only, and of bounded length. */
const CURSOR_RE = /^[A-Za-z0-9_\-=]{1,512}$/;

/**
 * Build the upstream query from the incoming one: `limit` must be a positive integer and `cursor`
 * an opaque token; anything else is dropped.
 *
 * @param incoming The request's query string.
 * @returns The forwarded query, or the name of the first invalid parameter.
 */
function forwardedQuery(incoming: URLSearchParams): { query: URLSearchParams } | { invalid: string } {
  const query = new URLSearchParams();
  const limit = incoming.get('limit');
  if (limit !== null) {
    if (!/^\d+$/.test(limit)) return { invalid: 'limit' };
    query.set('limit', limit);
  }
  const cursor = incoming.get('cursor');
  if (cursor !== null && cursor !== '') {
    if (!CURSOR_RE.test(cursor)) return { invalid: 'cursor' };
    query.set('cursor', cursor);
  }
  return { query };
}

export async function GET(request: NextRequest, { params }: { params: Promise<{ endpointId: string }> }) {
  const { endpointId } = await params;
  if (!endpointId || !UUID_RE.test(endpointId)) {
    return NextResponse.json({ success: false, error: 'Invalid endpoint id' }, { status: 400 });
  }

  const forwarded = forwardedQuery(new URL(request.url).searchParams);
  if ('invalid' in forwarded) {
    return NextResponse.json({ success: false, error: `Invalid ${forwarded.invalid}` }, { status: 400 });
  }

  const ctx = await getAuthenticatedTenantContext();
  if (!ctx.ok) {
    return NextResponse.json({ success: false, error: ctx.error }, { status: ctx.status });
  }

  const suffix = forwarded.query.toString() ? `?${forwarded.query.toString()}` : '';
  const { data, error, status } = await proxyRestGet(
    ctx.user,
    `/mcp/${encodeURIComponent(ctx.tenantSlug)}/endpoints/${encodeURIComponent(endpointId)}/versions${suffix}`,
  );
  if (error) {
    return NextResponse.json({ success: false, error }, { status: status >= 400 ? status : 502 });
  }
  return NextResponse.json(data, { status: status || 200 });
}
