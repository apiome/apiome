/**
 * **Serve pacts as a mock** — the model of the dialog (PFX-9.7, #7325).
 *
 * A pact stub is a hosted mock that answers with what a provider's published pacts promise: the
 * hosted mock serves `{mock}/{tenant}/~pacts/{provider}/{name}/…`, answers each request with the
 * example of the interaction it matches, takes the provider state from `X-Mock-Scenario`, and
 * answers a request no interaction matches from the spec mock (or with a 501). REST saves it:
 * `PUT /v1/tenants/{t}/pact-stubs/{provider}/{name}` (`apiome pact stub` sends the same request).
 *
 * Pure: the choices the dialog offers, the stub's name, the bodies the proxy checks, the answer the
 * dialog reads, and **The same, from anywhere**. No fetching here.
 */

import { tenantPath, type PactAction } from './pact-commands';
import { FROM_MOCK_ROUTE, type Checked } from './pact-from-mock';

/** The REST path below `/v1/tenants/{slug}`. */
export const STUB_PROXY_PATH = 'pact-stubs';
/** The proxy the dialog sends to: `PUT /api/pact/stubs/{provider}/{name}`. */
export const STUB_BFF = '/api/pact/stubs';
/** The reserved URL segment of a stub on the mock host. */
export const STUB_URL_SEGMENT = '~pacts';

/** What answers a request no interaction matches. */
export const STUB_FALLBACKS = ['spec', 'not-implemented'] as const;
export type StubFallback = (typeof STUB_FALLBACKS)[number];

/** The dialog's wording for each fallback. */
export const FALLBACK_LABELS: Record<StubFallback, string> = {
  spec: 'Answer from the spec',
  'not-implemented': 'Return 501',
};

/** The hint under **When no interaction matches**. */
export const FALLBACK_HINT = 'Falling back to the spec mock means the stub is never a dead end.';

/** Why **Answer from the spec** cannot be chosen yet. */
export const NO_SPEC_MOCK =
  'Choose the mock in section 1 (a project and one of its versions) to answer from its spec.';

/** How many sources one stub combines (REST's limit). */
export const MAX_STUB_SOURCES = 10;
/** Longest name a source may carry. */
const MAX_NAME_CHARS = 200;

/** Which pacts a stub serves. */
export type StubSource =
  | { kind: 'main' }
  | { kind: 'deployed'; environment?: string | null }
  | { kind: 'version'; consumer: string; version: string };

/** One option of **Pacts to serve**. */
export interface StubChoice {
  id: string;
  label: string;
  source: StubSource;
}

/** The body of `PUT …/pact-stubs/{provider}/{name}`. */
export interface StubSaveBody {
  sources: StubSource[];
  fallback: StubFallback;
  fallback_mock?: { project: string; version: string };
}

/** A pact the stub serves. */
export interface StubPactRow {
  consumer: string;
  consumerVersion: string;
  interactions: number;
  sources: string[];
}

/** An interaction the stub answers. */
export interface StubInteractionRow {
  consumer: string;
  description: string;
  method: string;
  path: string;
  status: number;
  states: string[];
}

/** Something the stub does not serve, and why. */
export interface StubSkippedRow {
  what: string;
  reason: string;
}

/** What `PUT …/pact-stubs/{provider}/{name}` answers, as the dialog reads it. */
export interface StubAnswer {
  name: string;
  provider: string;
  url: string;
  created: boolean;
  fallback: StubFallback;
  fallbackMock: { project: string; version: string } | null;
  pacts: StubPactRow[];
  interactions: StubInteractionRow[];
  skipped: StubSkippedRow[];
  notes: string[];
  scenarios: string[];
}

/**
 * The options of **Pacts to serve**: every consumer's latest pact from its main branch; the page's
 * consumer version, when the page names one; whatever is deployed to each environment, and anywhere.
 *
 * @param input - The page's consumer and consumer version, and the workspace's environments.
 * @returns The options, the default first.
 */
