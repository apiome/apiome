/**
 * The run pages' model — SCT-6.5 (#7407): the address, the BFF checks, and how a run reads (banner,
 * stamps, tiles, cases worst first, the comparison with the run before it), against REST answers
 * **recorded from the real routes** (`tests/fixtures/contracts-runs-answers.json`, see
 * `apiome-rest/tests/test_contract_runs_ui_answers_db.py`).
 */

import recordedAnswers from './fixtures/contracts-runs-answers.json';
import { pickRunBody } from '../lib/contracts-list';
import {
  RUNS_ROUTE,
  changeSide,
  compareBlocker,
  compareRuns,
  downloadBlocker,
  durationText,
  filterRunCases,
  hasFilters,
  historyVerdict,
  pickDownloadFormat,
  pickWorkspaceRunsQuery,
  readRunDetail,
  readRunsQuery,
  runAgainCommand,
  runBanner,
  runCaseRows,
  runCasesCell,
  runCommandSurfaces,
  runRoute,
  runStamps,
  runTiles,
  runsCommandSurfaces,
  runsRoute,
  shortStamp,
  sinceOf,
  workspaceRunsQuery,
  type RunDetail,
  type RunFull,
  type WorkspaceRun,
} from '../lib/contracts-runs';
import { readWorkspaceRuns } from '../lib/contracts-runs-proxy';

type Recorded = { status: number; body: unknown };
const recorded = recordedAnswers as unknown as Record<string, Recorded>;
const detail = (name: string): RunDetail => readRunDetail(recorded[name].body)!;
const FAILED = detail('run-failed');
const PREVIOUS = detail('run-previous');
const PASSED = detail('run-passed');
const UNCHECKED = detail('run-unchecked');
const RUNNING = detail('run-running');
const NOW = new Date(Date.UTC(2026, 11, 1, 12));

describe('the address', () => {
  it('reads the filters, keeping what it can and naming what it cannot', () => {
    expect(readRunsQuery({})).toEqual({
      contract: '',
      project: '',
      version: '',
      verdict: 'all',
      trigger: 'all',
      date: '30d',
      cursor: '',
      problems: [],
    });
    const read = readRunsQuery({ contract: 'mobile-checkout', project: 'petstore', version: '2.0.0', verdict: 'failed', trigger: 'cli', date: '7d', cursor: 'abc' });
    expect(read).toMatchObject({ contract: 'mobile-checkout', project: 'petstore', version: '2.0.0', verdict: 'failed', trigger: 'cli', date: '7d', cursor: 'abc', problems: [] });
    expect(readRunsQuery({ contract: 'Not A Slug', verdict: 'nope', trigger: 'nightly', date: 'ever' }).problems).toEqual([
      '“Not A Slug” is not a contract handle.',
      '“nope” is not a verdict.',
      '“nightly” is not a trigger.',
      '“ever” is not a date range.',
    ]);
    expect(readRunsQuery({ version: 'x'.repeat(256) })).toMatchObject({ version: '', problems: ['A filter in the address is too long.'] });
  });

  it('writes the address back, leaving defaults out', () => {
    expect(runsRoute()).toBe(RUNS_ROUTE);
    expect(runsRoute({ contract: 'mobile-checkout', verdict: 'failed', date: '30d', trigger: 'all' })).toBe(`${RUNS_ROUTE}?contract=mobile-checkout&verdict=failed`);
    expect(runsRoute({ date: 'any', cursor: 'c1' })).toBe(`${RUNS_ROUTE}?date=any&cursor=c1`);
    expect(runRoute('mobile-checkout', 148)).toBe('/ade/dashboard/contracts/runs/mobile-checkout/148');
    expect(runRoute('mobile-checkout', 148, 3)).toBe('/ade/dashboard/contracts/runs/mobile-checkout/148?case=3');
  });

  it('turns the date filter into a start time, and the filters into the BFF query', () => {
    expect(sinceOf('any', NOW)).toBeNull();
    expect(sinceOf('today', NOW)).toBe('2026-12-01T00:00:00.000Z');
    expect(sinceOf('7d', NOW)).toBe('2026-11-24T12:00:00.000Z');
    expect(sinceOf('30d', NOW)).toBe('2026-11-01T12:00:00.000Z');
    const state = readRunsQuery({ contract: 'mobile-checkout', verdict: 'failed', trigger: 'manual', version: '2.0.0', project: 'petstore', cursor: 'c1' });
    expect(workspaceRunsQuery(state, NOW)).toBe(
      'limit=25&contract=mobile-checkout&project=petstore&version=2.0.0&verdict=failed&trigger=manual&since=2026-11-01T12%3A00%3A00.000Z&cursor=c1',
    );
    expect(workspaceRunsQuery(readRunsQuery({ date: 'any' }), NOW)).toBe('limit=25');
    expect(hasFilters(readRunsQuery({}))).toBe(false);
    expect(hasFilters(readRunsQuery({ date: 'any' }))).toBe(true);
    expect(hasFilters(readRunsQuery({ verdict: 'failed' }))).toBe(true);
  });
});

