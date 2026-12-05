/**
 * The BFF side of the agreements screens — CAG-1.2 (#6976); templates and legal text from CAG-1.3
 * (#6977); the negotiation of an agreement in review from CAG-1.4 (#6978); signing from CAG-1.5
 * (#6979); the dashboard's views and counts from CAG-1.6 (#6980).
 *
 * Each function runs one checked request as the signed-in user and passes REST's answer through:
 * the tenant and the `agreements` permission are REST's to decide. A refusal comes back as
 * `{ success: false, error, code? }` with REST's status — a save someone else got in front of is
 * REST's `412`, a save of an agreement that is no longer a draft its `409`; an unreachable REST
 * is a 503.
 *
 * Pure apart from the injected {@link RestCall}.
 */

import { pickView } from '@lib/agreement-dashboard';
import { refusal, type ProxyAnswer, type RestCall } from '@lib/contracts-proxy';

/** What the browser is told when apiome-rest cannot be reached. */
export const AGREEMENTS_UNAVAILABLE =
  'Agreements are unavailable (apiome-rest not reachable). Try again shortly.';

/** The list filters the screens send through, and the page size bounds REST accepts. */
const LIST_PARAMS = ['status', 'view', 'cursor', 'limit'] as const;

/**
 * REST's refusal as the BFF's ({@link refusal}), keeping what the agreement screens use besides
 * the message: the placeholder `names` a template's draft is missing (CAG-1.3), the parties an
 * activation is `missing` approvals from (CAG-1.4), and the first message of a validation list (a
 * FastAPI `422` whose `detail` is an array).
 *
 * @param status - REST's status.
 * @param body - REST's body.
 * @returns The BFF's answer.
 */
export function agreementRefusal(status: number, body: unknown): ProxyAnswer {
  const answer = refusal(status, body);
  const detail = (body as { detail?: unknown } | null)?.detail;
  const out = { ...(answer.body as Record<string, unknown>) };
  if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
    const names = (detail as Record<string, unknown>).names;
    if (Array.isArray(names) && names.every((name) => typeof name === 'string')) out.names = names;
    // CAG-1.4: the parties an activation is still waiting for (`approvals_incomplete`); CAG-1.5:
    // also the parties a signature is waiting for the approval of.
    const missing = (detail as Record<string, unknown>).missing;
    if (Array.isArray(missing) && missing.every((name) => typeof name === 'string'))
      out.missing = missing;
  }
  if (Array.isArray(detail) && detail.length) {
    const first = detail[0] as { msg?: unknown } | null;
    if (first && typeof first.msg === 'string') out.error = first.msg.replace(/^Value error, /, '');
  }
  return { status: answer.status, body: out };
}

/**
 * REST's answer as the BFF's: a success passes through with `success: true`.
 *
 * @param answer - REST's status and body, or `null` when unreachable.
 * @returns The BFF's answer.
 */
function passThrough(answer: { status: number; body: unknown } | null): ProxyAnswer {
  if (!answer) return { status: 503, body: { success: false, error: AGREEMENTS_UNAVAILABLE } };
  if (answer.status >= 400) return agreementRefusal(answer.status, answer.body);
  const body =
    answer.body && typeof answer.body === 'object' ? (answer.body as Record<string, unknown>) : {};
  return { status: answer.status, body: { success: true, ...body } };
}

/**
 * Read the list query the browser sent, keeping only what the list screen uses.
 *
 * @param search - The browser's query.
 * @returns The query for REST, or why it is refused.
 */
export function pickListQuery(
  search: URLSearchParams,
): { ok: true; query: string } | { ok: false; error: string } {
  const extra = [...search.keys()].find((key) => !(LIST_PARAMS as readonly string[]).includes(key));
  if (extra) return { ok: false, error: `${extra} is not a parameter of this list.` };
  const query = new URLSearchParams();
  for (const status of search.getAll('status')) {
    if (!/^[a-z_]{1,20}$/.test(status)) return { ok: false, error: 'status is not a status.' };
    query.append('status', status);
  }
  // CAG-1.6: the dashboard's view. `all` is REST's default and is not sent on.
  const view = pickView(search.get('view'));
  if (view === null) return { ok: false, error: 'view is all, expiring or violations.' };
  if (view !== 'all') query.set('view', view);
  const cursor = search.get('cursor');
  if (cursor !== null) {
    if (!cursor || cursor.length > 500) return { ok: false, error: 'cursor is empty or too long.' };
    query.set('cursor', cursor);
  }
  const limit = search.get('limit');
  if (limit !== null) {
    const value = Number(limit);
    if (!Number.isInteger(value) || value < 1 || value > 200)
      return { ok: false, error: 'limit is 1 to 200.' };
    query.set('limit', String(value));
  }
  return { ok: true, query: query.toString() };
}

