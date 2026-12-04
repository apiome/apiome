/**
 * One version snapshot of an agreement — CAG-1.4 (#6978), for "what changed in this version".
 *
 * `GET` answers the agreement's content as it was at version `number`. An id or number that is not
 * one is a 400 without calling REST. Runs as the signed-in user: tenancy and `agreements:view` are
 * REST's.
 */

import { NextRequest } from 'next/server';
import { isAgreementId } from '@lib/agreements';
import { readVersion } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string; number: string }> };

export async function GET(_request: NextRequest, context: Context) {
  const { id, number } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  if (!/^[1-9][0-9]{0,8}$/.test(number))
    return contractsError(400, 'That is not a version number.');
  return answerWithContractsCall((call) => readVersion(call, id, Number(number)));
}
