/**
 * The capture sessions of one mock version and consumer — PFX-9.3 (#7321).
 *
 * `GET ?project=&version=&consumer=` proxies `GET /v1/tenants/{slug}/pact-captures/sessions` with the
 * three filters (all required: the page watches one mock and one consumer) and the largest page.
 * The page polls it while it records, for the live call counter. Any other parameter, a missing,
 * repeated, empty or oversized one is a 400 naming it, without calling REST. Permissions
 * (`pacts:view`) and tenant scoping are REST's.
 */

import { NextRequest } from 'next/server';
import { CAPTURE_SESSIONS_PROXY_PATH, pickSessionsQuery } from '@lib/pact-from-mock';
import { withQuery } from '@lib/pact-pacticipants';
import { forwardPactRead, pactError } from '@lib/pact-proxy';

export const dynamic = 'force-dynamic';

/** REST's largest page: one consumer rarely has more live versions against one mock. */
const PAGE = 200;

export async function GET(request: NextRequest) {
  const picked = pickSessionsQuery(request.nextUrl.searchParams);
  if (!picked.ok) return pactError(400, picked.error);
  return forwardPactRead(withQuery(CAPTURE_SESSIONS_PROXY_PATH, picked.value, PAGE));
}
