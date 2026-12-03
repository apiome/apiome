/**
 * Candidate cases from a source — SCT-3.6 (#7390).
 *
 * `POST ?source=examples|har|capture|suite|tryit` asks REST
 * (`POST /v1/tenants/{slug}/contracts/{contract}/cases/from`) for candidate cases and answers its
 * review: each candidate redacted, resolved and checked. Nothing is saved. A HAR file or the
 * exchange JSON of a Try-it call is the request body, streamed through as it is; `url`, `method`
 * and `status` filter a HAR, `session` names a capture session, `suite` (and
 * `schema`) a Test bench suite. Any other parameter is a 400 naming
 * it without calling REST. Everything runs as the signed-in user: tenancy and `contracts:edit` are
 * REST's.
 */

import { NextRequest } from 'next/server';
import { contractPath, isContractSlug, pickSeedQuery } from '@lib/contracts-proxy';
import { contractsError, forwardSeedRequest } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

export async function POST(request: NextRequest, context: { params: Promise<{ slug: string }> }) {
  const { slug } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  const picked = pickSeedQuery(request.nextUrl.searchParams);
  if (!picked.ok) return contractsError(400, picked.error);
  return forwardSeedRequest(contractPath(slug, `/cases/from?${picked.query}`), request.body);
}
