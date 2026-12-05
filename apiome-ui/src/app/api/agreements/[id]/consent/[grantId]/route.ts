/**
 * One consent grant with its log — CAG-2.2 (#6982).
 *
 * `GET` answers the grant and every entry of its log (the grant, and the revocation or expiry that
 * ended it). An id that is not one is a 400 without calling REST. Runs as the signed-in user:
 * tenancy and `agreements:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { isConsentGrantId } from '@lib/agreement-consent';
import { isAgreementId } from '@lib/agreements';
import { readConsentGrant } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string; grantId: string }> };

export async function GET(_request: NextRequest, context: Context) {
  const { id, grantId } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  if (!isConsentGrantId(grantId)) return contractsError(400, 'That is not a consent grant id.');
  return answerWithContractsCall((call) => readConsentGrant(call, id, grantId));
}