/**
 * List the workspace's agreements (`GET /agreements`).
 *
 * @param call - The REST call as the signed-in user.
 * @param query - The checked query ({@link pickListQuery}).
 * @returns REST's `{ items, next_cursor }`, or its refusal.
 */
export async function listAgreements(call: RestCall, query: string): Promise<ProxyAnswer> {
  return passThrough(await call('GET', `agreements${query ? `?${query}` : ''}`));
}

/**
 * Read the dashboard's counts (`GET /agreements/dashboard`) — CAG-1.6 (#6980).
 *
 * @param call - The REST call as the signed-in user.
 * @returns REST's `{ total, active, expiring_this_month, expiring_soon, violations, as_of }`, or its refusal.
 */
export async function readDashboard(call: RestCall): Promise<ProxyAnswer> {
  return passThrough(await call('GET', 'agreements/dashboard'));
}

/**
 * Read one agreement (`GET /agreements/{id}`).
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @returns The agreement, or REST's refusal (404 for one that does not exist).
 */
export async function readAgreement(call: RestCall, id: string): Promise<ProxyAnswer> {
  return passThrough(await call('GET', `agreements/${encodeURIComponent(id)}`));
}

/**
 * Save an agreement's terms (`PATCH /agreements/{id}` with `terms` alone), under `If-Match` when
 * the version the editor read is known.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @param terms - The whole list, in the order the clauses are shown.
 * @param version - The version the editor read, or `null`.
 * @returns The agreement at its new version, or REST's refusal (409, 412 or 422).
 */
export async function saveTerms(
  call: RestCall,
  id: string,
  terms: Record<string, unknown>[],
  version: number | null,
): Promise<ProxyAnswer> {
  const headers = version ? { 'If-Match': `"v${version}"` } : undefined;
  return passThrough(
    await call('PATCH', `agreements/${encodeURIComponent(id)}`, { terms }, headers),
  );
}

/**
 * Save an agreement's legal text (`PATCH /agreements/{id}` with `legal_text` alone) — CAG-1.3.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @param legalText - The text, or `null` to clear it.
 * @param version - The version the screen read, or `null`.
 * @returns The agreement at its new version, or REST's refusal (409, 412 or 422).
 */
export async function saveLegalText(
  call: RestCall,
  id: string,
  legalText: string | null,
  version: number | null,
): Promise<ProxyAnswer> {
  const headers = version ? { 'If-Match': `"v${version}"` } : undefined;
  return passThrough(
    await call('PATCH', `agreements/${encodeURIComponent(id)}`, { legal_text: legalText }, headers),
  );
}

/**
 * List the agreement templates the workspace sees (`GET /agreement-templates`) — CAG-1.3.
 *
 * @param call - The REST call as the signed-in user.
 * @returns REST's `{ items }`, or its refusal.
 */
export async function listTemplates(call: RestCall): Promise<ProxyAnswer> {
  return passThrough(await call('GET', 'agreement-templates'));
}

/**
 * Save an agreement as a custom template (`POST /agreement-templates`) — CAG-1.3.
 *
 * @param call - The REST call as the signed-in user.
 * @param body - The checked body (`pickTemplateCreateBody`).
 * @returns The template, or REST's refusal (404, 409 or 422).
 */
export async function createTemplate(
  call: RestCall,
  body: Record<string, unknown>,
): Promise<ProxyAnswer> {
  return passThrough(await call('POST', 'agreement-templates', body));
}

/**
 * Create a draft agreement from a template (`POST /agreement-templates/{id}/instantiate`) —
 * CAG-1.3. A refusal for missing placeholders carries REST's `names` through.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The template's id (checked by the route).
 * @param body - The checked body (`pickInstantiateBody`).
 * @returns The new draft agreement, or REST's refusal (404 or 422).
 */
