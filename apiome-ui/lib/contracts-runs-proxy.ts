/**
 * The BFF side of the run pages — SCT-6.5 (#7407).
 *
 * Runs one checked request ({@link import('./contracts-runs')}'s `pick…` checks) as the signed-in user
 * and passes REST's answer through: the tenant and the `contracts` permission are REST's to decide. A
 * refusal comes back as `{ success: false, error, code? }` with REST's status; an unreachable REST is a 503.
 *
 * Pure apart from the injected {@link RestCall}.
 */

import { CONTRACTS_UNAVAILABLE, refusal, type ProxyAnswer, type RestCall } from '@lib/contracts-proxy';

/**
 * Every run of the workspace (`GET /contracts/runs`).
 *
 * @param call - The REST call as the signed-in user.
 * @param query - The checked query (filters, `limit`, `cursor`).
 * @returns REST's `{ items, next_cursor }` with `success: true`, or its refusal.
 */
export async function readWorkspaceRuns(call: RestCall, query: string): Promise<ProxyAnswer> {
  const answer = await call('GET', `contracts/runs${query ? `?${query}` : ''}`);
  if (!answer) return { status: 503, body: { success: false, error: CONTRACTS_UNAVAILABLE } };
  if (answer.status >= 400) return refusal(answer.status, answer.body);
  const body = answer.body && typeof answer.body === 'object' ? (answer.body as Record<string, unknown>) : {};
  return { status: answer.status, body: { success: true, ...body } };
}
