/**
 * **Generate a pact from a mock** — the model of `/ade/dashboard/pacts/from-mock` (PFX-9.3, #7321).
 *
 * A consumer runs against a hosted mock with `X-Mock-Capture: <consumer>@<version>` (PFX-9.1); the
 * calls land in a capture session; `POST …/pact-broker/pacts/generate` (PFX-9.2) turns the session
 * into a Pact v4 document and a report of how it was derived. This module holds everything the page
 * and its `/api/pact/from-mock/*` proxies decide without a component or a network call:
 *
 * * the capture tag, its rules (the REST rules, so a tag the mock would refuse is caught here) and
 *   the set-up snippet;
 * * checking the proxies' queries and bodies — an unknown field is refused by name, never dropped;
 * * reading the answers (versions with their mock state, sessions, the generation report);
 * * the captured-calls rows with the reason on every row;
 * * the strictness presets over the two axes (values, response fields);
 * * the page's one status line for each state the mockup's **Notes → States** lists;
 * * the changes since the previous pact, and **The same, from anywhere**.
 *
 * Nothing here throws on an answer it cannot read: a reader returns `null` and the page says so.
 */

import { tenantPath, type PactAction } from './pact-commands';

/** The page. */
export const FROM_MOCK_ROUTE = '/ade/dashboard/pacts/from-mock';

/** REST paths below `/v1/tenants/{slug}`. */
export const CAPTURE_SESSIONS_PROXY_PATH = 'pact-captures/sessions';
export const CAPTURE_LINKS_PROXY_PATH = 'pact-captures/links';
export const GENERATE_PROXY_PATH = 'pact-broker/pacts/generate';

/** The request header that tags a call for a consumer and version. */
export const CAPTURE_HEADER = 'X-Mock-Capture';

/** How often the page asks for the session while it records. */
export const POLL_MS = 5000;

/** The longest consumer name or version the mock records (REST `MAX_NAME_CHARS`). */
export const MAX_NAME_CHARS = 200;

/** The most overrides and left-out interactions one generation takes (REST's bounds). */
export const MAX_OVERRIDES = 200;
export const MAX_LEAVE_OUT = 500;

/** REST's code for a session that is unknown, expired or another workspace's. */
export const CODE_SESSION_NOT_FOUND = 'capture-session-not-found';

/** REST's code when no single pacticipant is bound to the mocked project. */
export const CODE_PROVIDER_UNKNOWN = 'pact-generate-provider-unknown';

