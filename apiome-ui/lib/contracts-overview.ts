/**
 * The **Contracts** landing and the area's tab row — SCT-6.1 (#7403): the shared model of
 * `/ade/dashboard/contracts`, its `/api/contracts` and `/api/contracts/summary` proxies, and the tab
 * row every Contracts page draws in its header.
 *
 * Everything here is pure: types mirroring apiome-rest (`GET /v1/tenants/{t}/contracts`), the tab
 * row's destinations, the landing's query (search, filter chip, page cursor — kept in the address),
 * the checks the proxies run before anything reaches REST (an unknown, repeated, empty or
 * out-of-range parameter is a 400 naming it), the summary the status strip and facts line read, and
 * the "Start something" entry points.
 *
 * Authority: `docs/mockups/contract-testing/overview.html`.
 */

import { CONTRACTS_UNAVAILABLE, refusal, type ProxyAnswer, type RestCall } from '@lib/contracts-proxy';

// --- types (apiome-rest `ContractOut`) ---------------------------------------------------------------

/** A contract's verdict: its newest finished run's, or `never-run`. */
export type ContractVerdict = 'passed' | 'failed' | 'unchecked' | 'never-run';

/** A reference to a project, team or consumer, as REST sends it. */
export interface ContractRef {
  id: string;
  slug: string | null;
  name: string | null;
  deleted?: boolean;
}

/** One saved contract, as the list sends it (only the fields the landing reads). */
export interface ContractRow {
  id: string;
  slug: string;
  name: string;
  description: string | null;
  project: ContractRef;
  /** `ok`, or `project-deleted` when the bound project is gone. */
  binding: string;
  /** `pinned:<version>`, `latest-published` or `every-version`. */
  version_policy: string;
  profile: string;
  /** `provider` or `consumer` reading. */
  mode: string;
  labels: string[];
  owner_team: ContractRef | null;
  revision: { number: number | null; case_count: number | null };
  latest_verdict: ContractVerdict;
  latest_run: { number: number; verdict: string | null; finished_at: string | null } | null;
}

/** One page of the list. */
export interface ContractPage {
  items: ContractRow[];
  next_cursor: string | null;
}

/** The workspace summary the strip and the facts line read (built by the BFF from the list). */
export interface ContractsSummary {
  /** Live contracts read. */
  contracts: number;
  /** Cases over every contract read (the current revision's). */
  cases: number;
  /** Contracts per verdict. */
  verdicts: Record<ContractVerdict, number>;
  /** Distinct projects the contracts are bound to. */
  projects: number;
  /** Up to three named contracts per category the strip shows. */
  attention: Record<'failed' | 'unchecked' | 'never-run', ContractAttention[]>;
  /** More contracts exist than the summary read ({@link SUMMARY_MAX_CONTRACTS}). */
  truncated: boolean;
}

/** A contract the strip names. */
export interface ContractAttention {
  slug: string;
  name: string;
  project: string | null;
}

// --- the tab row ---------------------------------------------------------------------------------------

/** The Contracts landing. */
export const CONTRACTS_ROUTE = '/ade/dashboard/contracts';

/** The id of one tab of the Contracts area. */
export type ContractTestingTabId = 'overview' | 'check' | 'contracts' | 'runs' | 'workflows' | 'settings';

/** One tab of the Contracts area. */
export interface ContractTestingTab {
  id: ContractTestingTabId;
  label: string;
  href: string;
  /** The tab's `title`: what the page is for. */
  description: string;
  /**
   * Whether the screen exists. Only shipped screens are drawn as tabs (DESIGN.md §10: no dead
   * controls); each SCT-EPIC-6 issue turns its tab on when its screen lands.
   */
  shipped: boolean;
}

/** Every tab of the area, in the mockup's order (`docs/mockups/contract-testing/overview.html`). */
export const CONTRACT_TESTING_TABS: readonly ContractTestingTab[] = [
  {
    id: 'overview',
    label: 'Overview',
    href: CONTRACTS_ROUTE,
    description: 'What needs attention, and every contract',
    shipped: true,
  },
  {
    id: 'check',
    label: 'Check',
    href: `${CONTRACTS_ROUTE}/check`,
    description: 'Check a payload against an operation of a spec',
    shipped: true,
  },
  {
    id: 'contracts',
    label: 'Contracts',
    href: `${CONTRACTS_ROUTE}/contracts`,
    description: 'Every saved contract, and new ones',
    shipped: true,
  },
  {
    id: 'runs',
    label: 'Runs',
    href: `${CONTRACTS_ROUTE}/runs`,
    description: 'Every run, from the page, the CLI and CI',
    shipped: true,
  },
  {
    id: 'workflows',
    label: 'Workflows',
    href: `${CONTRACTS_ROUTE}/workflows`,
    description: 'Check a recorded trace against an Arazzo workflow',
    shipped: true,
  },
  {
    id: 'settings',
    label: 'Settings',
    href: `${CONTRACTS_ROUTE}/settings`,
    description: 'Workspace defaults for checks and runs',
    shipped: false,
  },
];

