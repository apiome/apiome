/**
 * An agreement's usage compliance — CAG-2.4 (#6984).
 *
 * `GET` answers green, yellow or red for a range and today, with each deviation (`from` and `to`
 * pass through, checked). A query or id that is not one is a 400 without calling REST. Runs as the
 * signed-in user: tenancy and `agreements:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { pickUsageRangeQuery } from '@lib/agreement-usage';
import { isAgreementId } from '@lib/agreements';
import { readUsageCompliance } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const picked = pickUsageRangeQuery(request.nextUrl.searchParams);
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => readUsageCompliance(call, id, picked.query));
}
