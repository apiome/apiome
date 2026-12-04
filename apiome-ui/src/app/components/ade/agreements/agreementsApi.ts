/**
 * Browser calls for the agreements screens — CAG-1.2 (#6976) — through the `/api/agreements`
 * proxy. Nothing here talks to apiome-rest directly.
 *
 * Every call answers `{ ok: true, … }` or `{ ok: false, message, code?, status }`, so a screen can
 * tell a save someone else got in front of (`412`) or an agreement that is no longer a draft
 * (`409`) from any other refusal.
 */

import type { Agreement, AgreementTerm } from '@lib/agreements';

/** A refused or failed call. */
export interface AgreementCallFailure {
  ok: false;
  /** What to show. */
  message: string;
  /** REST's code (`precondition_failed`, `agreement_not_a_draft`…), when it sent one. */
  code?: string;
  /** The HTTP status; `0` when the request never got an answer. */
  status: number;
}

/**
 * Run a proxy call and read its answer.
 *
 * @param url - The proxy URL.
 * @param init - The request.
 * @param fallback - The message when the answer carries none.
 * @returns The parsed body as `{ ok: true, body }`, or the failure.
 */
async function call(
  url: string,
  init: RequestInit,
  fallback: string,
): Promise<{ ok: true; body: Record<string, unknown> } | AgreementCallFailure> {
  let response: Response;
  try {
    response = await fetch(url, { ...init, cache: 'no-store' });
  } catch {
    return { ok: false, message: fallback, status: 0 };
  }
  const body = (await response.json().catch(() => ({}))) as Record<string, unknown>;
  if (!response.ok) {
    return {
      ok: false,
      message: typeof body.error === 'string' && body.error ? body.error : fallback,
      ...(typeof body.code === 'string' ? { code: body.code } : {}),
      status: response.status,
    };
  }
  return { ok: true, body };
}

/**
 * The workspace's agreements, newest first (one page of up to 200).
 *
 * @returns The agreements, or the failure.
 */
export async function fetchAgreements(): Promise<
  { ok: true; agreements: Agreement[] } | AgreementCallFailure
> {
  const answer = await call(
    '/api/agreements?limit=200',
    { method: 'GET' },
    'Could not read the agreements.',
  );
  if (!answer.ok) return answer;
  return { ok: true, agreements: (answer.body.items as Agreement[] | undefined) ?? [] };
}

/**
 * One agreement.
 *
 * @param id - Its id.
 * @returns The agreement, or the failure.
 */
export async function fetchAgreement(
  id: string,
): Promise<{ ok: true; agreement: Agreement } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}`,
    { method: 'GET' },
    'Could not read the agreement.',
  );
  if (!answer.ok) return answer;
  return { ok: true, agreement: answer.body as unknown as Agreement };
}

/**
 * Save an agreement's terms: the whole list, in order, against the version they were read at.
 *
 * @param id - The agreement's id.
 * @param terms - The clauses.
 * @param version - The version the editor read.
 * @returns The agreement at its new version, or the failure.
 */
export async function saveAgreementTerms(
  id: string,
  terms: AgreementTerm[],
  version: number,
): Promise<{ ok: true; agreement: Agreement } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ terms, version }),
    },
    'Could not save the terms.',
  );
  if (!answer.ok) return answer;
  return { ok: true, agreement: answer.body as unknown as Agreement };
}