/**
 * The tabs drawn now: the shipped ones, in order.
 *
 * @param tabs - The area's tabs (defaults to {@link CONTRACT_TESTING_TABS}).
 * @returns The tabs with a screen.
 */
export function shippedTabs(tabs: readonly ContractTestingTab[] = CONTRACT_TESTING_TABS): ContractTestingTab[] {
  return tabs.filter((tab) => tab.shipped);
}

/** The breadcrumb every Contracts page starts with: `Home › Contracts`. */
export const CONTRACTS_CRUMBS = [
  { label: 'Home', href: '/ade/dashboard' },
  { label: 'Contracts', href: CONTRACTS_ROUTE },
] as const;

// --- the landing's query ---------------------------------------------------------------------------------

/** The table's filter chips, in the order they are drawn. */
export const CONTRACT_FILTERS = ['all', 'failed', 'unchecked', 'never-run', 'passed'] as const;

/** One filter chip. */
export type ContractFilter = (typeof CONTRACT_FILTERS)[number];

/** How each chip reads. */
export const FILTER_LABEL: Record<ContractFilter, string> = {
  all: 'All',
  failed: 'Failing',
  unchecked: 'Unchecked',
  'never-run': 'Never run',
  passed: 'Passing',
};

/** Rows per page of the table. */
export const CONTRACTS_PAGE_SIZE = 25;

/** The longest search text REST accepts. */
export const MAX_SEARCH_LENGTH = 200;

/** The longest page cursor REST accepts. */
export const MAX_CURSOR_LENGTH = 1000;

/** The most contracts the summary reads (ten REST pages of 100). */
export const SUMMARY_MAX_CONTRACTS = 1000;

/** The landing's state, as the address carries it. */
export interface OverviewQuery {
  q: string;
  filter: ContractFilter;
  /** REST's `next_cursor` of the page before, or `null` for the first page. */
  cursor: string | null;
  /** What in the address could not be used, worded for a notice (never dropped silently). */
  problems: string[];
}

/**
 * Read the landing's address.
 *
 * An unknown filter or an unusable cursor falls back to its default **and says so** in `problems`;
 * an over-long search is cut to {@link MAX_SEARCH_LENGTH} and says so too.
 *
 * @param query - The page's search parameters.
 * @returns The query.
 */
export function readOverviewQuery(query: Record<string, string | string[] | undefined>): OverviewQuery {
  const problems: string[] = [];
  const one = (key: string): string | null => {
    const value = query[key];
    if (Array.isArray(value)) {
      problems.push(`The ${key} parameter was given more than once; the first one is used.`);
      return value[0] ?? null;
    }
    return typeof value === 'string' ? value : null;
  };
  let q = (one('q') ?? '').trim();
  if (q.length > MAX_SEARCH_LENGTH) {
    problems.push(`The search is longer than ${MAX_SEARCH_LENGTH} characters, so it was shortened.`);
    q = q.slice(0, MAX_SEARCH_LENGTH);
  }
  const rawFilter = one('filter');
  let filter: ContractFilter = 'all';
  if (rawFilter !== null && rawFilter !== '') {
    if ((CONTRACT_FILTERS as readonly string[]).includes(rawFilter)) filter = rawFilter as ContractFilter;
    else problems.push(`There is no filter called “${rawFilter}”, so every contract is shown.`);
  }
  const rawCursor = one('cursor');
  let cursor: string | null = null;
  if (rawCursor !== null && rawCursor !== '') {
    if (rawCursor.length <= MAX_CURSOR_LENGTH) cursor = rawCursor;
    else problems.push('The page in the address cannot be used, so the first page is shown.');
  }
  return { q, filter, cursor, problems };
}

/**
 * The landing's address for a state (defaults left out).
 *
 * @param state - The search, filter and page cursor.
 * @returns The route.
 */
