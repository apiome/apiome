/**
 * **Create cases from what you already have** — SCT-3.6 (#7390): the model behind the review dialog.
 *
 * A contract's first cases rarely need writing by hand: the spec has examples, a browser recorded a
 * HAR, a consumer called the hosted mock, or someone just ran a Try-it call. The dialog asks REST
 * (`POST …/contracts/{slug}/cases/from`) for **candidate cases** from one of those sources, shows
 * each with its operation (or, for a Test bench suite's payload, its schema) and verdict, and saves only the ones a person keeps.
 *
 * This module is the pure half: the sources, the review's shape, the wording of its summary, which
 * candidates start ticked, and the two requests (the review, and the explicit save). Nothing is
 * saved by asking for a review.
 */

import { caseSchema } from './contracts-schema-case';

/** Where candidate cases come from. */
export type SeedSource = 'examples' | 'har' | 'capture' | 'suite' | 'tryit';

/** A verdict of the check engine. */
export type SeedVerdict = 'passed' | 'failed' | 'unchecked';

/** One source the dialog offers. */
export interface SeedSourceOption {
  id: SeedSource;
  /** The tab's label. */
  label: string;
  /** One sentence under the tabs. */
  hint: string;
}

/** The sources, in the order the dialog lists them. */
export const SEED_SOURCES: readonly SeedSourceOption[] = [
  {
    id: 'examples',
    label: 'Spec examples',
    hint: 'One case per operation and example of the bound version. They pass today and fail when a later version stops accepting them.',
  },
  {
    id: 'har',
    label: 'HAR file',
    hint: 'A recording from browser devtools or a proxy, up to 64 MB. Repeated calls of one operation and status become one case.',
  },
  {
    id: 'capture',
    label: 'Mock capture',
    hint: 'The calls one consumer made to the hosted mock, with the mock’s answers.',
  },
  {
    id: 'suite',
    label: 'Test bench suite',
    hint: 'The payloads of a saved suite, as schema cases with the same names and expectations. The suite is copied, not changed.',
  },
  {
    id: 'tryit',
    label: 'Try-it call',
    hint: 'The request and response of the call you just made.',
  },
];

/** The largest HAR file the dialog sends (REST's own limit is 64 MiB). */
export const MAX_HAR_BYTES = 64 * 1024 * 1024;

/** The operation a candidate resolved to. */
export interface SeedOperation {
  operationId: string | null;
  method: string;
  path: string;
  pointer: string;
}

/** One finding of a candidate's check. */
export interface SeedFinding {
  code: string;
  message: string;
  severity?: string;
}

/** One candidate case, redacted and checked. */
export interface SeedCandidate {
  index: number;
  /** The redacted exchange with its name, or `{ kind: 'schema', payload }`: what the save sends. */
  case: Record<string, unknown>;
  redactions: string[];
  verdict: SeedVerdict;
  operation: SeedOperation | null;
  check: { findings?: SeedFinding[]; resolution?: { reason?: string; outcome?: string }; unchecked?: { reason?: string }[] };
  /** How many calls of the source it stands for. */
  calls: number;
  /** The contract already holds this exact exchange. */
  in_contract: boolean;
  origin: { kind: string; synthesized?: string[]; restored?: string[]; fields_removed?: number; synthetic?: boolean } & Record<string, unknown>;
}

/** Something the source held that is not a candidate. */
export interface SeedSkipped {
  reason: string;
  count: number;
  message: string;
}

/** The review REST answers. */
export interface SeedReview {
  format: string;
  source: SeedSource;
  reference: string | null;
  version: { revision_id?: string | null; version_label?: string | null } | null;
  /** The contract's `ETag`, sent back as `If-Match` with the save. */
  revision_hash: string | null;
  reading: { mode: 'provider' | 'consumer'; contract_mode: 'provider' | 'consumer'; from_field_usage: boolean };
  summary: {
    read: number;
    candidates: number;
    by_verdict: Partial<Record<SeedVerdict, number>>;
    trimmed: number;
    skipped: SeedSkipped[];
  };
  candidates: SeedCandidate[];
  notes: string[];
}