describe('the BFF checks', () => {
  it('passes a good workspace query through and refuses what REST would not take', () => {
    const good = new URLSearchParams('contract=mobile-checkout&project=petstore&version=2.0.0&verdict=running&trigger=cli&since=2026-11-01T12:00:00.000Z&limit=25&cursor=abc');
    expect(pickWorkspaceRunsQuery(good)).toEqual({
      ok: true,
      value: 'contract=mobile-checkout&project=petstore&version=2.0.0&cursor=abc&verdict=running&trigger=cli&since=2026-11-01T12%3A00%3A00.000Z&limit=25',
    });
    expect(pickWorkspaceRunsQuery(new URLSearchParams(''))).toEqual({ ok: true, value: '' });
    const refused = (query: string) => {
      const picked = pickWorkspaceRunsQuery(new URLSearchParams(query));
      return picked.ok ? null : picked.error;
    };
    expect(refused('state=deleted')).toBe('state is not a parameter of this request.');
    expect(refused('verdict=a&verdict=b')).toBe('The verdict parameter is given more than once.');
    expect(refused('contract=Not%20A%20Slug')).toBe('contract must be a contract handle.');
    expect(refused('verdict=all')).toBe('verdict must be one of failed, unchecked, passed, running, error.');
    expect(refused('trigger=nightly')).toBe('trigger must be one of manual, cli, publish, schedule, draft-change.');
    expect(refused('since=yesterday')).toBe('since must be an ISO date and time.');
    expect(refused('limit=101')).toBe('limit must be a number from 1 to 100.');
    expect(refused('limit=0')).toBe('limit must be a number from 1 to 100.');
    expect(refused(`version=${'x'.repeat(256)}`)).toBe('version is longer than 255 characters.');
  });

  it('reads a download format, and a run body with a strictness override', () => {
    expect(pickDownloadFormat(new URLSearchParams('format=junit'))).toEqual({
      ok: true,
      value: { id: 'junit', label: 'JUnit XML', accept: 'application/junit+xml', extension: 'xml' },
    });
    expect(pickDownloadFormat(new URLSearchParams('format=markdown'))).toMatchObject({ ok: true, value: { accept: 'text/markdown', extension: 'md' } });
    expect(pickDownloadFormat(new URLSearchParams('format=sarif'))).toEqual({ ok: false, error: 'format must be one of junit, json, markdown.' });
    expect(pickDownloadFormat(new URLSearchParams('format=json&x=1'))).toEqual({ ok: false, error: 'x is not a parameter of this request.' });
    expect(pickRunBody({ version: '1.0.0', profile: 'strict' })).toEqual({ ok: true, value: { version: '1.0.0', profile: 'strict' } });
  });

  it('proxies the workspace list as the signed-in user', async () => {
    const asked: string[] = [];
    const call = async (method: string, path: string) => {
      asked.push(`${method} ${path}`);
      return recorded.runs;
    };
    const answer = await readWorkspaceRuns(call, 'limit=25');
    expect(asked).toEqual(['GET contracts/runs?limit=25']);
    expect(answer.status).toBe(200);
    expect(answer.body).toMatchObject({ success: true, next_cursor: null });
    expect(await readWorkspaceRuns(async () => null, '')).toEqual({ status: 503, body: { success: false, error: expect.stringContaining('unavailable') } });
    expect(await readWorkspaceRuns(async () => ({ status: 422, body: { detail: { code: 'contracts-run-invalid', message: 'not a cursor from this list' } } }), 'cursor=x')).toEqual({
      status: 422,
      body: { success: false, error: 'not a cursor from this list', code: 'contracts-run-invalid' },
    });
  });
});