export function overviewRoute(state: Partial<Omit<OverviewQuery, 'problems'>> = {}): string {
  const query = new URLSearchParams();
  if (state.q) query.set('q', state.q);
  if (state.filter && state.filter !== 'all') query.set('filter', state.filter);
  if (state.cursor) query.set('cursor', state.cursor);
  const rendered = query.toString();
  return rendered ? `${CONTRACTS_ROUTE}?${rendered}` : CONTRACTS_ROUTE;
}

// --- the proxies -------------------------------------------------------------------------------------------

/** The REST path of the list below `/v1/tenants/{slug}/` (no leading slash). */
export const LIST_PROXY_PATH = 'contracts';

/** The parameters the list proxy passes on, in this order. */
export const LIST_PARAMETERS = ['q', 'project', 'owner', 'label', 'verdict', 'state', 'limit', 'cursor'] as const;

/** The verdicts REST filters by. */
const VERDICTS: readonly ContractVerdict[] = ['passed', 'failed', 'unchecked', 'never-run'];

/** The longest project, owner or label REST accepts. */
const MAX_REF_LENGTH: Record<string, number> = { project: 200, owner: 200, label: 100 };

/**
 * What is wrong with a list-proxy query, or `null`.
 *
 * @param params - The browser's query string.
 * @returns The 400's message, or `null`.
 */
export function listQueryProblem(params: URLSearchParams): string | null {
  const allowed: readonly string[] = LIST_PARAMETERS;
  for (const key of new Set(params.keys())) {
    if (!allowed.includes(key)) return `Unsupported parameter ${key}: this read accepts ${allowed.join(', ')}.`;
    if (params.getAll(key).length > 1) return `The ${key} parameter is given more than once.`;
    const value = params.get(key) ?? '';
    if (!value.trim()) return `The ${key} parameter is empty.`;
    if (key === 'q' && value.length > MAX_SEARCH_LENGTH) {
      return `The q parameter is longer than ${MAX_SEARCH_LENGTH} characters.`;
    }
    if (key in MAX_REF_LENGTH && value.length > MAX_REF_LENGTH[key]) {
      return `The ${key} parameter is longer than ${MAX_REF_LENGTH[key]} characters.`;
    }
    if (key === 'state' && value !== 'live' && value !== 'deleted') return 'The state parameter must be live or deleted.';
    if (key === 'verdict' && !(VERDICTS as readonly string[]).includes(value)) {
      return `The verdict parameter must be one of ${VERDICTS.join(', ')}.`;
    }
    if (key === 'limit' && !isIntegerIn(value, 1, 100)) return 'The limit parameter must be a whole number from 1 to 100.';
    if (key === 'cursor' && value.length > MAX_CURSOR_LENGTH) {
      return `The cursor parameter is longer than ${MAX_CURSOR_LENGTH} characters.`;
    }
  }
  return null;
}

/** Whether a string is a whole number in a range. */
function isIntegerIn(value: string, min: number, max: number): boolean {
  if (!/^\d+$/.test(value)) return false;
  const parsed = Number(value);
  return parsed >= min && parsed <= max;
}

/**
 * The REST path of a checked list query, parameters in a fixed order.
 *
 * @param params - The checked query.
 * @returns The path with its query.
 */
export function listProxyPath(params: URLSearchParams): string {
  const query = new URLSearchParams();
  for (const key of LIST_PARAMETERS) {
    const value = params.get(key);
    if (value) query.set(key, value.trim());
  }
  const rendered = query.toString();
  return rendered ? `${LIST_PROXY_PATH}?${rendered}` : LIST_PROXY_PATH;
}

/**
 * The browser's list query for one state of the landing.
 *
 * @param state - The search, filter and page cursor.
 * @returns The proxy's query string (no `?`).
 */
export function listQuery(state: Pick<OverviewQuery, 'q' | 'filter' | 'cursor'>): string {
  const query = new URLSearchParams();
  if (state.q) query.set('q', state.q);
  if (state.filter !== 'all') query.set('verdict', state.filter);
  query.set('limit', String(CONTRACTS_PAGE_SIZE));
  if (state.cursor) query.set('cursor', state.cursor);
  return query.toString();
}

/**
 * Fold pages of the list into the landing's summary.
 *
 * @param rows - Every contract read, in REST's order.
 * @param truncated - Whether more contracts exist than were read.
 * @returns The counts and the named contracts per strip category.
 */
