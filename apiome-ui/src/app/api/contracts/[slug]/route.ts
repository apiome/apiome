/**
 * One saved contract — SCT-6.3 (#7405), SCT-6.4 (#7406).
 *
 * - `GET` reads it: its settings, binding, ignore rules and latest revision.
 * - `PATCH` changes its settings — any of `name`, `description`, `version_policy`, `profile`, `mode`,
 *   `ignore`, `owner_team`, `consumer` and `labels` (the list's **Label** action sends `labels`
 *   alone); only the fields sent change, and its cases and revisions are untouched.
 * - `DELETE` soft-deletes it, and it then shows in the list's Deleted view.
 *
 * Anything else is a 400 naming it, without calling REST. Runs as the signed-in user: tenancy,
 * `contracts:view`, `contracts:edit` and `contracts:delete` are REST's.
 */

import { NextRequest } from 'next/server';
import { isContractSlug } from '@lib/contracts-proxy';
import { pickSettingsBody } from '@lib/contracts-detail';
import { readContractPart, updateSettings } from '@lib/contracts-detail-proxy';
import { deleteContract } from '@lib/contracts-list-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ slug: string }> };

export async function GET(_request: NextRequest, context: Context) {
  const { slug } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  return answerWithContractsCall((call) => readContractPart(call, slug));
}

export async function PATCH(request: NextRequest, context: Context) {
  const { slug } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  const picked = pickSettingsBody(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => updateSettings(call, slug, picked.value));
}

export async function DELETE(_request: NextRequest, context: Context) {
  const { slug } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  return answerWithContractsCall((call) => deleteContract(call, slug));
}
