/**
 * Browser calls of the Contracts **Settings** page (SCT-6.8, #7410), through `/api/contracts/settings`
 * as the signed-in user; tenancy and permissions are apiome-rest's. None of them throws: every answer
 * is the value or a {@link CallFailure} the page shows where it belongs.
 */

import { readSettings, savedForm, SETTINGS_PROXY_PATH, type ContractsSettings, type SettingsDraft } from '@lib/contracts-settings';
import { failureOf, send, type CallFailure } from '../contractsCheck/checkApi';

export { failed, type CallFailure } from '../contractsCheck/checkApi';

/**
 * The workspace's settings.
 *
 * @returns The settings (the defaults while none were saved), or the failure.
 */
export async function fetchSettings(): Promise<ContractsSettings | CallFailure> {
  const answer = await send(SETTINGS_PROXY_PATH);
  const settings = answer && answer.status < 400 ? readSettings(answer.body) : null;
  return settings ?? failureOf(answer, 'Could not load the settings');
}

/**
 * Replace the workspace's settings.
 *
 * @param draft - Every setting.
 * @returns The settings as stored, or the failure (a rule REST refuses names itself in the message).
 */
export async function saveSettings(draft: SettingsDraft): Promise<ContractsSettings | CallFailure> {
  const answer = await send(SETTINGS_PROXY_PATH, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(savedForm(draft)),
  });
  const settings = answer && answer.status < 400 ? readSettings(answer.body) : null;
  return settings ?? failureOf(answer, 'Could not save the settings');
}
