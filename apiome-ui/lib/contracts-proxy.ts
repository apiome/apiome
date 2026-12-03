/**
 * The BFF side of the Contracts screens — SCT-3.6 (#7390).
 *
 * What `/api/contracts/…` accepts from the browser and how it reaches apiome-rest. Every call goes
 * to REST as the signed-in user: the tenant and the `contracts` permission are REST's to decide.
 *
 * - {@link pickSeedQuery} reads the query of a **cases from a source** request and refuses, naming
 *   it, anything it does not know — nothing reaches REST that the dialog did not mean to send.
 * - {@link pickSaveRequest} reads the body of the explicit save: the cases, the revision message,
 *   the revision hash the review was made against, and the optional switch to consumer reading.
 * - {@link saveCases} runs the save: the reading first (when asked), then the cases with
 *   `If-Match`, so a contract someone else changed since the review is refused, not overwritten.
 *
 * Pure apart from the injected {@link RestCall}.
 */

/** The sources REST reads candidate cases from. */
export const SEED_SOURCES = ['examples', 'har', 'capture', 'suite', 'tryit'] as const;

/** The most cases one save sends (a contract holds 500). */
export const MAX_SAVED_CASES = 500;

/** The most values of one HAR filter, and the longest value. */
const MAX_FILTER_VALUES = 20;
const MAX_FILTER_CHARS = 2000;

/** What the browser is told when apiome-rest cannot be reached. */
export const CONTRACTS_UNAVAILABLE = 'Contracts are unavailable (apiome-rest not reachable). Try again shortly.';

/** One REST call as the signed-in user: the status and parsed body, or `null` when unreachable. */
export type RestCall = (
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE',
  path: string,
  body?: unknown,
  headers?: Record<string, string>,
) => Promise<{ status: number; body: unknown } | null>;

/** What the BFF answers: the status and the JSON body. */
export interface ProxyAnswer {
  status: number;
  body: Record<string, unknown>;
}

/**
 * Whether a contract handle can be put in a REST path.
 *
 * @param slug - The handle from the URL.
 * @returns True for lowercase letters, digits and inner hyphens (1–128), as REST accepts them.
 */
export function isContractSlug(slug: string): boolean {
  return /^[a-z0-9](?:[a-z0-9-]{0,126}[a-z0-9])?$/.test(slug);
}

/**
 * The REST path of a contract's resource, below `/v1/tenants/{slug}/`.
 *
 * @param slug - The contract's handle.
 * @param suffix - E.g. `/cases` or `/cases/from?source=examples`.
 * @returns The path.
 */
export function contractPath(slug: string, suffix = ''): string {
  return `contracts/${encodeURIComponent(slug)}${suffix}`;
}

/**
 * Read the query of a **cases from a source** request.
 *
 * @param search - The browser's query: `source`, then `url` / `method` / `status` (HAR), `session`
 *   (capture), or `suite` and `schema` (Test bench suite).
 * @returns The query to send to REST, or why the request is refused.
 */
export function pickSeedQuery(search: URLSearchParams): { ok: true; query: string } | { ok: false; error: string } {
  const allowed = ['source', 'url', 'method', 'status', 'session', 'suite', 'schema'];
  const extra = [...search.keys()].find((key) => !allowed.includes(key));
  if (extra) return { ok: false, error: `${extra} is not a parameter of this request.` };
  const source = search.get('source') ?? '';
  if (!(SEED_SOURCES as readonly string[]).includes(source)) {
    return { ok: false, error: `source must be one of ${SEED_SOURCES.join(', ')}.` };
  }
  const query = new URLSearchParams({ source });
  for (const name of ['url', 'method', 'status']) {
    const values = search.getAll(name);
    if (values.length && source !== 'har') return { ok: false, error: `${name} filters a HAR file only.` };
    if (values.length > MAX_FILTER_VALUES) return { ok: false, error: `${name} takes at most ${MAX_FILTER_VALUES} values.` };
    for (const value of values) {
      if (!value.trim() || value.length > MAX_FILTER_CHARS) return { ok: false, error: `A ${name} filter is empty or too long.` };
      query.append(name, value.trim());
    }
  }
  const session = search.get('session');
  if (session !== null) {
    if (source !== 'capture') return { ok: false, error: 'session names a capture session (source=capture).' };
    if (!/^[0-9a-f-]{36}$/i.test(session)) return { ok: false, error: 'session must be a capture session id.' };
    query.set('session', session);
  } else if (source === 'capture') {
    return { ok: false, error: 'source=capture needs a session.' };
  }
  const suite = search.get('suite');
  const schema = search.get('schema');
  if (source !== 'suite') {
    if (suite !== null || schema !== null) return { ok: false, error: 'suite and schema name a Test bench suite (source=suite).' };
  } else {
    if (!/^[0-9a-f-]{36}$/i.test(suite ?? '')) return { ok: false, error: 'source=suite needs a suite id.' };
    query.set('suite', suite as string);
    if (schema !== null) {
      if (!schema.trim() || schema.length > MAX_FILTER_CHARS) return { ok: false, error: 'schema is empty or too long.' };
      query.set('schema', schema.trim());
    }
  }
  return { ok: true, query: query.toString() };
}

