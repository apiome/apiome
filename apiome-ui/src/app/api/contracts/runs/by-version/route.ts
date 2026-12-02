/**
 * A project's contract count and latest verdicts — SCT-6.7 (#7409).
 *
 * `GET ?project=` (id or slug; Catalog items too) proxies
 * `GET /v1/tenants/{slug}/contracts/runs/by-version`. Any other parameter is a 400 naming it. Runs as the
 * signed-in user: tenancy and `contracts:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';
import { pickVerdictsQuery, readVerdicts } from '@lib/contracts-verdicts';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const picked = pickVerdictsQuery(request.nextUrl.searchParams);
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => readVerdicts(call, picked.value));
}
