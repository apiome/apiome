/**
 * The BFF side of one contract's page — SCT-6.4 (#7406).
 *
 * Each function runs one checked request ({@link import('./contracts-detail')}'s `pick…` checks) as
 * the signed-in user and passes REST's answer through: the tenant and the `contracts` permission are
 * REST's to decide. A refusal comes back as `{ success: false, error, code? }` with REST's status —
 * a case write someone else got in front of is REST's `412`; an unreachable REST is a 503.
 *
 * Pure apart from the injected {@link RestCall}.
 */

import type { CaseWrite } from '@lib/contracts-detail';
import { CONTRACTS_UNAVAILABLE, contractPath, refusal, type ProxyAnswer, type RestCall } from '@lib/contracts-proxy';

/** REST's answer as the BFF's: a success passes through with `success: true`. */
function passThrough(answer: { status: number; body: unknown } | null): ProxyAnswer {
  if (!answer) return { status: 503, body: { success: false, error: CONTRACTS_UNAVAILABLE } };
  if (answer.status >= 400) return refusal(answer.status, answer.body);
  const body = answer.body && typeof answer.body === 'object' ? (answer.body as Record<string, unknown>) : {};
  return { status: answer.status, body: { success: true, ...body } };
}

/** The `If-Match` header of a case write, when the cases' revision hash is known. */
function ifMatch(hash: string | null): Record<string, string> | undefined {
  return hash ? { 'If-Match': `"${hash}"` } : undefined;
}

/**
 * Read something of a contract (`GET /contracts/{slug}{suffix}`).
 *
 * @param call - The REST call as the signed-in user.
 * @param slug - The handle.
 * @param suffix - `''` for the contract; `/cases`, `/status`, `/runs?limit=10`, `/runs/3`,
 *   `/revisions`, `/revisions/7`.
 * @returns REST's answer, or its refusal (404 for a contract that does not exist).
 */
export async function readContractPart(call: RestCall, slug: string, suffix = ''): Promise<ProxyAnswer> {
  return passThrough(await call('GET', contractPath(slug, suffix)));
}

/**
 * Change a contract's settings (`PATCH /contracts/{slug}`).
 *
 * @param call - The REST call as the signed-in user.
 * @param slug - The handle.
 * @param body - The checked settings: only the fields sent change.
 * @returns REST's `{ contract, advice }`, or its refusal (422 names the setting).
 */
export async function updateSettings(call: RestCall, slug: string, body: Record<string, unknown>): Promise<ProxyAnswer> {
  return passThrough(await call('PATCH', contractPath(slug), body));
}

/**
 * Edit, enable or disable one case (`PATCH /contracts/{slug}/cases/{id}`).
 *
 * @param call - The REST call as the signed-in user.
 * @param slug - The handle.
 * @param caseId - The case.
 * @param write - The changed fields and the revision hash the cases were read at.
 * @returns REST's `{ contract, cases, advice, revision_created }`, or its refusal.
 */
export async function updateCase(call: RestCall, slug: string, caseId: string, write: CaseWrite): Promise<ProxyAnswer> {
  return passThrough(await call('PATCH', contractPath(slug, `/cases/${caseId}`), write.body, ifMatch(write.ifMatch)));
}

/**
 * Delete one case (`DELETE /contracts/{slug}/cases/{id}`).
 *
 * @param call - The REST call as the signed-in user.
 * @param slug - The handle.
 * @param caseId - The case.
 * @param write - The checked query (`message`) and the revision hash.
 * @returns REST's write answer with the remaining cases, or its refusal.
 */
export async function deleteCase(
  call: RestCall,
  slug: string,
  caseId: string,
  write: { query: string; ifMatch: string | null },
): Promise<ProxyAnswer> {
  const path = contractPath(slug, `/cases/${caseId}${write.query ? `?${write.query}` : ''}`);
  return passThrough(await call('DELETE', path, undefined, ifMatch(write.ifMatch)));
}

/**
 * Put the cases in a new order (`POST /contracts/{slug}/cases/reorder`).
 *
 * @param call - The REST call as the signed-in user.
 * @param slug - The handle.
 * @param write - The order and the revision hash.
 * @returns REST's write answer with every case in its new place, or its refusal.
 */
export async function reorderCases(call: RestCall, slug: string, write: CaseWrite): Promise<ProxyAnswer> {
  return passThrough(await call('POST', contractPath(slug, '/cases/reorder'), write.body, ifMatch(write.ifMatch)));
}
