/**
 * A contract's runs — SCT-6.3 (#7405), SCT-6.4 (#7406).
 *
 * `GET ?limit=&before=` lists them, newest first (pages of at most 100): the contract page's
 * **Runs** tab. Tenancy and `contracts:view` are REST's.
 *
 * `POST` takes `{ version?, profile?, live? }`: the version to run against instead of the one the contract's
 * policy names (the list's **Run against…**), a strictness override (a run page's **Run again**,
 * SCT-6.5), and `live: { target, allow_mutating? }` — the contract page's **Run live…** (SCT-8.4), which
 * sends the cases' requests to that verification target. Anything else is a 400 naming it. Runs as the signed-in user:
 * tenancy and `contracts:create` are REST's.
 */

import { NextRequest } from 'next/server';
import { pickPageQuery } from '@lib/contracts-detail';
import { readContractPart } from '@lib/contracts-detail-proxy';
import { isContractSlug } from '@lib/contracts-proxy';
import { pickRunBody } from '@lib/contracts-list';
import { startRun } from '@lib/contracts-list-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

/** The largest page of runs REST gives. */
const MAX_PAGE = 100;

export async function GET(request: NextRequest, context: { params: Promise<{ slug: string }> }) {
  const { slug } = await context.params;
  if (!isContractSlug(slug)) return contractsError(400, 'That is not a contract handle.');
  const picked = pickPageQuery(request.nextUrl.searchParams, MAX_PAGE);
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => readContractPart(call, slug, `/runs${picked.value ? `?${picked.value}` : ''}`));
}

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
