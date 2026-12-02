/**
 * Restore a deleted contract from the Contracts list's Deleted view — SCT-6.3 (#7405).
 *
 * `POST /api/contracts/{id}/restore` names the deleted contract by its id (or the handle it had).
 * A live contract that has taken the handle since is REST's 409. Runs as the signed-in user:
 * tenancy and `contracts:delete` are REST's.
 */

import { NextRequest } from 'next/server';
import { isContractSlug } from '@lib/contracts-proxy';
import { restoreContract } from '@lib/contracts-list-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

export async function POST(_request: NextRequest, context: { params: Promise<{ slug: string }> }) {
  const { slug } = await context.params;
  // A contract id is a lowercase UUID, which the handle pattern also accepts.
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract id or handle.');
  return answerWithContractsCall((call) => restoreContract(call, slug));
}
