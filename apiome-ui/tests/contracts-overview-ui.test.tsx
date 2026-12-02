/**
 * The **Contracts** landing and the area's tab row — SCT-6.1 (#7403).
 *
 * Landing (`docs/mockups/contract-testing/overview.html`, Notes → States):
 * * populated: the tab row with Overview active, one status strip, the facts line, every contract
 *   with its project, policy, last run, verdict and owner, a row menu, "Start something" and the
 *   same from anywhere; header obeys the action cap; axe passes;
 * * read-only (no `contracts:create`): no New contract, no "keep it working" entries, no Run now;
 *   Check a payload, the table and the strip stay;
 * * empty workspace: no strip, no facts line, one empty state with Check a payload, and the
 *   explainer linking the page that tells the two testing areas apart;
 * * loading: skeleton rows, never a spinner; error: one banner with **Try again**, which re-reads;
 * * search, chips and the page cursor go into the address; anything unusable in it is reported;
 * * every action with no screen yet opens its `apiome contract` command.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `contracts-overview` and
 * `contracts-overview-empty`.
 */

import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import 'jest-axe/extend-expect';

const replace = jest.fn();
jest.mock('next/navigation', () => ({ useRouter: () => ({ replace, push: jest.fn() }) }));
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...props }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

import fixture from './fixtures/contracts-overview.json';
import ContractsOverviewClient from '../src/app/components/ade/contractsOverview/ContractsOverviewClient';
import { ContractTestingTabs } from '../src/app/components/ade/contractsOverview/ContractTestingTabs';
import {
  CONTRACT_TESTING_TABS,
  readOverviewQuery,
  summarize,
  type ContractRow,
  type ContractsSummary,
} from '../lib/contracts-overview';
import { countHeaderActions, pageGateViolations } from './helpers/page-gates';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const LIST = '/api/contracts?';
const SUMMARY = '/api/contracts?summary=1';
const EDITOR = { is_admin: false, permissions: ['contracts:view', 'contracts:create'] };
const VIEWER = { is_admin: false, permissions: ['contracts:view'] };
const ROWS = fixture.page.items as unknown as ContractRow[];
const FULL: ContractsSummary = summarize(ROWS, false);
const EMPTY: ContractsSummary = summarize([], false);

type Answer = { status: number; body: unknown } | Promise<never>;
let answers: Record<string, () => Answer>;
let calls: string[];

/** REST through the proxies: the longest route key the URL starts with answers. */
function installFetch() {
  global.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    calls.push(url);
    const key = Object.keys(answers)
      .sort((a, b) => b.length - a.length)
      .find((candidate) => url.startsWith(candidate));
    const answer = key ? answers[key]() : { status: 404, body: { success: false, error: 'not found' } };
    const { status, body } = await answer;
    return { ok: status < 400, status, json: async () => body } as Response;
  }) as unknown as typeof fetch;
}

/** Answer as a role. */
function as(role: typeof EDITOR) {
  answers['/api/access/permissions/me'] = () => ({ status: 200, body: { success: true, data: role } });
}

beforeEach(() => {
  replace.mockReset();
  calls = [];
  window.localStorage.clear();
  window.sessionStorage.clear();
  answers = {
    [LIST]: () => ({ status: 200, body: fixture.page }),
    [SUMMARY]: () => ({ status: 200, body: FULL }),
  };
  as(EDITOR);
  installFetch();
});

const open = (query: Record<string, string> = {}) => render(<ContractsOverviewClient query={readOverviewQuery(query)} />);

