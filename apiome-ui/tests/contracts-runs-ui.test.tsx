/**
 * The run pages — SCT-6.5 (#7407): one run (`run.html`) and every run of the workspace (`runs.html`).
 *
 * Against REST answers **recorded from the real routes** (`tests/fixtures/contracts-runs-answers.json`,
 * see `apiome-rest/tests/test_contract_runs_ui_answers_db.py`), passed through the BFF's answer shape:
 * * a **failed** run: banner, stamps, tiles, cases worst first, a case opened in the Check page's result
 *   view (spec fragment beside what the case has), axe and the page gates;
 * * **compare** with the previous run: the cases whose verdict changed; the first run cannot compare;
 * * a **passed** run, a **partly unchecked** run, a **running** run (progress, Download and Compare wait,
 *   the page follows it until it ends), a run that does not exist, a failed read;
 * * **Download** and **Run again** (the new run opens), and a read-only role;
 * * the Runs page: rows, every filter in the address, paging, a running row read again, the empty,
 *   no-match and failed states, read-only.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `contract-run` and `contract-runs`.
 */

import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import 'jest-axe/extend-expect';

const replace = jest.fn();
const push = jest.fn();
jest.mock('next/navigation', () => ({ useRouter: () => ({ replace, push }) }));
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...props }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

const loadRevisionDocument = jest.fn();
jest.mock('@/app/utils/revision-document', () => ({
  loadRevisionDocument: (...args: unknown[]) => loadRevisionDocument(...args),
}));

import recordedAnswers from './fixtures/contracts-runs-answers.json';
import RunClient from '../src/app/components/ade/contractsRuns/RunClient';
import RunsHistoryClient from '../src/app/components/ade/contractsRuns/RunsHistoryClient';
import { readRunsQuery } from '../lib/contracts-runs';
import { refusal } from '../lib/contracts-proxy';
import { countHeaderActions, pageGateViolations } from './helpers/page-gates';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const EDITOR = { is_admin: false, permissions: ['contracts:view', 'contracts:create', 'contracts:edit', 'contracts:delete'] };
const VIEWER = { is_admin: false, permissions: ['contracts:view'] };
const NOW = () => new Date(Date.UTC(2026, 11, 1, 12));
/** The bound version's document: what a finding's spec fragment is read from. */
const SPEC = {
  openapi: '3.0.3',
  paths: {
    '/pets/{id}': {
      get: {
        operationId: 'getPet',
        responses: { '200': { content: { 'application/json': { schema: { type: 'object', properties: { id: { type: 'string' } } } } } } },
      },
    },
  },
};

type Recorded = { status: number; body: unknown };
const recorded = recordedAnswers as unknown as Record<string, Recorded>;

/** A recorded REST answer as the BFF answers it. */
function bff(name: string, patch: Record<string, unknown> = {}): Recorded {
  const answer = recorded[name];
  if (answer.status >= 400) return refusal(answer.status, answer.body);
  return { status: answer.status, body: { success: true, ...(answer.body as object), ...patch } };
}

/** A recorded run with its `run` changed. */
function runWith(name: string, change: Record<string, unknown>, report: unknown = undefined): Recorded {
  const body = recorded[name].body as { run: Record<string, unknown>; report: unknown };
  return { status: 200, body: { success: true, run: { ...body.run, ...change }, report: report === undefined ? body.report : report } };
}

type Call = { method: string; url: string; body: unknown };
let answers: Record<string, (call: Call) => Recorded>;
let calls: Call[];

/** The proxies: `METHOD url-prefix` (or a bare prefix); the longest match answers. */
function installFetch() {
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? 'GET').toUpperCase();
    const raw = init?.body;
    const call = { method, url, body: typeof raw === 'string' ? JSON.parse(raw) : (raw ?? null) };
    calls.push(call);
    const key = Object.keys(answers)
      .filter((candidate) => {
        const [verb, prefix] = candidate.includes(' ') ? candidate.split(' ', 2) : [null, candidate];
        return (verb === null || verb === method) && url.startsWith(prefix);
      })
      .sort((a, b) => b.length - a.length)[0];
    const answer = await (key ? answers[key](call) : { status: 404, body: { success: false, error: 'not found' } });
    return { ok: answer.status < 400, status: answer.status, json: async () => answer.body } as Response;
  }) as unknown as typeof fetch;
}

