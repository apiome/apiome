/**
 * Pacts held for review — PFX-9.6 (#7324).
 *
 * `GET [?status=held|published|discarded|all][&limit=1-200]` proxies
 * `GET /v1/tenants/{slug}/pact-recording/held`: recorded pacts that got looser under a *Hold for
 * review* policy, newest first, and how many wait in the workspace (the landing's status strip
 * reads it too). Any other parameter, or a repeated or malformed one, is a 400 naming it, without
 * calling REST. Permissions (`pacts:view`) and tenant scoping are REST's.
 */

import { NextRequest } from 'next/server';
import { HELD_PROXY_PATH, pickHeldQuery } from '@lib/pact-recording';
import { forwardPactRead, pactError } from '@lib/pact-proxy';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const picked = pickHeldQuery(request.nextUrl.searchParams);
  if (!picked.ok) return pactError(400, picked.error);
  const query = picked.value.toString();
  return forwardPactRead(query ? `${HELD_PROXY_PATH}?${query}` : HELD_PROXY_PATH);
}
