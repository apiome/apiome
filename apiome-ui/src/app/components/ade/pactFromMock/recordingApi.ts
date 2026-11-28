/**
 * The calls of **Keep it current from CI** (PFX-9.6, #7324): the mock's standing recording policy
 * and the pacts it held for review. Each goes through an `/api/pact/from-mock/*` proxy as the
 * signed-in user; tenant scoping and the `pacts` permissions are REST's. None of them throws: the
 * panel shows every answer where it belongs.
 */

import {
  readHeldDetail,
  readHeldList,
  readHeldPact,
  readRecordingSetting,
  type HeldList,
  type HeldPact,
  type HeldPactDetail,
  type RecordingSetting,
  type SettingBody,
} from '@lib/pact-recording';
import type { CallFailure } from '../pactPublish/publishApi';

/** What the panel says when the network could not be reached. */
const UNREACHABLE = 'Apiome could not be reached. Try again shortly.';

/** The proxy's `error`, or a sentence with the status. */
function errorOf(body: unknown, status: number, fallback: string): string {
  const message = (body as { error?: unknown } | null)?.error;
  return typeof message === 'string' && message ? message : `${fallback} (${status}).`;
}

/**
 * Send one request, read its JSON and hand it to a reader.
 *
 * @param url - The proxy URL.
 * @param init - Fetch options.
 * @param read - Reads the answer, `null` when it cannot.
 * @param fallback - The failure's sentence without REST's.
 * @returns What the reader read, or the failure.
 */
export async function call<T>(
  url: string,
  init: RequestInit | undefined,
  read: (body: unknown) => T | null,
  fallback: string,
): Promise<T | CallFailure> {
  let status: number;
  let body: unknown;
  try {
    const response = await fetch(url, init);
    status = response.status;
    body = await response.json().catch(() => null);
  } catch {
    return { error: UNREACHABLE, status: 503 };
  }
  if (status >= 400) return { error: errorOf(body, status, fallback), status };
  return (
    read(body) ?? { error: 'The answer came back in a shape this page cannot read.', status: 502 }
  );
}

/** A JSON `POST` / `PUT`. */
export function json(method: string, body: unknown): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
}

/**
 * The policy of one mock version and consumer.
 *
 * @param names - The mock's project and version and the consumer.
 * @returns The setting, or the failure.
 */
export function fetchRecordingSetting(names: {
  project: string;
  version: string;
  consumer: string;
}): Promise<RecordingSetting | CallFailure> {
  return call(
    `/api/pact/from-mock/recording-settings?${new URLSearchParams(names).toString()}`,
    undefined,
    readRecordingSetting,
    'Could not read the recording policy',
  );
}

/**
 * Save the policy of one mock version and consumer.
 *
 * @param body - The mock, the consumer and the two choices.
 * @returns The setting as saved, or the failure.
 */
export function saveRecordingSetting(body: SettingBody): Promise<RecordingSetting | CallFailure> {
  return call(
    '/api/pact/from-mock/recording-settings',
    json('PUT', body),
    readRecordingSetting,
    'Could not save the recording policy',
  );
}

/**
 * The pacts waiting for review (newest first) and how many wait in the workspace.
 *
 * @param limit - Most rows.
 * @returns The list, or the failure.
 */
export function fetchHeldPacts(limit = 50): Promise<HeldList | CallFailure> {
  return call(
    `/api/pact/from-mock/held?${new URLSearchParams({ status: 'held', limit: String(limit) }).toString()}`,
    undefined,
    readHeldList,
    'Could not read the held pacts',
  );
}

/**
 * One held pact with its document.
 *
 * @param id - Its id.
 * @returns The detail, or the failure.
 */
export function fetchHeldPact(id: string): Promise<HeldPactDetail | CallFailure> {
  return call(
    `/api/pact/from-mock/held/${encodeURIComponent(id)}`,
    undefined,
    readHeldDetail,
    'Could not read the held pact',
  );
}

/**
 * Publish exactly the held document.
 *
 * @param id - The held pact.
 * @returns The held pact as stored now (published), or the failure (it stays held).
 */
export function approveHeldPact(id: string): Promise<HeldPact | CallFailure> {
  return call(
    `/api/pact/from-mock/held/${encodeURIComponent(id)}/approve`,
    { method: 'POST' },
    (body) => readHeldPact((body as { held?: unknown } | null)?.held),
    'Could not publish the held pact',
  );
}

/**
 * Decide not to publish a held pact (it is kept, marked discarded).
 *
 * @param id - The held pact.
 * @param note - Why, optionally.
 * @returns The held pact as stored now, or the failure.
 */
export function discardHeldPact(id: string, note: string): Promise<HeldPact | CallFailure> {
  return call(
    `/api/pact/from-mock/held/${encodeURIComponent(id)}/discard`,
    json('POST', note.trim() ? { note: note.trim() } : {}),
    readHeldPact,
    'Could not discard the held pact',
  );
}
