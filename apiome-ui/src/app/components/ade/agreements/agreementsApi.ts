/**
 * Browser calls for the agreements screens — CAG-1.2 (#6976) — through the `/api/agreements`
 * proxy, for the template library — CAG-1.3 (#6977) — through `/api/agreement-templates`, and for
 * the negotiation of an agreement in review — CAG-1.4 (#6978) — and its signing — CAG-1.5 (#6979).
 * Nothing here talks to apiome-rest directly.
 *
 * Every call answers `{ ok: true, … }` or `{ ok: false, message, code?, status }`, so a screen can
 * tell a save someone else got in front of (`412`) or an agreement that is no longer a draft
 * (`409`) from any other refusal.
 */

import type { DashboardSummary, DashboardView } from '@lib/agreement-dashboard';
import type { AgreementTemplate, TemplateCategory } from '@lib/agreement-templates';
import {
  MAX_COMMENTS_SHOWN,
  type AgreementComment,
  type AgreementContentLike,
  type AgreementEvent,
  type ApprovalState,
} from '@lib/agreement-negotiation';
import type {
  DataSharingDefinition,
  DataSharingElementBody,
  ShareableSchema,
} from '@lib/agreement-data-sharing';
import type {
  ConsentGrant,
  ConsentGrantBody,
  ConsentGrantDetail,
  ConsentStatus,
  ConsentSummary,
} from '@lib/agreement-consent';
import type {
  ConsentRevocation,
  RecallNotice,
  RecallState,
  RecallStep,
} from '@lib/agreement-recall';
import type { Renewal, RenewalConfigBody, RenewalState } from '@lib/agreement-renewal';
import type { SignatureBlock, SigningState } from '@lib/agreement-signing';
import type {
  AccessType,
  UsageCompliance,
  UsageEvent,
  UsageSettings,
  UsageSummary,
} from '@lib/agreement-usage';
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
  /** The parties an activation or a signature is still waiting for (CAG-1.4, CAG-1.5), when REST named them. */
  missing?: string[];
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
      ...(Array.isArray(body.missing) ? { missing: body.missing as string[] } : {}),
      status: response.status,
    };
  }
  return { ok: true, body };
}

/**
 * The workspace's agreements, newest first (one page of up to 200).
 *
 * @param view - A dashboard view (CAG-1.6): every agreement, those expiring soon, or violations.
 * @returns The agreements and whether there are more than the page holds, or the failure.
 */
export async function fetchAgreements(
  view: DashboardView = 'all',
): Promise<{ ok: true; agreements: Agreement[]; more: boolean } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements?limit=200${view === 'all' ? '' : `&view=${view}`}`,
    { method: 'GET' },
    'Could not read the agreements.',
  );
  if (!answer.ok) return answer;
  return {
    ok: true,
    agreements: (answer.body.items as Agreement[] | undefined) ?? [],
    more: Boolean(answer.body.next_cursor),
  };
}

/**
 * The dashboard's counts — CAG-1.6 (#6980).
 *
 * @returns The counts, or the failure.
 */
export async function fetchDashboardSummary(): Promise<
  { ok: true; summary: DashboardSummary } | AgreementCallFailure
> {
  const answer = await call(
    '/api/agreements/dashboard',
    { method: 'GET' },
    'Could not read the agreement counts.',
  );
  if (!answer.ok) return answer;
  return { ok: true, summary: answer.body as unknown as DashboardSummary };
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

// ------------------------------------------------------------------------ negotiation (CAG-1.4)

/**
 * A JSON `POST` to the proxy.
 *
 * @param body - The body, or nothing.
 * @returns The request.
 */
function post(body?: unknown): RequestInit {
  return body === undefined
    ? { method: 'POST' }
    : {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      };
}

/**
 * Every negotiation comment of an agreement, oldest first — read page by page, up to
 * {@link MAX_COMMENTS_SHOWN}.
 *
 * @param id - The agreement's id.
 * @returns The comments and whether there are more than were read, or the failure.
 */
export async function fetchComments(
  id: string,
): Promise<{ ok: true; comments: AgreementComment[]; more: boolean } | AgreementCallFailure> {
  const comments: AgreementComment[] = [];
  let cursor: string | null = null;
  do {
    const query: string = cursor ? `&cursor=${encodeURIComponent(cursor)}` : '';
    const answer = await call(
      `/api/agreements/${encodeURIComponent(id)}/comments?limit=200${query}`,
      { method: 'GET' },
      'Could not read the comments.',
    );
    if (!answer.ok) return answer;
    comments.push(...((answer.body.items as AgreementComment[] | undefined) ?? []));
    cursor = typeof answer.body.next_cursor === 'string' ? answer.body.next_cursor : null;
  } while (cursor && comments.length < MAX_COMMENTS_SHOWN);
  return { ok: true, comments, more: cursor !== null };
}

/** What a new comment is on: a clause, a thread, or the agreement (neither). */
export interface CommentTarget {
  termId?: string | null;
  parentId?: string | null;
}

/**
 * Add a comment on a clause or the agreement, or a reply to a thread.
 *
 * @param id - The agreement's id.
 * @param body - The comment's text.
 * @param target - The clause or the thread it belongs to.
 * @returns The comment, or the failure.
 */
export async function addComment(
  id: string,
  body: string,
  target: CommentTarget,
): Promise<{ ok: true; comment: AgreementComment } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/comments`,
    post({
      body,
      ...(target.parentId
        ? { parent_id: target.parentId }
        : target.termId
          ? { term_id: target.termId }
          : {}),
    }),
    'Could not add the comment.',
  );
  if (!answer.ok) return answer;
  return { ok: true, comment: answer.body as unknown as AgreementComment };
}