/** A save, checked. */
export interface SaveRequest {
  cases: Record<string, unknown>[];
  message: string | null;
  ifMatch: string | null;
  /** Set the contract's reading to consumer before saving. */
  consumerReading: boolean;
}

/**
 * Read the body of the explicit save.
 *
 * @param raw - The parsed JSON: `{ cases, message?, ifMatch?, mode? }`.
 * @returns The request, or the first reason it is refused.
 */
export function pickSaveRequest(raw: unknown): { ok: true; request: SaveRequest } | { ok: false; error: string } {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return { ok: false, error: 'The request must be a JSON object.' };
  const doc = raw as Record<string, unknown>;
  const extra = Object.keys(doc).find((key) => !['cases', 'message', 'ifMatch', 'mode'].includes(key));
  if (extra) return { ok: false, error: `${extra} is not a field of this request.` };
  const cases = doc.cases;
  if (!Array.isArray(cases) || cases.length === 0) return { ok: false, error: 'Send at least one case.' };
  if (cases.length > MAX_SAVED_CASES) return { ok: false, error: `A contract holds at most ${MAX_SAVED_CASES} cases.` };
  if (!cases.every((item) => item && typeof item === 'object' && !Array.isArray(item))) {
    return { ok: false, error: 'Every case must be an object.' };
  }
  if (doc.message !== undefined && doc.message !== null && (typeof doc.message !== 'string' || doc.message.length > 1000)) {
    return { ok: false, error: 'message must be text of at most 1,000 characters.' };
  }
  if (doc.ifMatch !== undefined && doc.ifMatch !== null && (typeof doc.ifMatch !== 'string' || !/^[0-9a-f]{64}$/.test(doc.ifMatch))) {
    return { ok: false, error: 'ifMatch must be a revision hash.' };
  }
  if (doc.mode !== undefined && doc.mode !== 'consumer') return { ok: false, error: 'mode can only be "consumer".' };
  return {
    ok: true,
    request: {
      cases: cases as Record<string, unknown>[],
      message: typeof doc.message === 'string' && doc.message.trim() ? doc.message.trim() : null,
      ifMatch: typeof doc.ifMatch === 'string' ? doc.ifMatch : null,
      consumerReading: doc.mode === 'consumer',
    },
  };
}

/**
 * REST's refusal as the dialog reads it.
 *
 * @param status - REST's status.
 * @param body - REST's body (`detail` is a message or `{ code, message, … }`).
 * @returns `{ success: false, error, code?, pointer? }` with the status.
 */
export function refusal(status: number, body: unknown): ProxyAnswer {
  const detail = (body as { detail?: unknown } | null)?.detail;
  const doc = detail && typeof detail === 'object' && !Array.isArray(detail) ? (detail as Record<string, unknown>) : {};
  const message =
    typeof detail === 'string'
      ? detail
      : typeof doc.message === 'string'
        ? doc.message
        : `The request was refused (${status}).`;
  return {
    status: status >= 400 ? status : 502,
    body: {
      success: false,
      error: message,
      ...(typeof doc.code === 'string' ? { code: doc.code } : {}),
      // A contract file's refusal names the JSON Pointer of the problem in the file (SCT-3.5).
      ...(typeof doc.pointer === 'string' && doc.pointer ? { pointer: doc.pointer } : {}),
    },
  };
}

/**
 * Save cases to a contract: the reading first when asked, then the cases under `If-Match`.
 *
 * @param call - The REST call as the signed-in user.
 * @param slug - The contract's handle.
 * @param request - The checked request.
 * @returns REST's answer of the case write (`{ contract, cases, advice, revision_created }`), or
 *   its refusal. A stale `ifMatch` is REST's `412`.
 */
export async function saveCases(call: RestCall, slug: string, request: SaveRequest): Promise<ProxyAnswer> {
  if (request.consumerReading) {
    // Settings do not change the cases' revision, so the hash of the review still guards the save.
    const changed = await call('PATCH', contractPath(slug), { mode: 'consumer' });
    if (!changed) return { status: 503, body: { success: false, error: CONTRACTS_UNAVAILABLE } };
    if (changed.status >= 400) return refusal(changed.status, changed.body);
  }
  const answer = await call(
    'POST',
    contractPath(slug, '/cases'),
    { cases: request.cases, ...(request.message ? { message: request.message } : {}) },
    request.ifMatch ? { 'If-Match': `"${request.ifMatch}"` } : undefined,
  );
  if (!answer) return { status: 503, body: { success: false, error: CONTRACTS_UNAVAILABLE } };
  if (answer.status >= 400) return refusal(answer.status, answer.body);
  return { status: 200, body: { success: true, ...(answer.body as Record<string, unknown>) } };
}
