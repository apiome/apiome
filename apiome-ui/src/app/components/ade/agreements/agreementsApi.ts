/**
 * Browser calls for the agreements screens — CAG-1.2 (#6976) — through the `/api/agreements`
 * proxy, and for the template library — CAG-1.3 (#6977) — through `/api/agreement-templates`.
 * Nothing here talks to apiome-rest directly.
 *
 * Every call answers `{ ok: true, … }` or `{ ok: false, message, code?, status }`, so a screen can
 * tell a save someone else got in front of (`412`) or an agreement that is no longer a draft
 * (`409`) from any other refusal.
 */

import type { AgreementTemplate, TemplateCategory } from '@lib/agreement-templates';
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
  /** The placeholders a template's draft is missing or refused (CAG-1.3), when REST named them. */
  names?: string[];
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
      ...(Array.isArray(body.names) ? { names: body.names as string[] } : {}),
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

/**
 * Save an agreement's legal text against the version it was read at (CAG-1.3).
 *
 * @param id - The agreement's id.
 * @param legalText - The text; blank clears it.
 * @param version - The version the screen read.
 * @returns The agreement at its new version, or the failure.
 */
export async function saveAgreementLegalText(
  id: string,
  legalText: string,
  version: number,
): Promise<{ ok: true; agreement: Agreement } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ legal_text: legalText.trim() ? legalText : null, version }),
    },
    'Could not save the legal text.',
  );
  if (!answer.ok) return answer;
  return { ok: true, agreement: answer.body as unknown as Agreement };
}

/**
 * The templates the workspace sees: the built-ins first, then its own (CAG-1.3).
 *
 * @returns The templates, or the failure.
 */
export async function fetchTemplates(): Promise<
  { ok: true; templates: AgreementTemplate[] } | AgreementCallFailure
> {
  const answer = await call(
    '/api/agreement-templates',
    { method: 'GET' },
    'Could not read the templates.',
  );
  if (!answer.ok) return answer;
  return { ok: true, templates: (answer.body.items as AgreementTemplate[] | undefined) ?? [] };
}

/** What **Use template** sends. */
export interface UseTemplateRequest {
  variables: Record<string, string>;
  title?: string;
  effective_start?: string;
  effective_end?: string;
}

/**
 * Create a draft agreement from a template (CAG-1.3).
 *
 * @param templateId - The template's id.
 * @param request - The placeholder values, and the optional title and dates.
 * @returns The new draft, or the failure (with the placeholder `names` REST refused).
 */
export async function createFromTemplate(
  templateId: string,
  request: UseTemplateRequest,
): Promise<{ ok: true; agreement: Agreement } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreement-templates/${encodeURIComponent(templateId)}/instantiate`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(request),
    },
    'Could not create the draft.',
  );
  if (!answer.ok) return answer;
  return { ok: true, agreement: answer.body as unknown as Agreement };
}

/** What **Save as template** sends. */
export interface SaveAsTemplateRequest {
  name: string;
  category: TemplateCategory;
  summary?: string;
  replace_party_names: boolean;
}

/**
 * Save an agreement as a custom template of the workspace (CAG-1.3).
 *
 * @param agreementId - The agreement to copy.
 * @param request - The template's name, category, summary and whether party names become
 *   placeholders.
 * @returns The template, or the failure (`template_name_taken` for a name in use).
 */
export async function saveAsTemplate(
  agreementId: string,
  request: SaveAsTemplateRequest,
): Promise<{ ok: true; template: AgreementTemplate } | AgreementCallFailure> {
  const answer = await call(
    '/api/agreement-templates',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...request, source_agreement_id: agreementId }),
    },
    'Could not save the template.',
  );
  if (!answer.ok) return answer;
  return { ok: true, template: answer.body as unknown as AgreementTemplate };
}