/**
 * An agreement's approval checklist.
 *
 * @param id - The agreement's id.
 * @returns The approval state, or the failure.
 */
export async function fetchApprovals(
  id: string,
): Promise<{ ok: true; approvals: ApprovalState } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/approvals`,
    { method: 'GET' },
    'Could not read the approvals.',
  );
  if (!answer.ok) return answer;
  return { ok: true, approvals: answer.body as unknown as ApprovalState };
}

/**
 * Record that a party approves the version the page shows.
 *
 * @param id - The agreement's id.
 * @param party - The party's name.
 * @param version - The version the page read.
 * @param note - An optional note kept with the approval.
 * @returns The approval state after it, or the failure (`412` when a proposal moved the agreement).
 */
export async function approveForParty(
  id: string,
  party: string,
  version: number,
  note: string,
): Promise<{ ok: true; approvals: ApprovalState } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/approve`,
    post({ party, version, ...(note.trim() ? { note } : {}) }),
    'Could not record the approval.',
  );
  if (!answer.ok) return answer;
  return { ok: true, approvals: answer.body as unknown as ApprovalState };
}

/**
 * Propose a new list of clauses for an agreement in review, against the version the page read.
 *
 * @param id - The agreement's id.
 * @param terms - The whole proposed list, in order.
 * @param version - The version the page read.
 * @param summary - What changes and why.
 * @returns The agreement at its new version, or the failure.
 */
export async function proposeTerms(
  id: string,
  terms: AgreementTerm[],
  version: number,
  summary: string,
): Promise<{ ok: true; agreement: Agreement } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/propose`,
    post({ terms, version, ...(summary.trim() ? { summary } : {}) }),
    'Could not send the proposal.',
  );
  if (!answer.ok) return answer;
  return { ok: true, agreement: answer.body as unknown as Agreement };
}

/**
 * Move an agreement along its lifecycle: submit a draft for review, or activate one in review.
 *
 * @param id - The agreement's id.
 * @param action - `submit` or `activate`.
 * @returns The agreement after the move, or the failure (`approvals_incomplete` with `missing`).
 */
export async function moveAgreementStatus(
  id: string,
  action: 'submit' | 'activate',
): Promise<{ ok: true; agreement: Agreement } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/${action}`,
    post(),
    action === 'submit' ? 'Could not submit the agreement.' : 'Could not activate the agreement.',
  );
  if (!answer.ok) return answer;
  return { ok: true, agreement: answer.body as unknown as Agreement };
}

/**
 * An agreement's events, newest first (up to 200).
 *
 * @param id - The agreement's id.
 * @returns The events, or the failure.
 */
