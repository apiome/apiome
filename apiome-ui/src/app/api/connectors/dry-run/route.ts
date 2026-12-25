/**
 * Connector dry run (CDG-1.7, #5958): ask the provider what a connector would sync, storing nothing.
 *
 * Proxies `POST /v1/tenants/{slug}/connectors/dry-run`. The body carries credentials for this one call;
 * the proxy forwards them and keeps nothing. A static sibling of `[id]`, so it never collides with it.
 */

import { NextRequest, NextResponse } from 'next/server';
import { jsonBodyOr400 } from '@lib/json-body';
import { forwardConnectorRequest, resolveConnectorTenant, tenantUrl } from '@lib/connectors-proxy';

export const dynamic = 'force-dynamic';

export async function POST(request: NextRequest) {
  const resolved = await resolveConnectorTenant();
  if ('error' in resolved) return resolved.error;
  const body = await jsonBodyOr400(request);
  if (body instanceof NextResponse) return body;
  return forwardConnectorRequest(tenantUrl(resolved.slug, 'api-sources/dry-run'), {
    method: 'POST',
    user: resolved.user,
    body,
  });
}