export function stubChoices(input: {
  consumer: string;
  consumerVersion: string;
  environments: string[];
}): StubChoice[] {
  const choices: StubChoice[] = [
    { id: 'main', label: 'All consumers · latest on main', source: { kind: 'main' } },
  ];
  const consumer = input.consumer.trim();
  const version = input.consumerVersion.trim();
  if (consumer && version) {
    choices.push({
      id: `version:${consumer}@${version}`,
      label: `${consumer} · ${version}`,
      source: { kind: 'version', consumer, version },
    });
  }
  for (const environment of input.environments) {
    choices.push({
      id: `deployed:${environment}`,
      label: `Whatever is deployed to ${environment}`,
      source: { kind: 'deployed', environment },
    });
  }
  choices.push({
    id: 'deployed',
    label: 'Whatever is deployed anywhere',
    source: { kind: 'deployed' },
  });
  return choices;
}

/**
 * A source as `apiome pact stub --pacts` writes it.
 *
 * @param source - The source.
 * @returns `main`, `deployed`, `deployed:<env>` or `<consumer>@<version>`.
 */
export function sourceToken(source: StubSource): string {
  if (source.kind === 'main') return 'main';
  if (source.kind === 'deployed')
    return source.environment ? `deployed:${source.environment}` : 'deployed';
  return `${source.consumer}@${source.version}`;
}

/** Lowercase letters and digits, everything else one dash. */
function slug(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');
}

/**
 * The stub's name: its sources as a URL segment, as REST and the CLI derive it.
 *
 * @param sources - The sources.
 * @returns `main`, `deployed-production`, `orders-ui-3-4-0` …; `stub` when nothing is left.
 */
export function defaultStubName(sources: StubSource[]): string {
  const name = sources
    .map((source) => slug(sourceToken(source).replace('@', '-')))
    .filter(Boolean)
    .join('-')
    .slice(0, 63)
    .replace(/-+$/, '');
  return name || 'stub';
}

/**
 * Where the stub will answer, before it exists: `…/~pacts/{provider}/{name}`.
 *
 * @param provider - The provider's name.
 * @param name - The stub's name.
 * @returns The path's tail (the mock host and the workspace come with the answer).
 */
export function stubPathPreview(provider: string, name: string): string {
  return `…/${STUB_URL_SEGMENT}/${slug(provider) || '<provider>'}/${name}`;
}

/**
 * The body the dialog sends.
 *
 * @param input - The chosen source, the fallback and the page's mock.
 * @returns The body, or why it cannot be sent.
 */
export function stubBody(input: {
  source: StubSource;
  fallback: StubFallback;
  project: string;
  version: string;
}): Checked<StubSaveBody> {
  const project = input.project.trim();
  const version = input.version.trim();
  if (input.fallback === 'spec' && !(project && version)) return { ok: false, error: NO_SPEC_MOCK };
  return {
    ok: true,
    value: {
      sources: [input.source],
      fallback: input.fallback,
      ...(input.fallback === 'spec' ? { fallback_mock: { project, version } } : {}),
    },
  };
}

/**
 * Where the landing's row menu **Serve as a mock** goes: Generate a pact from a mock with the
 * dialog open on the row's provider, and the row's consumer version offered as the pacts to serve.
 *
 * @param row - The consumer and provider names and the consumer version.
 * @returns The page's address.
 */
export function stubDialogRoute(row: {
  provider: string;
  consumer: string;
  consumerVersion: string;
}): string {
  const query = new URLSearchParams({ stub: 'open', provider: row.provider });
  if (row.consumer && row.consumerVersion) {
    query.set('consumer', row.consumer);
    query.set('consumerVersion', row.consumerVersion);
  }
  return `${FROM_MOCK_ROUTE}?${query.toString()}`;
}

// --- the proxy's checks -----------------------------------------------------------------------------

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function nameText(value: unknown, what: string): Checked<string> {
  if (typeof value !== 'string' || !value.trim())
    return { ok: false, error: `${what} is missing.` };
  if (value.length > MAX_NAME_CHARS)
    return { ok: false, error: `${what} is longer than ${MAX_NAME_CHARS} characters.` };
  return { ok: true, value: value.trim() };
}