export async function fetchEvents(
  id: string,
): Promise<{ ok: true; events: AgreementEvent[] } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/events`,
    { method: 'GET' },
    'Could not read the history.',
  );
  if (!answer.ok) return answer;
  return {
    ok: true,
    events: (answer.body.items as AgreementEvent[] | undefined) ?? [],
  };
}

/**
 * The agreement's content as it was at one version.
 *
 * @param id - The agreement's id.
 * @param number - The version number.
 * @returns The snapshot, or the failure.
 */
export async function fetchVersion(
  id: string,
  number: number,
): Promise<{ ok: true; version: AgreementContentLike } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/versions/${number}`,
    { method: 'GET' },
    'Could not read the earlier version.',
  );
  if (!answer.ok) return answer;
  return { ok: true, version: answer.body as unknown as AgreementContentLike };
}

// ---------------------------------------------------------------------------- signing (CAG-1.5)

/**
 * An agreement's signing state: who has signed the current version, every signature recorded, the
 * acknowledgment a signer accepts and the stored signed PDF.
 *
 * @param id - The agreement's id.
 * @returns The state, or the failure.
 */
export async function fetchSignatures(
  id: string,
): Promise<{ ok: true; signing: SigningState } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/signatures`,
    { method: 'GET' },
    'Could not read the signatures.',
  );
  if (!answer.ok) return answer;
  return { ok: true, signing: answer.body as unknown as SigningState };
}

/**
 * Sign the version on screen for a party. The last required signature activates the agreement.
 *
 * @param id - The agreement's id.
 * @param version - The version the page shows; a 412 means a proposal moved the agreement on.
 * @param block - The filled-in signature block, its acknowledgment ticked.
 * @returns The signing state after the signature, or the failure (409 `approvals_incomplete` with
 *   the `missing` parties, 409 `already_signed`, 412).
 */
export async function signForParty(
  id: string,
  version: number,
  block: SignatureBlock,
): Promise<{ ok: true; signing: SigningState } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/sign`,
    post({
      party: block.party,
      version,
      signer_name: block.signerName,
      ...(block.signerTitle.trim() ? { signer_title: block.signerTitle } : {}),
      acknowledged: block.acknowledged,
    }),
    'Could not record the signature.',
  );
  if (!answer.ok) return answer;
  return { ok: true, signing: answer.body as unknown as SigningState };
}

// ----------------------------------------------------------------------- data sharing (CAG-2.1)

/** Where the data-sharing spec of an agreement downloads from (a link, not a fetch). */
export function dataSharingSpecUrl(id: string): string {
  return `/api/agreements/${encodeURIComponent(id)}/data-sharing/spec`;
}

/**
 * An agreement's data-sharing definition — CAG-2.1 (#6981).
 *
 * @param id - The agreement's id.
 * @returns The definition, or the failure.
 */
export async function fetchDataSharing(
  id: string,
): Promise<{ ok: true; definition: DataSharingDefinition } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/data-sharing`,
    { method: 'GET' },
    'Could not read the data sharing.',
  );
  if (!answer.ok) return answer;
  return { ok: true, definition: answer.body as unknown as DataSharingDefinition };
}

/**
 * Save an agreement's data-sharing definition — the whole list, in order — against the version it
 * was read at. Every change writes the agreement's next version.
 *
 * @param id - The agreement's id.
 * @param elements - The definition (`toElementBodies`).
 * @param version - The version the tab read.
 * @returns The definition at the agreement's new version, or the failure.
 */
export async function saveDataSharingDefinition(
  id: string,
  elements: DataSharingElementBody[],
  version: number,
): Promise<{ ok: true; definition: DataSharingDefinition } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/data-sharing`,
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ elements, version }),
    },
    'Could not save the data sharing.',
  );
  if (!answer.ok) return answer;
  return { ok: true, definition: answer.body as unknown as DataSharingDefinition };
}

/**
 * The class schemas an agreement can share, for the picker: one page of up to 200.
 *
 * @param q - Text in the class name, project slug or project name; blank for all.
 * @returns The schemas and whether there are more than the page holds, or the failure.
 */
export async function fetchShareableSchemas(
  q: string,
): Promise<{ ok: true; schemas: ShareableSchema[]; more: boolean } | AgreementCallFailure> {
  const query = new URLSearchParams({ limit: '200' });
  if (q.trim()) query.set('q', q.trim());
  const answer = await call(
    `/api/agreements/shareable-schemas?${query.toString()}`,
    { method: 'GET' },
    'Could not read the schemas.',
  );
  if (!answer.ok) return answer;
  return {
    ok: true,
    schemas: (answer.body.items as ShareableSchema[] | undefined) ?? [],
    more: Boolean(answer.body.next_cursor),
  };
}

