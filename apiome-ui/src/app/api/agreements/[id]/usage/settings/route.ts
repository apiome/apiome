/**
 * How long an agreement's access log is kept — CAG-2.4 (#6984).
 *
 * - `GET` answers the archive period (`archive_days`, default 365) and, once the agreement has
 *   ended, the last day the log is kept.
 * - `PUT` sets the archive period (`{ archive_days }`, 0 to 3650).
 *
 * A body or id that is not one is a 400 without calling REST. Runs as the signed-in user: tenancy,
 * `agreements:view` and `agreements:edit` are REST's.
 */

import { NextRequest } from 'next/server';
import { pickUsageSettings } from '@lib/agreement-usage';
import { isAgreementId } from '@lib/agreements';
import { readUsageSettings, saveUsageSettings } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(_request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  return answerWithContractsCall((call) => readUsageSettings(call, id));
}

export async function PUT(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const picked = pickUsageSettings(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => saveUsageSettings(call, id, picked.body));
}
