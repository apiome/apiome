/**
 * The model of the **Contracts** landing — SCT-6.1 (#7403): the tab row, the address, the proxy's
 * parameter checks, the summary the strip and facts line read, and the wording.
 */

import fixture from './fixtures/contracts-overview.json';
import {
  CONTRACT_TESTING_TABS,
  CONTRACTS_ROUTE,
  SUMMARY_MAX_CONTRACTS,
  WAYS_IN,
  contractSubline,
  formatRunWhen,
  listProxyPath,
  listQuery,
  listQueryProblem,
  nameList,
  overviewRoute,
  overviewStatuses,
  policyText,
  readListPage,
  readOverviewQuery,
  readSummary,
  rowCommands,
  shippedTabs,
  summarize,
  summaryQueryProblem,
  verdictText,
  type ContractRow,
} from '../lib/contracts-overview';
import type { RestCall } from '../lib/contracts-proxy';

const ROWS = fixture.page.items as unknown as ContractRow[];

describe('the tab row', () => {
  it('names the six tabs of the mockup, in order, under the area route', () => {
    expect(CONTRACT_TESTING_TABS.map((tab) => tab.label)).toEqual([
      'Overview',
      'Check',
      'Contracts',
      'Runs',
      'Workflows',
      'Settings',
    ]);
    for (const tab of CONTRACT_TESTING_TABS) expect(tab.href.startsWith(CONTRACTS_ROUTE)).toBe(true);
    expect(CONTRACT_TESTING_TABS[0].href).toBe('/ade/dashboard/contracts');
  });

  it('draws only the screens that exist', () => {
    expect(shippedTabs().map((tab) => tab.id)).toEqual(['overview', 'check', 'contracts', 'runs', 'workflows', 'settings']);
    expect(shippedTabs(CONTRACT_TESTING_TABS.map((tab) => ({ ...tab, shipped: true })))).toHaveLength(6);
  });

  it('keeps every tab description to 14 words', () => {
    for (const tab of CONTRACT_TESTING_TABS) expect(tab.description.split(/\s+/).length).toBeLessThanOrEqual(14);
  });
});

describe('the address', () => {
  it('reads the search, the filter and the page cursor', () => {
    expect(readOverviewQuery({ q: ' checkout ', filter: 'failed', cursor: 'abc' })).toEqual({
      q: 'checkout',
      filter: 'failed',
      cursor: 'abc',
      problems: [],
    });
    expect(readOverviewQuery({})).toEqual({ q: '', filter: 'all', cursor: null, problems: [] });
  });

  it('reports what it could not use, and falls back', () => {
    const read = readOverviewQuery({ filter: 'red', q: ['a', 'b'], cursor: 'x'.repeat(1001) });
    expect(read.filter).toBe('all');
    expect(read.q).toBe('a');
    expect(read.cursor).toBeNull();
    expect(read.problems).toEqual([
      'The q parameter was given more than once; the first one is used.',
      'There is no filter called “red”, so every contract is shown.',
      'The page in the address cannot be used, so the first page is shown.',
    ]);
  });

  it('shortens an over-long search and says so', () => {
    const read = readOverviewQuery({ q: 'x'.repeat(250) });
    expect(read.q).toHaveLength(200);
    expect(read.problems[0]).toMatch(/shortened/);
  });

  it('writes the address with the defaults left out', () => {
    expect(overviewRoute()).toBe('/ade/dashboard/contracts');
    expect(overviewRoute({ q: 'pay', filter: 'all', cursor: null })).toBe('/ade/dashboard/contracts?q=pay');
    expect(overviewRoute({ filter: 'never-run', cursor: 'c2' })).toBe(
      '/ade/dashboard/contracts?filter=never-run&cursor=c2',
    );
  });

  it('asks the proxy for one page, the chip as REST’s verdict', () => {
    expect(listQuery({ q: '', filter: 'all', cursor: null })).toBe('limit=25');
    expect(listQuery({ q: 'pay', filter: 'unchecked', cursor: 'c2' })).toBe('q=pay&verdict=unchecked&limit=25&cursor=c2');
  });
});