describe('a run in the history', () => {
  const rows = (recorded.runs.body as { items: WorkspaceRun[] }).items;

  it('reads each recorded run: verdict, cases and duration', () => {
    expect(rows.map((run) => [run.contract_slug, run.number, historyVerdict(run).label, runCasesCell(run), durationText(run.duration_ms)])).toEqual([
      ['big-checkout', 1, 'Running', '0 / 3', '—'],
      ['mobile-checkout', 2, 'Failed', '2 / 4', '12 ms'],
      ['partner-refunds', 1, 'Passed, 1 unchecked', '1 / 2', '12 ms'],
      ['pets-smoke', 1, 'Passed', '1 / 1', '12 ms'],
      ['mobile-checkout', 1, 'Failed', '2 / 4', '12 ms'],
    ]);
    expect(rows[2]).toMatchObject({ trigger: 'cli', message: 'build 2211', project_name: 'Pets' });
    expect(historyVerdict({ ...rows[1], state: 'error', verdict: null })).toEqual({ label: 'Could not run', status: 'failed' });
  });

  it('formats durations and stamps', () => {
    expect(durationText(null)).toBe('—');
    expect(durationText(320)).toBe('320 ms');
    expect(durationText(1400)).toBe('1.4 s');
    expect(durationText(125_000)).toBe('2 min 5 s');
    expect(durationText(120_000)).toBe('2 min');
    expect(shortStamp('7c4e00000000a1')).toBe('sha256:7c4e…a1');
  });
});

describe('one run', () => {
  it('reads a finished run with its report and case ids, and a running one without', () => {
    expect(FAILED.run.number).toBe(2);
    expect(FAILED.report?.entries).toHaveLength(4);
    expect(FAILED.caseIds.every((id) => typeof id === 'string')).toBe(true);
    expect(RUNNING.run.state).toBe('running');
    expect(RUNNING.report).toBeNull();
    expect(readRunDetail({ nope: true })).toBeNull();
  });

  it('says what happened in the banner, for every state', () => {
    expect(runBanner(FAILED.run, FAILED.report, PREVIOUS.run)).toEqual({
      tone: 'danger',
      title: 'Failed — 1 of 4 cases do not fit 2.0.0.',
      body: 'The most common error is response.body.schema (1).',
    });
    expect(runBanner(PASSED.run, PASSED.report)).toEqual({ tone: 'ok', title: 'Passed — every enabled case fits 1.0.0.', body: null });
    expect(runBanner(UNCHECKED.run, UNCHECKED.report)).toEqual({
      tone: 'warn',
      title: '1 of 2 cases were not checked against 1.0.0.',
      body: 'Wallet top-up: no path template fits /wallet/top-ups.',
    });
    expect(runBanner(RUNNING.run, null)).toEqual({ tone: 'accent', title: 'Checking 0 of 3 cases…', body: 'The page follows the run until it ends.' });
    const broken: RunFull = { ...FAILED.run, state: 'error', verdict: null, error: 'The spec could not be read.' };
    expect(runBanner(broken, null)).toEqual({ tone: 'danger', title: 'The run could not finish.', body: 'The spec could not be read.' });
    // The run before it is named when its verdict differs.
    expect(runBanner(PASSED.run, PASSED.report, FAILED.run).body).toBe('The previous run, against 2.0.0, failed.');
  });

  it('names exactly what was checked, and counts the cases', () => {
    expect(runStamps(FAILED.run).map((stamp) => `${stamp.label} ${stamp.value}`)).toEqual([
      'Version 2.0.0',
      `Spec stamp ${shortStamp(FAILED.run.spec_sha256)}`,
      'Contract r1',
      'Started by Manual · ada@example.com',
      'Checked Balanced · provider',
      'Took 12 ms',
      'Started 2026-12-01 10:00 UTC',
    ]);
    expect(runTiles(FAILED.run).map((tile) => [tile.label, tile.value])).toEqual([
      ['Passed', 2],
      ['Failed', 1],
      ['Unchecked', 1],
      ['Disabled', 0],
    ]);
    expect(runTiles(RUNNING.run).map((tile) => tile.value)).toEqual([null, null, null, 0]);
  });

  it('lists the cases worst first, with their operation and findings', () => {
    const rows = runCaseRows(FAILED.report!);
    expect(rows.map((row) => [row.name, row.operation, row.verdict, row.findings])).toEqual([
      ['Read a pet', 'GET /pets/{id}', 'failed', '1 error'],
      ['Wallet top-up', 'POST /wallet/top-ups', 'unchecked', 'no operation'],
      ['Read a pet with a text id', 'GET /pets/{id}', 'passed', '—'],
      ['Reject an id that is not a number', 'GET /pets/{id}', 'passed', 'rejected as expected'],
    ]);
    expect(filterRunCases(rows, 'failed').map((row) => row.name)).toEqual(['Read a pet']);
    expect(filterRunCases(rows, 'unchecked').map((row) => row.name)).toEqual(['Wallet top-up']);
    expect(filterRunCases(rows, 'all')).toHaveLength(4);
  });
});