// ---------------------------------------------------------------------------- consent (CAG-2.2)

/**
 * Where an agreement's consent audit trail downloads from (a link, not a fetch).
 *
 * @param id - The agreement's id.
 * @param format - `csv` or `json`.
 * @returns The proxy URL.
 */
export function consentExportUrl(id: string, format: 'csv' | 'json'): string {
  return `/api/agreements/${encodeURIComponent(id)}/consent/export?format=${format}`;
}

/**
 * An agreement's consent grants, newest first — CAG-2.2 (#6982): one page of up to 200.
 *
 * @param id - The agreement's id.
 * @param status - Keep only grants of this status; every grant when left out.
 * @returns The grants and whether there are more than the page holds, or the failure.
 */
export async function fetchConsentGrants(
  id: string,
  status?: ConsentStatus,
): Promise<{ ok: true; grants: ConsentGrant[]; more: boolean } | AgreementCallFailure> {
  const query = new URLSearchParams({ limit: '200' });
  if (status) query.set('status', status);
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/consent?${query.toString()}`,
    { method: 'GET' },
    'Could not read the consent grants.',
  );
  if (!answer.ok) return answer;
  return {
    ok: true,
    grants: (answer.body.items as ConsentGrant[] | undefined) ?? [],
    more: Boolean(answer.body.next_cursor),
  };
}

/**
 * An agreement's consent status — CAG-2.2.
 *
 * @param id - The agreement's id.
 * @returns The aggregate and per-class status, or the failure.
 */
export async function fetchConsentSummary(
  id: string,
): Promise<{ ok: true; summary: ConsentSummary } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/consent/status`,
    { method: 'GET' },
    'Could not read the consent status.',
  );
  if (!answer.ok) return answer;
  return { ok: true, summary: answer.body as unknown as ConsentSummary };
}

/**
 * Record a consent grant — CAG-2.2.
 *
 * @param id - The agreement's id.
 * @param body - The grant (`toConsentBody`).
 * @returns The grant with its log, or the failure.
 */
export async function recordConsentGrant(
  id: string,
  body: ConsentGrantBody,
): Promise<{ ok: true; grant: ConsentGrantDetail } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/consent`,
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) },
    'Could not record the consent.',
  );
  if (!answer.ok) return answer;
  return { ok: true, grant: answer.body as unknown as ConsentGrantDetail };
}

/**
 * One consent grant with its log — CAG-2.2.
 *
 * @param id - The agreement's id.
 * @param grantId - The grant's id.
 * @returns The grant, or the failure.
 */
export async function fetchConsentGrant(
  id: string,
  grantId: string,
): Promise<{ ok: true; grant: ConsentGrantDetail } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/consent/${encodeURIComponent(grantId)}`,
    { method: 'GET' },
    'Could not read the consent grant.',
  );
  if (!answer.ok) return answer;
  return { ok: true, grant: answer.body as unknown as ConsentGrantDetail };
}

/**
 * Revoke a consent grant — CAG-2.2, with the recall cascade of CAG-2.5 (#6985).
 *
 * @param id - The agreement's id.
 * @param grantId - The grant's id.
 * @param reason - Why.
 * @param deadlineDays - The data recall's compliance deadline, in days (1–365).
 * @returns The grant, now revoked, with the recall notice sent and the agreement's status move, or
 *   the failure (`409 consent_not_active`).
 */
export async function revokeConsentGrant(
  id: string,
  grantId: string,
  reason: string,
  deadlineDays: number,
): Promise<{ ok: true; revocation: ConsentRevocation } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/consent/${encodeURIComponent(grantId)}/revoke`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason, recall_deadline_days: deadlineDays }),
    },
    'Could not revoke the consent.',
  );
  if (!answer.ok) return answer;
  return { ok: true, revocation: answer.body as unknown as ConsentRevocation };
}

// ---------------------------------------------------------------------------- recall (CAG-2.5)

/**
 * An agreement's data recall notices, newest first — CAG-2.5 (#6985): one page of up to 200.
 *
 * @param id - The agreement's id.
 * @param state - `open` (deletion not confirmed yet), `overdue`, `completed` or `all`.
 * @returns The notices and whether there are more, or the failure.
 */
export async function fetchRecallNotices(
  id: string,
  state: RecallState,
): Promise<{ ok: true; notices: RecallNotice[]; more: boolean } | AgreementCallFailure> {
  const query = new URLSearchParams({ state, limit: '200' });
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/recall-notices?${query.toString()}`,
    { method: 'GET' },
    'Could not read the recall notices.',
  );
  if (!answer.ok) return answer;
  return {
    ok: true,
    notices: (answer.body.items as RecallNotice[] | undefined) ?? [],
    more: Boolean(answer.body.next_cursor),
  };
}

