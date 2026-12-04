/**
 * One agreement — CAG-1.2 (#6976), the SLA Definition Editor.
 *
 * - `GET` reads it, with its current terms and version.
 * - `PATCH` saves its terms: `{ terms, version }` — the whole list in the order the clauses are
 *   shown, and the version the editor read (sent to REST as `If-Match`, so a save over someone
 *   else's edit is a 412, not an overwrite).
 *
 * A body or id that is not one is a 400 without calling REST. Runs as the signed-in user: tenancy,
 * `agreements:view` and `agreements:edit` are REST's, as is the check of every clause.
 */

import { NextRequest } from 'next/server';
import { isAgreementId, pickTermsPatch } from '@lib/agreements';
import { readAgreement, saveTerms } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(_request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  return answerWithContractsCall((call) => readAgreement(call, id));
}

export async function PATCH(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const picked = pickTermsPatch(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => saveTerms(call, id, picked.terms, picked.version));
}