export async function instantiateTemplate(
  call: RestCall,
  id: string,
  body: Record<string, unknown>,
): Promise<ProxyAnswer> {
  return passThrough(
    await call('POST', `agreement-templates/${encodeURIComponent(id)}/instantiate`, body),
  );
}

// ------------------------------------------------------------------------ negotiation (CAG-1.4)

/**
 * The path of one agreement in REST, with an optional tail.
 *
 * @param id - The agreement's id (checked by the route).
 * @param tail - E.g. `comments`.
 * @returns The path under the tenant.
 */
function agreementPath(id: string, tail = ''): string {
  return `agreements/${encodeURIComponent(id)}${tail ? `/${tail}` : ''}`;
}

/**
 * List an agreement's negotiation comments, oldest first (`GET /agreements/{id}/comments`).
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id.
 * @param query - The checked query (`pickCommentsQuery`).
 * @returns REST's `{ items, next_cursor }`, or its refusal.
 */
export async function listComments(
  call: RestCall,
  id: string,
  query: string,
): Promise<ProxyAnswer> {
  return passThrough(
    await call('GET', `${agreementPath(id, 'comments')}${query ? `?${query}` : ''}`),
  );
}

/**
 * Add a comment or a reply (`POST /agreements/{id}/comments`).
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id.
 * @param body - The checked body (`pickCommentBody`).
 * @returns The comment, or REST's refusal (404, 409 or 422).
 */
export async function createComment(
  call: RestCall,
  id: string,
  body: Record<string, unknown>,
): Promise<ProxyAnswer> {
  return passThrough(await call('POST', agreementPath(id, 'comments'), body));
}

/**
 * Propose a revision of an agreement in review (`POST /agreements/{id}/propose`), under `If-Match`
 * when the version the page read is known.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id.
 * @param body - The checked body (`pickProposeBody`).
 * @param version - The version the page read, or `null`.
 * @returns The agreement at its new version, or REST's refusal (409, 412 or 422).
 */
export async function proposeRevision(
  call: RestCall,
  id: string,
  body: Record<string, unknown>,
  version: number | null,
): Promise<ProxyAnswer> {
  const headers = version ? { 'If-Match': `"v${version}"` } : undefined;
  return passThrough(await call('POST', agreementPath(id, 'propose'), body, headers));
}

/**
 * Record a party's approval of the current version (`POST /agreements/{id}/approve`).
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id.
 * @param body - The checked body (`pickApproveBody`).
 * @returns The approval state, or REST's refusal (409, 412 or 422).
 */
export async function approveVersion(
  call: RestCall,
  id: string,
  body: Record<string, unknown>,
): Promise<ProxyAnswer> {
  return passThrough(await call('POST', agreementPath(id, 'approve'), body));
}

/**
 * Read an agreement's approval state (`GET /agreements/{id}/approvals`).
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id.
 * @returns The checklist and history, or REST's refusal.
 */
export async function readApprovals(call: RestCall, id: string): Promise<ProxyAnswer> {
  return passThrough(await call('GET', agreementPath(id, 'approvals')));
}

/**
 * Move an agreement along its lifecycle (`POST /agreements/{id}/submit` or `…/activate`).
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id.
 * @param action - `submit` (draft → in review) or `activate` (in review → active).
 * @param body - The checked body (`pickTransitionBody`), or `null`.
 * @returns The agreement after the move, or REST's refusal — `409 approvals_incomplete` with the
 *   `missing` parties when an activation is still waiting for approvals.
 */
export async function moveAgreement(
  call: RestCall,
  id: string,
  action: 'submit' | 'activate',
  body: Record<string, unknown> | null,
): Promise<ProxyAnswer> {
  return passThrough(await call('POST', agreementPath(id, action), body ?? undefined));
}

/**
 * List an agreement's events, newest first (`GET /agreements/{id}/events`): one page of up to 200.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id.
 * @returns REST's `{ items, next_cursor }`, or its refusal.
 */
export async function listEvents(call: RestCall, id: string): Promise<ProxyAnswer> {
  return passThrough(await call('GET', `${agreementPath(id, 'events')}?limit=200`));
}

/**
 * Read one version snapshot (`GET /agreements/{id}/versions/{number}`).
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id.
 * @param number - The version number (checked by the route).
 * @returns The snapshot, or REST's refusal.
 */
export async function readVersion(
  call: RestCall,
  id: string,
  number: number,
): Promise<ProxyAnswer> {
  return passThrough(await call('GET', agreementPath(id, `versions/${number}`)));
}