function pickSource(raw: unknown, index: number): Checked<StubSource> {
  const where = `Source ${index + 1}`;
  if (!isObject(raw)) return { ok: false, error: `${where} must be an object.` };
  const allowed: Record<string, string[]> = {
    main: ['kind'],
    deployed: ['kind', 'environment'],
    version: ['kind', 'consumer', 'version'],
  };
  const kind = raw.kind;
  if (typeof kind !== 'string' || !allowed[kind])
    return { ok: false, error: `${where}: kind must be one of main, deployed, version.` };
  const unknown = Object.keys(raw).find((key) => !allowed[kind].includes(key));
  if (unknown) return { ok: false, error: `${where}: a ${kind} source does not take ${unknown}.` };
  if (kind === 'main') return { ok: true, value: { kind: 'main' } };
  if (kind === 'deployed') {
    if (raw.environment === undefined || raw.environment === null || raw.environment === '')
      return { ok: true, value: { kind: 'deployed' } };
    const environment = nameText(raw.environment, `${where}: the environment`);
    return environment.ok
      ? { ok: true, value: { kind: 'deployed', environment: environment.value } }
      : environment;
  }
  const consumer = nameText(raw.consumer, `${where}: the consumer`);
  if (!consumer.ok) return consumer;
  const version = nameText(raw.version, `${where}: the version`);
  if (!version.ok) return version;
  return { ok: true, value: { kind: 'version', consumer: consumer.value, version: version.value } };
}

/**
 * Check the body of a stub to save. An unknown field or value is refused by name, never dropped.
 *
 * @param raw - The browser's body.
 * @returns The REST body, or the sentence that refuses it.
 */
export function pickStubBody(raw: unknown): Checked<StubSaveBody> {
  if (!isObject(raw)) return { ok: false, error: 'The body must be a JSON object.' };
  const unknown = Object.keys(raw).find(
    (key) => !['sources', 'fallback', 'fallback_mock'].includes(key),
  );
  if (unknown) return { ok: false, error: `Unsupported field ${unknown}.` };
  if (!Array.isArray(raw.sources) || !raw.sources.length || raw.sources.length > MAX_STUB_SOURCES)
    return { ok: false, error: `sources must list 1 to ${MAX_STUB_SOURCES} sources.` };
  const sources: StubSource[] = [];
  for (const [index, item] of raw.sources.entries()) {
    const picked = pickSource(item, index);
    if (!picked.ok) return picked;
    sources.push(picked.value);
  }
  if (!(STUB_FALLBACKS as readonly unknown[]).includes(raw.fallback))
    return { ok: false, error: `fallback must be one of ${STUB_FALLBACKS.join(', ')}.` };
  const body: StubSaveBody = { sources, fallback: raw.fallback as StubFallback };
  if (raw.fallback_mock !== undefined) {
    const mock = raw.fallback_mock;
    if (!isObject(mock) || Object.keys(mock).some((key) => key !== 'project' && key !== 'version'))
      return { ok: false, error: 'fallback_mock must be { project, version }.' };
    const project = nameText(mock.project, 'The fallback project');
    if (!project.ok) return project;
    const version = nameText(mock.version, 'The fallback version');
    if (!version.ok) return version;
    body.fallback_mock = { project: project.value, version: version.value };
  }
  return { ok: true, value: body };
}

/**
 * Check the proxy's path: the provider (any name, encoded for REST) and a stub name.
 *
 * @param provider - The provider segment, decoded.
 * @param name - The stub name segment.
 * @returns The REST path below the tenant, or the refusal.
 */
export function stubRestPath(provider: string, name: string): Checked<string> {
  const who = nameText(provider, 'The provider');
  if (!who.ok) return who;
  if (!/^[a-z0-9][a-z0-9-]{0,62}$/.test(name))
    return { ok: false, error: 'A stub name is 1–63 lowercase letters, digits and dashes.' };
  return { ok: true, value: `/${STUB_PROXY_PATH}/${encodeURIComponent(who.value)}/${name}` };
}

// --- the answer -------------------------------------------------------------------------------------

function strings(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : [];
}

/**
 * Read REST's answer.
 *
 * @param body - The JSON answer.
 * @returns The answer, or `null` when it is not one.
 */
