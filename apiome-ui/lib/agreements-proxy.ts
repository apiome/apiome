/**
 * The BFF side of the agreements screens — CAG-1.2 (#6976); templates and legal text from CAG-1.3
 * (#6977).
 *
 * Each function runs one checked request as the signed-in user and passes REST's answer through:
 * the tenant and the `agreements` permission are REST's to decide. A refusal comes back as
 * `{ success: false, error, code? }` with REST's status — a save someone else got in front of is
 * REST's `412`, a save of an agreement that is no longer a draft its `409`; an unreachable REST
 * is a 503.
 *
 * Pure apart from the injected {@link RestCall}.
 */

import { refusal, type ProxyAnswer, type RestCall } from '@lib/contracts-proxy';

/** What the browser is told when apiome-rest cannot be reached. */
export const AGREEMENTS_UNAVAILABLE =
  'Agreements are unavailable (apiome-rest not reachable). Try again shortly.';

/** The list filters the screens send through, and the page size bounds REST accepts. */
const LIST_PARAMS = ['status', 'cursor', 'limit'] as const;

/**
 * REST's refusal as the BFF's ({@link refusal}), keeping what the agreement screens use besides
 * the message: the placeholder `names` a template's draft is missing (CAG-1.3), and the first
 * message of a validation list (a FastAPI `422` whose `detail` is an array).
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