function as(role: typeof EDITOR) {
  answers['/api/access/permissions/me'] = () => ({ status: 200, body: { success: true, data: role } });
}

const MOBILE = '/api/contracts/mobile-checkout';

beforeEach(() => {
  replace.mockReset();
  push.mockReset();
  calls = [];
  loadRevisionDocument.mockReset();
  loadRevisionDocument.mockResolvedValue({ text: JSON.stringify(SPEC), sha256: 'x', notModified: false });
  answers = {
    [`GET ${MOBILE}`]: () => bff('contract-mobile-checkout'),
    [`GET ${MOBILE}/runs/2`]: () => bff('run-failed'),
    [`GET ${MOBILE}/runs/1`]: () => bff('run-previous'),
    [`GET ${MOBILE}/runs?before=2`]: () => bff('previous'),
    'GET /api/contracts/pets-smoke': () => bff('contract-pets-smoke'),
    'GET /api/contracts/pets-smoke/runs/1': () => bff('run-passed'),
    'GET /api/contracts/partner-refunds': () => bff('contract-partner-refunds'),
    'GET /api/contracts/partner-refunds/runs/1': () => bff('run-unchecked'),
    'GET /api/contracts/big-checkout': () => bff('contract-big-checkout'),
    'GET /api/contracts/big-checkout/runs/1': () => bff('run-running'),
    'GET /api/contracts/runs?': () => bff('runs'),
    'GET /api/contracts?': () => bff('contracts'),
    '/api/projects': () => ({ status: 200, body: { success: true, projects: [{ id: 'p1', slug: 'petstore', name: 'Pets' }] } }),
    '/api/versions': () => ({
      status: 200,
      body: {
        success: true,
        versions: [
          { id: 'v2', versionId: '2.0.0', published: false },
          { id: 'v1', versionId: '1.0.0', published: true },
        ],
      },
    }),
  };
  as(EDITOR);
  installFetch();
});

const openRun = (slug = 'mobile-checkout', number = 2, caseIndex: number | null = null) =>
  render(<RunClient slug={slug} number={number} caseIndex={caseIndex} />);
const openRuns = (query: Record<string, string> = {}) => render(<RunsHistoryClient query={readRunsQuery(query)} now={NOW} />);

/** Open a Radix menu from its trigger. */
function openMenu(trigger: HTMLElement) {
  fireEvent.pointerDown(trigger, { button: 0, ctrlKey: false });
  fireEvent.keyDown(trigger, { key: 'Enter' });
}

