/**
 * Exchange a workspace API key for a short-lived preview token — RCU-61 (#7865).
 *
 * `POST /api/published/preview-token` with `{ projectSlug, version, apiKey }` calls
 * `POST /v1/preview-token/{tenant}/{project}/{version}` with the key in `X-API-Key`, and answers
 * `{ success: true, token, expiresAt }`. The Published page puts that token in the viewer's URL, so
 * the key itself never reaches browser history, an access log or a `Referer`.
 *
 * The workspace is the session's, never the body's. The key is what authorizes the call: REST
 * refuses one of another workspace (401) and a restricted machine key (403). It is not logged here.
 */

import { NextRequest, NextResponse } from 'next/server';
import { jsonBodyOr400 } from '@lib/json-body';
import { getAuthenticatedTenantContext } from '@lib/primitives-api-proxy';
import { restCall } from '@lib/rest-call';
import { restErrorMessage } from '@lib/rest-error-message';

export const dynamic = 'force-dynamic';

/** What a header can carry: a key with anything else in it is a bad paste, not a key. */
const HEADER_SAFE = /^[\x21-\x7e]+$/;

/** A failure envelope. */
function refuse(error: string, status: number): NextResponse {
  return NextResponse.json({ success: false, error }, { status });
}

/** `POST /api/published/preview-token` — see the module comment. */
export async function POST(request: NextRequest) {
  const context = await getAuthenticatedTenantContext();
  if (!context.ok) return refuse(context.error, context.status);

  const body = await jsonBodyOr400(request);
  if (body instanceof NextResponse) return body;
  const { projectSlug, version, apiKey } = body;
  if (typeof projectSlug !== 'string' || typeof version !== 'string' || typeof apiKey !== 'string') {
    return refuse('A project, a version and an API key are required.', 400);
  }
  const key = apiKey.trim();
  if (!HEADER_SAFE.test(key)) return refuse('That is not an API key.', 400);

  let rest: Response;
  try {
    rest = await restCall({
      method: 'POST',
      path: ['preview-token', context.tenantSlug, projectSlug, version],
      headers: { 'X-API-Key': key },
      cache: 'no-store',
    });
  } catch {
    return refuse('apiome-rest could not be reached.', 502);
  }

  const data = await rest.json().catch(() => null);
  if (!rest.ok) return refuse(restErrorMessage(data), rest.status);
  if (typeof data?.token !== 'string') return refuse('The preview could not be opened.', 502);
  return NextResponse.json(
    { success: true, token: data.token, expiresAt: data.expires_at },
    { headers: { 'Cache-Control': 'no-store' } }
  );
}
