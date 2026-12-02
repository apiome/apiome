/**
 * Run a contract from the Contracts list — SCT-6.3 (#7405).
 *
 * `POST` takes `{ version? }`: the version to run against instead of the one the contract's policy
 * names (the list's **Run against…**). Anything else is a 400 naming it. Runs as the signed-in user:
 * tenancy and `contracts:create` are REST's.
 */

import { NextRequest } from 'next/server';
import { isContractSlug } from '@lib/contracts-proxy';
import { pickRunBody } from '@lib/contracts-list';
import { startRun } from '@lib/contracts-list-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

export async function POST(request: NextRequest, context: { params: Promise<{ slug: string }> }) {
  const { slug } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  const text = await request.text().catch(() => '');
  let raw: unknown = null;
  if (text.trim()) {
    try {
      raw = JSON.parse(text);
    } catch {
      return contractsError(400, 'The request must be JSON.');
    }
  }
  const picked = pickRunBody(raw);
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => startRun(call, slug, picked.value));
}
