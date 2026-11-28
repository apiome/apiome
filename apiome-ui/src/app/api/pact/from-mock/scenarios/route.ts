/**
 * Operations × mock scenarios of one mocked version — PFX-9.5 (#7323).
 *
 * `GET ?project=&version=` proxies `GET /v1/tenants/{slug}/pact-broker/pacts/generate/scenarios`:
 * for every operation and scenario, what the mock answers, or why the pair cannot be served. Any
 * other parameter, a missing, repeated, empty or oversized one is a 400 naming it, without calling
 * REST. Permissions (`pacts:view`, `versions:view`) and tenant scoping are REST's.
 */

import { NextRequest } from 'next/server';
import { SCENARIOS_PROXY_PATH, pickScenariosQuery } from '@lib/pact-from-mock-sources';
import { forwardPactRead, pactError } from '@lib/pact-proxy';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const picked = pickScenariosQuery(request.nextUrl.searchParams);
  if (!picked.ok) return pactError(400, picked.error);
  return forwardPactRead(`${SCENARIOS_PROXY_PATH}?${picked.value.toString()}`);
}