/**
 * Record one consumer step on a recall notice — CAG-2.5: acknowledging the notice, or confirming
 * that the data is deleted (by the revoked grant).
 *
 * @param id - The agreement's id.
 * @param notice - The notice (its `id` and `grant_id`).
 * @param step - `acknowledge` or `confirm`.
 * @param body - `{ party, note?, evidence_url? }` (`toRecallStepBody`).
 * @returns The notice after the step, or the failure (`422 unknown_consumer_party`, `409`).
 */
export async function recordRecallStep(
  id: string,
  notice: Pick<RecallNotice, 'id' | 'grant_id'>,
  step: RecallStep,
  body: Record<string, string>,
): Promise<{ ok: true; notice: RecallNotice } | AgreementCallFailure> {
  const agreement = encodeURIComponent(id);
  const url =
    step === 'acknowledge'
      ? `/api/agreements/${agreement}/recall-notices/${encodeURIComponent(notice.id)}/acknowledge`
      : `/api/agreements/${agreement}/consent/${encodeURIComponent(notice.grant_id)}/confirm-deletion`;
  const answer = await call(
    url,
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) },
    step === 'acknowledge' ? 'Could not record the acknowledgement.' : 'Could not record the deletion.',
  );
  if (!answer.ok) return answer;
  return { ok: true, notice: answer.body as unknown as RecallNotice };
}

// ---------------------------------------------------------------------------- renewal (CAG-2.3)

/**
 * An agreement's renewal state — CAG-2.3 (#6983).
 *
 * @param id - The agreement's id.
 * @returns The settings, dates, the renewal in progress and the open actions, or the failure.
 */
export async function fetchRenewalState(
  id: string,
): Promise<{ ok: true; state: RenewalState } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/renewal-config`,
    { method: 'GET' },
    'Could not read the renewal settings.',
  );
  if (!answer.ok) return answer;
  return { ok: true, state: answer.body as unknown as RenewalState };
}

/**
 * Save how an agreement renews — CAG-2.3.
 *
 * @param id - The agreement's id.
 * @param body - The settings (`toRenewalBody`).
 * @returns The renewal state after the save, or the failure.
 */
export async function saveRenewalSettings(
  id: string,
  body: RenewalConfigBody,
): Promise<{ ok: true; state: RenewalState } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/renewal-config`,
    { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) },
    'Could not save the renewal settings.',
  );
  if (!answer.ok) return answer;
  return { ok: true, state: answer.body as unknown as RenewalState };
}

/**
 * Renew an agreement manually: a successor draft for the next period — CAG-2.3.
 *
 * @param id - The agreement's id.
 * @param reason - Why, if the reader said.
 * @returns The renewal and the successor draft, or the failure.
 */
export async function renewAgreementNow(
  id: string,
  reason?: string,
): Promise<{ ok: true; renewal: Renewal; agreement: Agreement } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/renew`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(reason ? { reason } : {}),
    },
    'Could not renew the agreement.',
  );
  if (!answer.ok) return answer;
  return {
    ok: true,
    renewal: answer.body.renewal as Renewal,
    agreement: answer.body.agreement as Agreement,
  };
}

/**
 * Record a party's opt-out of an agreement's auto-renewal — CAG-2.3.
 *
 * @param id - The agreement's id.
 * @param party - The provider or consumer opting out.
 * @param reason - Why, if the reader said.
 * @returns The renewal state after it, or the failure.
 */
export async function optOutOfRenewal(
  id: string,
  party: string,
  reason?: string,
): Promise<{ ok: true; state: RenewalState } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/opt-out-renewal`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(reason ? { party, reason } : { party }),
    },
    'Could not record the opt-out.',
  );
  if (!answer.ok) return answer;
  return { ok: true, state: answer.body as unknown as RenewalState };
}

/**
 * An agreement's renewal history, newest first — CAG-2.3: one page of up to 200.
 *
 * @param id - The agreement's id.
 * @returns The renewals and whether there are more than the page holds, or the failure.
 */