/** A capture session the dialog can pick. */
export interface CaptureSessionOption {
  id: string;
  /** `orders-ui@3.4.0 · 1.0.0 · 42 calls`. */
  label: string;
}

/** A Test bench suite the dialog can pick. */
export interface SuiteOption {
  id: string;
  /** `Pets · project/petstore/Pet · 6 payloads`. */
  label: string;
}

/** What a review is asked with. */
export interface SeedRequest {
  source: SeedSource;
  /** `har`: URL, method and status filters, as typed (comma or space separated). */
  urls?: string;
  methods?: string;
  statuses?: string;
  /** `capture`: the session's id. */
  session?: string;
  /** `suite`: the suite's id, and the schema to check against when the suite names none. */
  suite?: string;
  schema?: string;
  /** `har`: the file. `tryit`: the exchange JSON. */
  body?: Blob | string;
}

const NUMBER = new Intl.NumberFormat('en-US');

/**
 * A count with its noun: `1 case`, `4,812 entries`.
 *
 * @param count - How many.
 * @param one - The singular noun.
 * @param many - The plural noun (default: `one` + `s`).
 * @returns The phrase.
 */
export function counted(count: number, one: string, many = `${one}s`): string {
  return `${NUMBER.format(count)} ${count === 1 ? one : many}`;
}

/**
 * Split a typed filter into its values.
 *
 * @param text - Values separated by commas or white space (`GET, post` · `2xx 404`).
 * @returns The values, trimmed, without empties or repeats.
 */
export function filterValues(text: string | undefined): string[] {
  const seen = new Set<string>();
  for (const part of (text ?? '').split(/[\s,]+/)) {
    if (part) seen.add(part);
  }
  return [...seen];
}

/**
 * Why a status filter cannot be sent, if it cannot.
 *
 * @param text - The typed filter.
 * @returns A sentence, or `null` when every value is a status (`201`) or a class (`2xx`).
 */
export function statusFilterProblem(text: string | undefined): string | null {
  const bad = filterValues(text).find((value) => !/^(?:[1-5]\d\d|[1-5]xx)$/i.test(value));
  return bad ? `"${bad}" is not a status. Use a code such as 200 or a class such as 2xx.` : null;
}

/**
 * The query of a review request.
 *
 * @param request - The source and its options.
 * @returns `source`, then `url` / `method` / `status` (HAR) `session` (capture) or `suite` / `schema`
 *   (Test bench suite).
 */
export function reviewQuery(request: SeedRequest): URLSearchParams {
  const query = new URLSearchParams({ source: request.source });
  if (request.source === 'har') {
    for (const value of filterValues(request.urls)) query.append('url', value);
    for (const value of filterValues(request.methods)) query.append('method', value.toUpperCase());
    for (const value of filterValues(request.statuses)) query.append('status', value.toLowerCase());
  }
  if (request.source === 'capture' && request.session) query.set('session', request.session);
  if (request.source === 'suite') {
    if (request.suite) query.set('suite', request.suite);
    if (request.schema?.trim()) query.set('schema', request.schema.trim());
  }
  return query;
}

/**
 * Why a review cannot be asked for yet, if it cannot.
 *
 * @param request - The source and its options.
 * @returns What is missing, or `null` when the request can be sent.
 */
export function requestBlocker(request: SeedRequest): string | null {
  if (request.source === 'har') {
    if (!request.body) return 'Choose a HAR file';
    if (typeof request.body !== 'string' && request.body.size > MAX_HAR_BYTES) return 'The file is over 64 MB';
    return statusFilterProblem(request.statuses);
  }
  if (request.source === 'capture' && !request.session) return 'Choose a capture session';
  if (request.source === 'suite' && !request.suite) return 'Choose a suite';
  if (request.source === 'tryit' && !request.body) return 'There is no call to read';
  return null;
}

