/**
 * Every run of the workspace — SCT-6.5 (#7407): the Contracts **Runs** page.
 *
 * `GET ?contract=&project=&version=&verdict=&trigger=&since=&limit=&cursor=` proxies
 * `GET /v1/tenants/{slug}/contracts/runs` (`{ items, next_cursor }`, newest first, pages of at most
 * 100). The query is checked first ({@link pickWorkspaceRunsQuery}): anything REST would not take is a
 * 400 naming it. Runs as the signed-in user: tenancy and `contracts:view` are REST's.
 *
 * A static segment, so Next.js serves it before `/api/contracts/[slug]` (`runs` is a reserved handle).
 */

import { NextRequest } from 'next/server';
import { contractsError, answerWithContractsCall } from '@lib/contracts-rest';
import { pickWorkspaceRunsQuery } from '@lib/contracts-runs';
import { readWorkspaceRuns } from '@lib/contracts-runs-proxy';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const picked = pickWorkspaceRunsQuery(request.nextUrl.searchParams);
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => readWorkspaceRuns(call, picked.value));
}
