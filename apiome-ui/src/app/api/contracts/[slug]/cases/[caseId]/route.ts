/**
 * One case of a contract — SCT-6.4 (#7406).
 *
 * - `PATCH` takes the changed fields of the case (`name`, `expect`, `operation`, `request`,
 *   `response`, `tags`, `enabled`), an optional revision `message` and `ifMatch`: the revision hash
 *   the cases were read at, sent to REST as `If-Match`, so cases someone else changed in between
 *   answer 412 instead of being overwritten.
 * - `DELETE ?message=&ifMatch=` removes the case (earlier revisions keep it).
 *
 * Anything else is a 400 naming it, without calling REST. Runs as the signed-in user: tenancy and
 * `contracts:edit` are REST's.
 */

import { NextRequest } from 'next/server';
import { isCaseId, pickCaseDelete, pickCaseUpdate } from '@lib/contracts-detail';
import { deleteCase, updateCase } from '@lib/contracts-detail-proxy';
import { isContractSlug } from '@lib/contracts-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ slug: string; caseId: string }> };

export async function PATCH(request: NextRequest, context: Context) {
  const { slug, caseId } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  if (!isCaseId(caseId)) return contractsError(400, 'That is not a case id.');
  const picked = pickCaseUpdate(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => updateCase(call, slug, caseId, picked.value));
}

export async function DELETE(request: NextRequest, context: Context) {
  const { slug, caseId } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  if (!isCaseId(caseId)) return contractsError(400, 'That is not a case id.');
  const picked = pickCaseDelete(request.nextUrl.searchParams);
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => deleteCase(call, slug, caseId, picked.value));
}