// ---------------------------------------------------------------------------- signing (CAG-1.5)

/**
 * Read an agreement's signing state (`GET /agreements/{id}/signatures`).
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id.
 * @returns The checklist, every signature and the signed PDF's description, or REST's refusal.
 */
export async function readSignatures(call: RestCall, id: string): Promise<ProxyAnswer> {
  return passThrough(await call('GET', agreementPath(id, 'signatures')));
}

/**
 * Sign the current version for a party (`POST /agreements/{id}/sign`). The last required signature
 * activates the agreement.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id.
 * @param body - The checked body (`pickSignBody`).
 * @param addressHeader - `signerAddressHeader(…)`: the signer's address for REST to record, or nothing.
 * @returns The signing state, or REST's refusal — `409 approvals_incomplete` with the `missing`
 *   parties, `409 already_signed`, `412` when a proposal moved the agreement on, or `422`.
 */
export async function signAgreement(
  call: RestCall,
  id: string,
  body: Record<string, unknown>,
  addressHeader?: Record<string, string>,
): Promise<ProxyAnswer> {
  return passThrough(await call('POST', agreementPath(id, 'sign'), body, addressHeader));
}

// ----------------------------------------------------------------------- data sharing (CAG-2.1)

/**
 * List the class schemas an agreement can share (`GET /agreements/shareable-schemas`) — CAG-2.1
 * (#6981): the frozen class schemas of the workspace's published or frozen project versions.
 *
 * @param call - The REST call as the signed-in user.
 * @param query - The checked query (`pickShareableQuery`).
 * @returns REST's `{ items, next_cursor }`, or its refusal.
 */
export async function listShareableSchemas(call: RestCall, query: string): Promise<ProxyAnswer> {
  return passThrough(await call('GET', `agreements/shareable-schemas${query ? `?${query}` : ''}`));
}

/**
 * Read an agreement's data-sharing definition (`GET /agreements/{id}/data-sharing`) — CAG-2.1.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @returns The definition, or REST's refusal.
 */
export async function readDataSharing(call: RestCall, id: string): Promise<ProxyAnswer> {
  return passThrough(await call('GET', agreementPath(id, 'data-sharing')));
}

/**
 * Replace a draft's data-sharing definition (`PUT /agreements/{id}/data-sharing`) — CAG-2.1 —
 * under `If-Match` when the version the tab read is known. An empty list removes the definition.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @param elements - The whole definition, in order (`pickDataSharingSave`).
 * @param version - The version the tab read, or `null`.
 * @returns The definition at the agreement's new version, or REST's refusal (409, 412 or 422 —
 *   `unknown_class_schema`, `unknown_properties`).
 */
export async function saveDataSharing(
  call: RestCall,
  id: string,
  elements: Record<string, unknown>[],
  version: number | null,
): Promise<ProxyAnswer> {
  const headers = version ? { 'If-Match': `"v${version}"` } : undefined;
  return passThrough(await call('PUT', agreementPath(id, 'data-sharing'), { elements }, headers));
}

// ---------------------------------------------------------------------------- consent (CAG-2.2)

/**
 * List an agreement's consent grants, newest first (`GET /agreements/{id}/consent`) — CAG-2.2 (#6982).
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @param query - The checked query (`pickConsentListQuery`).
 * @returns REST's `{ items, next_cursor }`, or its refusal.
 */
export async function listConsent(call: RestCall, id: string, query: string): Promise<ProxyAnswer> {
  return passThrough(await call('GET', `${agreementPath(id, 'consent')}${query ? `?${query}` : ''}`));
}

/**
 * Record a consent grant (`POST /agreements/{id}/consent`) — CAG-2.2.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @param body - The checked body (`pickConsentGrant`).
 * @returns The grant with its log, or REST's refusal — `409 agreement_not_open_for_consent`, `422`
 *   `unknown_shared_class` / `granted_in_future` / `expiry_before_grant`.
 */
export async function recordConsent(
  call: RestCall,
  id: string,
  body: Record<string, unknown>,
): Promise<ProxyAnswer> {
  return passThrough(await call('POST', agreementPath(id, 'consent'), body));
}

/**
 * An agreement's consent status (`GET /agreements/{id}/consent/status`) — CAG-2.2.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @returns The aggregate and per-class status, or REST's refusal.
 */
