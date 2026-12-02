/**
 * One saved contract, from the Contracts list — SCT-6.3 (#7405).
 *
 * `PATCH` takes `{ labels }` (the list's **Label** action changes nothing else) and `DELETE`
 * soft-deletes the contract, which then shows in the Deleted view. Anything else is a 400 naming it,
 * without calling REST. Runs as the signed-in user: tenancy, `contracts:edit` and `contracts:delete`
 * are REST's.
 */

import { NextRequest } from 'next/server';
import { isContractSlug } from '@lib/contracts-proxy';
import { pickLabelsBody } from '@lib/contracts-list';
import { deleteContract, setLabels } from '@lib/contracts-list-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ slug: string }> };

export async function PATCH(request: NextRequest, context: Context) {
  const { slug } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  const picked = pickLabelsBody(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => setLabels(call, slug, picked.value.labels));
}

export async function DELETE(_request: NextRequest, context: Context) {
  const { slug } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  return answerWithContractsCall((call) => deleteContract(call, slug));
}
