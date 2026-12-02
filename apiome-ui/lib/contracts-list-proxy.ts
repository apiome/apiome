/**
 * The BFF side of the Contracts list's writes — SCT-6.3 (#7405).
 *
 * Each function runs one checked request ({@link import('./contracts-list')}'s `pick…` checks) as
 * the signed-in user and passes REST's answer through: the tenant and the `contracts` permission are
 * REST's to decide. A refusal comes back as `{ success: false, error, code?, pointer? }` with REST's
 * status; an unreachable REST is a 503.
 *
 * Pure apart from the injected {@link RestCall}.
 */

import { CONTRACTS_UNAVAILABLE, contractPath, refusal, type ProxyAnswer, type RestCall } from '@lib/contracts-proxy';

/** REST's answer as the BFF's: a success passes through with `success: true`. */
function passThrough(answer: { status: number; body: unknown } | null): ProxyAnswer {
  if (!answer) return { status: 503, body: { success: false, error: CONTRACTS_UNAVAILABLE } };
  if (answer.status >= 400) return refusal(answer.status, answer.body);
  const body = answer.body && typeof answer.body === 'object' ? (answer.body as Record<string, unknown>) : {};
  return { status: answer.status, body: { success: true, ...body } };
}

/**
 * Create a contract (`POST /contracts`).
 *
 * @param call - The REST call as the signed-in user.
 * @param body - The checked body.
 * @returns REST's `{ contract, cases, advice, revision_created }` (201), or its refusal.
 */
export async function createContract(call: RestCall, body: Record<string, unknown>): Promise<ProxyAnswer> {
  return passThrough(await call('POST', 'contracts', body));
}

/**
 * Replace a contract's labels (`PATCH /contracts/{slug}`).
 *
 * @param call - The REST call as the signed-in user.
 * @param slug - The handle.
 * @param labels - The whole new list.
 * @returns REST's write answer, or its refusal.
 */
export async function setLabels(call: RestCall, slug: string, labels: string[]): Promise<ProxyAnswer> {
  return passThrough(await call('PATCH', contractPath(slug), { labels }));
}

/**
 * Start a run of a contract (`POST /contracts/{slug}/runs`).
 *
 * @param call - The REST call as the signed-in user.
 * @param slug - The handle.
 * @param body - `{ version? }`: the version to run against instead of the policy's.
 * @returns REST's run (201), or its refusal.
 */
export async function startRun(call: RestCall, slug: string, body: { version?: string }): Promise<ProxyAnswer> {
  return passThrough(await call('POST', contractPath(slug, '/runs'), body));
}

/**
 * Soft-delete a contract (`DELETE /contracts/{slug}`).
 *
 * @param call - The REST call as the signed-in user.
 * @param slug - The handle.
 * @returns The deleted contract, or REST's refusal.
 */
export async function deleteContract(call: RestCall, slug: string): Promise<ProxyAnswer> {
  return passThrough(await call('DELETE', contractPath(slug)));
}

/**
 * Restore a deleted contract (`POST /contracts/{id}/restore`).
 *
 * @param call - The REST call as the signed-in user.
 * @param id - The deleted contract's id (or the handle it had).
 * @returns The restored contract, or REST's refusal (409 when a live contract took the handle).
 */
export async function restoreContract(call: RestCall, id: string): Promise<ProxyAnswer> {
  return passThrough(await call('POST', contractPath(id, '/restore')));
}