export function readStubAnswer(body: unknown): StubAnswer | null {
  if (!isObject(body) || typeof body.url !== 'string' || typeof body.name !== 'string') return null;
  const report = isObject(body.report) ? body.report : {};
  const rows = (value: unknown) => (Array.isArray(value) ? value.filter(isObject) : []);
  const mock = isObject(body.fallback_mock) ? body.fallback_mock : null;
  return {
    name: body.name,
    provider: typeof body.provider === 'string' ? body.provider : '',
    url: body.url,
    created: body.created === true,
    fallback: body.fallback === 'not-implemented' ? 'not-implemented' : 'spec',
    fallbackMock:
      mock && typeof mock.project === 'string' && typeof mock.version === 'string'
        ? { project: mock.project, version: mock.version }
        : null,
    pacts: rows(report.pacts).map((row) => ({
      consumer: String(row.consumer ?? ''),
      consumerVersion: String(row.consumer_version ?? ''),
      interactions: Number(row.interactions ?? 0),
      sources: strings(row.sources),
    })),
    interactions: rows(report.interactions).map((row) => ({
      consumer: String(row.consumer ?? ''),
      description: String(row.description ?? ''),
      method: String(row.method ?? ''),
      path: String(row.path ?? ''),
      status: Number(row.status ?? 0),
      states: strings(row.states),
    })),
    skipped: rows(report.skipped).map((row) => ({
      what:
        typeof row.source === 'string'
          ? `Source ${row.source}`
          : [
              row.consumer,
              row.consumer_version,
              row.description ? `— ${String(row.description)}` : '',
            ]
              .filter(Boolean)
              .join(' '),
      reason: String(row.reason ?? ''),
    })),
    notes: strings(report.notes),
    scenarios: strings(report.scenarios),
  };
}

/**
 * The answer's headline: `Serving 4 interactions from 2 pacts.`
 *
 * @param answer - The answer.
 * @returns The sentence.
 */
export function stubHeadline(answer: StubAnswer): string {
  const n = answer.interactions.length;
  const p = answer.pacts.length;
  if (!n)
    return 'The stub is saved, but no interaction is served yet: every request gets the fallback.';
  return `Serving ${n} ${n === 1 ? 'interaction' : 'interactions'} from ${p} ${p === 1 ? 'pact' : 'pacts'}.`;
}

/**
 * A ready-to-run call of the stub, for the answer: the first interaction, with its state.
 *
 * @param answer - The answer.
 * @returns The `curl` line, or `null` when nothing is served.
 */
export function stubExample(answer: StubAnswer): string | null {
  const first = answer.interactions[0];
  if (!first) return null;
  const scenario = first.states[0]
    ? ` -H 'X-Mock-Scenario: ${first.states[0].replace(/'/g, "'\\''")}'`
    : '';
  return `curl -X ${first.method} -H "X-Api-Key: $APIOME_API_KEY"${scenario} '${answer.url}${first.path}'`;
}

// --- the same, from anywhere -------------------------------------------------------------------------

/**
 * What the dialog would do, for **The same, from anywhere**: `apiome pact stub` and the REST `PUT`.
 *
 * @param input - The provider, the source, the fallback, the page's mock.
 * @returns The action a `CommandBlock` renders.
 */
export function stubCommandAction(input: {
  provider: string;
  source: StubSource;
  fallback: StubFallback;
  project: string;
  version: string;
  tenant?: string;
}): PactAction {
  const provider = input.provider.trim() || '<provider>';
  const name = defaultStubName([input.source]);
  const mock = `${input.project.trim() || '<project>'}/${input.version.trim() || '<version>'}`;
  return {
    verb: 'stub',
    options: [
      { flag: '--provider', value: provider },
      { flag: '--pacts', value: sourceToken(input.source) },
      { flag: '--fallback', value: input.fallback },
      { flag: '--fallback-mock', value: input.fallback === 'spec' ? mock : '' },
    ],
    rest: {
      method: 'PUT',
      path: tenantPath(
        input.tenant ?? '',
        `/${STUB_PROXY_PATH}/${encodeURIComponent(provider)}/${name}`,
      ),
      body: {
        sources: [input.source],
        fallback: input.fallback,
        ...(input.fallback === 'spec'
          ? {
              fallback_mock: {
                project: input.project.trim() || '<project>',
                version: input.version.trim() || '<version>',
              },
            }
          : {}),
      },
    },
  };
}