describe('a failed run', () => {
  it('explains itself: banner, stamps, tiles and the cases worst first, and passes axe', async () => {
    const { container } = openRun();
    expect(await screen.findByTestId('crn-banner')).toHaveTextContent('Failed — 1 of 4 cases do not fit 2.0.0.');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Mobile checkout · run #2');
    expect(within(screen.getByTestId('contracts-tabs')).getByRole('link', { name: /Runs/ })).toHaveAttribute('aria-current', 'page');
    await waitFor(() => expect(screen.getByTestId('crn-run-again')).toBeInTheDocument());
    expect(countHeaderActions(container)).toMatchObject({ primary: 1, secondary: 1, overflow: 1 });
    expect(pageGateViolations(container)).toEqual([]);
    // The previous run passed on another version: the banner says so once it is read.
    expect(screen.getByTestId('crn-banner')).toHaveTextContent('The most common error is response.body.schema (1).');
    expect(screen.getByTestId('crn-stamps')).toHaveTextContent('Version 2.0.0');
    expect(screen.getByTestId('crn-stamp-revision')).toHaveTextContent('Contract r1');
    expect(screen.getByTestId('crn-stamp-trigger')).toHaveTextContent('Manual · ada@example.com');
    expect(screen.getByTestId('crn-stamp-stamp')).toHaveTextContent(/sha256:[0-9a-f]{4}…[0-9a-f]{2}/);
    expect(screen.getByTestId('crn-tile-failed')).toHaveTextContent('Failed1');
    expect(screen.getByTestId('crn-tile-unchecked')).toHaveTextContent('Unchecked1');

    const cases = screen.getByTestId('crn-cases');
    const names = within(cases).getAllByRole('row').slice(1).map((row) => within(row).getByRole('button').textContent);
    expect(names).toEqual([
      'Read a pet — show its findings',
      'Wallet top-up — show its findings',
      'Read a pet with a text id — show its findings',
      'Reject an id that is not a number — show its findings',
    ]);
    expect(screen.getByTestId('crn-case-0')).toHaveAttribute('aria-current', 'true');
    expect(screen.getByTestId('crn-case-2')).toHaveTextContent('rejected as expected');

    // The worst case is open in the Check page's result view, read-only.
    const result = screen.getByTestId('crn-case-result');
    expect(result).toHaveTextContent('Read a pet');
    expect(within(result).getByTestId('ctk-resolved')).toHaveTextContent('GET/pets/{id}');
    expect(within(result).getByTestId('ctk-finding')).toHaveTextContent('response.body.schema');
    await waitFor(() => expect(within(result).getByText('Spec expects')).toBeInTheDocument());
    expect(within(result).getByText('Case has')).toBeInTheDocument();
    expect(within(result).queryByText('Ignore with a reason')).toBeNull();
    expect(loadRevisionDocument).toHaveBeenCalled();

    expect(screen.getByTestId('crn-commands')).toHaveTextContent('apiome contract runs show mobile-checkout 2 --format junit --out run-2.xml');
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contract-run', liveMarkup(container.firstElementChild!));
  });

  it('opens another case, keeps it in the address, and narrows with the chips', async () => {
    openRun('mobile-checkout', 2, 2);
    const result = await screen.findByTestId('crn-case-result');
    expect(result).toHaveTextContent('Reject an id that is not a number');
    expect(result).toHaveTextContent('The spec must refuse this case.');
    fireEvent.click(within(screen.getByTestId('crn-case-1')).getByRole('button'));
    expect(replace).toHaveBeenCalledWith('/ade/dashboard/contracts/runs/mobile-checkout/2?case=1', { scroll: false });

    fireEvent.click(screen.getByTestId('crn-chip-unchecked'));
    expect(screen.getByTestId('crn-chip-unchecked')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('crn-case-3')).toBeInTheDocument();
    expect(screen.queryByTestId('crn-case-0')).toBeNull();
    expect(screen.getByTestId('crn-cases-count')).toHaveTextContent('1 of 4 cases');
  });

  it('shows a case that resolves to no operation without offering a pick', async () => {
    openRun('mobile-checkout', 2, 3);
    const result = await screen.findByTestId('crn-case-result');
    expect(result).toHaveTextContent('Wallet top-up');
    expect(within(result).getByTestId('ctk-unresolved')).toHaveTextContent('No operation was checked: no path template fits /wallet/top-ups.');
    expect(within(result).queryByRole('button', { name: /Check against/ })).toBeNull();
  });
});

describe('compare with the previous run', () => {
  it('lists the cases whose verdict changed', async () => {
    openRun();
    await waitFor(() => expect(screen.getByTestId('crn-compare')).toBeEnabled());
    fireEvent.click(screen.getByTestId('crn-compare'));
    const panel = await screen.findByTestId('crn-comparison');
    await waitFor(() => expect(panel).toHaveTextContent('#2 against #1'));
    expect(panel).toHaveTextContent('2.0.0 compared with 1.0.0 · same contract revision r1');
    const changes = within(panel).getAllByTestId('crn-change');
    expect(changes.map((item) => item.textContent)).toEqual(['Read a petPassed→Failed', 'Read a pet with a text idFailed→Passed']);
    expect(within(changes[0]).getByRole('link')).toHaveAttribute('href', '/ade/dashboard/contracts/runs/mobile-checkout/2?case=0');
    expect(within(panel).getByTestId('crn-compare-kept')).toHaveTextContent('2 cases kept their verdict.');
    expect(calls.some((call) => call.url === `${MOBILE}/runs?before=2&limit=10`)).toBe(true);
    expect(screen.getByTestId('crn-compare')).toHaveTextContent('Hide the comparison');
    fireEvent.click(screen.getByTestId('crn-compare'));
    expect(screen.queryByTestId('crn-comparison')).toBeNull();
  });

  it('cannot compare the first run of a contract', async () => {
    openRun('pets-smoke', 1);
    expect(await screen.findByTestId('crn-banner')).toHaveTextContent('Passed — every enabled case fits 1.0.0.');
    expect(screen.getByTestId('crn-compare')).toBeDisabled();
    expect(screen.getByTestId('crn-compare')).toHaveAttribute('title', 'This is the first run of this contract.');
    expect(calls.some((call) => call.url.includes('/runs?before='))).toBe(false);
  });
});