export function summarize(rows: readonly ContractRow[], truncated: boolean): ContractsSummary {
  const verdicts: Record<ContractVerdict, number> = { passed: 0, failed: 0, unchecked: 0, 'never-run': 0 };
  const attention: ContractsSummary['attention'] = { failed: [], unchecked: [], 'never-run': [] };
  const projects = new Set<string>();
  let cases = 0;
  for (const row of rows) {
    const verdict: ContractVerdict = (VERDICTS as readonly string[]).includes(row.latest_verdict)
      ? row.latest_verdict
      : 'never-run';
    verdicts[verdict] += 1;
    cases += row.revision?.case_count ?? 0;
    if (row.project?.id) projects.add(row.project.id);
    if (verdict !== 'passed' && attention[verdict].length < 3) {
      attention[verdict].push({ slug: row.slug, name: row.name, project: row.project?.name ?? null });
    }
  }
  return { contracts: rows.length, cases, verdicts, projects: projects.size, attention, truncated };
}

/** The page size the summary reads REST with. */
const SUMMARY_PAGE = 100;

/**
 * Pass one checked list read through to REST.
 *
 * @param call - The REST call as the signed-in user.
 * @param params - The checked query ({@link listQueryProblem} found nothing).
 * @returns REST's page, or its refusal as `{ success: false, error }`.
 */
export async function readListPage(call: RestCall, params: URLSearchParams): Promise<ProxyAnswer> {
  const answer = await call('GET', listProxyPath(params));
  if (!answer) return { status: 503, body: { success: false, error: CONTRACTS_UNAVAILABLE } };
  if (answer.status >= 400) return refusal(answer.status, answer.body);
  return { status: 200, body: answer.body as Record<string, unknown> };
}

/**
 * Read the workspace's live contracts, page by page, into the landing's summary.
 *
 * Reads at most {@link SUMMARY_MAX_CONTRACTS} (ten pages of 100); past that the summary says it
 * is `truncated`, and the page says so rather than showing a short count as the whole.
 *
 * @param call - The REST call as the signed-in user.
 * @returns The summary, or REST's refusal.
 */
export async function readSummary(call: RestCall): Promise<ProxyAnswer> {
  const rows: ContractRow[] = [];
  let cursor: string | null = null;
  do {
    const query = new URLSearchParams({ limit: String(SUMMARY_PAGE) });
    if (cursor) query.set('cursor', cursor);
    const answer = await call('GET', listProxyPath(query));
    if (!answer) return { status: 503, body: { success: false, error: CONTRACTS_UNAVAILABLE } };
    if (answer.status >= 400) return refusal(answer.status, answer.body);
    const page = answer.body as Partial<ContractPage> | null;
    rows.push(...(Array.isArray(page?.items) ? page.items : []));
    cursor = typeof page?.next_cursor === 'string' && page.next_cursor ? page.next_cursor : null;
  } while (cursor && rows.length < SUMMARY_MAX_CONTRACTS);
  return { status: 200, body: { ...summarize(rows.slice(0, SUMMARY_MAX_CONTRACTS), cursor !== null) } };
}

/**
 * What is wrong with a summary query, or `null`: it takes `summary=1` and nothing else.
 *
 * @param params - The browser's query string.
 * @returns The 400's message, or `null`.
 */
export function summaryQueryProblem(params: URLSearchParams): string | null {
  const extra = [...new Set(params.keys())].find((key) => key !== 'summary');
  if (extra) return `The summary read takes no other parameter (${extra} was given).`;
  if (params.getAll('summary').length !== 1 || params.get('summary') !== '1') return 'The summary parameter must be 1.';
  return null;
}

// --- wording ------------------------------------------------------------------------------------------------

/** How each verdict reads, and the badge status that colours it. */
export const VERDICT_TEXT: Record<ContractVerdict, { label: string; status: string }> = {
  failed: { label: 'Failed', status: 'failed' },
  unchecked: { label: 'Passed, some unchecked', status: 'warn' },
  'never-run': { label: 'Not run', status: 'unknown' },
  passed: { label: 'Passed', status: 'passed' },
};

/**
 * How a verdict reads; an unknown value reads as **Not run**.
 *
 * @param verdict - The verdict.
 * @returns The label and badge status.
 */
export function verdictText(verdict: string): { label: string; status: string } {
  return VERDICT_TEXT[verdict as ContractVerdict] ?? VERDICT_TEXT['never-run'];
}