/** What the source's items are called in the summary. */
const READ_NOUN: Record<SeedSource, [string, string]> = {
  examples: ['example', 'examples'],
  har: ['HAR entry', 'HAR entries'],
  capture: ['captured call', 'captured calls'],
  suite: ['payload', 'payloads'],
  tryit: ['call', 'calls'],
};

/**
 * The review in one sentence.
 *
 * @param review - The review.
 * @returns `4 candidate cases from 9 HAR entries · 4 passed`.
 */
export function reviewHeadline(review: SeedReview): string {
  const [one, many] = READ_NOUN[review.source];
  const verdicts = (['passed', 'failed', 'unchecked'] as const)
    .filter((verdict) => review.summary.by_verdict[verdict])
    .map((verdict) => `${NUMBER.format(review.summary.by_verdict[verdict] ?? 0)} ${verdict}`);
  const head = `${counted(review.summary.candidates, 'candidate case')} from ${counted(review.summary.read, one, many)}`;
  return verdicts.length ? `${head} · ${verdicts.join(', ')}` : head;
}

/**
 * The candidates ticked when a review arrives: the ones that pass and the contract does not hold.
 *
 * A failed or unchecked candidate is shown, never pre-ticked: a contract seeded from it would fail
 * its first run.
 *
 * @param review - The review.
 * @returns The ticked candidates' `index` values.
 */
export function defaultSelection(review: SeedReview): number[] {
  return review.candidates
    .filter((candidate) => candidate.verdict === 'passed' && !candidate.in_contract)
    .map((candidate) => candidate.index);
}

/**
 * A candidate's name. A schema case keeps it in its payload document.
 *
 * @param candidate - The candidate.
 * @returns The name.
 */
export function candidateName(candidate: SeedCandidate): string {
  const payload = candidate.case.payload as { name?: unknown } | undefined;
  return String(candidate.case.name ?? payload?.name ?? `Case ${candidate.index + 1}`);
}

/**
 * The schema a candidate's payload is checked against.
 *
 * @param candidate - The candidate.
 * @returns Its name or pointer, or `null` for a candidate that is not a schema case.
 */
export function candidateSchema(candidate: SeedCandidate): string | null {
  return caseSchema(candidate.case as { kind: string; payload?: Record<string, unknown> | null });
}

/**
 * Why a candidate did not pass, in one line.
 *
 * @param candidate - The candidate.
 * @returns The first finding's message (and how many more), the reason it is unchecked, or `null`
 *   for one that passed.
 */
export function candidateProblem(candidate: SeedCandidate): string | null {
  if (candidate.verdict === 'passed') return null;
  const findings = candidate.check.findings ?? [];
  if (findings.length) {
    const more = findings.length > 1 ? ` (+${findings.length - 1} more)` : '';
    return `${findings[0].message}${more}`;
  }
  return candidate.check.unchecked?.[0]?.reason ?? candidate.check.resolution?.reason ?? null;
}

/**
 * What was done to a candidate before it was shown.
 *
 * @param candidate - The candidate.
 * @returns Short notes: calls collapsed, values redacted, fields trimmed, parts built from the schema.
 */
export function candidateNotes(candidate: SeedCandidate): string[] {
  const notes: string[] = [];
  const payload = candidate.case.payload as { expect?: unknown } | undefined;
  if (payload?.expect === 'invalid') notes.push('must be rejected');
  if (candidate.origin.synthetic) notes.push('generated');
  if (candidate.calls > 1) notes.push(`${NUMBER.format(candidate.calls)} calls`);
  if (candidate.redactions.length) notes.push(`${counted(candidate.redactions.length, 'value')} redacted`);
  if (candidate.origin.fields_removed) notes.push(`${counted(candidate.origin.fields_removed, 'field')} not read, removed`);
  const built = (candidate.origin.synthesized ?? []).filter((part) => part !== 'a placeholder credential');
  if (built.length) notes.push(`built from the schema: ${built.join(', ')}`);
  if (candidate.in_contract) notes.push('already in this contract');
  return notes;
}