describe('the other states of a run', () => {
  it('a partly unchecked run names what was not checked and why', async () => {
    openRun('partner-refunds', 1);
    const banner = await screen.findByTestId('crn-banner');
    expect(banner).toHaveClass('crn-banner--warn');
    expect(banner).toHaveTextContent('Passed, 1 unchecked');
    expect(banner).toHaveTextContent('1 of 2 cases were not checked against 1.0.0.');
    expect(banner).toHaveTextContent('Wallet top-up: no path template fits /wallet/top-ups.');
    expect(screen.getByTestId('crn-stamp-trigger')).toHaveTextContent('CLI · ada@example.com');
    expect(screen.getByTestId('crn-stamps')).toHaveTextContent('“build 2211”');
  });

  it('a running run shows its progress, waits to compare and download, and is followed until it ends', async () => {
    let reads = 0;
    answers['GET /api/contracts/big-checkout/runs/1'] = () => {
      reads += 1;
      if (reads === 1) return bff('run-running');
      if (reads === 2) return runWith('run-running', { cases_done: 2 }, null);
      return runWith('run-passed', { number: 1, case_count: 3, cases_done: 3, counts: { passed: 3, failed: 0, unchecked: 0, disabled: 0 } });
    };
    openRun('big-checkout', 1);
    const banner = await screen.findByTestId('crn-banner');
    expect(banner).toHaveTextContent('Checking 0 of 3 cases…');
    expect(screen.getByTestId('crn-progress')).toHaveAttribute('max', '3');
    expect(screen.getByTestId('crn-cases-wait')).toHaveTextContent('The cases and their findings appear when the run ends.');
    expect(screen.getByTestId('crn-compare')).toBeDisabled();
    expect(screen.getByTestId('crn-compare')).toHaveAttribute('title', 'Available when the run ends.');
    await waitFor(() => expect(screen.getByTestId('crn-run-again')).toBeDisabled());
    openMenu(screen.getByTestId('page-header-overflow'));
    expect(await screen.findByTestId('page-header-overflow-download-junit')).toHaveAttribute('aria-disabled', 'true');
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });

    await waitFor(() => expect(screen.getByTestId('crn-banner')).toHaveTextContent('Checking 2 of 3 cases…'), { timeout: 4000 });
    await waitFor(() => expect(screen.getByTestId('crn-banner')).toHaveTextContent('Passed — every enabled case fits 1.0.0.'), { timeout: 4000 });
    expect(screen.queryByTestId('crn-progress')).toBeNull();
    expect(screen.getByTestId('crn-cases')).toBeInTheDocument();
  }, 15000);

  it('a run that does not exist, and a read that failed', async () => {
    answers[`GET ${MOBILE}/runs/99`] = () => bff('run-not-found');
    const { unmount } = openRun('mobile-checkout', 99);
    expect(await screen.findByTestId('crn-missing')).toHaveTextContent('No run #99 of mobile-checkout.');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Run not found');
    unmount();

    answers[`GET ${MOBILE}/runs/2`] = () => ({ status: 404, body: { success: false, error: 'This run was removed by the retention rule (keep 200 runs, 180 days).', code: 'contracts-run-pruned' } });
    const pruned = openRun();
    expect(await screen.findByTestId('crn-missing')).toHaveTextContent('This run was removed.This run was removed by the retention rule (keep 200 runs, 180 days).');
    pruned.unmount();

    let tries = 0;
    answers[`GET ${MOBILE}/runs/2`] = () => (++tries === 1 ? { status: 503, body: { success: false, error: 'Contracts are unavailable.' } } : bff('run-failed'));
    openRun();
    expect(await screen.findByTestId('crn-error')).toHaveTextContent('Contracts are unavailable.');
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByTestId('crn-banner')).toHaveTextContent('Failed');
  });
});