/** Whether a value is a plain JSON object. */
function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** A string field, or `''`. */
function text(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

/** A non-negative whole number field, or `0`. */
function count(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? Math.floor(value) : 0;
}

// --- the capture tag -------------------------------------------------------------------------------

/**
 * Why a consumer name or version cannot be recorded, as the mock itself would refuse it.
 *
 * @param value - What was typed.
 * @param label - `consumer` or `consumer version`, named in the sentence.
 * @returns The reason, or `null` when it can.
 */
export function nameProblem(value: string, label: string): string | null {
  if (!value.trim()) return `Give the ${label}.`;
  if (value !== value.trim()) return `The ${label} has a space at its start or end.`;
  if (value.length > MAX_NAME_CHARS)
    return `The ${label} is longer than ${MAX_NAME_CHARS} characters.`;
  if (/[\x00-\x1f\x7f]/.test(value)) return `The ${label} contains a control character.`;
  return null;
}

/**
 * The `X-Mock-Capture` value for a consumer and version. The mock splits on the last `@`, so a
 * scoped name (`@acme/web`) keeps its own.
 *
 * @param consumer - The consumer's name, as its pacts name it.
 * @param version - The consumer version.
 * @returns E.g. `Orders UI@3.4.0`.
 */
export function captureTag(consumer: string, version: string): string {
  return `${consumer}@${version}`;
}

/**
 * The lines a consumer needs to be recorded: where the mock is, and the headers to send. A tag without
 * an API key is not recorded (RMK-6, #7730), unless the address is on the workspace's allow-list.
 *
 * @param mockBaseUrl - The mock's base URL.
 * @param consumer - The consumer's name.
 * @param version - The consumer version.
 * @returns Three lines, the tag with its explanation as a comment.
 */
export function setupSnippet(mockBaseUrl: string, consumer: string, version: string): string {
  return [
    `API_BASE_URL=${mockBaseUrl}`,
    `${CAPTURE_HEADER}: ${captureTag(consumer, version)}     # on every request, or once in your HTTP client`,
    'X-Api-Key: <an API key of this workspace>',
  ].join('\n');
}

// --- mocks -----------------------------------------------------------------------------------------

/** One version of a project, with what the page needs to know about its hosted mock. */
export interface MockVersion {
  /** The version record's id (the mock toggle's address). */
  id: string;
  /** The version label, e.g. `2.7.0` — what the mock URL and a capture session carry. */
  label: string;
  /** Whether the hosted mock is switched on. */
  mockEnabled: boolean;
  /** Where the mock answers, or `null` while it is off. */
  mockBaseUrl: string | null;
  /** A draft version's mock is private: every call needs a workspace API key. */
  mockPrivate: boolean;
}

/**
 * Read the versions of a project from `/api/versions?projectId=…`.
 *
 * @param body - The proxy's answer.
 * @returns The versions, in the order given, or `null` when the answer is not a version list.
 */
export function readMockVersions(body: unknown): MockVersion[] | null {
  if (!isObject(body) || !Array.isArray(body.versions)) return null;
  return body.versions.flatMap((raw) => {
    if (!isObject(raw)) return [];
    const id = text(raw.id);
    const label = text(raw.versionId) || text(raw.version_id);
    if (!id || !label) return [];
    const mockBaseUrl = text(raw.mockBaseUrl) || text(raw.mock_base_url) || null;
    return [
      {
        id,
        label,
        mockEnabled: raw.mockEnabled === true || raw.mock_enabled === true,
        mockBaseUrl,
        mockPrivate: raw.mockPrivate === true || raw.mock_private === true,
      },
    ];
  });
}

/**
 * Whether a version can be recorded against: its mock is on and has an address.
 *
 * @param version - The version, or `null` when none is chosen.
 * @returns `true` when calls can reach it.
 */
export function mockIsOn(
  version: MockVersion | null,
): version is MockVersion & { mockBaseUrl: string } {
  return Boolean(version && version.mockEnabled && version.mockBaseUrl);
}

// --- sessions --------------------------------------------------------------------------------------

/** Calls recorded for one consumer and version against one mock version. */
export interface CaptureSession {
  id: string;
  project: string;
  version: string;
  consumer: string;
  consumerVersion: string;
  callCount: number;
  /** Calls that reached the writer but were not stored. */
  refusedCount: number;
  /** Refused calls by reason: `session-full`, `credential-residual`. */
  refused: Record<string, number>;
  lastCallAt: string | null;
  expiresAt: string | null;
  /**
   * Field-usage reports received (PFX-9.8): operations with at least one report, and report items
   * merged into them. `operations: 0` means *Only what was read* is not available.
   */
  fieldUsage: { operations: number; reports: number };
}

/** A page of sessions and how long captures are kept. */
export interface CaptureSessionList {
  sessions: CaptureSession[];
  retentionDays: number | null;
}

/**
 * Read `GET …/pact-captures/sessions`.
 *
 * @param body - REST's answer.
 * @returns The sessions, or `null` when the answer is not a session list.
 */
export function readSessions(body: unknown): CaptureSessionList | null {
  if (!isObject(body) || !Array.isArray(body.sessions)) return null;
  const sessions = body.sessions.flatMap((raw) => {
    if (!isObject(raw) || !text(raw.id)) return [];
    const refused: Record<string, number> = {};
    if (isObject(raw.refused))
      for (const [reason, n] of Object.entries(raw.refused))
        if (count(n)) refused[reason] = count(n);
    return [
      {
        id: text(raw.id),
        project: text(raw.project),
        version: text(raw.version),
        consumer: text(raw.consumer),
        consumerVersion: text(raw.consumer_version),
        callCount: count(raw.call_count),
        refusedCount: count(raw.refused_count),
        refused,
        lastCallAt: text(raw.last_call_at) || null,
        expiresAt: text(raw.expires_at) || null,
        fieldUsage: {
          operations: isObject(raw.field_usage) ? count(raw.field_usage.operations) : 0,
          reports: isObject(raw.field_usage) ? count(raw.field_usage.reports) : 0,
        },
      },
    ];
  });
  return { sessions, retentionDays: count(body.retention_days) || null };
}

/**
 * The session of one consumer version among those listed for a mock version.
 *
 * @param sessions - Sessions of the mock version and consumer.
 * @param consumerVersion - The consumer version.
 * @returns The session, or `null` when no call was recorded for it (or its calls have expired).
 */
export function findSession(
  sessions: CaptureSession[],
  consumerVersion: string,
): CaptureSession | null {
  return sessions.find((session) => session.consumerVersion === consumerVersion) ?? null;
}

/** What each refusal reason means, for the line under the counter. */
const REFUSAL_WORDS: Record<string, string> = {
  'session-full': 'the session is full (5,000 calls)',
  'credential-residual': 'a credential was still in the call after redaction',
};

/**
 * Calls the mock served but did not store, said in words.
 *
 * @param session - The session.
 * @returns One sentence, or `null` when every call was stored.
 */
export function refusedSentence(session: CaptureSession): string | null {
  if (!session.refusedCount) return null;
  const reasons = Object.entries(session.refused).map(
    ([reason, n]) => `${n} because ${REFUSAL_WORDS[reason] ?? reason}`,
  );
  const noun = session.refusedCount === 1 ? 'call was' : 'calls were';
  return `${session.refusedCount} ${noun} served but not recorded${reasons.length ? `: ${reasons.join(', ')}` : ''}.`;
}

// --- the proxies' input ----------------------------------------------------------------------------

/** A checked input, or the sentence that refuses it. */
export type Checked<T> = { ok: true; value: T } | { ok: false; error: string };

/** The filters the session list accepts. All three are needed: the page lists one mock and consumer. */
export const SESSION_FILTERS = ['project', 'version', 'consumer'] as const;

/**
 * Check the session list's query.
 *
 * @param params - The browser's query string.
 * @returns The REST query, or a 400's sentence naming the parameter.
 */
export function pickSessionsQuery(params: URLSearchParams): Checked<URLSearchParams> {
  const query = new URLSearchParams();
  for (const [key, value] of params.entries()) {
    if (!(SESSION_FILTERS as readonly string[]).includes(key)) {
      return {
        ok: false,
        error: `Unsupported parameter ${key}: this list accepts ${SESSION_FILTERS.join(', ')}.`,
      };
    }
    if (query.has(key))
      return { ok: false, error: `The ${key} parameter is given more than once.` };
    if (!value || value.length > MAX_NAME_CHARS)
      return { ok: false, error: `The ${key} parameter is empty or too long.` };
    query.set(key, value);
  }
  for (const key of SESSION_FILTERS)
    if (!query.has(key)) return { ok: false, error: `The ${key} parameter is required.` };
  return { ok: true, value: query };
}

/**
 * Whether a session id from a route can be sent to REST (a UUID).
 *
 * @param id - The route segment.
 * @returns `true` for a UUID.
 */
export function isSessionId(id: string): boolean {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(id);
}

/** How a field's values are matched. */
export const MATCHING_MODES = ['exact', 'type', 'spec'] as const;
export type Matching = (typeof MATCHING_MODES)[number];

/** Which response fields the pact expects. */
export const FIELD_MODES = ['all', 'read'] as const;
export type FieldMode = (typeof FIELD_MODES)[number];

/** The matchers a per-field override may set (`omit` leaves the field out). */
export const OVERRIDE_MATCHERS = [
  'exact',
  'type',
  'integer',
  'number',
  'decimal',
  'boolean',
  'uuid',
  'datetime',
  'date',
  'regex',
  'omit',
] as const;
export type OverrideMatcher = (typeof OVERRIDE_MATCHERS)[number];

/** What each override matcher is called in the select. */
export const OVERRIDE_LABELS: Record<OverrideMatcher, string> = {
  exact: 'Exactly this value',
  type: 'Any value of the same type',
  integer: 'An integer',
  number: 'A number',
  decimal: 'A decimal',
  boolean: 'A boolean',
  uuid: 'A UUID',
  datetime: 'An ISO-8601 date-time',
  date: 'An ISO-8601 date',
  regex: 'Matches an expression…',
  omit: 'Leave the field out',
};

/** One per-field override of the generated response matching. */
export interface FieldOverride {
  /** The operation: `<METHOD> <spec path>`. */
  interaction: string;
  /** The response body field: `$.id`, `$.items[*].sku`. */
  path: string;
  match: OverrideMatcher;
  /** The expression, for `match: regex`. */
  regex?: string;
}

/**
 * Why an override cannot be added, before anything is sent.
 *
 * @param override - The draft.
 * @param existing - The overrides already listed.
 * @returns The reason, or `null`.
 */
export function overrideProblem(override: FieldOverride, existing: FieldOverride[]): string | null {
  if (!override.interaction) return 'Choose the operation.';
  const path = override.path.trim();
  if (!path) return 'Give the field, e.g. $.id.';
  if (!path.startsWith('$')) return 'A field path starts with $, e.g. $.id or $.lines[*].sku.';
  if (path.length > 500) return 'The field path is longer than 500 characters.';
  if (override.match === 'regex') {
    const regex = override.regex ?? '';
    if (!regex) return 'Give the expression the value must match.';
    if (regex.length > 2000) return 'The expression is longer than 2000 characters.';
    try {
      new RegExp(regex);
    } catch {
      return 'The expression does not compile.';
    }
  }
  if (existing.some((other) => other.interaction === override.interaction && other.path === path)) {
    return 'That field already has an override: remove it first.';
  }
  if (existing.length >= MAX_OVERRIDES) return `A pact takes at most ${MAX_OVERRIDES} overrides.`;
  return null;
}

/** The mock version and the pact's consumer, for a source other than a session (PFX-9.5). */
export interface MockAndConsumerBody {
  project: string;
  version: string;
  consumer: string;
  consumer_version: string;
}

/** Past traffic: the capture history of one mock version for one consumer (PFX-9.5, #7323). */
export interface TrafficBody extends MockAndConsumerBody {
  /** ISO-8601 with a time zone. */
  since?: string;
  until?: string;
  /** An API key id, or `none` for calls made without one. */
  caller?: string;
}

/** Operations × mock scenarios, with no traffic (PFX-9.5, #7323). */
export interface ScenariosBody extends MockAndConsumerBody {
  pairs: Array<{ operation: string; scenario: string }>;
}

/** The body of the generate proxy, as REST reads it: exactly one of `session`, `traffic`, `scenarios`. */
export interface GenerateBody {
  session?: string;
  traffic?: TrafficBody;
  scenarios?: ScenariosBody;
  provider?: string;
  matching: Matching;
  fields: FieldMode;
  overrides: Array<{ interaction: string; path: string; match: OverrideMatcher; regex?: string }>;
  leave_out: string[];
}

/** The fields the generate proxy accepts. */
export const GENERATE_FIELDS = [
  'session',
  'traffic',
  'scenarios',
  'provider',
  'matching',
  'fields',
  'overrides',
  'leave_out',
] as const;

/** The most operation × scenario pairs one generation takes (REST's `MAX_PAIRS`). */
export const MAX_PAIRS = 500;

/** The `caller` of calls made without an API key. */
export const CALLER_NONE = 'none';

/** An ISO-8601 instant with a time zone, as REST requires for a window. */
export function isZonedInstant(value: unknown): value is string {
  return (
    typeof value === 'string' &&
    value.length <= 40 &&
    /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$/.test(value) &&
    !Number.isNaN(Date.parse(value))
  );
}

/**
 * Check the mock version and consumer of a `traffic` or `scenarios` source.
 *
 * @param raw - The source object.
 * @param where - Its field name, for the sentence.
 * @param extra - The other fields the source takes.
 * @returns The four names, or the sentence that refuses them.
 */
function pickMockAndConsumer(
  raw: unknown,
  where: string,
  extra: readonly string[],
): Checked<MockAndConsumerBody> {
  if (!isObject(raw)) return { ok: false, error: `${where} must be an object.` };
  const allowed = ['project', 'version', 'consumer', 'consumer_version', ...extra];
  const unknown = Object.keys(raw).find((key) => !allowed.includes(key));
  if (unknown) return { ok: false, error: `Unsupported field ${where}.${unknown}.` };
  for (const key of ['project', 'version'] as const) {
    const value = raw[key];
    if (typeof value !== 'string' || !value || value.length > MAX_NAME_CHARS)
      return { ok: false, error: `${where}.${key} must be a name of at most ${MAX_NAME_CHARS} characters.` };
  }
  for (const [key, label] of [
    ['consumer', 'consumer'],
    ['consumer_version', 'consumer version'],
  ] as const) {
    const problem = nameProblem(text(raw[key]), label);
    if (problem) return { ok: false, error: `${where}.${key}: ${problem}` };
  }
  return {
    ok: true,
    value: {
      project: text(raw.project),
      version: text(raw.version),
      consumer: text(raw.consumer),
      consumer_version: text(raw.consumer_version),
    },
  };
}

/**
 * Check a `traffic` source.
 *
 * @param raw - The source object.
 * @returns The source, or the sentence that refuses it.
 */
function pickTraffic(raw: unknown): Checked<TrafficBody> {
  const base = pickMockAndConsumer(raw, 'traffic', ['since', 'until', 'caller']);
  if (!base.ok) return base;
  const source = raw as Record<string, unknown>;
  const body: TrafficBody = { ...base.value };
  for (const key of ['since', 'until'] as const) {
    if (source[key] === undefined) continue;
    if (!isZonedInstant(source[key]))
      return {
        ok: false,
        error: `traffic.${key} must be an ISO-8601 instant with a time zone, e.g. 2026-11-28T09:00:00Z.`,
      };
    body[key] = source[key] as string;
  }
  if (body.since && body.until && Date.parse(body.since) >= Date.parse(body.until))
    return { ok: false, error: 'traffic.since must be before traffic.until.' };
  if (source.caller !== undefined) {
    if (
      typeof source.caller !== 'string' ||
      (source.caller !== CALLER_NONE && !isSessionId(source.caller))
    )
      return { ok: false, error: `traffic.caller must be an API key id or ${CALLER_NONE}.` };
    body.caller = source.caller;
  }
  return { ok: true, value: body };
}

/**
 * Check a `scenarios` source.
 *
 * @param raw - The source object.
 * @returns The source, or the sentence that refuses it.
 */
function pickScenarios(raw: unknown): Checked<ScenariosBody> {
  const base = pickMockAndConsumer(raw, 'scenarios', ['pairs']);
  if (!base.ok) return base;
  const pairs = (raw as Record<string, unknown>).pairs;
  if (!Array.isArray(pairs) || !pairs.length || pairs.length > MAX_PAIRS)
    return { ok: false, error: `scenarios.pairs must list 1 to ${MAX_PAIRS} pairs.` };
  const picked: ScenariosBody['pairs'] = [];
  for (const [index, pair] of pairs.entries()) {
    const where = `scenarios.pairs[${index}]`;
    if (!isObject(pair)) return { ok: false, error: `${where} must be an object.` };
    const extra = Object.keys(pair).find((key) => key !== 'operation' && key !== 'scenario');
    if (extra) return { ok: false, error: `Unsupported field ${where}.${extra}.` };
    if (typeof pair.operation !== 'string' || pair.operation.length < 3 || pair.operation.length > 500)
      return { ok: false, error: `${where}.operation must be an operation, e.g. GET /invoices/{id}.` };
    if (typeof pair.scenario !== 'string' || !pair.scenario || pair.scenario.length > MAX_NAME_CHARS)
      return { ok: false, error: `${where}.scenario must be a scenario name.` };
    picked.push({ operation: pair.operation, scenario: pair.scenario });
  }
  return { ok: true, value: { ...base.value, pairs: picked } };
}

/**
 * Check the generate proxy's body. `fields: read` is passed on: REST refuses it with the reason
 * (no field-usage reports yet), and the page shows that reason rather than a second copy of it.
 *
 * @param raw - The parsed request body.
 * @returns The body to forward, or a 400's sentence naming the field.
 */
export function pickGenerateBody(raw: unknown): Checked<GenerateBody> {
  if (!isObject(raw)) return { ok: false, error: 'The request body must be a JSON object.' };
  for (const key of Object.keys(raw)) {
    if (!(GENERATE_FIELDS as readonly string[]).includes(key)) {
      return {
        ok: false,
        error: `Unsupported field ${key}: a generation takes ${GENERATE_FIELDS.join(', ')}.`,
      };
    }
  }
  const sources = (['session', 'traffic', 'scenarios'] as const).filter(
    (key) => raw[key] !== undefined,
  );
  if (sources.length !== 1)
    return { ok: false, error: 'Give exactly one of session, traffic or scenarios.' };
  const body: GenerateBody = {
    matching: 'type',
    fields: 'all',
    overrides: [],
    leave_out: [],
  };
  if (sources[0] === 'session') {
    if (typeof raw.session !== 'string' || !isSessionId(raw.session))
      return { ok: false, error: 'session must be a capture session id.' };
    body.session = raw.session;
  } else if (sources[0] === 'traffic') {
    const traffic = pickTraffic(raw.traffic);
    if (!traffic.ok) return traffic;
    body.traffic = traffic.value;
  } else {
    const scenarios = pickScenarios(raw.scenarios);
    if (!scenarios.ok) return scenarios;
    body.scenarios = scenarios.value;
  }
  if (raw.provider !== undefined) {
    if (
      typeof raw.provider !== 'string' ||
      !raw.provider.trim() ||
      raw.provider.length > MAX_NAME_CHARS
    ) {
      return {
        ok: false,
        error: `provider must be a name of at most ${MAX_NAME_CHARS} characters.`,
      };
    }
    body.provider = raw.provider.trim();
  }
  if (raw.matching !== undefined) {
    if (!(MATCHING_MODES as readonly unknown[]).includes(raw.matching)) {
      return { ok: false, error: `matching must be one of ${MATCHING_MODES.join(', ')}.` };
    }
    body.matching = raw.matching as Matching;
  }
  if (raw.fields !== undefined) {
    if (!(FIELD_MODES as readonly unknown[]).includes(raw.fields))
      return { ok: false, error: `fields must be one of ${FIELD_MODES.join(', ')}.` };
    body.fields = raw.fields as FieldMode;
  }
  if (raw.overrides !== undefined) {
    if (!Array.isArray(raw.overrides) || raw.overrides.length > MAX_OVERRIDES) {
      return { ok: false, error: `overrides must be a list of at most ${MAX_OVERRIDES}.` };
    }
    for (const [index, item] of raw.overrides.entries()) {
      const where = `overrides[${index}]`;
      if (!isObject(item)) return { ok: false, error: `${where} must be an object.` };
      const extra = Object.keys(item).find(
        (key) => !['interaction', 'path', 'match', 'regex'].includes(key),
      );
      if (extra) return { ok: false, error: `Unsupported field ${where}.${extra}.` };
      if (
        typeof item.interaction !== 'string' ||
        item.interaction.length < 3 ||
        item.interaction.length > 500
      ) {
        return {
          ok: false,
          error: `${where}.interaction must be an operation, e.g. POST /invoices.`,
        };
      }
      if (typeof item.path !== 'string' || !item.path || item.path.length > 500)
        return { ok: false, error: `${where}.path must be a field path.` };
      if (!(OVERRIDE_MATCHERS as readonly unknown[]).includes(item.match)) {
        return {
          ok: false,
          error: `${where}.match must be one of ${OVERRIDE_MATCHERS.join(', ')}.`,
        };
      }
      if (
        item.regex !== undefined &&
        (typeof item.regex !== 'string' || item.regex.length > 2000)
      ) {
        return { ok: false, error: `${where}.regex must be text of at most 2000 characters.` };
      }
      body.overrides.push({
        interaction: item.interaction,
        path: item.path,
        match: item.match as OverrideMatcher,
        ...(typeof item.regex === 'string' && item.regex ? { regex: item.regex } : {}),
      });
    }
  }
  if (raw.leave_out !== undefined) {
    const list = raw.leave_out;
    if (
      !Array.isArray(list) ||
      list.length > MAX_LEAVE_OUT ||
      list.some((name) => typeof name !== 'string' || !name || name.length > 1200)
    ) {
      return {
        ok: false,
        error: `leave_out must be a list of at most ${MAX_LEAVE_OUT} interaction names.`,
      };
    }
    body.leave_out = list as string[];
  }
  return { ok: true, value: body };
}

/** The body of the capture-URL proxy, as REST reads it. */
export interface LinkBody {
  project: string;
  version: string;
  consumer: string;
  consumer_version: string;
}

/**
 * Check the capture-URL proxy's body.
 *
 * @param raw - The parsed request body.
 * @returns The body to forward, or a 400's sentence naming the field.
 */
export function pickLinkBody(raw: unknown): Checked<LinkBody> {
  if (!isObject(raw)) return { ok: false, error: 'The request body must be a JSON object.' };
  const fields = ['project', 'version', 'consumer', 'consumer_version'] as const;
  const extra = Object.keys(raw).find((key) => !(fields as readonly string[]).includes(key));
  if (extra)
    return {
      ok: false,
      error: `Unsupported field ${extra}: a capture URL takes ${fields.join(', ')}.`,
    };
  for (const key of fields) {
    const value = raw[key];
    if (typeof value !== 'string' || !value.trim() || value.length > MAX_NAME_CHARS) {
      return { ok: false, error: `${key} must be text of at most ${MAX_NAME_CHARS} characters.` };
    }
  }
  return {
    ok: true,
    value: {
      project: raw.project as string,
      version: raw.version as string,
      consumer: raw.consumer as string,
      consumer_version: raw.consumer_version as string,
    },
  };
}

// --- strictness ------------------------------------------------------------------------------------

/** The presets over the two axes. */
export const STRICTNESS_PRESETS = ['loose', 'balanced', 'strict'] as const;
export type StrictnessPreset = (typeof STRICTNESS_PRESETS)[number];

/** What each preset sets, and what it is called. */
export const PRESETS: Record<
  StrictnessPreset,
  { label: string; matching: Matching; fields: FieldMode; hint: string }
> = {
  loose: {
    label: 'Loose',
    matching: 'type',
    fields: 'read',
    hint: 'Values by type; only the fields the consumer read.',
  },
  balanced: {
    label: 'Balanced',
    matching: 'type',
    fields: 'all',
    hint: 'Values by type; every field the mock returned.',
  },
  strict: {
    label: 'Strict',
    matching: 'spec',
    fields: 'all',
    hint: 'Values by type and the spec’s formats and patterns; every field.',
  },
};

/** Why *Only what was read* — and with it *Loose* — cannot be chosen. */
export const FIELD_USAGE_UNAVAILABLE =
  'Needs field-usage reports from the SDK’s fieldUsage hook or the mock’s browser recorder, which these calls do not have. Every returned field is expected instead.';

/** Why *Only what was read* cannot be chosen for operations × scenarios: no consumer code ran. */
export const FIELD_USAGE_NO_CONSUMER =
  'Operations × scenarios involve no consumer code, so nothing reports which fields were read. Every returned field is expected instead.';

/**
 * Why *Only what was read* (and *Loose*) cannot be chosen, or `null` when it can (PFX-9.8).
 *
 * A recorded session needs at least one field-usage report; past traffic needs one in a session the
 * range read (the last report says so); operations × scenarios and standing CI recording never have
 * one here.
 *
 * @param source - The page's source.
 * @param session - The watched capture session, for a recorded session.
 * @param report - The last generation's report.
 * @returns The reason, or `null`.
 */
export function fieldUsageProblem(
  source: string,
  session: Pick<CaptureSession, 'fieldUsage'> | null,
  report: Pick<GenerateReport, 'fieldUsage'> | null,
): string | null {
  if (source === 'scenarios') return FIELD_USAGE_NO_CONSUMER;
  if (source === 'record' && (session?.fieldUsage.operations ?? 0) > 0) return null;
  if (source === 'traffic' && report?.fieldUsage.available) return null;
  return FIELD_USAGE_UNAVAILABLE;
}

/** What each matching mode is called. */
export const MATCHING_LABELS: Record<Matching, string> = {
  exact: 'Exact',
  type: 'By type',
  spec: 'From the spec',
};

/** What each matching mode does to a value, for the hint under the control. */
export const MATCHING_HINTS: Record<Matching, string> = {
  exact: '"amount": 1250 → exactly 1250, as the first call returned it.',
  type: '"amount": 1250 → any number. Ids and dates may be any value of the same type.',
  spec: '"amount": 1250 → any integer. Also takes the spec’s formats (uuid, date-time, date) and patterns.',
};

/**
 * The preset the two axes amount to.
 *
 * @param matching - The values axis.
 * @param fields - The fields axis.
 * @returns The preset, or `null` for a combination no preset names (exact values).
 */
export function presetOf(matching: Matching, fields: FieldMode): StrictnessPreset | null {
  return (
    STRICTNESS_PRESETS.find(
      (id) => PRESETS[id].matching === matching && PRESETS[id].fields === fields,
    ) ?? null
  );
}

// --- the generation --------------------------------------------------------------------------------

/** One interaction of the report. */
export interface ReportInteraction {
  description: string;
  /**
   * `<METHOD> <spec path>`; for other protocols (PFX-9.8) `graphql query GetInvoice`,
   * `grpc /pkg.Service/Method` or `message <channel>`.
   */
  operation: string;
  /** `http`, `graphql`, `grpc` or `message`. */
  protocol: string;
  /** `read` when only the fields the consumer read are expected; `all` otherwise. */
  fields: FieldMode;
  status: number;
  state: string | null;
  /** Where the provider state came from: `scenario`, `session`, or `null`. */
  stateSource: string | null;
  calls: number;
  distinctPaths: number;
  notes: string[];
  leftOut: Array<{ path: string; reason: string }>;
  redacted: Array<{ path: string; handling: string; reason: string }>;
  /** Why it is not in the pact, for an interaction left out by request. */
  reason: string | null;
}

/** One call (or, for scenarios, one pair) the pact does not use. */
export interface ReportExcluded {
  method: string;
  path: string;
  /** `0` for a scenario pair the mock cannot serve. */
  status: number;
  origin: string;
  /** The scenario of a pair the mock cannot serve, else `null`. */
  scenario: string | null;
  reason: string;
}

/** Where the interactions came from (PFX-9.5): a session, past traffic, or scenarios. */
export interface ReportSource {
  kind: 'session' | 'traffic' | 'scenarios';
  /** Past traffic: the range held more calls than one generation reads. */
  truncated: boolean;
  /** Why, when it did. */
  reason: string | null;
}

/** What one override did. */
export interface ReportOverride {
  interaction: string;
  path: string;
  match: string;
  appliedTo: string[];
  notApplied: string[];
}

/** The changes since the consumer's previous pact. */
export interface ReportPrevious {
  compared: boolean;
  reason: string | null;
  consumerVersion: string | null;
  same: boolean;
  added: string[];
  removed: string[];
  changed: Array<{ interaction: string; fieldsAdded: string[]; fieldsRemoved: string[] }>;
  unchanged: number;
  looser: boolean;
}

/** How the pact was derived. */
export interface GenerateReport {
  source: ReportSource;
  consumer: string;
  consumerVersion: string;
  provider: string;
  matching: string;
  /** The fields mode the pact was generated with. */
  fields: FieldMode;
  /** The source's field-usage reports (PFX-9.8). */
  fieldUsage: { available: boolean; operations: number; reports: number; unmatched: string[] };
  calls: number;
  interactions: ReportInteraction[];
  leftOutInteractions: ReportInteraction[];
  excluded: ReportExcluded[];
  overrides: ReportOverride[];
  emptyReason: string | null;
  specReason: string | null;
  specUsage: {
    operationsUsed: number;
    operationsTotal: number;
    fieldsUsed: number;
    fieldsTotal: number;
  } | null;
  specCheck: {
    success: boolean | null;
    failures: Array<{ interaction: string; message: string }>;
    reason: string | null;
  } | null;
  previous: ReportPrevious | null;
  bytes: number;
  publishProblem: string | null;
}

/** A generated pact (or none) and its report. */
export interface GenerateAnswer {
  pact: Record<string, unknown> | null;
  report: GenerateReport;
}

/** A list of strings, anything else dropped. */
function strings(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : [];
}

/** One interaction row of the report. */
function readInteraction(raw: unknown): ReportInteraction[] {
  if (!isObject(raw) || !text(raw.description)) return [];
  const pairs = (value: unknown) => (Array.isArray(value) ? value.filter(isObject) : []);
  return [
    {
      description: text(raw.description),
      operation: text(raw.operation),
      protocol: text(raw.protocol) || 'http',
      fields: raw.fields === 'read' ? 'read' : 'all',
      status: count(raw.status),
      state: text(raw.state) || null,
      stateSource: text(raw.state_source) || null,
      calls: count(raw.calls),
      distinctPaths: count(raw.distinct_paths),
      notes: strings(raw.notes),
      leftOut: pairs(raw.left_out).map((item) => ({
        path: text(item.path),
        reason: text(item.reason),
      })),
      redacted: pairs(raw.redacted).map((item) => ({
        path: text(item.path),
        handling: text(item.handling),
        reason: text(item.reason),
      })),
      reason: text(raw.reason) || null,
    },
  ];
}

/**
 * Read `POST …/pact-broker/pacts/generate`.
 *
 * @param body - REST's answer.
 * @returns The pact and report, or `null` when the answer has no report.
 */
export function readGenerateAnswer(body: unknown): GenerateAnswer | null {
  if (!isObject(body) || !isObject(body.report)) return null;
  const report = body.report;
  const list = (value: unknown) => (Array.isArray(value) ? value : []);
  const usage = isObject(report.spec_usage) ? report.spec_usage : null;
  const check = isObject(report.spec_check) ? report.spec_check : null;
  const previous = isObject(report.previous) ? report.previous : null;
  const source = isObject(report.source) ? report.source : {};
  const kind = text(source.kind);
  return {
    pact: isObject(body.pact) ? body.pact : null,
    report: {
      source: {
        kind: kind === 'traffic' || kind === 'scenarios' ? kind : 'session',
        truncated: source.truncated === true,
        reason: text(source.reason) || null,
      },
      consumer: text(report.consumer),
      consumerVersion: text(report.consumer_version),
      provider: text(report.provider),
      matching: text(report.matching),
      fields: report.fields === 'read' ? 'read' : 'all',
      fieldUsage: {
        available: isObject(report.field_usage) && report.field_usage.available === true,
        operations: isObject(report.field_usage) ? count(report.field_usage.operations) : 0,
        reports: isObject(report.field_usage) ? count(report.field_usage.reports) : 0,
        unmatched: isObject(report.field_usage) ? strings(report.field_usage.unmatched) : [],
      },
      calls: isObject(report.summary) ? count(report.summary.calls) : 0,
      interactions: list(report.interactions).flatMap(readInteraction),
      leftOutInteractions: list(report.left_out_interactions).flatMap(readInteraction),
      excluded: list(report.excluded)
        .filter(isObject)
        .map((item) => ({
          method: text(item.method),
          path: text(item.path),
          status: count(item.status),
          origin: text(item.origin),
          scenario: text(item.scenario) || null,
          reason: text(item.reason),
        })),
      overrides: list(report.overrides)
        .filter(isObject)
        .map((item) => ({
          interaction: text(item.interaction),
          path: text(item.path),
          match: text(item.match),
          appliedTo: strings(item.applied_to),
          notApplied: list(item.not_applied)
            .filter(isObject)
            .map((row) => text(row.reason))
            .filter(Boolean),
        })),
      emptyReason: text(report.empty_reason) || null,
      specReason: text(report.spec_reason) || null,
      specUsage: usage
        ? {
            operationsUsed: count(usage.operations_used),
            operationsTotal: count(usage.operations_total),
            fieldsUsed: count(usage.response_fields_used),
            fieldsTotal: count(usage.response_fields_total),
          }
        : null,
      specCheck: check
        ? {
            success: typeof check.success === 'boolean' ? check.success : null,
            failures: list(check.failures)
              .filter(isObject)
              .map((item) => ({
                interaction: text(item.interaction),
                message: text(item.message),
              })),
            reason: text(check.reason) || null,
          }
        : null,
      previous: previous
        ? {
            compared: previous.compared === true,
            reason: text(previous.reason) || null,
            consumerVersion: text(previous.consumer_version) || null,
            same: previous.same === true,
            added: strings(previous.added),
            removed: strings(previous.removed),
            changed: list(previous.changed)
              .filter(isObject)
              .map((item) => ({
                interaction: text(item.interaction),
                fieldsAdded: strings(item.fields_added),
                fieldsRemoved: strings(item.fields_removed),
              })),
            unchanged: count(previous.unchanged),
            looser: previous.looser === true,
          }
        : null,
      bytes: count(report.bytes),
      publishProblem: text(report.publish_problem) || null,
    },
  };
}

// --- the captured-calls table ----------------------------------------------------------------------

/** One row of **Captured calls**. */
export interface CapturedRow {
  /** Stable within one report. */
  key: string;
  /** The interaction's description: what unticking sends as `leave_out`. `null` for calls no pact can use. */
  interaction: string | null;
  /** Whether the row is in the pact. */
  included: boolean;
  /** Whether the tick can change (a call the pact cannot use is always out). */
  canToggle: boolean;
  method: string;
  path: string;
  status: number;
  /** The tag in the Provider state column: `scenario: not-found`, `session`, `chaos`, … or `null`. */
  stateTag: string | null;
  /** The state's name as the pact writes it, or `null`. */
  stateName: string | null;
  /** Why the row is in or out — never empty. */
  reason: string;
  calls: number;
}

/** A status's tone in the status vocabulary. */
export function statusTone(status: number): 'passed' | 'warn' | 'failed' {
  return status >= 500 ? 'failed' : status >= 400 ? 'warn' : 'passed';
}

/** The reason an interaction is in the pact as it is. */
function includedReason(row: ReportInteraction): string {
  const parts: string[] = [];
  if (row.distinctPaths > 1) parts.push(`${row.distinctPaths} paths merged into one interaction`);
  if (row.stateSource === 'scenario') parts.push('State from X-Mock-Scenario');
  else if (row.stateSource === 'session') parts.push('Stateful: answered from the X-Mock-Session');
  else parts.push('Answered from the spec');
  if (row.leftOut.length)
    parts.push(`${row.leftOut.length} ${row.leftOut.length === 1 ? 'field' : 'fields'} left out`);
  return parts.join(' · ');
}

/** `GET /invoices/{id}` → its two halves. */
function splitOperation(operation: string): { method: string; path: string } {
  const at = operation.indexOf(' ');
  return at < 0
    ? { method: '', path: operation }
    : { method: operation.slice(0, at), path: operation.slice(at + 1) };
}

/**
 * The rows of **Captured calls**: every interaction in the pact, every interaction left out by
 * request, and every call the pact cannot use (grouped) — each with its reason.
 *
 * @param report - The generation report.
 * @returns The rows: in the pact first, then left out by request, then unusable.
 */
export function capturedRows(report: GenerateReport): CapturedRow[] {
  const fromInteraction = (row: ReportInteraction, included: boolean): CapturedRow => ({
    key: `i:${row.description}`,
    interaction: row.description,
    included,
    canToggle: row.calls > 0,
    ...splitOperation(row.operation),
    status: row.status,
    stateTag:
      row.stateSource === 'scenario'
        ? `scenario: ${row.state ?? ''}`
        : row.stateSource === 'session'
          ? 'session'
          : null,
    stateName: row.stateSource === 'scenario' ? null : row.state,
    reason: included ? includedReason(row) : (row.reason ?? 'Left out by request.'),
    calls: row.calls,
  });
  const grouped = new Map<string, CapturedRow>();
  for (const call of report.excluded) {
    const key = `x:${call.method} ${call.path} ${call.status} ${call.origin} ${call.scenario ?? ''}`;
    const row = grouped.get(key);
    if (row) row.calls += 1;
    else {
      grouped.set(key, {
        key,
        interaction: null,
        included: false,
        canToggle: false,
        method: call.method,
        path: call.path,
        status: call.status,
        stateTag: call.scenario ? `scenario: ${call.scenario}` : call.origin || null,
        stateName: null,
        reason: call.reason || 'Left out.',
        calls: 1,
      });
    }
  }
  return [
    ...report.interactions.map((row) => fromInteraction(row, true)),
    // A name the session has no interaction for (calls: 0) is not a row: the page drops it from its list.
    ...report.leftOutInteractions
      .filter((row) => row.calls > 0)
      .map((row) => fromInteraction(row, false)),
    ...grouped.values(),
  ];
}

/**
 * `23 calls → 6 distinct`.
 *
 * @param report - The report.
 * @param rows - Its rows.
 * @returns The line beside the table's heading.
 */
export function capturedCountLine(report: GenerateReport, rows: CapturedRow[]): string {
  const noun = report.source.kind === 'scenarios' ? 'pair' : 'call';
  return `${report.calls} ${report.calls === 1 ? noun : `${noun}s`} → ${rows.length} distinct`;
}

/** One sensitive value and what became of it. */
export interface RedactionRow {
  where: string;
  field: string;
  /** `Example` (restored from the spec's example) or `Removed`. */
  handling: 'Example' | 'Removed';
}

/**
 * The sensitive values the mock's redaction rules took out, and what the pact holds instead.
 *
 * @param report - The report.
 * @returns One row per interaction and field, capped at 20.
 */
export function redactionRows(report: GenerateReport): RedactionRow[] {
  const rows: RedactionRow[] = [];
  for (const interaction of report.interactions) {
    for (const item of interaction.redacted)
      rows.push({ where: interaction.operation, field: item.path, handling: 'Example' });
    for (const item of interaction.leftOut) {
      if (/redaction/i.test(item.reason))
        rows.push({ where: interaction.operation, field: item.path, handling: 'Removed' });
    }
  }
  return rows.slice(0, 20);
}

// --- the aside -------------------------------------------------------------------------------------

/**
 * How much of the spec the consumer uses.
 *
 * @param report - The report.
 * @returns The bar's percentage and the sentence, or `null` when the spec could not be read.
 */
export function usageSummary(
  report: GenerateReport,
): { percent: number; label: string; line: string } | null {
  const usage = report.specUsage;
  if (!usage || !usage.operationsTotal) return null;
  const percent = Math.min(100, Math.round((usage.operationsUsed / usage.operationsTotal) * 100));
  const label = `${usage.operationsUsed} of ${usage.operationsTotal} operations used`;
  const fields = usage.fieldsTotal
    ? ` · ${usage.fieldsUsed} of ${usage.fieldsTotal} response fields of those operations`
    : '';
  return {
    percent,
    label,
    line: `${usage.operationsUsed} of ${usage.operationsTotal} operations${fields}. The provider can change the rest without breaking ${report.consumer}.`,
  };
}

/**
 * The pact against the mocked spec revision.
 *
 * @param report - The report.
 * @param versionLabel - The mocked version.
 * @returns The line and its tone.
 */
export function mockedSpecLine(
  report: GenerateReport,
  versionLabel: string,
): { tone: 'ok' | 'warn'; text: string } {
  const check = report.specCheck;
  if (!check || check.success === null) {
    return {
      tone: 'warn',
      text: `${versionLabel} — not compared: ${check?.reason ?? report.specReason ?? 'the mocked spec could not be read'}`,
    };
  }
  if (check.success) return { tone: 'ok', text: `${versionLabel} — the mocked spec` };
  const n = check.failures.length;
  return {
    tone: 'warn',
    text: `${versionLabel} — ${n} ${n === 1 ? 'difference' : 'differences'} from the mocked spec: ${check.failures[0]?.message ?? ''}`,
  };
}

// --- the review ------------------------------------------------------------------------------------

/** One line of **Changes since the last pact**. */
export interface ChangeLine {
  kind: 'new' | 'gone' | 'changed' | 'same' | 'note';
  /** The bold lead: `New`, `No longer expected`, … */
  lead: string;
  text: string;
}

/**
 * The changes since the consumer's previous pact, as lines.
 *
 * @param previous - The report's diff, or `null`.
 * @returns The lines; a pact with nothing to compare with says why.
 */
export function changeLines(previous: ReportPrevious | null): ChangeLine[] {
  if (!previous || !previous.compared) {
    return [
      {
        kind: 'note',
        lead: 'First pact',
        text: previous?.reason ?? 'There is no previous pact to compare with.',
      },
    ];
  }
  if (previous.same) {
    return [
      {
        kind: 'same',
        lead: 'Unchanged',
        text: `The same pact as ${previous.consumerVersion ?? 'the previous version'} published.`,
      },
    ];
  }
  const lines: ChangeLine[] = [
    ...previous.added.map((name) => ({ kind: 'new' as const, lead: 'New', text: name })),
    ...previous.removed.map((name) => ({
      kind: 'gone' as const,
      lead: 'No longer expected',
      text: name,
    })),
  ];
  for (const change of previous.changed) {
    if (change.fieldsAdded.length) {
      lines.push({
        kind: 'changed',
        lead: 'Now expected',
        text: `${change.fieldsAdded.join(', ')} on ${change.interaction}`,
      });
    }
    if (change.fieldsRemoved.length) {
      lines.push({
        kind: 'gone',
        lead: 'No longer needed',
        text: `${change.fieldsRemoved.join(', ')} on ${change.interaction}`,
      });
    }
  }
  if (previous.unchanged) {
    lines.push({
      kind: 'same',
      lead: '',
      text: `${previous.unchanged} ${previous.unchanged === 1 ? 'interaction' : 'interactions'} unchanged`,
    });
  }
  return lines;
}

/**
 * The callout under the changes when the pact asks for less than the last one.
 *
 * @param previous - The report's diff, or `null`.
 * @returns The sentence, or `null` when nothing got looser.
 */
export function looserNote(previous: ReportPrevious | null): string | null {
  if (!previous?.compared || !previous.looser) return null;
  const places =
    previous.removed.length +
    previous.changed.filter((change) => change.fieldsRemoved.length).length;
  return `Looser than before in ${places === 1 ? 'one place' : `${places} places`}: the provider is no longer held to what was dropped. A provider verified against the old pact stays verified for the unchanged parts.`;
}

/**
 * The file name a downloaded pact gets.
 *
 * @param consumer - The consumer's name.
 * @param provider - The provider's name.
 * @returns E.g. `orders-ui-billing-service.json`.
 */
export function pactFileName(consumer: string, provider: string): string {
  const slug = (name: string) =>
    name
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '') || 'pact';
  return `${slug(consumer)}-${slug(provider)}.json`;
}

