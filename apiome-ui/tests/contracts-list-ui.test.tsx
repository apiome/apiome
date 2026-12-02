/**
 * **All contracts**, **New contract** and **Import contract files** — SCT-6.3 (#7405).
 *
 * The list (`docs/mockups/contract-testing/contracts.html`, Notes → States):
 * * populated: the tab row with Contracts active, Import contract files and New contract in the
 *   header, every contract with its handle, project, policy, cases, last run, verdict, owner and
 *   labels, selection boxes; axe passes;
 * * read-only (no `contracts:create` / `contracts:edit` / `contracts:delete`): no selection, no bulk
 *   bar, no header actions, and Restore is hidden in the Deleted view;
 * * search, project, owner, label, verdict chips, the Deleted chip and the page go into the address;
 * * a selection opens the bulk bar: Run against…, Label, Download files, Delete;
 * * empty workspace, a filter that matches nothing, loading skeletons and the error banner.
 *
 * New contract and Import contract files run against REST answers **recorded from the real routes**
 * (`tests/fixtures/contracts-list-answers.json`, see `apiome-rest/tests/test_contract_ui_answers_db.py`),
 * passed through the BFF's own answer shape.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `contracts-list`, `contracts-new` and
 * `contracts-import`.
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

import overview from './fixtures/contracts-overview.json';
import check from './fixtures/contracts-check.json';
import recordedAnswers from './fixtures/contracts-list-answers.json';
import ContractsListClient from '../src/app/components/ade/contractsList/ContractsListClient';
import { readListQuery, type ListDialog, type ListRow } from '../lib/contracts-list';
import { refusal } from '../lib/contracts-proxy';
import { countHeaderActions } from './helpers/page-gates';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const EDITOR = { is_admin: false, permissions: ['contracts:view', 'contracts:create', 'contracts:edit', 'contracts:delete'] };
const VIEWER = { is_admin: false, permissions: ['contracts:view'] };
const LABELS: Record<string, string[]> = { 'mobile-checkout': ['mobile'], 'partner-refunds': ['partner'], 'checkout-flow': ['web'] };
const ROWS = (overview.page.items as unknown as ListRow[]).map((row) => ({ ...row, labels: LABELS[row.slug] ?? row.labels }));
const PAGE = { items: ROWS, next_cursor: null };
const TEAMS = {
  teams: [
    { id: 't-mobile', slug: 'mobile', name: 'Mobile team' },
    { id: 't-partners', slug: 'partners', name: 'Partner squad' },
  ],
  count: 2,
};
const CONSUMERS = { consumers: [{ consumer: { id: 'c-ios', slug: 'ios-app', name: 'iOS app' } }] };

type Recorded = { status: number; body: unknown };
const recorded = recordedAnswers as Record<string, Recorded>;

/** A recorded REST answer as the BFF answers it: a success with `success: true`, a refusal through `refusal`. */
function bff(name: string): { status: number; body: unknown } {
  const answer = recorded[name];
  if (answer.status >= 400) return refusal(answer.status, answer.body);
  return { status: answer.status, body: { success: true, ...(answer.body as object) } };
}

type Answer = { status: number; body: unknown };
type Call = { method: string; url: string; body: unknown };
let answers: Record<string, (call: Call) => Answer>;
let calls: Call[];

/** The proxies: `METHOD url-prefix` (or a bare prefix for any method); the longest match answers. */
function installFetch() {
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? 'GET').toUpperCase();
    const raw = init?.body;
    const body = typeof raw === 'string' ? JSON.parse(raw) : raw ?? null;
    const call = { method, url, body };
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

/** Answer as a role. */
function as(role: typeof EDITOR) {
  answers['/api/access/permissions/me'] = () => ({ status: 200, body: { success: true, data: role } });
}

beforeEach(() => {
  replace.mockReset();
  push.mockReset();
  calls = [];
  window.localStorage.clear();
  answers = {
    'GET /api/contracts?': () => ({ status: 200, body: PAGE }),
    '/api/projects': () => ({ status: 200, body: { success: true, projects: check.projects } }),
    '/api/versions': () => ({ status: 200, body: { success: true, versions: check.versions } }),
    '/api/teams': () => ({ status: 200, body: TEAMS }),
    '/api/consumers/': () => ({ status: 200, body: CONSUMERS }),
  };
  as(EDITOR);
  installFetch();
});