describe('the list proxy’s checks', () => {
  const problem = (query: string) => listQueryProblem(new URLSearchParams(query));

  it('accepts every parameter REST knows', () => {
    expect(problem('')).toBeNull();
    expect(problem('q=pay&project=payments-api&owner=web&label=mobile&verdict=never-run&limit=100&cursor=x')).toBeNull();
  });

  it('refuses an unknown, repeated, empty or out-of-range parameter, naming it', () => {
    expect(problem('sort=name')).toMatch(/^Unsupported parameter sort/);
    expect(problem('state=archived')).toBe('The state parameter must be live or deleted.');
    expect(problem('q=a&q=b')).toBe('The q parameter is given more than once.');
    expect(problem('q=')).toBe('The q parameter is empty.');
    expect(problem('q=%20')).toBe('The q parameter is empty.');
    expect(problem(`q=${'x'.repeat(201)}`)).toBe('The q parameter is longer than 200 characters.');
    expect(problem(`label=${'x'.repeat(101)}`)).toBe('The label parameter is longer than 100 characters.');
    expect(problem('verdict=red')).toMatch(/^The verdict parameter must be one of passed, failed/);
    expect(problem('limit=0')).toMatch(/limit/);
    expect(problem('limit=101')).toMatch(/limit/);
    expect(problem('limit=2.5')).toMatch(/limit/);
    expect(problem(`cursor=${'x'.repeat(1001)}`)).toMatch(/cursor/);
  });

  it('builds REST’s path with the parameters in a fixed order', () => {
    expect(listProxyPath(new URLSearchParams(''))).toBe('contracts');
    expect(listProxyPath(new URLSearchParams('limit=25&q=pay&verdict=failed'))).toBe('contracts?q=pay&verdict=failed&limit=25');
  });

  it('takes summary=1 and nothing else for the summary', () => {
    expect(summaryQueryProblem(new URLSearchParams('summary=1'))).toBeNull();
    expect(summaryQueryProblem(new URLSearchParams('summary=1&q=x'))).toMatch(/q was given/);
    expect(summaryQueryProblem(new URLSearchParams('summary=yes'))).toBe('The summary parameter must be 1.');
    expect(summaryQueryProblem(new URLSearchParams('summary=1&summary=1'))).toBe('The summary parameter must be 1.');
  });
});

describe('the REST reads', () => {
  it('passes a list page through, and REST’s refusal as an error', async () => {
    const calls: string[] = [];
    const ok: RestCall = async (_method, path) => {
      calls.push(path);
      return { status: 200, body: fixture.page };
    };
    expect(await readListPage(ok, new URLSearchParams('verdict=failed&limit=25'))).toEqual({ status: 200, body: fixture.page });
    expect(calls).toEqual(['contracts?verdict=failed&limit=25']);

    const refused: RestCall = async () => ({ status: 403, body: { detail: 'Permission denied' } });
    expect(await readListPage(refused, new URLSearchParams())).toEqual({
      status: 403,
      body: { success: false, error: 'Permission denied' },
    });
    const down: RestCall = async () => null;
    expect((await readListPage(down, new URLSearchParams())).status).toBe(503);
  });

  it('pages through the list for the summary', async () => {
    const calls: string[] = [];
    const call: RestCall = async (_method, path) => {
      calls.push(path);
      return path.includes('cursor=')
        ? { status: 200, body: { items: ROWS.slice(3), next_cursor: null } }
        : { status: 200, body: { items: ROWS.slice(0, 3), next_cursor: 'n1' } };
    };
    const answer = await readSummary(call);
    expect(calls).toEqual(['contracts?limit=100', 'contracts?limit=100&cursor=n1']);
    expect(answer.status).toBe(200);
    expect(answer.body).toMatchObject({ contracts: 5, cases: 55, projects: 2, truncated: false });
  });

  it('stops at the cap and says the summary is truncated', async () => {
    let pages = 0;
    const row = ROWS[1];
    const call: RestCall = async () => {
      pages += 1;
      return { status: 200, body: { items: Array.from({ length: 100 }, () => row), next_cursor: `n${pages}` } };
    };
    const answer = await readSummary(call);
    expect(pages).toBe(SUMMARY_MAX_CONTRACTS / 100);
    expect(answer.body).toMatchObject({ contracts: SUMMARY_MAX_CONTRACTS, truncated: true });
  });

  it('answers REST’s refusal or absence mid-way', async () => {
    expect(await readSummary(async () => ({ status: 401, body: { detail: 'Sign in' } }))).toEqual({
      status: 401,
      body: { success: false, error: 'Sign in' },
    });
    expect((await readSummary(async () => null)).status).toBe(503);
  });
});