export async function readConsentStatus(call: RestCall, id: string): Promise<ProxyAnswer> {
  return passThrough(await call('GET', agreementPath(id, 'consent/status')));
}

/**
 * One consent grant with its log (`GET /agreements/{id}/consent/{grant}`) — CAG-2.2.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @param grantId - The grant's id (checked by the route).
 * @returns The grant, or REST's refusal.
 */
export async function readConsentGrant(call: RestCall, id: string, grantId: string): Promise<ProxyAnswer> {
  return passThrough(await call('GET', agreementPath(id, `consent/${encodeURIComponent(grantId)}`)));
}

/**
 * Revoke a consent grant (`POST /agreements/{id}/consent/{grant}/revoke`) — CAG-2.2, with the
 * recall cascade of CAG-2.5 (#6985).
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @param grantId - The grant's id (checked by the route).
 * @param body - `{ reason, recall_deadline_days? }` (`pickRevocation`).
 * @returns The grant, now revoked, with `recall_notice`, `agreement_status` and `moved`, or REST's
 *   refusal (`409 consent_not_active`).
 */
export async function revokeConsent(
  call: RestCall,
  id: string,
  grantId: string,
  body: { reason: string; recall_deadline_days?: number },
): Promise<ProxyAnswer> {
  return passThrough(
    await call('POST', agreementPath(id, `consent/${encodeURIComponent(grantId)}/revoke`), body),
  );
}

// ---------------------------------------------------------------------------- recall (CAG-2.5)

/**
 * List an agreement's data recall notices, newest first (`GET /agreements/{id}/recall-notices`) —
 * CAG-2.5 (#6985).
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @param query - The checked query (`pickRecallListQuery`).
 * @returns REST's `{ items, next_cursor }`, or its refusal.
 */
export async function listRecallNotices(call: RestCall, id: string, query: string): Promise<ProxyAnswer> {
  return passThrough(await call('GET', `${agreementPath(id, 'recall-notices')}${query ? `?${query}` : ''}`));
}

/**
 * Acknowledge a recall notice for a consumer party
 * (`POST /agreements/{id}/recall-notices/{notice}/acknowledge`) — CAG-2.5.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @param noticeId - The notice's id (checked by the route).
 * @param body - `{ party, note? }` (`pickRecallStep`).
 * @returns The notice, or REST's refusal (`422 unknown_consumer_party`, `409 recall_already_acknowledged`).
 */
export async function acknowledgeRecall(
  call: RestCall,
  id: string,
  noticeId: string,
  body: Record<string, string>,
): Promise<ProxyAnswer> {
  return passThrough(
    await call('POST', agreementPath(id, `recall-notices/${encodeURIComponent(noticeId)}/acknowledge`), body),
  );
}

/**
 * Confirm the deletion of the data a revoked grant covered
 * (`POST /agreements/{id}/consent/{grant}/confirm-deletion`) — CAG-2.5.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @param grantId - The revoked grant's id (checked by the route).
 * @param body - `{ party, note?, evidence_url? }` (`pickRecallStep`).
 * @returns The notice, or REST's refusal (`422 unknown_consumer_party`, `409 recall_already_completed`,
 *   `404 agreement_recall_notice_not_found`).
 */
export async function confirmRecallDeletion(
  call: RestCall,
  id: string,
  grantId: string,
  body: Record<string, string>,
): Promise<ProxyAnswer> {
  return passThrough(
    await call('POST', agreementPath(id, `consent/${encodeURIComponent(grantId)}/confirm-deletion`), body),
  );
}

// ---------------------------------------------------------------------------- renewal (CAG-2.3)

/**
 * An agreement's renewal state (`GET /agreements/{id}/renewal-config`) — CAG-2.3 (#6983).
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @returns The settings, dates, renewal in progress and open actions, or REST's refusal.
 */
export async function readRenewal(call: RestCall, id: string): Promise<ProxyAnswer> {
  return passThrough(await call('GET', agreementPath(id, 'renewal-config')));
}

/**
 * Save how an agreement renews (`PUT /agreements/{id}/renewal-config`) — CAG-2.3.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @param body - The checked body (`pickRenewalConfig`).
 * @returns The renewal state after the save, or REST's refusal — `409 agreement_ended` /
 *   `renewal_needs_dates` / `opt_out_window_too_short`.
 */
