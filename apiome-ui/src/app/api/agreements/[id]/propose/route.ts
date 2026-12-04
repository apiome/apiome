/**
 * Propose changes to an agreement in review — CAG-1.4 (#6978).
 *
 * `POST { terms, summary?, version? }` — the whole new list of clauses, why, and the version the
 * page read (sent to REST as `If-Match`, so a proposal over someone else's is a 412). REST writes
 * it as the next version; every party approves again. A proposal that changes nothing is REST's
 * 422. An id or body that is not one is a 400 without calling REST. Runs as the signed-in user:
 * tenancy and `agreements:edit` are REST's, as is the check of every clause.
 */

import { NextRequest } from 'next/server';
import { pickProposeBody } from '@lib/agreement-negotiation';
import { isAgreementId } from '@lib/agreements';
import { proposeRevision } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function POST(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const picked = pickProposeBody(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => proposeRevision(call, id, picked.body, picked.version));
}