describe('compare with the previous run', () => {
  it('lists the cases whose verdict changed, worst change first', () => {
    const comparison = compareRuns(FAILED, PREVIOUS);
    expect(comparison.title).toBe('#2 against #1');
    expect(comparison.subtitle).toBe('2.0.0 compared with 1.0.0 · same contract revision r1');
    expect(comparison.changed.map((change) => [change.name, change.from, change.to, change.index])).toEqual([
      ['Read a pet', 'passed', 'failed', 0],
      ['Read a pet with a text id', 'failed', 'passed', 1],
    ]);
    expect(comparison.kept).toBe(2);
    expect(compareRuns(FAILED, FAILED)).toMatchObject({ changed: [], kept: 4, subtitle: 'both against 2.0.0 · same contract revision r1 · same spec stamp' });
  });

  it('counts a case only in one run as added or removed', () => {
    const fewer: RunDetail = { ...PREVIOUS, report: { ...PREVIOUS.report!, entries: PREVIOUS.report!.entries.slice(0, 3) }, caseIds: PREVIOUS.caseIds.slice(0, 3) };
    const added = compareRuns(FAILED, fewer).changed.find((change) => change.name === 'Wallet top-up');
    expect(added).toEqual({ name: 'Wallet top-up', index: 3, from: 'absent', to: 'unchecked' });
    const removed = compareRuns(fewer, FAILED).changed.find((change) => change.name === 'Wallet top-up');
    expect(removed).toEqual({ name: 'Wallet top-up', index: null, from: 'unchecked', to: 'absent' });
    expect(changeSide('absent')).toBe('Not in the run');
    expect(changeSide('failed')).toBe('Failed');
  });

  it('says why Compare and Download wait', () => {
    expect(compareBlocker(RUNNING.run, undefined)).toBe('Available when the run ends.');
    expect(compareBlocker(PASSED.run, null)).toBe('This is the first run of this contract.');
    expect(compareBlocker(FAILED.run, PREVIOUS.run)).toBeNull();
    expect(compareBlocker(FAILED.run, { ...PREVIOUS.run, state: 'error' })).toBe('The run before this one did not finish.');
    expect(downloadBlocker(RUNNING.run)).toBe('Available when the run ends.');
    expect(downloadBlocker({ ...FAILED.run, state: 'error' })).toBe('The run did not finish, so it has no report.');
    expect(downloadBlocker(FAILED.run)).toBeNull();
  });
});

describe('the same, from anywhere', () => {
  it('names the commands of a run, Run again and the history', () => {
    expect(runAgainCommand('mobile-checkout', '2.0.0', '')).toBe('apiome contract test --contract mobile-checkout --version 2.0.0');
    expect(runAgainCommand('mobile-checkout', '', 'strict')).toBe('apiome contract test --contract mobile-checkout --profile strict');
    const run = runCommandSurfaces('mobile-checkout', 2, '2.0.0');
    expect(run[0].text).toContain('apiome contract runs show mobile-checkout 2 --format junit --out run-2.xml');
    expect(run[0].text).toContain('apiome contract test --contract mobile-checkout --version 2.0.0');
    expect(run[1].text).toContain('GET  /v1/tenants/{tenant}/contracts/mobile-checkout/runs/2   Accept: application/junit+xml');
    const history = runsCommandSurfaces({ contract: 'mobile-checkout', verdict: 'failed' });
    expect(history[0].text).toContain('apiome contract runs list mobile-checkout --verdict failed');
    expect(history[1].text).toBe('GET /v1/tenants/{tenant}/contracts/runs?contract=mobile-checkout&verdict=failed');
    expect(runsCommandSurfaces({ contract: '', verdict: 'all' })[1].text).toBe('GET /v1/tenants/{tenant}/contracts/runs');
  });
});