describe('download and run again', () => {
  it('downloads the report in each format', async () => {
    const clicked: string[] = [];
    const click = jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
      clicked.push(`${this.getAttribute('href')} ${this.download}`);
    });
    openRun();
    await screen.findByTestId('crn-banner');
    for (const format of ['junit', 'json', 'markdown']) {
      openMenu(screen.getByTestId('page-header-overflow'));
      fireEvent.click(await screen.findByTestId(`page-header-overflow-download-${format}`));
    }
    expect(clicked).toEqual([
      '/api/contracts/mobile-checkout/runs/2/download?format=junit mobile-checkout-run-2.xml',
      '/api/contracts/mobile-checkout/runs/2/download?format=json mobile-checkout-run-2.json',
      '/api/contracts/mobile-checkout/runs/2/download?format=markdown mobile-checkout-run-2.md',
    ]);
    click.mockRestore();
  });

  it('runs again against another version with another strictness, and opens the new run', async () => {
    answers[`POST ${MOBILE}/runs`] = () => bff('run-again');
    openRun();
    fireEvent.click(await screen.findByTestId('crn-run-again'));
    const dialog = await screen.findByTestId('crn-again-dialog');
    expect(within(dialog).getByTestId('crn-again-version')).toHaveValue('2.0.0');
    await waitFor(() => expect(within(dialog).getByRole('option', { name: '1.0.0' })).toBeInTheDocument());
    expect(within(dialog).getByTestId('crn-again-command')).toHaveTextContent('apiome contract test --contract mobile-checkout --version 2.0.0');
    fireEvent.change(within(dialog).getByTestId('crn-again-version'), { target: { value: '1.0.0' } });
    fireEvent.change(within(dialog).getByTestId('crn-again-profile'), { target: { value: 'strict' } });
    expect(within(dialog).getByTestId('crn-again-command')).toHaveTextContent('apiome contract test --contract mobile-checkout --version 1.0.0 --profile strict');
    fireEvent.click(within(dialog).getByTestId('crn-again-run'));
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/ade/dashboard/contracts/runs/mobile-checkout/${(recorded['run-again'].body as { number: number }).number}`));
    expect(calls.find((call) => call.method === 'POST')?.body).toEqual({ version: '1.0.0', profile: 'strict' });
  });

  it('says why Run again was refused and keeps the dialog open', async () => {
    answers[`POST ${MOBILE}/runs`] = () => ({ status: 409, body: { success: false, error: 'The contract’s project is deleted.' } });
    openRun();
    fireEvent.click(await screen.findByTestId('crn-run-again'));
    fireEvent.click(within(await screen.findByTestId('crn-again-dialog')).getByTestId('crn-again-run'));
    expect(await screen.findByTestId('crn-again-error')).toHaveTextContent('The contract’s project is deleted.');
    expect(push).not.toHaveBeenCalled();
  });

  it('a read-only role has no Run again; Download stays', async () => {
    as(VIEWER);
    openRun();
    await screen.findByTestId('crn-banner');
    await waitFor(() => expect(calls.some((call) => call.url === '/api/access/permissions/me')).toBe(true));
    expect(screen.queryByTestId('crn-run-again')).toBeNull();
    openMenu(screen.getByTestId('page-header-overflow'));
    expect(await screen.findByTestId('page-header-overflow-download-junit')).not.toHaveAttribute('aria-disabled', 'true');
  });
});

describe('the Runs page', () => {
  it('lists every run newest first, with contract, version, trigger, verdict and duration, and passes axe', async () => {
    const { container } = openRuns();
    const table = await screen.findByTestId('crs-table');
    await waitFor(() => expect(within(table).getAllByRole('row')).toHaveLength(6));
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Runs');
    expect(within(screen.getByTestId('contracts-tabs')).getByRole('link', { name: /Runs/ })).toHaveAttribute('aria-current', 'page');
    await waitFor(() => expect(screen.getByTestId('crs-run-contract')).toBeInTheDocument());
    expect(pageGateViolations(container)).toEqual([]);
    expect(screen.getByTestId('crs-row-big-checkout-1')).toHaveTextContent('#1 of Big checkoutBig checkoutPets1.0.0Manual · ada@example.comRunning0 / 3—now');
    expect(screen.getByTestId('crs-row-mobile-checkout-2')).toHaveTextContent('Failed2 / 412 ms2026-12-01 10:00 UTC');
    expect(screen.getByTestId('crs-row-partner-refunds-1')).toHaveTextContent('CLI · ada@example.comPassed, 1 unchecked1 / 2');
    expect(within(screen.getByTestId('crs-row-mobile-checkout-2')).getByRole('link')).toHaveAttribute('href', '/ade/dashboard/contracts/runs/mobile-checkout/2');
    expect(screen.getByTestId('crs-count')).toHaveTextContent('5 runs · kept for 180 days or the last 200 per contract');
    expect(calls.find((call) => call.url.startsWith('/api/contracts/runs?'))?.url).toBe('/api/contracts/runs?limit=25&since=2026-11-01T12%3A00%3A00.000Z');
    await waitFor(() => expect(within(screen.getByTestId('crs-contract')).getByRole('option', { name: 'Mobile checkout' })).toBeInTheDocument());
    expect(screen.getByTestId('crs-commands')).toHaveTextContent('apiome contract runs list <contract>');
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contract-runs', liveMarkup(container.firstElementChild!));
  });

  it('says how long runs are kept from the workspace settings (SCT-6.8)', async () => {
    answers['/api/contracts/settings'] = () => ({
      status: 200,
      body: {
        success: true,
        default_profile: 'balanced',
        default_mode: 'provider',
        run_keep_count: 50,
        run_keep_days: 30,
        ignore: [],
        agent_run_start: false,
        gate_policy: 'warn',
        configured: true,
        can_edit: true,
        updated_at: null,
      },
    });
    as(EDITOR);
    render(<RunsHistoryClient query={readRunsQuery({})} now={NOW} />);
    await waitFor(() => expect(screen.getByTestId('crs-count')).toHaveTextContent('kept for 30 days or the last 50 per contract'));
  });

  it('keeps every filter in the address', async () => {
    openRuns({ contract: 'mobile-checkout', verdict: 'failed' });
    await screen.findByTestId('crs-table');
    expect(calls.find((call) => call.url.startsWith('/api/contracts/runs?'))?.url).toBe(
      '/api/contracts/runs?limit=25&contract=mobile-checkout&verdict=failed&since=2026-11-01T12%3A00%3A00.000Z',
    );
    expect(screen.getByTestId('crs-chip-failed')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('crs-commands')).toHaveTextContent('apiome contract runs list mobile-checkout --verdict failed');
    fireEvent.click(screen.getByTestId('crs-chip-unchecked'));
    expect(push).toHaveBeenLastCalledWith('/ade/dashboard/contracts/runs?contract=mobile-checkout&verdict=unchecked');
    await waitFor(() => expect(within(screen.getByTestId('crs-project')).getByRole('option', { name: 'Pets' })).toBeInTheDocument());
    fireEvent.change(screen.getByTestId('crs-project'), { target: { value: 'petstore' } });
    expect(push).toHaveBeenLastCalledWith('/ade/dashboard/contracts/runs?contract=mobile-checkout&project=petstore&verdict=failed');
    fireEvent.change(screen.getByTestId('crs-trigger'), { target: { value: 'cli' } });
    expect(push).toHaveBeenLastCalledWith('/ade/dashboard/contracts/runs?contract=mobile-checkout&verdict=failed&trigger=cli');
    fireEvent.change(screen.getByTestId('crs-date'), { target: { value: 'today' } });
    expect(push).toHaveBeenLastCalledWith('/ade/dashboard/contracts/runs?contract=mobile-checkout&verdict=failed&date=today');
    fireEvent.change(screen.getByTestId('crs-version'), { target: { value: '2.0.0' } });
    fireEvent.submit(screen.getByTestId('crs-version'));
    expect(push).toHaveBeenLastCalledWith('/ade/dashboard/contracts/runs?contract=mobile-checkout&version=2.0.0&verdict=failed');
    fireEvent.change(screen.getByTestId('crs-contract'), { target: { value: '' } });
    expect(push).toHaveBeenLastCalledWith('/ade/dashboard/contracts/runs?verdict=failed');
  });

  it('pages with the cursor', async () => {
    answers['GET /api/contracts/runs?'] = (call) => (call.url.includes('cursor=cursor-1') ? bff('runs-page-2') : bff('runs-page-1'));
    const { unmount } = openRuns();
    await waitFor(() => expect(screen.getByTestId('crs-next')).toBeEnabled());
    expect(screen.getByTestId('crs-first')).toBeDisabled();
    expect(screen.getByTestId('crs-count')).toHaveTextContent('2 runs on this page');
    fireEvent.click(screen.getByTestId('crs-next'));
    expect(push).toHaveBeenLastCalledWith('/ade/dashboard/contracts/runs?cursor=cursor-1');
    unmount();
    openRuns({ cursor: 'cursor-1' });
    await waitFor(() => expect(screen.getByTestId('crs-first')).toBeEnabled());
    expect(calls.some((call) => call.url.includes('cursor=cursor-1'))).toBe(true);
    fireEvent.click(screen.getByTestId('crs-first'));
    expect(push).toHaveBeenLastCalledWith('/ade/dashboard/contracts/runs');
  });

  it('reads a running row again until it ends', async () => {
    let reads = 0;
    answers['GET /api/contracts/big-checkout/runs/1'] = () =>
      ++reads < 2 ? runWith('run-running', { cases_done: 1 }, null) : runWith('run-running', { state: 'complete', verdict: 'passed', cases_done: 3, counts: { passed: 3 } }, null);
    openRuns();
    const row = await screen.findByTestId('crs-row-big-checkout-1');
    expect(row).toHaveTextContent('Running');
    await waitFor(() => expect(screen.getByTestId('crs-row-big-checkout-1')).toHaveTextContent('Running1 / 3'), { timeout: 4000 });
    await waitFor(() => expect(screen.getByTestId('crs-row-big-checkout-1')).toHaveTextContent('Passed3 / 3'), { timeout: 4000 });
  }, 15000);

  it('says when there are no runs, when none match, and when the read failed', async () => {
    answers['GET /api/contracts/runs?'] = () => bff('runs-none');
    const first = openRuns();
    expect(await screen.findByTestId('crs-empty')).toHaveTextContent('No runs yetRun a contract, or record one from CI.');
    first.unmount();

    const second = openRuns({ trigger: 'schedule' });
    expect(await screen.findByTestId('crs-no-match')).toHaveTextContent('No run matches these filters.');
    fireEvent.click(screen.getByTestId('crs-clear'));
    expect(push).toHaveBeenLastCalledWith('/ade/dashboard/contracts/runs?date=any');
    second.unmount();

    let tries = 0;
    answers['GET /api/contracts/runs?'] = () => (++tries === 1 ? { status: 503, body: { success: false, error: 'Contracts are unavailable.' } } : bff('runs'));
    openRuns();
    expect(await screen.findByTestId('crs-error')).toHaveTextContent('Contracts are unavailable.');
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByTestId('crs-table')).toBeInTheDocument();
  });

  it('names what in the address it could not use, and hides Run a contract from a read-only role', async () => {
    as(VIEWER);
    openRuns({ verdict: 'nope' });
    expect(await screen.findByTestId('crs-problems')).toHaveTextContent('“nope” is not a verdict.');
    await screen.findByTestId('crs-table');
    await waitFor(() => expect(calls.some((call) => call.url === '/api/access/permissions/me')).toBe(true));
    expect(screen.queryByTestId('crs-run-contract')).toBeNull();
  });
});

afterAll(() => {
  act(() => undefined);
});

describe('a live run (SCT-8.4)', () => {
  beforeEach(() => {
    answers[`GET ${MOBILE}/runs/4`] = () => bff('run-live');
    answers[`GET ${MOBILE}/runs/5`] = () => bff('run-live-down');
    answers[`GET ${MOBILE}/runs?before=`] = () => bff('runs-live');
  });

  it('names its target, says what it answered, shows both responses, and passes axe', async () => {
    const { container } = openRun('mobile-checkout', 4, 1);
    expect(await screen.findByTestId('crn-banner')).toHaveTextContent(
      'Failed — for 1 of 4 cases, what Staging answers does not fit 1.0.0 or the stored response.',
    );
    expect(screen.getByTestId('crn-banner')).toHaveTextContent('A live run does not change the contract’s status.');
    expect(screen.getByTestId('crn-stamp-live')).toHaveTextContent('Live against Staging');
    await waitFor(() => expect(screen.getByTestId('crn-run-again')).toBeInTheDocument());
    expect(pageGateViolations(container)).toEqual([]);
    // A live run is not compared with the run before it.
    expect(screen.getByTestId('crn-compare')).toBeDisabled();
    expect(document.getElementById('crn-compare-why')).toHaveTextContent('A live run checks what a target answers');

    // The failing case: the spec's finding and the comparison's, then both responses.
    const result = screen.getByTestId('crn-case-result');
    expect(result).toHaveTextContent('Read a pet with a text id');
    expect(within(result).getAllByTestId('ctk-finding').map((item) => item.textContent)).toEqual(
      expect.arrayContaining([expect.stringContaining('live.field.missing'), expect.stringContaining('response.body.schema')]),
    );
    const live = within(result).getByTestId('crn-live');
    expect(within(live).getByTestId('crn-live-outcome')).toHaveTextContent('Answered');
    expect(within(live).getByTestId('crn-live-stored')).toHaveTextContent('The case stores · 200');
    expect(within(live).getByTestId('crn-live-stored')).toHaveTextContent('"id": "two"');
    expect(within(live).getByTestId('crn-live-answer')).toHaveTextContent('The target answered · 200');
    expect(within(live).getByTestId('crn-live-answer')).toHaveTextContent('"name": "Tom"');
    expect(screen.getByTestId('crn-commands')).toHaveTextContent('apiome contract test --contract mobile-checkout --version 1.0.0 --live staging');
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contract-run-live', liveMarkup(container.firstElementChild!));
  });

  it('says why a case was not sent', async () => {
    openRun('mobile-checkout', 4, 3);
    const result = await screen.findByTestId('crn-case-result');
    expect(result).toHaveTextContent('Wallet top-up');
    expect(within(result).getByTestId('crn-live-outcome')).toHaveTextContent('Not sent');
    expect(within(result).getByTestId('crn-live-reason')).toHaveTextContent('Not sent: no path template fits /wallet/top-ups');
    expect(within(result).queryByTestId('crn-live-answer')).toBeNull();
  });

  it('reads Could not connect when the target never answered — not Failed', async () => {
    openRun('mobile-checkout', 5);
    const banner = await screen.findByTestId('crn-banner');
    expect(banner).toHaveTextContent('Could not connect');
    expect(banner).toHaveTextContent('Could not connect to Down.');
    expect(banner).toHaveTextContent('No case was checked, so this run says nothing about the contract.');
    expect(banner).not.toHaveTextContent('Failed');
    expect(screen.getByTestId('crn-stamp-live')).toHaveTextContent('Live against Down');
    expect(screen.queryByTestId('crn-cases')).toBeNull();
  });

  it('is passed over as the run before a run of the stored cases', async () => {
    // Run #3 is followed back past nothing; run #6 would look back past the live runs #5 and #4.
    answers[`GET ${MOBILE}/runs/6`] = () => runWith('run-failed', { number: 6 });
    openRun('mobile-checkout', 6);
    await screen.findByTestId('crn-banner');
    await waitFor(() => expect(calls.some((call) => call.url === `${MOBILE}/runs?before=6&limit=10`)).toBe(true));
    await waitFor(() => expect(screen.getByTestId('crn-compare')).toBeEnabled());
    fireEvent.click(screen.getByTestId('crn-compare'));
    // The run before #6 is #3: the live runs #5 and #4 are not read.
    await waitFor(() => expect(calls.some((call) => call.url === `${MOBILE}/runs/3`)).toBe(true));
    expect(calls.some((call) => call.url === `${MOBILE}/runs/5` || call.url === `${MOBILE}/runs/4`)).toBe(false);
  });

  it('is marked Live in the Runs page', async () => {
    const page = recorded['runs-live'].body as { items: Record<string, unknown>[] };
    const rows = page.items.map((item) => ({ ...item, contract_slug: 'mobile-checkout', contract_name: 'Mobile checkout', project_id: 'p1', project_name: 'Pets' }));
    answers['GET /api/contracts/runs?'] = () => ({ status: 200, body: { success: true, items: rows, next_cursor: null } });
    openRuns();
    expect(await screen.findByTestId('crs-live-mobile-checkout-4')).toHaveTextContent('Live · Staging');
    expect(screen.getByTestId('crs-row-mobile-checkout-5')).toHaveTextContent('Live · DownCould not connect');
    expect(screen.queryByTestId('crs-live-mobile-checkout-3')).toBeNull();
  });
});

describe('under Strict Mode, which mounts every effect twice (as `next dev` does)', () => {
  it('still loads a run', async () => {
    render(
      <React.StrictMode>
        <RunClient slug="mobile-checkout" number={2} caseIndex={null} />
      </React.StrictMode>,
    );
    expect(await screen.findByTestId('crn-case-result')).toBeInTheDocument();
  });

  it('still loads the run history', async () => {
    render(
      <React.StrictMode>
        <RunsHistoryClient query={readRunsQuery({})} now={NOW} />
      </React.StrictMode>,
    );
    expect(await screen.findByTestId('crs-table')).toBeInTheDocument();
  });
});