/**
 * A version policy as the table's **Checked against** column reads it.
 *
 * @param policy - `pinned:<version>`, `latest-published` or `every-version`.
 * @returns E.g. `Pinned to 3.0.2`, `Latest published version`, `Every version, drafts included`.
 */
export function policyText(policy: string): string {
  if (policy === 'latest-published') return 'Latest published version';
  if (policy === 'every-version') return 'Every version, drafts included';
  if (policy.startsWith('pinned:') && policy.length > 'pinned:'.length) return `Pinned to ${policy.slice(7)}`;
  return policy || '—';
}

/**
 * The second line of a contract's cell: cases, profile and reading.
 *
 * @param row - The contract.
 * @returns E.g. `14 cases · balanced · provider reading`.
 */
export function contractSubline(row: Pick<ContractRow, 'revision' | 'profile' | 'mode'>): string {
  const count = row.revision?.case_count ?? 0;
  const parts = [`${count} ${count === 1 ? 'case' : 'cases'}`];
  if (row.profile) parts.push(row.profile);
  if (row.mode) parts.push(`${row.mode} reading`);
  return parts.join(' · ');
}

/**
 * When something happened, as the table prints it: `2026-11-24 14:05 UTC`, or `never`.
 *
 * UTC on purpose — the same row reads the same for every viewer and in every screenshot.
 *
 * @param iso - An ISO-8601 timestamp.
 * @returns The short form.
 */
export function formatRunWhen(iso: string | null | undefined): string {
  if (!iso) return 'never';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return 'never';
  return `${date.toISOString().slice(0, 16).replace('T', ' ')} UTC`;
}

/**
 * A list of names as a sentence: `A`, `A and B`, `A, B and 2 more`.
 *
 * @param names - The named contracts.
 * @param total - How many contracts the category holds.
 * @returns The sentence fragment.
 */
export function nameList(names: readonly string[], total: number): string {
  const more = total - names.length;
  if (more > 0) return `${names.join(', ')} and ${more} more`;
  if (names.length <= 1) return names.join('');
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
}

// --- the status strip ------------------------------------------------------------------------------------------

/** One status of the strip, before it is drawn. */
export interface OverviewStatus {
  id: 'failed' | 'unchecked' | 'never-run';
  tone: 'danger' | 'warn';
  label: string;
  title: string;
  body: string;
  /** The filter chip that lists the category. */
  filter: ContractFilter;
}

/**
 * The strip's statuses: failing contracts, contracts with cases that match no operation, and
 * contracts never run — each only when there is one. An empty list means the strip is absent.
 *
 * @param summary - The landing's summary.
 * @returns The statuses, in reading order.
 */
export function overviewStatuses(summary: ContractsSummary): OverviewStatus[] {
  const { verdicts, attention } = summary;
  const names = (key: keyof ContractsSummary['attention']) =>
    nameList(
      attention[key].map((item) => item.name),
      verdicts[key],
    );
  const out: OverviewStatus[] = [];
  if (verdicts.failed > 0) {
    out.push({
      id: 'failed',
      tone: 'danger',
      label: `${verdicts.failed} failing`,
      title: `${names('failed')} ${verdicts.failed === 1 ? 'fails' : 'fail'} on the newest run.`,
      body: 'Open the contract to read which cases differ from the spec, and how.',
      filter: 'failed',
    });
  }
  if (verdicts.unchecked > 0) {
    out.push({
      id: 'unchecked',
      tone: 'warn',
      label: `${verdicts.unchecked} with cases that match no operation`,
      title: `${names('unchecked')} ${verdicts.unchecked === 1 ? 'has' : 'have'} cases that match no operation.`,
      body: 'Those cases are saved, but read “unchecked” until you pick their operation.',
      filter: 'unchecked',
    });
  }
  if (verdicts['never-run'] > 0) {
    out.push({
      id: 'never-run',
      tone: 'warn',
      label: `${verdicts['never-run']} never run`,
      title: `${names('never-run')} ${verdicts['never-run'] === 1 ? 'has' : 'have'} never been run.`,
      body: 'Run a contract from the CLI or CI to get its first verdict.',
      filter: 'never-run',
    });
  }
  return out;
}

// --- Start something ------------------------------------------------------------------------------------------

/** One entry point. A shipped screen has a `route`; an action with no screen yet has its `command`. */
export interface WayIn {
  id: string;
  title: string;
  description: string;
  route?: string;
  /** The `apiome contract` command, for an action whose screen ships later in SCT-EPIC-6. */
  command?: string;
}

