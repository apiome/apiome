/**
 * An agreement's renewal history — CAG-2.3 (#6983).
 *
 * `GET` lists the agreement's renewals and the one it is the successor of, newest first (`limit`
 * and `cursor` pass through, checked). An id or query that is not one is a 400 without calling REST.
 * Runs as the signed-in user: tenancy and `agreements:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { pickRenewalListQuery } from '@lib/agreement-renewal';
import { isAgreementId } from '@lib/agreements';
import { listRenewals } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const picked = pickRenewalListQuery(request.nextUrl.searchParams);
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => listRenewals(call, id, picked.query));
}