const open = (query: Record<string, string> = {}, dialog: ListDialog = null) =>
  render(<ContractsListClient query={readListQuery(query, dialog)} initialProject={dialog === 'new' ? (query.project ?? '') : ''} />);
const writes = (method: string, prefix: string) => calls.filter((call) => call.method === method && call.url.startsWith(prefix));
const bodyMarkup = () => liveMarkup(document.body).replace(/^<body[^>]*>|<\/body>$/g, '');

/** Wait until the role is read and the rows are drawn. */
async function loaded() {
  await screen.findByTestId('ctc-row-mobile-checkout');
  await waitFor(() => expect(screen.getByTestId('ctc-new')).toBeInTheDocument());
}

describe('All contracts', () => {
  it('lists every contract with its labels and selection, and passes axe', async () => {
    const { container } = open();
    await loaded();
    const tabs = screen.getByTestId('contracts-tabs');
    expect(within(tabs).getByRole('link', { name: /Contracts/ })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByTestId('ctc-import')).toHaveTextContent('Import contract files');
    expect(countHeaderActions(container)).toMatchObject({ primary: 1, secondary: 1 });

    const row = screen.getByTestId('ctc-row-mobile-checkout');
    expect(row).toHaveTextContent('Mobile checkout');
    expect(row).toHaveTextContent('mobile-checkout');
    // The name opens the contract's page (SCT-6.4).
    expect(within(row).getByRole('link', { name: 'Mobile checkout' })).toHaveAttribute('href', '/ade/dashboard/contracts/contracts/mobile-checkout');
    expect(row).toHaveTextContent('Payments API');
    expect(row).toHaveTextContent('Every version, drafts included');
    expect(row).toHaveTextContent('14');
    expect(row).toHaveTextContent('Failed');
    expect(row).toHaveTextContent('Mobile team');
    expect(within(row).getByRole('button', { name: 'mobile' })).toBeInTheDocument();
    expect(screen.getByTestId('ctc-count')).toHaveTextContent('5 contracts');
    expect(screen.getByTestId('ctc-cli')).toHaveTextContent('apiome contract list --verdict failed');
    expect(calls.find((call) => call.url.startsWith('/api/contracts?'))?.url).toBe('/api/contracts?limit=25');

    // Choose two rows: the bulk bar names them and offers every action.
    fireEvent.click(screen.getByTestId('ctc-select-mobile-checkout'));
    fireEvent.click(screen.getByTestId('ctc-select-partner-refunds'));
    const bar = screen.getByTestId('ctc-bulk');
    expect(bar).toHaveTextContent('2 selected');
    expect(within(bar).getAllByRole('button').map((button) => button.textContent)).toEqual([
      'Run against…',
      'Label',
      'Download files',
      'Delete',
      'Clear selection',
    ]);
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contracts-list', liveMarkup(container.firstElementChild!));

    fireEvent.click(screen.getByTestId('ctc-select-all'));
    expect(screen.getByTestId('ctc-bulk')).toHaveTextContent('5 selected');
    fireEvent.click(screen.getByTestId('ctc-bulk-clear'));
    expect(screen.queryByTestId('ctc-bulk')).toBeNull();
  });

  it('shows a read-only role no selection, no bulk bar, no header actions and no Restore', async () => {
    as(VIEWER);
    answers['GET /api/contracts?state=deleted'] = () => bff('list-deleted');
    const { unmount } = open();
    await screen.findByTestId('ctc-row-mobile-checkout');
    await waitFor(() => expect(calls.some((call) => call.url === '/api/access/permissions/me')).toBe(true));
    expect(screen.queryByTestId('ctc-select-all')).toBeNull();
    expect(screen.queryByTestId('ctc-select-mobile-checkout')).toBeNull();
    expect(screen.queryByTestId('ctc-new')).toBeNull();
    expect(screen.queryByTestId('ctc-import')).toBeNull();
    expect(screen.queryByTestId('ctc-bulk')).toBeNull();
    unmount();

    open({ view: 'deleted' });
    const deleted = await screen.findByTestId('ctc-deleted-fraud-checks');
    expect(deleted).toHaveTextContent('1 Dec 2026 by ada@example.com');
    expect(screen.queryByTestId('ctc-restore-fraud-checks')).toBeNull();
  });

  it('keeps search, project, owner, label, chips and the Deleted view in the address', async () => {
    open({ q: 'pay' });
    await loaded();
    expect(calls.find((call) => call.url.startsWith('/api/contracts?'))?.url).toBe('/api/contracts?q=pay&limit=25');
    fireEvent.change(screen.getByTestId('ctc-search'), { target: { value: 'checkout' } });
    fireEvent.submit(screen.getByRole('search'));
    expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/contracts?q=checkout');
    await waitFor(() => expect(screen.getByTestId('ctc-project')).toHaveTextContent('Payments API'));
    fireEvent.change(screen.getByTestId('ctc-project'), { target: { value: 'payments-api' } });
    expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/contracts?q=pay&project=payments-api');
    await waitFor(() => expect(screen.getByTestId('ctc-owner')).toHaveTextContent('Mobile team'));
    fireEvent.change(screen.getByTestId('ctc-owner'), { target: { value: 'mobile' } });
    expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/contracts?q=pay&owner=mobile');
    fireEvent.click(screen.getByTestId('ctc-chip-failed'));
    expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/contracts?q=pay&filter=failed');
    fireEvent.click(screen.getByTestId('ctc-label-partner-refunds-partner'));
    expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/contracts?q=pay&label=partner');
    fireEvent.click(screen.getByTestId('ctc-chip-deleted'));
    expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/contracts?q=pay&view=deleted');
  });

  it('reads the label filter from the address and clears it from its chip', async () => {
    open({ label: 'partner', filter: 'broken' });
    await loaded();
    expect(calls.find((call) => call.url.startsWith('/api/contracts?'))?.url).toBe('/api/contracts?label=partner&limit=25');
    expect(screen.getByTestId('ctc-problems')).toHaveTextContent('There is no filter called “broken”');
    fireEvent.click(screen.getByTestId('ctc-chip-label'));
    expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/contracts');
  });

  it('runs the chosen contracts against a version', async () => {
    answers['POST /api/contracts/'] = () => bff('run');
    open();
    await loaded();
    fireEvent.click(screen.getByTestId('ctc-select-mobile-checkout'));
    fireEvent.click(screen.getByTestId('ctc-select-partner-refunds'));
    fireEvent.click(screen.getByTestId('ctc-bulk-run'));
    const dialog = await screen.findByTestId('ctc-run-dialog');
    expect(dialog).toHaveTextContent('Mobile checkout and Partner refunds');
    fireEvent.change(within(dialog).getByTestId('ctc-run-version'), { target: { value: '3.1.0' } });
    expect(within(dialog).getByTestId('ctc-bulk-command')).toHaveTextContent(
      'apiome contract test --contract mobile-checkout --contract partner-refunds --version 3.1.0',
    );
    fireEvent.click(within(dialog).getByTestId('ctc-bulk-confirm'));
    await waitFor(() => expect(screen.queryByTestId('ctc-run-dialog')).toBeNull());
    expect(writes('POST', '/api/contracts/').map((call) => [call.url, call.body])).toEqual([
      ['/api/contracts/mobile-checkout/runs', { version: '3.1.0' }],
      ['/api/contracts/partner-refunds/runs', { version: '3.1.0' }],
    ]);
    expect(screen.getByTestId('ctc-notice')).toHaveTextContent('2 contracts are running.');
  });

  it('labels, downloads and deletes the chosen contracts, naming what one refuses', async () => {
    answers['PATCH /api/contracts/'] = () => bff('label');
    answers['DELETE /api/contracts/mobile-checkout'] = () => bff('delete');
    answers['DELETE /api/contracts/partner-refunds'] = () => ({ status: 403, body: { success: false, error: 'Permission denied' } });
    const clicks = jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
    open();
    await loaded();
    fireEvent.click(screen.getByTestId('ctc-select-mobile-checkout'));
    fireEvent.click(screen.getByTestId('ctc-select-partner-refunds'));

    fireEvent.click(screen.getByTestId('ctc-bulk-label'));
    let dialog = await screen.findByTestId('ctc-label-dialog');
    expect(within(dialog).getByTestId('ctc-bulk-confirm')).toBeDisabled();
    fireEvent.change(within(dialog).getByTestId('ctc-label-text'), { target: { value: 'partner' } });
    fireEvent.click(within(dialog).getByTestId('ctc-bulk-confirm'));
    await waitFor(() => expect(screen.queryByTestId('ctc-label-dialog')).toBeNull());
    // Partner refunds already carries the label, so only Mobile checkout is written.
    expect(writes('PATCH', '/api/contracts/').map((call) => [call.url, call.body])).toEqual([
      ['/api/contracts/mobile-checkout', { labels: ['mobile', 'partner'] }],
    ]);

    await screen.findByTestId('ctc-row-mobile-checkout');
    fireEvent.click(screen.getByTestId('ctc-select-mobile-checkout'));
    fireEvent.click(screen.getByTestId('ctc-select-partner-refunds'));
    fireEvent.click(screen.getByTestId('ctc-bulk-download'));
    expect(clicks).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId('ctc-notice')).toHaveTextContent('Downloading 2 contract files.');
    clicks.mockRestore();

    fireEvent.click(screen.getByTestId('ctc-bulk-delete'));
    dialog = await screen.findByTestId('ctc-delete-dialog');
    expect(within(dialog).getByTestId('ctc-delete-names')).toHaveTextContent('Mobile checkout and Partner refunds stop running.');
    expect(within(dialog).getByTestId('ctc-bulk-command')).toHaveTextContent('apiome contract delete mobile-checkout partner-refunds');
    fireEvent.click(within(dialog).getByTestId('ctc-bulk-confirm'));
    expect(await within(dialog).findByTestId('ctc-bulk-problems')).toHaveTextContent('Partner refunds: Permission denied');
    expect(writes('DELETE', '/api/contracts/')).toHaveLength(2);
    expect(screen.getByTestId('ctc-notice')).toHaveTextContent('1 contract deleted.');
  });

  it('restores a contract from the Deleted view', async () => {
    answers['GET /api/contracts?state=deleted'] = () => bff('list-deleted');
    answers['POST /api/contracts/'] = () => bff('restore');
    open({ view: 'deleted' });
    expect(await screen.findByTestId('ctc-deleted-note')).toHaveTextContent('keep their cases, revisions and runs');
    const deleted = await screen.findByTestId('ctc-deleted-fraud-checks');
    expect(screen.queryByTestId('ctc-chip-failed')).toBeNull();
    const id = (recorded['list-deleted'].body as { items: ListRow[] }).items[0].id;
    fireEvent.click(await within(deleted).findByTestId('ctc-restore-fraud-checks'));
    await waitFor(() => expect(screen.getByTestId('ctc-notice')).toHaveTextContent('Restored Fraud checks.'));
    expect(writes('POST', '/api/contracts/').map((call) => call.url)).toEqual([`/api/contracts/${id}/restore`]);
  });

  it('says how to start on an empty workspace, and offers Clear filters when a filter matches nothing', async () => {
    answers['GET /api/contracts?'] = () => ({ status: 200, body: { items: [], next_cursor: null } });
    const { unmount } = open();
    const empty = await screen.findByTestId('ctc-empty');
    expect(empty).toHaveTextContent('No contracts yet');
    expect(empty).toHaveTextContent('Save a case from the Check page, or import contract files.');
    await within(empty).findByTestId('ctc-empty-new');
    unmount();

    open({ q: 'nothing', project: 'payments-api' });
    const none = await screen.findByTestId('ctc-no-match');
    expect(none).toHaveTextContent('No contract matches these filters.');
    fireEvent.click(within(none).getByTestId('ctc-clear'));
    expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/contracts');
  });

  it('draws skeleton rows while loading, and one banner with Try again on a failure', async () => {
    let fail = true;
    let release: () => void = () => undefined;
    answers['GET /api/contracts?'] = () =>
      fail ? { status: 403, body: { success: false, error: 'Permission denied' } } : { status: 200, body: PAGE };
    open();
    const banner = await screen.findByTestId('ctc-error');
    expect(banner).toHaveTextContent('Permission denied');
    expect(screen.queryByTestId('ctc-bulk')).toBeNull();
    fail = false;
    const pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    answers['GET /api/contracts?'] = () => pending.then(() => ({ status: 200, body: PAGE })) as unknown as Answer;
    fireEvent.click(within(banner).getByRole('button', { name: 'Try again' }));
    expect(await screen.findByTestId('ctc-skeleton')).toBeInTheDocument();
    await act(async () => release());
    expect(await screen.findByTestId('ctc-row-mobile-checkout')).toBeInTheDocument();
  });
});