export async function saveRenewalConfig(
  call: RestCall,
  id: string,
  body: Record<string, unknown>,
): Promise<ProxyAnswer> {
  return passThrough(await call('PUT', agreementPath(id, 'renewal-config'), body));
}

/**
 * Renew an agreement manually (`POST /agreements/{id}/renew`) — CAG-2.3.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @param body - The checked body (`pickRenewBody`).
 * @returns `{ renewal, agreement }` (the successor draft), or REST's refusal —
 *   `409 agreement_not_renewable` / `renewal_in_progress`.
 */
export async function renewAgreement(
  call: RestCall,
  id: string,
  body: Record<string, unknown>,
): Promise<ProxyAnswer> {
  return passThrough(await call('POST', agreementPath(id, 'renew'), body));
}

/**
 * Opt a party out of an agreement's auto-renewal (`POST /agreements/{id}/opt-out-renewal`) — CAG-2.3.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @param body - The checked body (`pickOptOutBody`).
 * @returns The renewal state after it, or REST's refusal — `409 not_auto_renewing` /
 *   `opt_out_window_closed` / `already_opted_out`, `422 party_cannot_opt_out`.
 */
export async function optOutRenewal(
  call: RestCall,
  id: string,
  body: Record<string, unknown>,
): Promise<ProxyAnswer> {
  return passThrough(await call('POST', agreementPath(id, 'opt-out-renewal'), body));
}

/**
 * An agreement's renewal history, newest first (`GET /agreements/{id}/renewals`) — CAG-2.3.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id (checked by the route).
 * @param query - The checked query (`pickRenewalListQuery`).
 * @returns REST's `{ items, next_cursor }`, or its refusal.
 */
export async function listRenewals(call: RestCall, id: string, query: string): Promise<ProxyAnswer> {
  return passThrough(await call('GET', `${agreementPath(id, 'renewals')}${query ? `?${query}` : ''}`));
}

// ------------------------------------------------------------------------------- usage (CAG-2.4)

/**
 * An agreement's data usage against its limits (`GET /agreements/{id}/usage`) — CAG-2.4 (#6984).
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id.
 * @param query - The checked query (`pickUsageRangeQuery`).
 * @returns Every day of the range per shared class and access type, or REST's refusal.
 */
export async function readUsage(call: RestCall, id: string, query: string): Promise<ProxyAnswer> {
  return passThrough(await call('GET', `${agreementPath(id, 'usage')}${query ? `?${query}` : ''}`));
}

/**
 * An agreement's usage compliance (`GET /agreements/{id}/usage/compliance`) — CAG-2.4.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id.
 * @param query - The checked query (`pickUsageRangeQuery`).
 * @returns The level of the range and today, and each deviation, or REST's refusal.
 */
export async function readUsageCompliance(
  call: RestCall,
  id: string,
  query: string,
): Promise<ProxyAnswer> {
  return passThrough(
    await call('GET', `${agreementPath(id, 'usage/compliance')}${query ? `?${query}` : ''}`),
  );
}

/**
 * One page of an agreement's data access log (`GET /agreements/{id}/usage/logs`) — CAG-2.4.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id.
 * @param query - The checked query (`pickUsageLogQuery`).
 * @returns `{ items, next_cursor }`, or REST's refusal.
 */
export async function listUsageLogs(call: RestCall, id: string, query: string): Promise<ProxyAnswer> {
  return passThrough(
    await call('GET', `${agreementPath(id, 'usage/logs')}${query ? `?${query}` : ''}`),
  );
}

/**
 * How long an agreement's access log is kept (`GET /agreements/{id}/usage/settings`) — CAG-2.4.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id.
 * @returns `{ archive_days, is_default, ended_on, retained_until, … }`, or REST's refusal.
 */
export async function readUsageSettings(call: RestCall, id: string): Promise<ProxyAnswer> {
  return passThrough(await call('GET', agreementPath(id, 'usage/settings')));
}

/**
 * Set how long an agreement's access log is kept (`PUT /agreements/{id}/usage/settings`) — CAG-2.4.
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The agreement's id.
 * @param body - The checked body (`pickUsageSettings`).
 * @returns The settings after the save, or REST's refusal.
 */
export async function saveUsageSettings(
  call: RestCall,
  id: string,
  body: { archive_days: number },
): Promise<ProxyAnswer> {
  return passThrough(await call('PUT', agreementPath(id, 'usage/settings'), body));
}
