/**
 * The anonymous payload check of a published version — SCT-7.5 (#7416).
 *
 * One call: `POST /v1/browse/tenants/{t}/projects/{p}/versions/{v}/check`. It runs **in the reader's
 * browser** against the public REST URL, so the per-address limit sees the reader and the payload
 * never passes through the Browse server. Framework-free; `fetch` is injectable for tests.
 */

import { buildExchange, EMPTY_FORM, isObject, type ExchangeForm, type Json } from './payload';
import { readReport, type ReportEntry } from './report';

/** The published version a check runs against. */
export interface PublicVersionCoords {
  tenantSlug: string;
  projectSlug: string;
  versionSlug: string;
}

/** What one check sends: an exchange, or a payload and the schema it is checked against (SCT-9.11). */
export type PublicCheckInput = { exchange: Json } | { payload: Json };

/** The outcome of a check: the result of what was sent, or one sentence saying why there is none. */
export type PublicCheckOutcome = { ok: true; entry: ReportEntry } | { ok: false; message: string };

/**
 * The check's address.
 *
 * @param restBase - The browser-reachable REST root ending in `/v1`.
 * @param coords - The published version.
 * @returns The URL.
 */
export function publicCheckUrl(restBase: string, coords: PublicVersionCoords): string {
  const [tenant, project, version] = [coords.tenantSlug, coords.projectSlug, coords.versionSlug].map(encodeURIComponent);
  return `${restBase.replace(/\/+$/, '')}/browse/tenants/${tenant}/projects/${project}/versions/${version}/check`;
}

/**
 * The form an operation starts with: its method and nothing else. The address stays empty so a
 * response (or a body) can be checked on its own; the operation is named either way.
 *
 * @param method - The operation's method.
 * @returns The form.
 */
export function initialForm(method: string): ExchangeForm {
  return { ...EMPTY_FORM, method: method.toUpperCase() };
}

/**
 * The exchange a form makes for an operation.
 *
 * @param form - The form as typed.
 * @param path - The operation's path template; with the form's method it names the operation.
 * @returns The exchange, or every reason it cannot be built.
 */
export function operationExchange(form: ExchangeForm, path: string): { exchange: Json | null; problems: string[] } {
  return buildExchange(form, { method: form.method, path });
}

/**
 * The payload document a typed payload makes for a schema (SCT-9.11).
 *
 * @param schema - The schema's name; empty when none was chosen.
 * @param text - The payload as typed.
 * @returns The `apiome.contract.payload/v1` document, or every reason it cannot be built.
 */
export function schemaPayload(schema: string, text: string): { payload: Json | null; problems: string[] } {
  const problems = schema ? [] : ['Choose a schema first.'];
  if (!text.trim()) return { payload: null, problems: [...problems, 'Type a payload first.'] };
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch (error) {
    problems.push(`The payload is not JSON: ${error instanceof Error ? error.message : 'it could not be read'}.`);
  }
  return problems.length > 0 ? { payload: null, problems } : { payload: { schema, body: { json: value } }, problems };
}

/**
 * Why a check was refused, as the panel shows it.
 *
 * @param status - The HTTP status.
 * @param body - The parsed refusal, or null.
 * @param retryAfter - The `Retry-After` header, or null.
 * @returns One sentence.
 */
export function publicCheckFailure(status: number, body: unknown, retryAfter: string | null): string {
  if (status === 429) {
    const seconds = Number.parseInt(retryAfter ?? '', 10);
    return seconds > 0
      ? `Too many checks. Try again in ${seconds} ${seconds === 1 ? 'second' : 'seconds'}.`
      : 'Too many checks. Wait a minute, then try again.';
  }
  const detail = isObject(body) && isObject(body.detail) ? body.detail : null;
  if (detail?.code === 'contracts-check-too-large') return 'This payload is too large to check here. Try a smaller one.';
  if (status < 500 && typeof detail?.message === 'string' && detail.message) return detail.message;
  return 'The check could not run. Try again in a moment.';
}

/**
 * Check one exchange or one payload against a published version. Never throws.
 *
 * @param restBase - The browser-reachable REST root.
 * @param coords - The published version.
 * @param input - The exchange, or the payload and its schema.
 * @param fetchImpl - `fetch`, injectable for tests.
 * @returns Its result, or why there is none.
 */
export async function checkPublicPayload(
  restBase: string,
  coords: PublicVersionCoords,
  input: PublicCheckInput,
  fetchImpl: typeof fetch = fetch
): Promise<PublicCheckOutcome> {
  try {
    const response = await fetchImpl(publicCheckUrl(restBase, coords), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(input),
      cache: 'no-store',
    });
    const body: unknown = await response.json().catch(() => null);
    if (!response.ok) {
      return { ok: false, message: publicCheckFailure(response.status, body, response.headers.get('Retry-After')) };
    }
    const entry = readReport(body)?.entries[0];
    return entry ? { ok: true, entry } : { ok: false, message: publicCheckFailure(500, null, null) };
  } catch {
    return { ok: false, message: publicCheckFailure(500, null, null) };
  }
}