describe('New contract', () => {
  /** Fill the form as the mockup shows it. */
  async function fill() {
    const dialog = await screen.findByTestId('ctc-new-dialog');
    await waitFor(() => expect(within(dialog).getByTestId('ctc-new-project')).toBeEnabled());
    fireEvent.change(within(dialog).getByTestId('ctc-new-name'), { target: { value: 'Mobile checkout' } });
    fireEvent.change(within(dialog).getByTestId('ctc-new-project'), { target: { value: 'payments-api' } });
    await waitFor(() => expect(within(dialog).getByTestId('ctc-new-owner')).toHaveTextContent('Mobile team'));
    fireEvent.change(within(dialog).getByTestId('ctc-new-owner'), { target: { value: 't-mobile' } });
    return dialog;
  }

  it('starts from the workspace’s strictness and reading (SCT-6.8)', async () => {
    answers['GET /api/contracts/settings'] = () => ({
      status: 200,
      body: {
        success: true,
        default_profile: 'lenient',
        default_mode: 'consumer',
        run_keep_count: 200,
        run_keep_days: 180,
        ignore: [],
        agent_run_start: false,
        gate_policy: 'warn',
        configured: true,
        can_edit: false,
        updated_at: null,
      },
    });
    open({}, 'new');
    const dialog = await screen.findByTestId('ctc-new-dialog');
    await waitFor(() => expect(within(dialog).getByTestId('ctc-new-profile')).toHaveValue('lenient'));
    expect(within(dialog).getByTestId('ctc-new-mode')).toHaveValue('consumer');
  });

  it('opens from /new, follows the name with the handle, and creates the contract', async () => {
    answers['POST /api/contracts'] = () => bff('create');
    open({}, 'new');
    const dialog = await fill();
    expect(within(dialog).getByTestId('ctc-new-handle')).toHaveTextContent('Handle: mobile-checkout');
    expect(within(dialog).getByTestId('ctc-new-command')).toHaveTextContent('apiome contract push mobile-checkout.contract.yaml');

    // The version I pick: the project's versions, drafts named.
    fireEvent.click(within(dialog).getByTestId('ctc-policy-pinned').querySelector('input')!);
    expect(within(dialog).getByTestId('ctc-new-why')).toHaveTextContent('Pick the version to pin.');
    await waitFor(() => expect(within(dialog).getByTestId('ctc-new-version')).toHaveTextContent('3.1.0 (draft)'));
    fireEvent.change(within(dialog).getByTestId('ctc-new-version'), { target: { value: '3.0.2' } });
    fireEvent.change(within(dialog).getByTestId('ctc-new-profile'), { target: { value: 'strict' } });
    await waitFor(() => expect(within(dialog).getByTestId('ctc-new-consumer')).toHaveTextContent('iOS app'));
    fireEvent.change(within(dialog).getByTestId('ctc-new-consumer'), { target: { value: 'c-ios' } });

    // First cases: pasted curl.
    fireEvent.click(within(dialog).getByTestId('ctc-first-paste').querySelector('input')!);
    fireEvent.change(within(dialog).getByTestId('ctc-new-paste'), { target: { value: 'curl https://api.example.com/pets/1' } });
    expect(within(dialog).getByTestId('ctc-new-paste-note')).toBeInTheDocument();
    expect(within(dialog).queryByTestId('ctc-new-why')).toBeNull();
    expect(await axe(document.body, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contracts-new', bodyMarkup());

    fireEvent.click(within(dialog).getByTestId('ctc-new-create'));
    await waitFor(() => expect(screen.queryByTestId('ctc-new-dialog')).toBeNull());
    expect(writes('POST', '/api/contracts').map((call) => call.body)).toEqual([
      {
        slug: 'mobile-checkout',
        name: 'Mobile checkout',
        project: 'payments-api',
        version_policy: 'pinned:3.0.2',
        profile: 'strict',
        mode: 'provider',
        owner_team: 't-mobile',
        consumer: 'c-ios',
        input: 'curl https://api.example.com/pets/1',
        source: 'curl',
      },
    ]);
    // The notice reads REST's recorded answer: one case, resolved.
    expect(screen.getByTestId('ctc-notice')).toHaveTextContent('Created Checkout flow with 1 case.');
  });

  it('shows REST’s refusal in the dialog, and lets the handle be changed', async () => {
    answers['POST /api/contracts'] = () => ({ status: 409, body: { success: false, error: 'A live contract has the handle mobile-checkout.' } });
    open({}, 'new');
    const dialog = await fill();
    fireEvent.click(within(dialog).getByTestId('ctc-new-slug-edit'));
    fireEvent.change(within(dialog).getByTestId('ctc-new-slug'), { target: { value: 'Check' } });
    expect(within(dialog).getByTestId('ctc-new-why')).toHaveTextContent('“check” is kept for Apiome’s own pages');
    fireEvent.change(within(dialog).getByTestId('ctc-new-slug'), { target: { value: 'mobile-checkout' } });
    fireEvent.click(within(dialog).getByTestId('ctc-new-create'));
    expect(await within(dialog).findByTestId('ctc-new-error')).toHaveTextContent('A live contract has the handle mobile-checkout.');
  });

  it('creates the contract empty, then opens the review of the spec’s examples', async () => {
    answers['POST /api/contracts'] = () => bff('create-from-plan');
    open({ project: 'payments-api' }, 'new');
    const dialog = await screen.findByTestId('ctc-new-dialog');
    await waitFor(() => expect(within(dialog).getByTestId('ctc-new-project')).toHaveValue('payments-api'));
    fireEvent.change(within(dialog).getByTestId('ctc-new-name'), { target: { value: 'Fraud checks' } });
    fireEvent.click(within(dialog).getByTestId('ctc-first-examples').querySelector('input')!);
    expect(within(dialog).getByTestId('ctc-new-review-note')).toHaveTextContent('nothing is added before you choose');
    fireEvent.click(within(dialog).getByTestId('ctc-new-create'));
    const review = await screen.findByTestId('contract-from-source-dialog');
    expect(review).toHaveTextContent('Fraud checks');
    expect(writes('POST', '/api/contracts')[0].body).not.toHaveProperty('cases');
    expect(screen.getByTestId('ctc-notice')).toHaveTextContent('Created Fraud checks with 0 cases.');
  });
});

describe('Import contract files', () => {
  const file = (name: string, text = 'format: apiome.contract/v1\n') => new File([text], name, { type: 'application/yaml' });

  it('shows what each file does before anything is saved, then imports only what changes', async () => {
    answers['PUT /api/contracts/checkout/file?dry_run=1'] = () => bff('plan-change');
    answers['PUT /api/contracts/fraud-checks/file?dry_run=1'] = () => bff('plan-create');
    answers['PUT /api/contracts/same/file?dry_run=1'] = () => bff('plan-no-change');
    answers['PUT /api/contracts/broken/file?dry_run=1'] = () => bff('plan-refused');
    answers['POST /api/contracts'] = () => bff('create-from-plan');
    answers['PUT /api/contracts/checkout/file?'] = () => bff('import-change');
    answers['PUT /api/contracts/fraud-checks/file'] = () => bff('import-create');
    open({ import: '1' });
    const dialog = await screen.findByTestId('ctc-import-dialog');
    expect(within(dialog).getByTestId('ctc-import-confirm')).toBeDisabled();
    fireEvent.change(within(dialog).getByTestId('ctc-import-file'), {
      target: {
        files: [
          file('checkout.contract.yaml'),
          file('fraud-checks.contract.yaml'),
          file('same.contract.yaml'),
          file('broken.contract.yaml'),
          file('notes.txt'),
        ],
      },
    });
    await waitFor(() => expect(within(dialog).getByTestId('ctc-import-confirm')).toHaveTextContent('Import 2 contracts'));
    const row = (name: string) => within(dialog).getByTestId(`ctc-import-row-${name}`);
    expect(row('checkout.contract.yaml')).toHaveTextContent('Changes');
    expect(row('checkout.contract.yaml')).toHaveTextContent('1 setting changed, 1 case added, 1 edited — new revision');
    expect(row('checkout.contract.yaml')).toHaveTextContent('profile: balanced → strict');
    expect(row('fraud-checks.contract.yaml')).toHaveTextContent('Fraud checks');
    expect(row('fraud-checks.contract.yaml')).toHaveTextContent('Creates');
    expect(row('same.contract.yaml')).toHaveTextContent('No change');
    expect(row('broken.contract.yaml')).toHaveTextContent('Refused');
    expect(row('broken.contract.yaml')).toHaveTextContent('/cases/0/expect: `expect` is `valid` or `invalid`');
    expect(row('notes.txt')).toHaveTextContent('Not a contract file');
    expect(within(dialog).getByTestId('ctc-import-note')).toHaveTextContent('2 files are refused and will be skipped.');
    fireEvent.change(within(dialog).getByTestId('ctc-import-message'), { target: { value: 'Sync from mobile-app' } });
    expect(within(dialog).getByTestId('ctc-import-command')).toHaveTextContent(
      'apiome contract push contracts/ --message "Sync from mobile-app" --dry-run',
    );
    expect(await axe(document.body, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contracts-import', bodyMarkup());

    fireEvent.click(within(dialog).getByTestId('ctc-import-confirm'));
    await waitFor(() => expect(screen.queryByTestId('ctc-import-dialog')).toBeNull());
    const head = (recorded['plan-change'].body as { contract: { revision: { content_hash: string } } }).contract.revision.content_hash;
    expect(calls.filter((call) => call.method !== 'GET' && !call.url.includes('dry_run')).map((call) => [call.method, call.url])).toEqual([
      ['PUT', `/api/contracts/checkout/file?message=Sync+from+mobile-app&ifMatch=${head}`],
      ['POST', '/api/contracts'],
      ['PUT', '/api/contracts/fraud-checks/file?message=Sync+from+mobile-app'],
    ]);
    // The new contract is created with the body REST's dry run gave, then its file is imported.
    expect(writes('POST', '/api/contracts')[0].body).toEqual((recorded['plan-create'].body as { create: unknown }).create);
    expect(screen.getByTestId('ctc-notice')).toHaveTextContent('Imported 2 contracts.');
  });

  it('says when nothing would change, and refuses a create for a role that cannot create', async () => {
    as({ is_admin: false, permissions: ['contracts:view', 'contracts:edit'] });
    answers['PUT /api/contracts/same/file?dry_run=1'] = () => bff('plan-no-change');
    answers['PUT /api/contracts/fraud-checks/file?dry_run=1'] = () => bff('plan-create');
    open({ import: '1' });
    const dialog = await screen.findByTestId('ctc-import-dialog');
    await waitFor(() => expect(screen.getByTestId('ctc-import')).toBeInTheDocument());
    fireEvent.change(within(dialog).getByTestId('ctc-import-file'), {
      target: { files: [file('same.contract.yaml'), file('fraud-checks.contract.yaml')] },
    });
    await waitFor(() => expect(within(dialog).getByTestId('ctc-import-row-fraud-checks.contract.yaml')).toHaveTextContent('Refused'));
    expect(within(dialog).getByTestId('ctc-import-row-fraud-checks.contract.yaml')).toHaveTextContent('your role cannot create contracts');
    expect(within(dialog).getByTestId('ctc-import-note')).toHaveTextContent('Nothing to change.');
    expect(within(dialog).getByTestId('ctc-import-confirm')).toBeDisabled();
    expect(screen.queryByTestId('ctc-new')).toBeNull();
  });
});