export async function fetchRenewals(
  id: string,
): Promise<{ ok: true; renewals: Renewal[]; more: boolean } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/renewals?limit=200`,
    { method: 'GET' },
    'Could not read the renewal history.',
  );
  if (!answer.ok) return answer;
  return {
    ok: true,
    renewals: (answer.body.items as Renewal[] | undefined) ?? [],
    more: Boolean(answer.body.next_cursor),
  };
}

// ------------------------------------------------------------------------------- usage (CAG-2.4)

/**
 * An agreement's data usage against its limits — CAG-2.4 (#6984).
 *
 * @param id - The agreement's id.
 * @param range - The first and last UTC day (REST's last 30 days when left out).
 * @returns Every day of the range per shared class and access type, or the failure.
 */
export async function fetchUsage(
  id: string,
  range?: { from: string; to: string },
): Promise<{ ok: true; summary: UsageSummary } | AgreementCallFailure> {
  const query = range ? `?${new URLSearchParams(range).toString()}` : '';
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/usage${query}`,
    { method: 'GET' },
    'Could not read the data usage.',
  );
  if (!answer.ok) return answer;
  return { ok: true, summary: answer.body as unknown as UsageSummary };
}

/**
 * An agreement's usage compliance — CAG-2.4.
 *
 * @param id - The agreement's id.
 * @param range - The first and last UTC day.
 * @returns The levels and deviations, or the failure.
 */
export async function fetchUsageCompliance(
  id: string,
  range?: { from: string; to: string },
): Promise<{ ok: true; compliance: UsageCompliance } | AgreementCallFailure> {
  const query = range ? `?${new URLSearchParams(range).toString()}` : '';
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/usage/compliance${query}`,
    { method: 'GET' },
    'Could not read the usage compliance.',
  );
  if (!answer.ok) return answer;
  return { ok: true, compliance: answer.body as unknown as UsageCompliance };
}

/** The access log's filters. */
export interface UsageLogFilters {
  from?: string;
  to?: string;
  access_type?: AccessType;
  party?: string;
}

/**
 * One page of an agreement's access log, newest first — CAG-2.4.
 *
 * @param id - The agreement's id.
 * @param filters - The day range, access type and party to keep.
 * @param cursor - The previous page's `next_cursor`.
 * @param limit - The page size (default 25).
 * @returns The events and the next page's cursor, or the failure.
 */
export async function fetchUsageLogs(
  id: string,
  filters: UsageLogFilters,
  cursor?: string | null,
  limit = 25,
): Promise<{ ok: true; events: UsageEvent[]; nextCursor: string | null } | AgreementCallFailure> {
  const query = new URLSearchParams({ limit: String(limit) });
  for (const [key, value] of Object.entries(filters)) if (value) query.set(key, value);
  if (cursor) query.set('cursor', cursor);
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/usage/logs?${query.toString()}`,
    { method: 'GET' },
    'Could not read the access log.',
  );
  if (!answer.ok) return answer;
  return {
    ok: true,
    events: (answer.body.items as UsageEvent[] | undefined) ?? [],
    nextCursor: typeof answer.body.next_cursor === 'string' ? answer.body.next_cursor : null,
  };
}

/**
 * How long an agreement's access log is kept — CAG-2.4.
 *
 * @param id - The agreement's id.
 * @returns The settings, or the failure.
 */
export async function fetchUsageSettings(
  id: string,
): Promise<{ ok: true; settings: UsageSettings } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/usage/settings`,
    { method: 'GET' },
    'Could not read the usage retention.',
  );
  if (!answer.ok) return answer;
  return { ok: true, settings: answer.body as unknown as UsageSettings };
}

/**
 * Set how long an agreement's access log is kept after it ends — CAG-2.4.
 *
 * @param id - The agreement's id.
 * @param archiveDays - Days, 0 to 3650.
 * @returns The settings after the save, or the failure.
 */
export async function saveUsageRetention(
  id: string,
  archiveDays: number,
): Promise<{ ok: true; settings: UsageSettings } | AgreementCallFailure> {
  const answer = await call(
    `/api/agreements/${encodeURIComponent(id)}/usage/settings`,
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ archive_days: archiveDays }),
    },
    'Could not save the retention.',
  );
  if (!answer.ok) return answer;
  return { ok: true, settings: answer.body as unknown as UsageSettings };
}
