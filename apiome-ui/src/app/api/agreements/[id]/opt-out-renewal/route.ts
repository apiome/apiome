/**
 * Opt out of an agreement's auto-renewal — CAG-2.3 (#6983).
 *
 * `POST { party, reason? }` records that a provider or consumer does not want the agreement renewed;
 * it then ends on its end date. A body or id that is not one is a 400 without calling REST. Runs as
 * the signed-in user: tenancy, `agreements:edit`, the party check and the window are REST's.
 */

import { NextRequest } from 'next/server';
import { pickOptOutBody } from '@lib/agreement-renewal';
import { isAgreementId } from '@lib/agreements';
import { optOutRenewal } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function POST(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const picked = pickOptOutBody(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => optOutRenewal(call, id, { ...picked.body }));
}
