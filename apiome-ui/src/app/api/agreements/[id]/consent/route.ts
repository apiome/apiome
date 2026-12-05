/**
 * An agreement's consent grants — CAG-2.2 (#6982), Consent Tracking Engine.
 *
 * - `GET` lists the grants, newest first, each with its status (`status`, `class_schema_id`,
 *   `limit` and `cursor` pass through, checked).
 * - `POST` records a grant for a class the agreement shares: who granted it, how, when, until when
 *   and links to the evidence.
 *
 * A body, query or id that is not one is a 400 without calling REST. Runs as the signed-in user:
 * tenancy, `agreements:view` and `agreements:edit` are REST's, as are the checks that the agreement
 * is in review or in effect and that the class is one it shares.
 */

import { NextRequest } from 'next/server';
import { pickConsentGrant, pickConsentListQuery } from '@lib/agreement-consent';
import { isAgreementId } from '@lib/agreements';
import { listConsent, recordConsent } from '@lib/agreements-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

type Context = { params: Promise<{ id: string }> };

export async function GET(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const picked = pickConsentListQuery(request.nextUrl.searchParams);
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => listConsent(call, id, picked.query));
}

export async function POST(request: NextRequest, context: Context) {
  const { id } = await context.params;
  if (!isAgreementId(id)) return contractsError(400, 'That is not an agreement id.');
  const picked = pickConsentGrant(await request.json().catch(() => null));
  if (!picked.ok) return contractsError(400, picked.error);
  return answerWithContractsCall((call) => recordConsent(call, id, picked.body));
}
