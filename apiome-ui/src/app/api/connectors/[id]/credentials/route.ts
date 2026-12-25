/**
 * Store or replace a connector's credential (CDG-1.7, #5958). Proxies
 * `PUT /v1/tenants/{slug}/connectors/{id}/credentials`; REST seals it and returns only field names.
 */

import { NextRequest, NextResponse } from 'next/server';
import { jsonBodyOr400 } from '@lib/json-body';
import { forwardConnectorRequest, resolveConnectorTenant, tenantUrl } from '@lib/connectors-proxy';

export const dynamic = 'force-dynamic';

export async function PUT(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const resolved = await resolveConnectorTenant();
  if ('error' in resolved) return resolved.error;
  const body = await jsonBodyOr400(request);
  if (body instanceof NextResponse) return body;
  return forwardConnectorRequest(tenantUrl(resolved.slug, `api-sources/${encodeURIComponent(id)}/credentials`), {
    method: 'PUT',
    user: resolved.user,
    body,
  });
}
