/**
 * The BFF side of the agreements screens — CAG-1.2 (#6976).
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
 * REST's answer as the BFF's: a success passes through with `success: true`.
 *
 * @param answer - REST's status and body, or `null` when unreachable.
 * @returns The BFF's answer.
 */
function passThrough(answer: { status: number; body: unknown } | null): ProxyAnswer {
  if (!answer) return { status: 503, body: { success: false, error: AGREEMENTS_UNAVAILABLE } };
  if (answer.status >= 400) return refusal(answer.status, answer.body);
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
