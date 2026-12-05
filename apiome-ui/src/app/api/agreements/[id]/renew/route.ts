/**
 * Renew an agreement manually — CAG-2.3 (#6983).
 *
 * `POST { reason? }` copies the agreement into a successor draft for the next period and answers
 * `{ renewal, agreement }`. A body or id that is not one is a 400 without calling REST. Runs as the
 * signed-in user: tenancy, `agreements:edit` and the status checks are REST's.
 */

import { NextRequest } from 'next/server';
import { pickRenewBody } from '@lib/agreement-renewal';
import { isAgreementId } from '@lib/agreements';
import { renewAgreement } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function POST(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const text = await request.text().catch(() => '');
  let raw: unknown = null;
  if (text.trim()) {
    try {
      raw = JSON.parse(text);
    } catch {
      return contractsError(400, 'Send a JSON object.');
    }
  }
  const picked = pickRenewBody(raw);
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => renewAgreement(call, id, { ...picked.body }));
}
