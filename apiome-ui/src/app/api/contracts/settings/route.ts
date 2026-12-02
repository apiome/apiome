/**
 * The Contracts settings — SCT-6.8 (#7410): the Contracts **Settings** page.
 *
 * - `GET` reads them (`GET /v1/tenants/{slug}/contracts/settings`): the defaults, the run retention,
 *   the workspace-wide ignore rules, the agents switch and the publish-gate policy, with `can_edit`.
 * - `PUT` replaces them all. The body is checked first ({@link pickSettingsBody}): anything REST would
 *   not take is a 400 naming it, without calling REST.
 *
 * Runs as the signed-in user: tenancy, `contracts:view` and `contracts:delete` are REST's.
 *
 * A static segment, so Next.js serves it before `/api/contracts/[slug]` (`settings` is a reserved handle).
 */

import { NextRequest } from 'next/server';
import { contractsError, answerWithContractsCall } from '@lib/contracts-rest';
import { pickSettingsBody } from '@lib/contracts-settings';
import { readSettingsOf, saveSettingsOf } from '@lib/contracts-settings-proxy';

export const dynamic = 'force-dynamic';

export async function GET() {
  return answerWithContractsCall((call) => readSettingsOf(call));
}

export async function PUT(request: NextRequest) {
  const picked = pickSettingsBody(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => saveSettingsOf(call, picked.value));
}
