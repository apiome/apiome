/**
 * The Contracts landing's reads — SCT-6.1 (#7403).
 *
 * `GET /api/contracts` proxies `GET /v1/tenants/{slug}/contracts` with `q`, `project`, `owner`,
 * `label`, `verdict` (`passed`, `failed`, `unchecked`, `never-run`), `limit` (1–100) and `cursor`.
 * `GET /api/contracts?summary=1` reads the live contracts page by page (at most 1,000) and answers
 * the counts the status strip and facts line show. Anything else, a repeated or empty parameter, an
 * unknown verdict or an out-of-range limit is a 400 naming it, without calling REST. Permissions
 * (`contracts:view`) and tenant scoping are REST's.
 */

import { NextRequest } from 'next/server';
import { listQueryProblem, readListPage, readSummary, summaryQueryProblem } from '@lib/contracts-overview';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const search = request.nextUrl.searchParams;
  if (search.has('summary')) {
    const problem = summaryQueryProblem(search);
    if (problem) return contractsError(400, problem);
    return answerWithContractsCall((call) => readSummary(call));
  }
  const problem = listQueryProblem(search);
  if (problem) return contractsError(400, problem);
  return answerWithContractsCall((call) => readListPage(call, search));
}
