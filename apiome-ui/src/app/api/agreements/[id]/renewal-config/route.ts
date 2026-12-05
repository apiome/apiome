/**
 * An agreement's renewal settings — CAG-2.3 (#6983), Expiration & Renewal Management.
 *
 * - `GET` reads the renewal state: mode, notice lead times, decision deadline, the next period, the
 *   renewal in progress and what can be done now.
 * - `PUT { mode, notice_days, decision_days }` saves how the agreement renews.
 *
 * A body or id that is not one is a 400 without calling REST. Runs as the signed-in user: tenancy,
 * `agreements:view` / `agreements:edit` and the checks of dates and the opt-out window are REST's.
 */

import { NextRequest } from 'next/server';
import { pickRenewalConfig } from '@lib/agreement-renewal';
import { isAgreementId } from '@lib/agreements';
import { readRenewal, saveRenewalConfig } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(_request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  return answerWithContractsCall((call) => readRenewal(call, id));
}

export async function PUT(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const picked = pickRenewalConfig(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => saveRenewalConfig(call, id, { ...picked.body }));
}