/** A group of entry points, by who is asking. */
export interface WayInGroup {
  id: string;
  title: string;
  ways: readonly WayIn[];
}

/** Check one payload against a version, from a file. */
export const CHECK_COMMAND = 'apiome contract check exchange.json --project <project> --version <version>';

/** Create or update saved contracts from contract files. */
export const PUSH_COMMAND = 'apiome contract push ./contracts';

/** Run a folder of contract files in CI. */
export const TEST_COMMAND = 'apiome contract test ./contracts';

/** Check a recorded trace against an Arazzo workflow. */
export const TRACE_COMMAND =
  'apiome contract trace checkout.har --project <project> --version <version> --workflow <workflow>';

/** List the saved contracts — what the table shows. */
export const LIST_COMMAND = 'apiome contract list';

/**
 * "Start something", grouped by who is asking (the mockup's three cards). **Check a payload** opens
 * its page (SCT-6.2); **New contract** and **Import contract files** open their dialogs on the
 * Contracts list (SCT-6.3); **Run history** opens the Runs page (SCT-6.5); **Check a workflow trace**
 * opens its page (SCT-6.6). **Test contracts in CI** is a command.
 */
export const WAYS_IN: readonly WayInGroup[] = [
  {
    id: 'payload',
    title: 'I have a payload',
    ways: [
      {
        id: 'check',
        title: 'Check a payload',
        description: 'A request, a response, curl or a HAR. Nothing is saved.',
        route: `${CONTRACTS_ROUTE}/check`,
      },
      {
        id: 'trace',
        title: 'Check a workflow trace',
        description: 'A recorded sequence of calls against an Arazzo workflow.',
        route: `${CONTRACTS_ROUTE}/workflows`,
      },
    ],
  },
  {
    id: 'keep',
    title: 'I want to keep it working',
    ways: [
      {
        id: 'new',
        title: 'New contract',
        description: 'Name your cases and the versions they must hold against.',
        route: `${CONTRACTS_ROUTE}/contracts/new`,
      },
      {
        id: 'import',
        title: 'Import contract files',
        description: '.contract.yaml files from your repository.',
        route: `${CONTRACTS_ROUTE}/contracts?import=1`,
      },
    ],
  },
  {
    id: 'pipeline',
    title: 'I run the pipeline',
    ways: [
      {
        id: 'ci',
        title: 'Test contracts in CI',
        description: 'apiome contract test, in any pipeline.',
        command: TEST_COMMAND,
      },
      {
        id: 'runs',
        title: 'Run history',
        description: 'Every run of a contract, from the CLI and CI.',
        route: `${CONTRACTS_ROUTE}/runs`,
      },
    ],
  },
];

/** One action of a table row's ⋯ menu: the command that does it, until its screen ships. */
export interface RowCommand {
  id: 'show' | 'run' | 'runs' | 'download';
  label: string;
  description: string;
  command: string;
  /** The screen that does it, once it ships: the row opens it instead of the command. */
  route?: string;
  /** Changes something, so a read-only role does not see it. */
  writes: boolean;
}

/**
 * The ⋯ menu of one contract's row.
 *
 * @param slug - The contract's handle.
 * @returns The actions, in the mockup's order. **Show the contract** opens its page (SCT-6.4); **Runs**
 *   opens the Runs page filtered to the contract (SCT-6.5).
 */
export function rowCommands(slug: string): RowCommand[] {
  return [
    {
      id: 'show',
      label: 'Show the contract',
      description: 'Its settings, cases and latest verdicts.',
      command: `apiome contract show ${slug}`,
      route: `${CONTRACTS_ROUTE}/contracts/${encodeURIComponent(slug)}`,
      writes: false,
    },
    {
      id: 'run',
      label: 'Run now',
      description: 'Check every case against the versions its policy names.',
      command: `apiome contract test --contract ${slug}`,
      writes: true,
    },
    {
      id: 'runs',
      label: 'Runs',
      description: 'Every run of this contract, newest first.',
      command: `apiome contract runs list ${slug}`,
      route: `${CONTRACTS_ROUTE}/runs?contract=${encodeURIComponent(slug)}`,
      writes: false,
    },
    {
      id: 'download',
      label: 'Download as a file',
      description: 'The contract as a .contract.yaml file to keep in a repository.',
      command: `apiome contract pull ${slug}`,
      writes: false,
    },
  ];
}
