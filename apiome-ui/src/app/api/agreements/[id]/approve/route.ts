/**
 * Record a party's approval of an agreement's current version — CAG-1.4 (#6978).
 *
 * `POST { party, version?, note? }` answers the approval checklist. `version` is the one the page
 * read: REST answers 412 when a proposal has moved the agreement on, so nobody approves terms they
 * have not seen. An id or body that is not one is a 400 without calling REST. Runs as the signed-in
 * user, who records the approval on the party's behalf: tenancy and `agreements:edit` are REST's.
 */

import { NextRequest } from 'next/server';
import { pickApproveBody } from '@lib/agreement-negotiation';
import { isAgreementId } from '@lib/agreements';
import { approveVersion } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function POST(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const picked = pickApproveBody(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => approveVersion(call, id, picked.body));
}
