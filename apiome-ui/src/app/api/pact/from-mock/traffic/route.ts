/**
 * What a past-traffic filter holds — PFX-9.5 (#7323).
 *
 * `GET ?project=&version=&consumer=[&since=][&until=][&caller=]` proxies
 * `GET /v1/tenants/{slug}/pact-broker/pacts/generate/traffic`: the captured calls of one mock version
 * for one consumer in a window and from a caller, and the window's callers. Any other parameter, a
 * missing, repeated, empty, oversized or malformed one is a 400 naming it, without calling REST.
 * Permissions (`pacts:view`, `versions:view`) and tenant scoping are REST's.
 */

import { NextRequest } from 'next/server';
import { TRAFFIC_PROXY_PATH, pickTrafficQuery } from '@lib/pact-from-mock-sources';
import { forwardPactRead, pactError } from '@lib/pact-proxy';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const picked = pickTrafficQuery(request.nextUrl.searchParams);
  if (!picked.ok) return pactError(400, picked.error);
  return forwardPactRead(`${TRAFFIC_PROXY_PATH}?${picked.value.toString()}`);
}
