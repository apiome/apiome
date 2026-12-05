/**
 * An agreement's data access log — CAG-2.4 (#6984).
 *
 * `GET` lists the reported access events, newest first; `from`, `to`, `access_type`, `party`,
 * `class_schema_id`, `limit` and `cursor` pass through, checked. A query or id that is not one is a
 * 400 without calling REST. Runs as the signed-in user: tenancy and `agreements:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { pickUsageLogQuery } from '@lib/agreement-usage';
import { isAgreementId } from '@lib/agreements';
import { listUsageLogs } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const picked = pickUsageLogQuery(request.nextUrl.searchParams);
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => listUsageLogs(call, id, picked.query));
}
