/**
 * Read an agreement's signing state — CAG-1.5 (#6979).
 *
 * `GET` answers the checklist (who has signed the current version), every signature recorded, the
 * acknowledgment a signer accepts, and the stored signed PDF's hash and size. An id that is not one
 * is a 400 without calling REST. Runs as the signed-in user: tenancy and `agreements:view` are REST's.
 */

import { isAgreementId } from '@lib/agreements';
import { readSignatures } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(_request: Request, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  return answerWithContractsCall((call) => readSignatures(call, id));
}