describe('the summary and the strip', () => {
  it('counts verdicts, cases and projects, naming the contracts that need you', () => {
    const summary = summarize(ROWS, false);
    expect(summary.verdicts).toEqual({ passed: 2, failed: 1, unchecked: 1, 'never-run': 1 });
    expect(summary.cases).toBe(55);
    expect(summary.projects).toBe(2);
    expect(summary.attention.failed).toEqual([{ slug: 'mobile-checkout', name: 'Mobile checkout', project: 'Payments API' }]);
  });

  it('reads an unknown verdict as never run', () => {
    const odd = { ...ROWS[1], latest_verdict: 'odd' } as unknown as ContractRow;
    expect(summarize([odd], false).verdicts['never-run']).toBe(1);
  });

  it('draws failing, unchecked and never-run statuses, worst first, only when present', () => {
    const statuses = overviewStatuses(summarize(ROWS, false));
    expect(statuses.map((status) => [status.id, status.tone, status.label])).toEqual([
      ['failed', 'danger', '1 failing'],
      ['unchecked', 'warn', '1 with cases that match no operation'],
      ['never-run', 'warn', '1 never run'],
    ]);
    expect(statuses[0].title).toBe('Mobile checkout fails on the newest run.');
    expect(overviewStatuses(summarize([ROWS[1]], false))).toEqual([]);
  });

  it('names at most three contracts and counts the rest', () => {
    const failed = Array.from({ length: 5 }, (_, n) => ({ ...ROWS[3], slug: `f${n}`, name: `F${n}` }));
    const summary = summarize(failed, false);
    expect(summary.attention.failed).toHaveLength(3);
    expect(overviewStatuses(summary)[0].title).toBe('F0, F1, F2 and 2 more fail on the newest run.');
  });

  it('lists names as a sentence', () => {
    expect(nameList([], 0)).toBe('');
    expect(nameList(['A'], 1)).toBe('A');
    expect(nameList(['A', 'B', 'C'], 3)).toBe('A, B and C');
  });
});

describe('wording', () => {
  it('reads a verdict, falling back to Not run', () => {
    expect(verdictText('failed')).toEqual({ label: 'Failed', status: 'failed' });
    expect(verdictText('passed').status).toBe('passed');
    expect(verdictText('whatever').label).toBe('Not run');
  });

  it('reads a version policy', () => {
    expect(policyText('latest-published')).toBe('Latest published version');
    expect(policyText('every-version')).toBe('Every version, drafts included');
    expect(policyText('pinned:3.0.2')).toBe('Pinned to 3.0.2');
    expect(policyText('pinned:')).toBe('pinned:');
    expect(policyText('')).toBe('—');
  });

  it('reads the contract cell’s second line', () => {
    expect(contractSubline(ROWS[3])).toBe('14 cases · balanced · provider reading');
    expect(contractSubline({ revision: { number: null, case_count: 1 }, profile: '', mode: '' })).toBe('1 case');
  });

  it('prints a run time in UTC, or never', () => {
    expect(formatRunWhen('2026-12-01T08:58:00Z')).toBe('2026-12-01 08:58 UTC');
    expect(formatRunWhen(null)).toBe('never');
    expect(formatRunWhen('not a date')).toBe('never');
  });
});

describe('the ways in and the row menu', () => {
  it('gives every entry point a command until its screen ships', () => {
    const ways = WAYS_IN.flatMap((group) => group.ways);
    expect(ways.map((way) => way.id)).toEqual(['check', 'trace', 'new', 'import', 'ci', 'runs']);
    for (const way of ways) {
      expect(way.route ?? way.command).toBeTruthy();
      if (way.command) expect(way.command.startsWith('apiome contract ')).toBe(true);
    }
  });

  it('opens New contract and Import contract files on the Contracts list (SCT-6.3)', () => {
    const ways = Object.fromEntries(WAYS_IN.flatMap((group) => group.ways).map((way) => [way.id, way]));
    expect(ways.new.route).toBe('/ade/dashboard/contracts/contracts/new');
    expect(ways.import.route).toBe('/ade/dashboard/contracts/contracts?import=1');
    expect(ways.new.command).toBeUndefined();
    expect(ways.import.command).toBeUndefined();
  });

  it('opens Run history on the Runs page (SCT-6.5)', () => {
    const ways = Object.fromEntries(WAYS_IN.flatMap((group) => group.ways).map((way) => [way.id, way]));
    expect(ways.runs.route).toBe('/ade/dashboard/contracts/runs');
    expect(ways.runs.command).toBeUndefined();
    // SCT-6.6: the trace check has its page.
    expect(ways.trace).toMatchObject({ route: '/ade/dashboard/contracts/workflows' });
    expect(ways.trace.command).toBeUndefined();
  });

  it('names one command per row action, the run marked as a write, and opens the contract’s page', () => {
    const commands = rowCommands('mobile-checkout');
    // SCT-6.4: Show the contract has its screen; SCT-6.5: Runs opens the Runs page for the contract.
    expect(commands.map((item) => item.route)).toEqual([
      '/ade/dashboard/contracts/contracts/mobile-checkout',
      undefined,
      '/ade/dashboard/contracts/runs?contract=mobile-checkout',
      undefined,
    ]);
    expect(commands.map((item) => [item.id, item.command, item.writes])).toEqual([
      ['show', 'apiome contract show mobile-checkout', false],
      ['run', 'apiome contract test --contract mobile-checkout', true],
      ['runs', 'apiome contract runs list mobile-checkout', false],
      ['download', 'apiome contract pull mobile-checkout', false],
    ]);
  });
});