// --- the status line -------------------------------------------------------------------------------

/** Where the recording is. */
export type RecordingPhase = 'idle' | 'recording' | 'stopped';

/** What the page knows, for its one status line. */
export interface StatusInput {
  /** The chosen version, or `null`. */
  version: MockVersion | null;
  /** The project's name, for the sentence. */
  projectName: string;
  phase: RecordingPhase;
  session: CaptureSession | null;
  /** A session the page was watching is no longer listed. */
  expired: boolean;
  retentionDays: number | null;
  report: GenerateReport | null;
  /** A failed read or generation. */
  error: string | null;
  /** What in the address could not be used; said only while nothing more pressing is. */
  address?: string | null;
  /**
   * Where the interactions come from (PFX-9.5). Only a recording needs the mock on, waits for a
   * first call, or sends a workspace key to a private mock; past traffic and scenarios do not.
   */
  source?: 'record' | 'traffic' | 'scenarios' | 'ci';
}

/** The page's status line. */
export interface StatusLine {
  id: 'error' | 'mock-off' | 'expired' | 'waiting' | 'off-spec' | 'private' | 'address';
  tone: 'danger' | 'warn' | 'info';
  text: string;
}

/**
 * The one line above the page's sections (DESIGN §5.4): the most pressing state, or `null`.
 *
 * @param input - What the page knows.
 * @returns The line.
 */
