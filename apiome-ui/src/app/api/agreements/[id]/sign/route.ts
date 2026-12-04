/**
 * Sign an agreement's current version for a party — CAG-1.5 (#6979).
 *
 * `POST { party, version, signer_name, signer_title?, acknowledged: true }` answers the signing
 * state; the last required signature activates the agreement. `version` is the one the page read:
 * REST answers 412 when a proposal has moved the agreement on, so nobody signs terms they have not
 * seen. An id or body that is not one — an unticked acknowledgment included — is a 400 without
 * calling REST. The browser's address is passed to REST as `X-Forwarded-For`, so the signature
 * records the signer's address and not this server's. Runs as the signed-in user, who signs on the
 * party's behalf: tenancy and `agreements:edit` are REST's.
 */

import { NextRequest } from 'next/server';
import { pickSignBody, signerAddressHeader } from '@lib/agreement-signing';
import { isAgreementId } from '@lib/agreements';
import { signAgreement } from '@lib/agreements-proxy';
import { resolveClientIp } from '@lib/auth/client-ip';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function POST(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const picked = pickSignBody(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  const address = signerAddressHeader(resolveClientIp(request.headers));
  return answerWithContractsCall((call) => signAgreement(call, id, picked.body, address));
}
