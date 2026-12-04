/**
 * An agreement's events — CAG-1.4 (#6978), for the negotiation history.
 *
 * `GET` answers what happened to the agreement, newest first (up to 200): created, edited,
 * submitted, each proposal and approval, activated. Runs as the signed-in user: tenancy and
 * `agreements:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { isAgreementId } from '@lib/agreements';
import { listEvents } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(_request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  return answerWithContractsCall((call) => listEvents(call, id));
}