export function statusLine(input: StatusInput): StatusLine | null {
  if (input.error) return { id: 'error', tone: 'danger', text: input.error };
  // CI runs record against the mock too, so a mock that is off matters to both.
  const recording = (input.source ?? 'record') === 'record';
  const againstMock = recording || input.source === 'ci';
  if (againstMock && input.version && !mockIsOn(input.version)) {
    return {
      id: 'mock-off',
      tone: 'warn',
      text: `Turn on the hosted mock for ${input.projectName} ${input.version.label} to record against it.`,
    };
  }
  if (input.expired) {
    const kept = input.retentionDays
      ? `kept ${input.retentionDays} ${input.retentionDays === 1 ? 'day' : 'days'}`
      : 'past their retention';
    return {
      id: 'expired',
      tone: 'warn',
      text: `This session’s calls are gone (${kept}). Record again to capture new ones.`,
    };
  }
  if (recording && input.phase === 'recording' && !input.session?.callCount) {
    return {
      id: 'waiting',
      tone: 'info',
      text: `Waiting for the first call. Check the URL, the ${CAPTURE_HEADER} header and the API key.`,
    };
  }
  if (
    input.report &&
    !input.report.interactions.length &&
    input.report.emptyReason &&
    !input.report.leftOutInteractions.some((row) => row.calls)
  ) {
    return { id: 'off-spec', tone: 'warn', text: input.report.emptyReason };
  }
  if (recording && input.version?.mockPrivate && input.phase !== 'stopped') {
    return {
      id: 'private',
      tone: 'info',
      text: `${input.projectName} ${input.version.label} is a draft, so its mock is private: every call needs a workspace API key, also through a capture URL.`,
    };
  }
  if (input.address) return { id: 'address', tone: 'warn', text: input.address };
  return null;
}