/**
 * Why the ticked candidates cannot be saved, if they cannot.
 *
 * @param picked - How many candidates are ticked.
 * @param busy - A request is running.
 * @returns The reason, or `undefined` when **Add cases** can be pressed.
 */
export function saveBlocker(picked: number, busy: boolean): string | undefined {
  if (busy) return 'Wait for the request to finish';
  if (picked === 0) return 'Tick at least one case';
  return undefined;
}

/** What a try-it panel sent and received. */
export interface TryItCall {
  name?: string;
  method: string;
  /** An absolute URL, or a path starting with `/` (its query included). */
  url: string;
  requestHeaders?: Record<string, string>;
  requestBody?: string | null;
  status: number;
  responseHeaders?: Record<string, string>;
  responseBody?: string | null;
}

/**
 * A Try-it or mock try-out call as exchange JSON: the body of a `tryit` review, and what **Check
 * against the spec** hands to the Check page.
 *
 * @param call - What the try-it panel sent and received.
 * @returns One `apiome.contract.exchange/v1` exchange as text.
 */
export function tryItExchange(call: TryItCall): string {
  const target = () => {
    if (!call.url.startsWith('/')) return { url: call.url };
    const mark = call.url.indexOf('?');
    if (mark < 0) return { path: call.url };
    const query = [...new URLSearchParams(call.url.slice(mark + 1))].map(([name, value]) => ({ name, value }));
    return { path: call.url.slice(0, mark), ...(query.length ? { query } : {}) };
  };
  const pairs = (headers?: Record<string, string>) =>
    Object.entries(headers ?? {}).map(([name, value]) => ({ name, value }));
  const contentType = (headers?: Record<string, string>) =>
    Object.entries(headers ?? {}).find(([name]) => name.toLowerCase() === 'content-type')?.[1];
  const body = (text: string | null | undefined, type: string | undefined) => {
    if (text === null || text === undefined || text === '') return undefined;
    if (type && /json/i.test(type)) {
      try {
        return { contentType: type, json: JSON.parse(text) as unknown };
      } catch {
        // Declared JSON that does not parse is kept as text, so the check can say so.
      }
    }
    return { ...(type ? { contentType: type } : {}), text };
  };
  const requestBody = body(call.requestBody, contentType(call.requestHeaders));
  const responseBody = body(call.responseBody, contentType(call.responseHeaders));
  return JSON.stringify({
    ...(call.name ? { name: call.name } : {}),
    request: {
      method: call.method.toUpperCase(),
      ...target(),
      headers: pairs(call.requestHeaders),
      ...(requestBody ? { body: requestBody } : {}),
    },
    response: {
      status: call.status,
      headers: pairs(call.responseHeaders),
      ...(responseBody ? { body: responseBody } : {}),
    },
  });
}

/**
 * The message of a refused request.
 *
 * @param body - The parsed answer.
 * @param fallback - What to say when it carries no message.
 * @returns The message.
 */
function refusal(body: unknown, fallback: string): string {
  const error = (body as { error?: unknown } | null)?.error;
  return typeof error === 'string' && error ? error : fallback;
}

/**
 * Ask for a review. Nothing is saved.
 *
 * @param slug - The contract's handle.
 * @param request - The source and its options.
 * @returns The review.
 * @throws Error with REST's message when the request is refused.
 */
