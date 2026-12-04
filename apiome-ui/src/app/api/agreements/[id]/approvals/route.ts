/**
 * An agreement's approval state — CAG-1.4 (#6978).
 *
 * `GET` answers the checklist: per party whether it has approved the current version, who recorded
 * it and the newest version it ever approved, plus `complete`, `missing` and the approval history.
 * Runs as the signed-in user: tenancy and `agreements:view` are REST's.
 */

import { NextRequest } from 'next/server';
import { isAgreementId } from '@lib/agreements';
import { readApprovals } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(_request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  return answerWithContractsCall((call) => readApprovals(call, id));
}