/**
 * `02:14` from a duration.
 *
 * @param ms - Milliseconds.
 * @returns Minutes and seconds, each at least two digits.
 */
export function elapsedLabel(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${pad(Math.floor(seconds / 60))}:${pad(seconds % 60)}`;
}

// --- the address -----------------------------------------------------------------------------------

/** What the address pre-fills. */
export interface FromMockPrefill {
  project: string;
  version: string;
  consumer: string;
  consumerVersion: string;
  /** The source to open on (`?source=`, e.g. `ci` from the landing's held status); `''` = record. */
  source: string;
  /** The provider **Serve pacts as a mock** starts on (`?provider=`, from the landing's row menu). */
  provider: string;
  /** `open` opens **Serve pacts as a mock** (`?stub=open`, PFX-9.7). */
  stub: string;
  /** Parameters that could not be used, each said in a sentence. */
  problems: string[];
}

/** The parameters the page reads. */
export const PREFILL_PARAMS = [
  'project',
  'version',
  'consumer',
  'consumerVersion',
  'source',
  'provider',
  'stub',
] as const;

/** The sources `?source=` may name (the page's source cards, PFX-9.5 / 9.6). */
export const PREFILL_SOURCES = ['record', 'traffic', 'scenarios', 'ci'] as const;

/**
 * Read the page's query string. Anything it cannot use is reported, never dropped.
 *
 * @param query - Next's `searchParams`.
 * @returns The pre-fill.
 */
export function readFromMockPrefill(
  query: Record<string, string | string[] | undefined>,
): FromMockPrefill {
  const prefill: FromMockPrefill = {
    project: '',
    version: '',
    consumer: '',
    consumerVersion: '',
    source: '',
    provider: '',
    stub: '',
    problems: [],
  };
  for (const [key, raw] of Object.entries(query)) {
    if (raw === undefined) continue;
    if (!(PREFILL_PARAMS as readonly string[]).includes(key)) {
      prefill.problems.push(`The address has ${key}, which this page does not read.`);
      continue;
    }
    if (Array.isArray(raw)) {
      prefill.problems.push(`The address gives ${key} more than once; none was used.`);
      continue;
    }
    if (raw.length > MAX_NAME_CHARS) {
      prefill.problems.push(
        `The ${key} in the address is longer than ${MAX_NAME_CHARS} characters; it was not used.`,
      );
      continue;
    }
    if (key === 'source' && !(PREFILL_SOURCES as readonly string[]).includes(raw)) {
      prefill.problems.push(
        `The source in the address must be one of ${PREFILL_SOURCES.join(', ')}; it was not used.`,
      );
      continue;
    }
    if (key === 'stub' && raw !== 'open') {
      prefill.problems.push('The stub in the address must be open; it was not used.');
      continue;
    }
    prefill[key as (typeof PREFILL_PARAMS)[number]] = raw;
  }
  return prefill;
}

// --- the same, from anywhere -----------------------------------------------------------------------

/** The test command **The same, from anywhere** shows; the page has no field for it. */
export const RECORD_EXAMPLE_COMMAND = 'npm test';

/**
 * What the page would do, for **The same, from anywhere**: `apiome pact record` (PFX-9.4, #7322)
 * wraps the consumer's tests — it starts a capture, runs them against the mock, waits for the calls,
 * generates the pact and publishes it — and the GitHub Action's `record` command does the same.
 * The REST pill is the generation request itself. Overrides and left-out interactions are the
 * review's, which the command has no flag for, so each is listed as not carried.
 *
 * @param input - The mock, the consumer, the session and the choices.
 * @returns The action a `CommandBlock` renders.
 */
export function fromMockCommandAction(input: {
  project: string;
  version: string;
  consumer: string;
  consumerVersion: string;
  session: string | null;
  provider: string;
  matching: Matching;
  /** Which response fields (PFX-9.8); `read` adds `--fields read`. */
  fields?: FieldMode;
  overrides: FieldOverride[];
  leaveOut: string[];
  tenant?: string;
}): PactAction {
  const fields = input.fields ?? 'all';
  const mock = `${input.project.trim() || '<project>'}/${input.version.trim() || '<version>'}`;
  const unsupported: PactAction['unsupported'] = [];
  if (input.overrides.length) {
    unsupported.push({
      what: `Per-field overrides (${input.overrides.length})`,
      reason: 'apiome pact record generates with the Values and Response fields choices only; review the overrides here.',
      inRest: true,
    });
  }
  if (input.leaveOut.length) {
    unsupported.push({
      what: `Interactions left out (${input.leaveOut.length})`,
      reason: 'apiome pact record keeps every interaction the tests made; leave some out here, or stop the tests making them.',
      inRest: true,
    });
  }
  return {
    verb: 'record',
    options: [
      { flag: '--mock', value: mock, actionInput: 'mock' },
      { flag: '--consumer', value: input.consumer.trim() || '<consumer>', actionInput: 'pacticipant' },
      { flag: '--consumer-app-version', value: input.consumerVersion.trim(), actionInput: 'version' },
      { flag: '--provider', value: input.provider.trim(), actionInput: 'provider' },
      { flag: '--matching', value: input.matching, actionInput: 'matching' },
      ...(fields === 'read' ? [{ flag: '--fields', value: 'read', actionInput: 'fields' }] : []),
      { flag: '--publish', value: true, actionInput: 'publish' },
    ],
    wrapped: { value: RECORD_EXAMPLE_COMMAND, actionInput: 'run' },
    rest: {
      method: 'POST',
      path: tenantPath(input.tenant ?? '', `/${GENERATE_PROXY_PATH}`),
      body: {
        session: input.session ?? '<capture session id>',
        ...(input.provider.trim() ? { provider: input.provider.trim() } : {}),
        matching: input.matching,
        ...(fields === 'read' ? { fields } : {}),
        ...(input.overrides.length ? { overrides: input.overrides } : {}),
        ...(input.leaveOut.length ? { leave_out: input.leaveOut } : {}),
      },
    },
    ...(unsupported.length ? { unsupported } : {}),
  };
}
