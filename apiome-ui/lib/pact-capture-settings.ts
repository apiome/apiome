/**
 * Pacts **Settings → Mock capture** — RMK-6 (#7730).
 *
 * A mock call tagged `X-Mock-Capture: <consumer>@<version>` is recorded when it carries an API key of the
 * workspace, or when its address is on the workspace's allow-list, which is empty until somebody fills
 * it. This module is the model behind the tab and its proxy (`/api/pact/capture-settings`); REST
 * (`app.pact_capture_routes`) owns every rule, so an entry that is not a network is refused there, with
 * its reason.
 */

import { tenantPath, type PactAction, type PactOption } from './pact-commands';

/** The tab. */
export const CAPTURE_TAB_ROUTE = '/ade/dashboard/pacts/settings?tab=capture';

/** The REST path below `/v1/tenants/{slug}` the proxy forwards to. */
export const CAPTURE_SETTINGS_PROXY_PATH = 'pact-captures/settings';

/** The field REST asks for when a list lets every address record. */
const CONFIRM_FIELD = 'confirm_any_address';

/** `GET …/pact-captures/settings`. */
export interface CaptureSettings {
  retention_days: number;
  allowed_cidrs: string[];
  configured: boolean;
  refused_calls: number;
  last_refused_reason?: string | null;
  last_refused_at?: string | null;
  updated_by_label?: string | null;
  updated_at?: string | null;
  can_edit: boolean;
  limits: { max_allowed_cidrs: number; min_retention_days: number; max_retention_days: number };
}

/** What a save sends. */
export interface CaptureSettingsBody {
  retention_days: number;
  allowed_cidrs: string[];
  confirm_any_address?: boolean;
}

/** The form: the addresses as typed, one per line, and the days as typed. */
export interface CaptureForm {
  addresses: string;
  days: string;
}

/**
 * The form of the saved settings.
 *
 * @param settings - The saved settings.
 * @returns The form.
 */
export function captureFormOf(settings: CaptureSettings): CaptureForm {
  return { addresses: settings.allowed_cidrs.join('\n'), days: String(settings.retention_days) };
}

/**
 * The addresses of the text area.
 *
 * @param text - One address or network per line; commas and spaces separate too.
 * @returns Each entry once, in the order typed.
 */
export function addressList(text: string): string[] {
  return Array.from(new Set(text.split(/[\s,]+/).filter(Boolean)));
}

/**
 * Whether a list plainly lets every address record (`0.0.0.0/0`, `::/0`), so the tab asks before saving.
 * REST also finds lists that only add up to every address; {@link asksToConfirm} reads that answer.
 *
 * @param cidrs - The entries.
 * @returns Whether an entry covers everything.
 */
export function coversEveryAddress(cidrs: readonly string[]): boolean {
  return cidrs.some((cidr) => /\/0+$/.test(cidr));
}

/**
 * Whether REST refused a list because it lets every address record.
 *
 * @param message - The refusal.
 * @returns Whether the tab must ask for the confirmation.
 */
export function asksToConfirm(message: string): boolean {
  return message.includes(CONFIRM_FIELD);
}

/**
 * The body a form saves.
 *
 * @param form - The form.
 * @param limits - The limits REST sent with the settings.
 * @returns The body, or why the form cannot be saved.
 */
export function captureBodyOf(
  form: CaptureForm,
  limits: CaptureSettings['limits'],
): { ok: true; body: CaptureSettingsBody } | { ok: false; error: string } {
  const days = /^\d+$/.test(form.days.trim()) ? Number(form.days.trim()) : NaN;
  if (!(days >= limits.min_retention_days && days <= limits.max_retention_days)) {
    return {
      ok: false,
      error: `Keep captured calls between ${limits.min_retention_days} and ${limits.max_retention_days} days.`,
    };
  }
  const cidrs = addressList(form.addresses);
  if (cidrs.length > limits.max_allowed_cidrs) {
    return { ok: false, error: `List at most ${limits.max_allowed_cidrs} addresses or networks.` };
  }
  return { ok: true, body: { retention_days: days, allowed_cidrs: cidrs } };
}

/**
 * Whether a body is what is saved already.
 *
 * @param body - The form's body.
 * @param settings - The saved settings.
 * @returns Whether nothing changed.
 */
export function sameCaptureSettings(body: CaptureSettingsBody, settings: CaptureSettings): boolean {
  return (
    body.retention_days === settings.retention_days && body.allowed_cidrs.join() === settings.allowed_cidrs.join()
  );
}

/**
 * Check the proxy's `PUT` body before it is forwarded, so an unknown field is named and never dropped.
 *
 * @param body - The parsed JSON.
 * @returns The body, or why it is refused.
 */
export function checkCaptureSettingsBody(
  body: unknown,
): { ok: true; body: Record<string, unknown> } | { ok: false; error: string } {
  if (!body || typeof body !== 'object' || Array.isArray(body)) {
    return { ok: false, error: 'Send the settings as a JSON object.' };
  }
  const record = body as Record<string, unknown>;
  for (const [key, value] of Object.entries(record)) {
    if (key === 'retention_days') {
      if (!Number.isInteger(value)) return { ok: false, error: 'retention_days must be a whole number.' };
    } else if (key === 'allowed_cidrs') {
      if (!Array.isArray(value) || value.some((entry) => typeof entry !== 'string')) {
        return { ok: false, error: 'allowed_cidrs must be a list of addresses or networks.' };
      }
    } else if (key === CONFIRM_FIELD) {
      if (typeof value !== 'boolean') return { ok: false, error: `${CONFIRM_FIELD} must be true or false.` };
    } else {
      return { ok: false, error: `Unsupported field ${key}.` };
    }
  }
  return { ok: true, body: record };
}

/**
 * The form as `apiome pact capture-settings set` and its REST `PUT`.
 *
 * @param body - What the form would save.
 * @param tenant - The workspace handle, or `''` for `{tenant}`.
 * @returns The action for `pactCommandSurfaces`.
 */
export function captureCommandAction(body: CaptureSettingsBody, tenant = ''): PactAction {
  const options: PactOption[] = [
    body.allowed_cidrs.length > 0
      ? { flag: '--allow', value: body.allowed_cidrs }
      : { flag: '--no-allowed', value: true },
    ...(body.confirm_any_address ? [{ flag: '--confirm-any-address', value: true }] : []),
    { flag: '--retention-days', value: String(body.retention_days) },
  ];
  return {
    verb: 'capture-settings set',
    options,
    rest: { method: 'PUT', path: tenantPath(tenant, `/${CAPTURE_SETTINGS_PROXY_PATH}`), body },
  };
}
