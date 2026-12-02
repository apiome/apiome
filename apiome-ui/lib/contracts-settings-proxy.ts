/**
 * The BFF side of the Contracts settings — SCT-6.8 (#7410).
 *
 * Runs one checked request ({@link import('./contracts-settings')}'s `pickSettingsBody`) as the
 * signed-in user and passes REST's answer through: the tenant, `contracts:view` for the read and
 * `contracts:delete` for the save are REST's to decide. A refusal comes back as
 * `{ success: false, error, code? }` with REST's status; an unreachable REST is a 503.
 *
 * Pure apart from the injected {@link RestCall}.
 */

import { CONTRACTS_UNAVAILABLE, refusal, type ProxyAnswer, type RestCall } from '@lib/contracts-proxy';
import type { SettingsDraft } from '@lib/contracts-settings';

/** The REST path below `/v1/tenants/{slug}/`. */
const SETTINGS_PATH = 'contracts/settings';

/** Pass REST's answer through as `{ success: true, …settings }`, or its refusal. */
function passThrough(answer: { status: number; body: unknown } | null): ProxyAnswer {
  if (!answer) return { status: 503, body: { success: false, error: CONTRACTS_UNAVAILABLE } };
  if (answer.status >= 400) return refusal(answer.status, answer.body);
  const body = answer.body && typeof answer.body === 'object' ? (answer.body as Record<string, unknown>) : {};
  return { status: answer.status, body: { success: true, ...body } };
}

/**
 * Read the workspace's settings (`GET /contracts/settings`).
 *
 * @param call - The REST call as the signed-in user.
 * @returns REST's settings with `success: true`, or its refusal.
 */
export async function readSettingsOf(call: RestCall): Promise<ProxyAnswer> {
  return passThrough(await call('GET', SETTINGS_PATH));
}

/**
 * Replace the workspace's settings (`PUT /contracts/settings`).
 *
 * @param call - The REST call as the signed-in user.
 * @param body - The checked settings.
 * @returns REST's settings as stored with `success: true`, or its refusal (a 422 carries its `code` and the field).
 */
export async function saveSettingsOf(call: RestCall, body: SettingsDraft): Promise<ProxyAnswer> {
  return passThrough(await call('PUT', SETTINGS_PATH, body));
}