describe('Contracts landing', () => {
  it('shows the strip, facts, every contract and the ways in, and passes axe', async () => {
    const { container } = open();
    await screen.findByTestId('ctl-count');
    await screen.findByTestId('ctl-new');
    const table = screen.getByTestId('ctl-contracts-table');

    // The tab row, Overview active; only shipped tabs are drawn.
    const tabs = screen.getByTestId('contracts-tabs');
    expect(within(tabs).getByRole('link', { name: /Overview/ })).toHaveAttribute('aria-current', 'page');
    expect(within(tabs).getAllByRole('link')).toHaveLength(CONTRACT_TESTING_TABS.filter((tab) => tab.shipped).length);

    // One strip, the failing chip open.
    const strip = screen.getByRole('group', { name: 'Contract status' });
    expect(within(strip).getAllByRole('button').map((chip) => chip.textContent)).toEqual([
      expect.stringContaining('1 failing'),
      expect.stringContaining('1 with cases that match no operation'),
      expect.stringContaining('1 never run'),
    ]);
    expect(screen.getByText('Mobile checkout fails on the newest run.')).toBeVisible();
    // One banner: the explainer stays away while the strip is shown.
    expect(screen.queryByTestId('ctl-explainer-link')).toBeNull();

    // The facts line.
    const facts = screen.getByLabelText('Contracts summary');
    expect(facts).toHaveTextContent('5 contracts');
    expect(facts).toHaveTextContent('55 cases');
    expect(facts).toHaveTextContent('2 passing');
    expect(facts).toHaveTextContent('2 projects');

    // The table.
    expect(within(table).getAllByRole('row').slice(1)).toHaveLength(5);
    const mobile = screen.getByTestId('ctl-row-mobile-checkout');
    expect(mobile).toHaveTextContent('Mobile checkout');
    expect(mobile).toHaveTextContent('14 cases · balanced · provider reading');
    expect(mobile).toHaveTextContent('Payments API');
    expect(mobile).toHaveTextContent('Every version, drafts included');
    expect(mobile).toHaveTextContent('2026-12-01 08:58 UTC');
    expect(mobile).toHaveTextContent('Failed');
    expect(mobile).toHaveTextContent('Mobile team');
    const billing = screen.getByTestId('ctl-row-billing-webhooks');
    expect(billing).toHaveTextContent('never');
    expect(billing).toHaveTextContent('Not run');
    expect(screen.getByTestId('ctl-row-ledger-sync')).toHaveTextContent('Pinned to 3.0.2');
    expect(screen.getByTestId('ctl-count')).toHaveTextContent('5 contracts of 5');
    expect(calls).toContain('/api/contracts?limit=25');
    expect(calls).toContain(SUMMARY);

    // Chip counts come from the summary.
    expect(screen.getByTestId('ctl-chip-failed')).toHaveTextContent('Failing1');
    expect(screen.getByTestId('ctl-chip-passed')).toHaveTextContent('Passing2');

    // Header: one primary, one secondary, the rest in ⋯.
    const header = container.querySelector('[data-testid="page-header"]')!;
    expect(countHeaderActions(header)).toEqual({ primary: 1, secondary: 1, overflow: 1, selects: [] });
    expect(pageGateViolations(container)).toEqual([]);

    // Start something, and the same from anywhere.
    expect(screen.getByTestId('ctl-ways')).toHaveTextContent('I want to keep it working');
    expect(screen.getByTestId('ctl-cli')).toHaveTextContent('apiome contract check');

    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contracts-overview', liveMarkup(container.firstElementChild!));
  });

  it('hides the writes from a read-only role and keeps Check a payload', async () => {
    as(VIEWER);
    const { container } = open();
    await screen.findByTestId('ctl-count');
    await waitFor(() => expect(calls).toContain('/api/access/permissions/me'));
    await act(async () => undefined);
    expect(screen.queryByTestId('ctl-new')).toBeNull();
    expect(screen.getByTestId('ctl-check')).toBeInTheDocument();
    expect(screen.getByTestId('ctl-ways')).not.toHaveTextContent('I want to keep it working');
    const header = container.querySelector('[data-testid="page-header"]')!;
    expect(countHeaderActions(header)).toEqual({ primary: 1, secondary: 0, overflow: 1, selects: [] });
    expect(screen.getByRole('group', { name: 'Contract status' })).toBeInTheDocument();
  });

  it('shows an empty workspace: no strip, no facts, one empty state and the explainer', async () => {
    answers[LIST] = () => ({ status: 200, body: { items: [], next_cursor: null } });
    answers[SUMMARY] = () => ({ status: 200, body: EMPTY });
    const { container } = open();
    const empty = await screen.findByTestId('ctl-empty');
    expect(empty).toHaveTextContent('No contracts yet');
    expect(within(empty).getByRole('link', { name: /Check a payload/ })).toHaveAttribute(
      'href',
      '/ade/dashboard/contracts/check',
    );
    await screen.findByTestId('ctl-new');
    expect(screen.queryByRole('group', { name: 'Contract status' })).toBeNull();
    expect(screen.queryByLabelText('Contracts summary')).toBeNull();
    expect(screen.queryByTestId('ctl-search')).toBeNull();
    const explainer = screen.getByTestId('ctl-first-run');
    expect(explainer).toHaveTextContent('A contract is a set of requests and responses you expect to keep working.');
    expect(screen.getByTestId('ctl-explainer-link')).toHaveAttribute(
      'href',
      'https://docs.apiome.dev/ship/contracts/contracts-vs-pacts',
    );
    expect(pageGateViolations(container)).toEqual([]);
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contracts-overview-empty', liveMarkup(container.firstElementChild!));
  });

  it('shows the explainer when contracts exist and nothing needs you', async () => {
    const passing = ROWS.filter((row) => row.latest_verdict === 'passed');
    answers[LIST] = () => ({ status: 200, body: { items: passing, next_cursor: null } });
    answers[SUMMARY] = () => ({ status: 200, body: summarize(passing, false) });
    open();
    await screen.findByTestId('ctl-count');
    expect(screen.queryByRole('group', { name: 'Contract status' })).toBeNull();
    expect(await screen.findByTestId('ctl-explainer-link')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Got it' }));
    expect(screen.queryByTestId('ctl-explainer-link')).toBeNull();
  });

  it('draws skeleton rows while the contracts load, never a spinner', async () => {
    answers[LIST] = () => new Promise<never>(() => undefined);
    open();
    expect(await screen.findByTestId('ctl-skeleton')).toBeInTheDocument();
    expect(screen.queryByRole('status', { name: /loading/i })).toBeNull();
  });

  it('shows one banner with Try again when the read fails, and re-reads', async () => {
    answers[LIST] = () => ({ status: 403, body: { success: false, error: 'Permission denied' } });
    const { container } = open();
    const banner = await screen.findByTestId('ctl-error');
    expect(banner).toHaveTextContent('Permission denied');
    expect(screen.queryByRole('group', { name: 'Contract status' })).toBeNull();
    expect(pageGateViolations(container)).toEqual([]);
    answers[LIST] = () => ({ status: 200, body: fixture.page });
    fireEvent.click(within(banner).getByRole('button', { name: 'Try again' }));
    expect(await screen.findByTestId('ctl-contracts-table')).toBeInTheDocument();
    expect(calls.filter((url) => url.startsWith(LIST) && url !== SUMMARY)).toHaveLength(2);
  });

  it('puts the search, a chip and the page cursor into the address', async () => {
    answers[LIST] = () => ({ status: 200, body: { ...fixture.page, next_cursor: 'n2' } });
    open({ filter: 'unchecked' });
    await screen.findByTestId('ctl-contracts-table');
    expect(calls).toContain('/api/contracts?verdict=unchecked&limit=25');
    expect(screen.getByTestId('ctl-chip-unchecked')).toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(screen.getByTestId('ctl-chip-failed'));
    expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts?filter=failed');

    fireEvent.change(screen.getByTestId('ctl-search'), { target: { value: ' checkout ' } });
    fireEvent.submit(screen.getByRole('search'));
    expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts?q=checkout&filter=unchecked');

    fireEvent.click(await screen.findByRole('button', { name: 'Next' }));
    expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts?filter=unchecked&cursor=n2');
    expect(screen.getByRole('button', { name: 'First page' })).toBeDisabled();
  });

  it('lists a strip category through its chip', async () => {
    open();
    await screen.findByText('Mobile checkout fails on the newest run.');
    fireEvent.click(screen.getByRole('button', { name: 'List them' }));
    expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts?filter=failed');
  });

  it('reports what in the address it could not use', async () => {
    open({ filter: 'red' });
    const problems = await screen.findByTestId('ctl-problems');
    expect(problems).toHaveTextContent('There is no filter called “red”');
    expect(calls).toContain('/api/contracts?limit=25');
  });

  it('says when nothing matches, and offers every contract', async () => {
    answers[LIST] = () => ({ status: 200, body: { items: [], next_cursor: null } });
    open({ q: 'nothing' });
    const none = await screen.findByTestId('ctl-no-match');
    expect(none).toHaveTextContent('Nothing matches “nothing”');
    fireEvent.click(within(none).getByRole('button', { name: 'Show every contract' }));
    expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts');
  });

  it('opens the Check page from the header and the ways in', async () => {
    open();
    expect(await screen.findByTestId('ctl-check')).toHaveAttribute('href', '/ade/dashboard/contracts/check');
    expect(screen.getByTestId('ctl-way-check')).toHaveAttribute('href', '/ade/dashboard/contracts/check');
    expect(within(screen.getByTestId('contracts-tabs')).getByRole('link', { name: /Check/ })).toHaveAttribute(
      'href',
      '/ade/dashboard/contracts/check',
    );
  });

  it('opens the command of an action with no screen yet', async () => {
    open();
    expect(await screen.findByTestId('ctl-way-trace')).toHaveAttribute('href', '/ade/dashboard/contracts/workflows');
    fireEvent.click(screen.getByTestId('ctl-way-ci'));
    const dialog = await screen.findByTestId('ctl-command-dialog');
    expect(dialog).toHaveTextContent('Test contracts in CI');
    expect(within(dialog).getByTestId('command-block-code')).toHaveTextContent('apiome contract test ./contracts');
    fireEvent.click(within(dialog).getAllByRole('button', { name: 'Close' })[0]);
    await waitFor(() => expect(screen.queryByTestId('ctl-command-dialog')).toBeNull());

  });

  it('opens New contract and Import contract files on the Contracts list', async () => {
    open();
    expect(await screen.findByTestId('ctl-new')).toHaveAttribute('href', '/ade/dashboard/contracts/contracts/new');
    expect(screen.getByTestId('ctl-way-new')).toHaveAttribute('href', '/ade/dashboard/contracts/contracts/new');
    expect(screen.getByTestId('ctl-way-import')).toHaveAttribute('href', '/ade/dashboard/contracts/contracts?import=1');
    expect(within(screen.getByTestId('contracts-tabs')).getByRole('link', { name: /Contracts/ })).toHaveAttribute(
      'href',
      '/ade/dashboard/contracts/contracts',
    );
  });

  it('opens a row action’s command from the row menu', async () => {
    open();
    const trigger = await screen.findByTestId('ctl-row-menu-mobile-checkout');
    fireEvent.pointerDown(trigger, { button: 0, ctrlKey: false });
    fireEvent.keyDown(trigger, { key: 'Enter' });
    const run = await screen.findByTestId('ctl-row-run');
    // Show the contract has its page (SCT-6.4): the row is a link, like the contract's name.
    expect(screen.getByTestId('ctl-row-show')).toHaveAttribute('href', '/ade/dashboard/contracts/contracts/mobile-checkout');
    expect(screen.getByTestId('ctl-open-mobile-checkout')).toHaveAttribute('href', '/ade/dashboard/contracts/contracts/mobile-checkout');
    fireEvent.click(run);
    expect(await screen.findByTestId('ctl-command-dialog')).toHaveTextContent(
      'apiome contract test --contract mobile-checkout',
    );
  });

  it('says when the summary counted only the first thousand', async () => {
    answers[SUMMARY] = () => ({ status: 200, body: { ...FULL, truncated: true } });
    open();
    expect(await screen.findByLabelText('Contracts summary')).toHaveTextContent('counted over the first 1,000');
  });
});

describe('the Contracts tab row', () => {
  it('marks only the page’s own tab', () => {
    render(<ContractTestingTabs active="runs" tabs={CONTRACT_TESTING_TABS} />);
    const links = screen.getAllByRole('link');
    expect(links.map((link) => link.textContent)).toEqual(['Overview', 'Check', 'Contracts', 'Runs', 'Workflows', 'Settings']);
    expect(links.filter((link) => link.getAttribute('aria-current') === 'page').map((l) => l.textContent)).toEqual(['Runs']);
  });

  it('links each tab below the area route', () => {
    render(<ContractTestingTabs active="overview" tabs={CONTRACT_TESTING_TABS} />);
    expect(screen.getByRole('link', { name: /Workflows/ })).toHaveAttribute('href', '/ade/dashboard/contracts/workflows');
  });
});
