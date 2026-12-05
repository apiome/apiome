/**
 * An agreement's consent status — CAG-2.2 (#6982).
 *
 * `GET` answers REST's aggregate (`all_consented`, `partial`, `missing`, `no_data_sharing`) and
 * how each shared class stands. An id that is not one is a 400 without calling REST. Runs as the
 * signed-in user: tenancy and `agreements:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { isAgreementId } from '@lib/agreements';
import { readConsentStatus } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(_request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  return answerWithContractsCall((call) => readConsentStatus(call, id));
}