export async function requestReview(slug: string, request: SeedRequest): Promise<SeedReview> {
  const response = await fetch(`/api/contracts/${encodeURIComponent(slug)}/cases/from?${reviewQuery(request)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    ...(request.body ? { body: request.body } : {}),
  });
  const body = (await response.json().catch(() => null)) as unknown;
  if (!response.ok) throw new Error(refusal(body, `The cases could not be read (${response.status}).`));
  return body as SeedReview;
}

/** What a save answers. */
export interface SeedSaved {
  /** How many cases were added. */
  added: number;
  /** The contract's reading was switched to consumer. */
  modeChanged: boolean;
}

/**
 * Save the ticked candidates as cases of the contract — the explicit second step.
 *
 * @param slug - The contract's handle.
 * @param review - The review the candidates came from (its `revision_hash` guards the save).
 * @param picked - The ticked candidates' `index` values.
 * @param options.consumerReading - Also set the contract's reading to consumer.
 * @returns How many cases were added.
 * @throws Error with REST's message when the save is refused (for example, someone else changed
 *   the cases since the review).
 */
export async function saveCandidates(
  slug: string,
  review: SeedReview,
  picked: readonly number[],
  options: { consumerReading?: boolean } = {},
): Promise<SeedSaved> {
  const wanted = new Set(picked);
  const cases = review.candidates.filter((candidate) => wanted.has(candidate.index)).map((candidate) => candidate.case);
  const response = await fetch(`/api/contracts/${encodeURIComponent(slug)}/cases`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      cases,
      message: `Add ${counted(cases.length, 'case')} from ${SEED_SOURCES.find((option) => option.id === review.source)?.label.toLowerCase()}`,
      ifMatch: review.revision_hash,
      ...(options.consumerReading ? { mode: 'consumer' } : {}),
    }),
  });
  const body = (await response.json().catch(() => null)) as { cases?: unknown[] } | null;
  if (!response.ok) throw new Error(refusal(body, `The cases could not be saved (${response.status}).`));
  return { added: body?.cases?.length ?? cases.length, modeChanged: Boolean(options.consumerReading) };
}

/**
 * The capture sessions of the contract's project.
 *
 * @param project - The project's handle.
 * @returns The sessions, newest activity first.
 * @throws Error with REST's message when they cannot be listed.
 */
export async function listCaptureSessions(project: string): Promise<CaptureSessionOption[]> {
  const response = await fetch(`/api/contracts/capture-sessions?project=${encodeURIComponent(project)}`);
  const body = (await response.json().catch(() => null)) as { sessions?: CaptureSessionOption[] } | null;
  if (!response.ok) throw new Error(refusal(body, `The capture sessions could not be listed (${response.status}).`));
  return body?.sessions ?? [];
}

/**
 * The workspace's Test bench suites, the contract's project first.
 *
 * Suites on a Catalog item or another project are listed too: a review of one says why its payloads
 * cannot be brought.
 *
 * @param project - The project's handle.
 * @returns The suites.
 * @throws Error with REST's message when they cannot be listed.
 */
export async function listSuites(project: string): Promise<SuiteOption[]> {
  const response = await fetch('/api/schemas/suites');
  const body = (await response.json().catch(() => null)) as { items?: unknown } | null;
  if (!response.ok) throw new Error(refusal(body, `The suites could not be listed (${response.status}).`));
  const suites = (Array.isArray(body?.items) ? body.items : []) as { id: string; name: string; ref: string; payload_count: number }[];
  const mine = (ref: string) => ref === `project/${project}` || ref.startsWith(`project/${project}/`);
  return [...suites]
    .sort((a, b) => Number(mine(b.ref)) - Number(mine(a.ref)))
    .map((suite) => ({ id: suite.id, label: `${suite.name} · ${suite.ref} · ${counted(suite.payload_count, 'payload')}` }));
}

/**
 * The schemas a contract of a project can name, to suggest them.
 *
 * @param project - The project's handle.
 * @param version - The version's label, or `latest`.
 * @returns The component schemas' names; none when they cannot be read (a name can still be typed).
 */
export async function listSchemas(project: string, version: string): Promise<string[]> {
  try {
    const response = await fetch(`/api/schemas/targets?ref=${encodeURIComponent(`project/${project}/${version}`)}`);
    const body = (await response.json()) as { component_schemas?: { name: string }[] };
    return response.ok ? (body.component_schemas ?? []).map((item) => item.name) : [];
  } catch {
    return [];
  }
}
