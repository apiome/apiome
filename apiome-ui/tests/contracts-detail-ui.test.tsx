/**
 * One contract's page: detail and case editor — SCT-6.4 (#7406).
 *
 * The page (`docs/mockups/contract-testing/contract.html`, Notes → States) against REST answers
 * **recorded from the real routes** (`tests/fixtures/contracts-detail-answers.json`, see
 * `apiome-rest/tests/test_contract_detail_ui_answers_db.py`), passed through the BFF's own answer
 * shape:
 * * populated: the facts line, one verdict tile per version, the cases with their operation,
 *   expectation and last verdict, the reason a case resolves to no operation; axe passes;
 * * **editing**: the editor opens a case as the Check page's form and saves only what changed;
 * * **reordering**: Move up / Move down and drag and drop save the new order;
 * * **conflict**: a write someone else got in front of (412) overwrites nothing and says who saved;
 * * **ignore-rule expiry**: an expired rule is marked and says its findings count again;
 * * **read-only**: no switches, drag handles, menus or header actions; Settings is read-only;
 * * the Runs, Revisions and Settings tabs, Run now, the empty, missing and failed states.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `contract-detail`,
 * `contract-case-editor` and `contract-revisions`.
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

/** Monaco as a textarea, so a body can be read and typed. */
jest.mock('@monaco-editor/react', () => {
  function MockMonaco(props: { value?: string; options?: { ariaLabel?: string }; onChange?: (value: string | undefined) => void }) {
    return (
      <textarea
        className="ctk-mono ctk-editor__plain"
        aria-label={props.options?.ariaLabel ?? 'Editor'}
        rows={8}
        value={props.value ?? ''}
        onChange={(event) => props.onChange?.(event.target.value)}
      />
    );
  }
  return { __esModule: true, default: MockMonaco };
});

const loadRevisionDocument = jest.fn();
jest.mock('@/app/utils/revision-document', () => ({
  loadRevisionDocument: (...args: unknown[]) => loadRevisionDocument(...args),
}));

import recordedAnswers from './fixtures/contracts-detail-answers.json';
import ContractDetailClient from '../src/app/components/ade/contractsDetail/ContractDetailClient';
import { readDetailQuery, type ContractCase, type ContractDetail, type Revision } from '../lib/contracts-detail';
import { refusal } from '../lib/contracts-proxy';
import { countHeaderActions, pageGateViolations } from './helpers/page-gates';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const EDITOR = { is_admin: false, permissions: ['contracts:view', 'contracts:create', 'contracts:edit', 'contracts:delete'] };
const VIEWER = { is_admin: false, permissions: ['contracts:view'] };
const SLUG = 'mobile-checkout';
const API = `/api/contracts/${SLUG}`;
const ROUTE = `/ade/dashboard/contracts/contracts/${SLUG}`;

type Recorded = { status: number; body: unknown };
const recorded = recordedAnswers as unknown as Record<string, Recorded>;
const CONTRACT = recorded.contract.body as ContractDetail;
const CASES = (recorded.cases.body as { items: ContractCase[] }).items;
const HEAD = (recorded.cases.body as { revision: { content_hash: string } }).revision.content_hash;
const [READ, TEXT_ID, REJECT, WALLET, REMOVE] = CASES;
/** The bound version's document: the one operation the recorded cases resolve to. */
const SPEC = { openapi: '3.0.3', paths: { '/pets/{id}': { get: { operationId: 'getPet' } } } };
const VERSIONS = [
  { id: 'v2', versionId: '2.0.0', published: false },
  { id: 'v1', versionId: '1.0.0', published: true },
];

/** A recorded REST answer as the BFF answers it: a success with `success: true`, a refusal through `refusal`. */
function bff(name: string, patch: Record<string, unknown> = {}): { status: number; body: unknown } {
  const answer = recorded[name];
  if (answer.status >= 400) return refusal(answer.status, answer.body);
  return { status: answer.status, body: { success: true, ...(answer.body as object), ...patch } };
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
  // Only the clock is faked, so an ignore rule's expiry reads the same on any day.
  jest.useFakeTimers({
    now: Date.UTC(2026, 11, 1, 12),
    doNotFake: [
      'setTimeout',
      'clearTimeout',
      'setInterval',
      'clearInterval',
      'setImmediate',
      'clearImmediate',
      'nextTick',
      'queueMicrotask',
      'performance',
      'hrtime',
      'requestAnimationFrame',
      'cancelAnimationFrame',
      'requestIdleCallback',
      'cancelIdleCallback',
    ],
  });
  replace.mockReset();
  push.mockReset();
  calls = [];
  window.localStorage.clear();
  window.history.replaceState(null, '', ROUTE);
  loadRevisionDocument.mockReset();
  loadRevisionDocument.mockResolvedValue({ text: JSON.stringify(SPEC), sha256: 'x', notModified: false });
  answers = {
    [`GET ${API}`]: () => bff('contract'),
    [`GET ${API}/cases`]: () => bff('cases'),
    [`GET ${API}/status`]: () => bff('status'),
    [`GET ${API}/runs?`]: () => bff('runs'),
    [`GET ${API}/runs/2`]: () => bff('run-report'),
    [`GET ${API}/revisions?`]: () => bff('revisions'),
    [`GET ${API}/revisions/3`]: () => bff('revision-3'),
    [`GET ${API}/revisions/2`]: () => bff('revision-2'),
    '/api/versions': () => ({ status: 200, body: { success: true, versions: VERSIONS } }),
    '/api/teams': () => ({ status: 200, body: { teams: [{ id: CONTRACT.owner_team?.id, slug: 'mobile', name: 'Mobile team' }], count: 1 } }),
    '/api/consumers/': () => ({ status: 200, body: { consumers: [{ consumer: { id: 'c-ios', slug: 'ios-app', name: 'iOS app' } }] } }),
  };
  as(EDITOR);
  installFetch();
});

afterEach(() => {
  jest.useRealTimers();
});

const open = (query: Record<string, string> = {}) => render(<ContractDetailClient slug={SLUG} query={readDetailQuery(query)} />);
const writes = (method: string, prefix: string) => calls.filter((call) => call.method === method && call.url.startsWith(prefix));
const bodyMarkup = () => liveMarkup(document.body).replace(/^<body[^>]*>|<\/body>$/g, '');
const row = (item: ContractCase) => screen.getByTestId(`ctd-row-${item.id}`);
const caseNames = () => screen.getAllByTestId(/^ctd-open-/).map((button) => button.textContent);

/** Wait until the role is read, the cases are drawn and the newest run's verdicts are in. */
async function loaded() {
  await screen.findByTestId(`ctd-row-${READ.id}`);
  await waitFor(() => expect(screen.getByTestId(`ctd-verdict-${READ.id}`)).toHaveTextContent('Failed'));
  await waitFor(() => expect(screen.getByTestId('ctd-add')).toBeInTheDocument());
}

/** Open a Radix menu from its trigger. */
function openMenu(trigger: HTMLElement) {
  fireEvent.pointerDown(trigger, { button: 0, ctrlKey: false });
  fireEvent.keyDown(trigger, { key: 'Enter' });
}

/** Open one of the page's tabs. */
function openTab(id: string) {
  fireEvent.mouseDown(screen.getByTestId(`ctd-tab-${id}`), { button: 0 });
}

describe('a contract’s page', () => {
  it('shows the policy, the latest verdict per version and the cases, and passes axe', async () => {
    const { container } = open();
    await loaded();
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Mobile checkout');
    expect(within(screen.getByTestId('contracts-tabs')).getByRole('link', { name: /Contracts/ })).toHaveAttribute('aria-current', 'page');
    expect(countHeaderActions(container)).toMatchObject({ primary: 1, secondary: 1, overflow: 1 });
    expect(pageGateViolations(container)).toEqual([]);
    expect(screen.getByTestId('ctd-run')).toHaveTextContent('Run now');
    expect(screen.getByTestId('ctd-run')).toBeEnabled();

    expect(screen.getByTestId('ctd-facts')).toHaveTextContent(
      'PetsEvery version, drafts includedBalanced · provider readingOwner Mobile teamRevision r3, 2026-12-01 10:00 UTClast saved by ada@example.com',
    );
    expect(screen.getByTestId('ctd-tile-2.0.0')).toHaveTextContent('2.0.0Failed 1 / 42 of 4 passed · 2026-12-01 10:00 UTC · Run #2');
    // SCT-6.5: a tile opens the run it reads.
    expect(screen.getByTestId('ctd-tile-run-2')).toHaveAttribute('href', '/ade/dashboard/contracts/runs/mobile-checkout/2');
    expect(screen.getByTestId('ctd-tile-1.0.0')).toHaveTextContent('Failed 1 / 4');

    expect(screen.getByTestId('ctd-tab-cases')).toHaveTextContent('Cases5');
    expect(screen.getByRole('columnheader', { name: 'Last verdict · 2.0.0' })).toBeInTheDocument();
    expect(caseNames()).toEqual(CASES.map((item) => item.name));
    expect(row(READ)).toHaveTextContent('tags: pets, happy-path');
    expect(row(READ)).toHaveTextContent('GET/pets/{id}');
    expect(screen.getByTestId(`ctd-verdict-${READ.id}`)).toHaveTextContent('Failed · 1 error');
    expect(screen.getByTestId(`ctd-verdict-${REJECT.id}`)).toHaveTextContent('Passed · rejected as expected');
    expect(within(row(REJECT)).getByText('Invalid')).toBeInTheDocument();
    expect(screen.getByTestId(`ctd-verdict-${REMOVE.id}`)).toHaveTextContent('Disabled');
    expect(screen.getByTestId(`ctd-switch-${REMOVE.id}`)).not.toBeChecked();
    expect(screen.getByTestId(`ctd-switch-${READ.id}`)).toBeChecked();
    expect(screen.getByTestId('ctd-count')).toHaveTextContent('5 cases');

    // A case that resolves to no operation in the bound version says why and offers the fix.
    expect(screen.getByTestId(`ctd-verdict-${WALLET.id}`)).toHaveTextContent('Unchecked');
    expect(screen.getByTestId(`ctd-unresolved-${WALLET.id}`)).toHaveTextContent(
      'No operation in 2.0.0: no path template fits /wallet/top-ups · Pick the operation',
    );
    expect(screen.queryByTestId(`ctd-unresolved-${READ.id}`)).toBeNull();

    const cli = screen.getByTestId('ctd-cli');
    expect(cli).toHaveTextContent('apiome contract show mobile-checkout');
    expect(cli).toHaveTextContent('apiome contract test --contract mobile-checkout --version 2.0.0');
    expect(cli).toHaveTextContent('apiome contract push contracts/mobile-checkout.contract.yaml');

    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contract-detail', liveMarkup(container.firstElementChild!));
  });

  it('narrows the cases with the chips and the search box', async () => {
    open();
    await loaded();
    fireEvent.click(screen.getByTestId('ctd-chip-failing'));
    expect(caseNames()).toEqual(['Read a pet']);
    expect(screen.getByTestId('ctd-count')).toHaveTextContent('1 of 5 cases · clear the filters to reorder');
    // Nothing can be dragged while some cases are out of sight.
    expect(screen.queryByTestId(`ctd-grip-${READ.id}`)).toBeNull();
    fireEvent.click(screen.getByTestId('ctd-chip-disabled'));
    expect(caseNames()).toEqual(['Remove a pet']);
    fireEvent.click(screen.getByTestId('ctd-chip-all'));
    fireEvent.change(screen.getByTestId('ctd-search'), { target: { value: 'wallet' } });
    expect(caseNames()).toEqual(['Wallet top-up']);
    fireEvent.change(screen.getByTestId('ctd-search'), { target: { value: 'nothing like this' } });
    expect(screen.getByTestId('ctd-no-match')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('ctd-clear'));
    expect(caseNames()).toHaveLength(5);
  });

  it('shows a read-only role no switches, drag handles, menus or header actions', async () => {
    as(VIEWER);
    const { container } = open();
    await screen.findByTestId(`ctd-row-${READ.id}`);
    await waitFor(() => expect(calls.some((call) => call.url === '/api/access/permissions/me')).toBe(true));
    expect(screen.queryByTestId('ctd-add')).toBeNull();
    expect(screen.queryByTestId('ctd-run')).toBeNull();
    expect(countHeaderActions(container)).toMatchObject({ primary: 0, secondary: 0 });
    expect(screen.queryByTestId(`ctd-switch-${READ.id}`)).toBeNull();
    expect(screen.queryByTestId(`ctd-grip-${READ.id}`)).toBeNull();
    expect(screen.queryByTestId(`ctd-menu-${READ.id}`)).toBeNull();
    expect(screen.queryByTestId(`ctd-pick-${WALLET.id}`)).toBeNull();
    expect(screen.getByTestId(`ctd-unresolved-${WALLET.id}`)).toHaveTextContent('no path template fits /wallet/top-ups');
    expect(screen.queryByRole('columnheader', { name: 'On' })).toBeNull();

    // A case still opens, to be read.
    fireEvent.click(screen.getByTestId(`ctd-open-${READ.id}`));
    const editor = await screen.findByTestId('ctd-editor');
    expect(within(editor).getByTestId('ctd-editor-readonly')).toHaveTextContent('You can view this case.');
    expect(within(editor).getByTestId('ctd-case-name')).toHaveAttribute('readonly');
    expect(within(editor).queryByTestId('ctd-editor-save')).toBeNull();
    expect(within(editor).queryByTestId('ctk-form')).toBeNull();
    expect(within(editor).getByTestId('ctd-editor-stored')).toHaveTextContent('"path": "/pets/1"');
    fireEvent.click(within(editor).getByTestId('ctd-editor-cancel'));

    openTab('settings');
    const settings = await screen.findByTestId('ctd-settings');
    expect(within(settings).getByTestId('ctd-settings-readonly')).toHaveTextContent('You can view this contract. Ask a workspace admin to edit it.');
    expect(within(settings).getByTestId('ctd-set-name')).toBeDisabled();
    expect(within(settings).getByTestId('ctd-set-policy')).toBeDisabled();
    expect(within(settings).queryByTestId('ctd-settings-save')).toBeNull();
    expect(within(settings).queryByTestId('ctd-rule-add')).toBeNull();
    expect(within(settings).queryByTestId('ctd-rule-remove-0')).toBeNull();
    expect(within(settings).queryByTestId('ctd-settings-delete')).toBeNull();
    expect(writes('PATCH', API)).toHaveLength(0);
  });
});

describe('editing a case', () => {
  it('opens the case as the Check page’s form and saves only what changed', async () => {
    open();
    await loaded();
    fireEvent.click(screen.getByTestId(`ctd-open-${READ.id}`));
    const editor = await screen.findByTestId('ctd-editor');
    expect(within(editor).getByTestId('ctd-editor-subtitle')).toHaveTextContent('Case 1 of 5 · last verdict on 2.0.0: Failed · 1 error');
    expect(within(editor).getByTestId('ctd-case-name')).toHaveValue('Read a pet');
    expect(within(editor).getByTestId('ctd-case-tags')).toHaveValue('pets, happy-path');
    expect(within(editor).getByRole('radio', { name: 'Valid' })).toBeChecked();
    expect(within(editor).getByTestId('ctk-method')).toHaveValue('GET');
    expect(within(editor).getByTestId('ctk-url')).toHaveValue('/pets/1');
    expect(within(editor).getByTestId('ctk-request-headers')).toHaveValue('Authorization: Bearer redacted-token');
    expect(within(editor).getByTestId('ctk-status')).toHaveValue('200');
    expect(within(editor).getByLabelText('Response body')).toHaveValue('{\n  "id": 1,\n  "name": "Rex"\n}');
    expect(within(editor).getByTestId('ctd-redactions')).toHaveTextContent('/request/headers/0/value');
    // The bound version's operations fill the picker.
    await waitFor(() => expect(editor.querySelector('#ctd-case-operations option')).toHaveAttribute('value', 'getPet'));
    expect(loadRevisionDocument).toHaveBeenCalledWith(CONTRACT.project.id, 'v2', undefined);

    // Nothing changed yet: nothing to save.
    expect(within(editor).getByTestId('ctd-editor-save')).toBeDisabled();
    expect(within(editor).getByTestId('ctd-editor-why')).toHaveTextContent('No changes to save.');

    fireEvent.change(within(editor).getByTestId('ctd-case-name'), { target: { value: 'Read one pet' } });
    fireEvent.change(within(editor).getByTestId('ctd-case-tags'), { target: { value: 'pets' } });
    writeA11yFixture('contract-case-editor', bodyMarkup());

    answers[`PATCH ${API}/cases/${READ.id}`] = () => bff('case-update');
    fireEvent.click(within(editor).getByTestId('ctd-editor-save'));
    expect(await screen.findByTestId('ctd-notice')).toHaveTextContent('Saved “Read one pet” as revision r4.');
    // The exchange was not touched, so it is not sent (and not redacted again).
    expect(writes('PATCH', `${API}/cases/`)[0].body).toEqual({ name: 'Read one pet', tags: ['pets'], message: 'Edited “Read one pet”', ifMatch: HEAD });
    expect(screen.queryByTestId('ctd-editor')).toBeNull();
    expect(caseNames()[0]).toBe('Read one pet');
    expect(screen.getByTestId('ctd-fact-revision')).toHaveTextContent('Revision r4');
    // The verdicts are of revision r3: the page says so.
    expect(screen.getByTestId('ctd-stale')).toHaveTextContent('Run #2 checked revision r3. The cases changed since (r4)');
  });

  it('saves an edited request and an Invalid expectation, and says why it cannot save', async () => {
    open();
    await loaded();
    fireEvent.click(screen.getByTestId(`ctd-open-${TEXT_ID.id}`));
    const editor = await screen.findByTestId('ctd-editor');
    fireEvent.change(within(editor).getByTestId('ctd-case-name'), { target: { value: '' } });
    expect(within(editor).getByTestId('ctd-editor-why')).toHaveTextContent('Name the case.');
    expect(within(editor).getByTestId('ctd-editor-save')).toBeDisabled();
    fireEvent.change(within(editor).getByTestId('ctd-case-name'), { target: { value: TEXT_ID.name } });

    fireEvent.change(within(editor).getByTestId('ctd-case-operation'), { target: { value: 'listPets' } });
    await waitFor(() => expect(within(editor).getByTestId('ctd-editor-why')).toHaveTextContent('This version has no operation called “listPets”.'));
    fireEvent.change(within(editor).getByTestId('ctd-case-operation'), { target: { value: 'getPet' } });
    fireEvent.click(within(editor).getByRole('radio', { name: 'Invalid' }));
    fireEvent.change(within(editor).getByTestId('ctk-url'), { target: { value: '/pets/two' } });

    answers[`PATCH ${API}/cases/${TEXT_ID.id}`] = () => bff('case-update');
    fireEvent.click(within(editor).getByTestId('ctd-editor-save'));
    await waitFor(() => expect(writes('PATCH', `${API}/cases/`)).toHaveLength(1));
    expect(writes('PATCH', `${API}/cases/`)[0].body).toEqual({
      expect: 'invalid',
      operation: { operationId: 'getPet' },
      request: { method: 'GET', path: '/pets/two' },
      response: { status: 200, body: { contentType: 'application/json', json: { id: 'two' } } },
      message: `Edited “${TEXT_ID.name}”`,
      ifMatch: HEAD,
    });
  });

  it('opens Pick the operation with the cursor in the operation box', async () => {
    open();
    await loaded();
    fireEvent.click(screen.getByTestId(`ctd-pick-${WALLET.id}`));
    const editor = await screen.findByTestId('ctd-editor');
    await waitFor(() => expect(within(editor).getByTestId('ctd-case-operation')).toHaveFocus());
    expect(within(editor).getByTestId('ctd-case-name')).toHaveValue('Wallet top-up');
  });

  it('adds a new case at the end', async () => {
    open();
    await loaded();
    fireEvent.click(screen.getByTestId('ctd-add'));
    const editor = await screen.findByTestId('ctd-editor');
    expect(within(editor).getByTestId('ctd-editor-subtitle')).toHaveTextContent('Case 6 of 6 · added at the end');
    expect(within(editor).getByTestId('ctd-editor-why')).toHaveTextContent('Name the case.');
    expect(within(editor).queryByTestId('ctd-editor-duplicate')).toBeNull();
    fireEvent.change(within(editor).getByTestId('ctd-case-name'), { target: { value: 'Read pet three' } });
    expect(within(editor).getByTestId('ctd-editor-why')).toHaveTextContent('Type a request or a response first.');
    fireEvent.change(within(editor).getByTestId('ctk-url'), { target: { value: '/pets/3' } });
    fireEvent.change(within(editor).getByTestId('ctk-status'), { target: { value: '200' } });

    const added = { ...REMOVE, id: '00000000-0000-4000-8000-0000000000aa', name: 'Read pet three', enabled: true, position: 5 };
    answers[`POST ${API}/cases`] = () => bff('case-add', { cases: [added] });
    fireEvent.click(within(editor).getByTestId('ctd-editor-save'));
    expect(await screen.findByTestId('ctd-notice')).toHaveTextContent('Saved “Read pet three”');
    expect(writes('POST', `${API}/cases`)[0].body).toEqual({
      cases: [{ request: { method: 'GET', path: '/pets/3' }, response: { status: 200 }, name: 'Read pet three', expect: 'valid' }],
      message: 'Added “Read pet three”',
      ifMatch: HEAD,
    });
    expect(caseNames()).toHaveLength(6);
    expect(caseNames()[5]).toBe('Read pet three');
  });

  it('enables, duplicates and deletes a case', async () => {
    open();
    await loaded();
    answers[`PATCH ${API}/cases/${REMOVE.id}`] = () => bff('case-disable', { cases: [{ ...REMOVE, enabled: true }] });
    fireEvent.click(screen.getByTestId(`ctd-switch-${REMOVE.id}`));
    await waitFor(() => expect(screen.getByTestId(`ctd-switch-${REMOVE.id}`)).toBeChecked());
    expect(writes('PATCH', `${API}/cases/`)[0].body).toEqual({ enabled: true, message: 'Enabled “Remove a pet”', ifMatch: HEAD });

    const copy = { ...REJECT, id: '00000000-0000-4000-8000-0000000000bb', name: `${REJECT.name} (copy)`, position: 5 };
    answers[`POST ${API}/cases`] = () => bff('case-add', { cases: [copy] });
    openMenu(screen.getByTestId(`ctd-menu-${REJECT.id}`));
    fireEvent.click(await screen.findByTestId(`ctd-duplicate-${REJECT.id}`));
    expect(await screen.findByTestId('ctd-notice')).toHaveTextContent('Added “Reject an id that is not a number (copy)” at the end.');
    const sent = writes('POST', `${API}/cases`)[0].body as { cases: Record<string, unknown>[]; message: string };
    expect(sent.message).toBe('Duplicated “Reject an id that is not a number”');
    expect(sent.cases[0]).toMatchObject({ name: 'Reject an id that is not a number (copy)', expect: 'invalid', tags: ['negative'], request: { path: '/pets/rex' } });
    expect(caseNames()).toHaveLength(6);

    answers[`DELETE ${API}/cases/${REMOVE.id}`] = () => bff('case-delete');
    openMenu(screen.getByTestId(`ctd-menu-${REMOVE.id}`));
    fireEvent.click(await screen.findByTestId(`ctd-delete-${REMOVE.id}`));
    const dialog = await screen.findByTestId('ctd-delete-dialog');
    expect(dialog).toHaveTextContent('Delete the case “Remove a pet”?');
    expect(dialog).toHaveTextContent('Earlier revisions keep the case');
    fireEvent.click(within(dialog).getByTestId('ctd-delete-confirm'));
    await waitFor(() => expect(screen.getByTestId('ctd-notice')).toHaveTextContent('Deleted “Remove a pet”.'));
    const deleted = new URL(writes('DELETE', `${API}/cases/`)[0].url, 'http://localhost');
    expect(deleted.pathname).toBe(`${API}/cases/${REMOVE.id}`);
    expect(Object.fromEntries(deleted.searchParams)).toMatchObject({ message: 'Deleted “Remove a pet”' });
    expect(caseNames()).toHaveLength(4);
    expect(screen.queryByTestId('ctd-delete-dialog')).toBeNull();
  });
});

describe('reordering', () => {
  const swapped = [TEXT_ID.id, READ.id, REJECT.id, WALLET.id, REMOVE.id];

  it('moves a case down from its menu and saves the new order', async () => {
    open();
    await loaded();
    answers[`POST ${API}/cases/reorder`] = () => bff('reorder');
    openMenu(screen.getByTestId(`ctd-menu-${READ.id}`));
    expect(await screen.findByTestId(`ctd-up-${READ.id}`)).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(screen.getByTestId(`ctd-down-${READ.id}`));
    await waitFor(() => expect(caseNames().slice(0, 2)).toEqual(['Read a pet with a text id', 'Read one pet']));
    expect(writes('POST', `${API}/cases/reorder`)[0].body).toEqual({ order: swapped, message: 'Moved “Read a pet”', ifMatch: HEAD });
  });

  it('saves the order a drag and drop leaves', async () => {
    open();
    await loaded();
    answers[`POST ${API}/cases/reorder`] = () => bff('reorder');
    expect(screen.getByTestId(`ctd-grip-${READ.id}`)).toBeInTheDocument();
    const dataTransfer = { setData: jest.fn(), effectAllowed: '' };
    fireEvent.dragStart(row(TEXT_ID), { dataTransfer });
    fireEvent.dragOver(row(READ), { dataTransfer });
    expect(row(READ)).toHaveClass('ctd-row--drop');
    fireEvent.drop(row(READ), { dataTransfer });
    await waitFor(() => expect(writes('POST', `${API}/cases/reorder`)).toHaveLength(1));
    expect(writes('POST', `${API}/cases/reorder`)[0].body).toEqual({ order: swapped, message: 'Moved “Read a pet with a text id”', ifMatch: HEAD });
    // Dropping a row on itself saves nothing.
    fireEvent.dragStart(row(REJECT), { dataTransfer });
    fireEvent.drop(row(REJECT), { dataTransfer });
    expect(writes('POST', `${API}/cases/reorder`)).toHaveLength(1);
  });
});

describe('a conflict (412)', () => {
  it('overwrites nothing, says who saved, and reloads their cases', async () => {
    open();
    await loaded();
    answers[`PATCH ${API}/cases/${READ.id}`] = () => bff('conflict');
    fireEvent.click(screen.getByTestId(`ctd-switch-${READ.id}`));
    const banner = await screen.findByTestId('ctd-conflict');
    expect(banner).toHaveAttribute('role', 'alert');
    expect(banner).toHaveTextContent('ada@example.com saved revision r3 of this contract while you were editing.');
    expect(banner).toHaveTextContent('Your change to “Read a pet” was not saved, and nothing of theirs was overwritten.');
    // The switch is as stored: the change did not go through.
    expect(screen.getByTestId(`ctd-switch-${READ.id}`)).toBeChecked();
    expect(screen.queryByTestId('ctd-problem')).toBeNull();
    expect(calls.some((call) => call.url === `${API}/revisions?limit=1`)).toBe(true);

    const reads = writes('GET', `${API}/cases`).length;
    fireEvent.click(within(banner).getByTestId('ctd-conflict-reload'));
    await waitFor(() => expect(screen.queryByTestId('ctd-conflict')).toBeNull());
    expect(writes('GET', `${API}/cases`).length).toBe(reads + 1);
  });

  it('keeps the editor open with what was typed, and shows their change', async () => {
    open();
    await loaded();
    fireEvent.click(screen.getByTestId(`ctd-open-${READ.id}`));
    const editor = await screen.findByTestId('ctd-editor');
    fireEvent.change(within(editor).getByTestId('ctd-case-name'), { target: { value: 'Read one pet' } });
    answers[`PATCH ${API}/cases/${READ.id}`] = () => bff('conflict');
    fireEvent.click(within(editor).getByTestId('ctd-editor-save'));
    expect(await within(editor).findByTestId('ctd-editor-error')).toHaveTextContent('Not saved: someone else saved this contract first.');
    expect(within(editor).getByTestId('ctd-case-name')).toHaveValue('Read one pet');
    fireEvent.click(within(editor).getByTestId('ctd-editor-cancel'));

    fireEvent.click(await screen.findByTestId('ctd-conflict-show'));
    expect(await screen.findByTestId('ctd-diff-title')).toHaveTextContent('r2 → r3');
    expect(window.location.search).toBe('?tab=revisions');
  });

  it('says a refusal that is not a conflict above the tabs', async () => {
    open();
    await loaded();
    answers[`PATCH ${API}/cases/${READ.id}`] = () => ({ status: 403, body: { success: false, error: 'You do not have permission to edit contracts.' } });
    fireEvent.click(screen.getByTestId(`ctd-switch-${READ.id}`));
    expect(await screen.findByTestId('ctd-problem')).toHaveTextContent('You do not have permission to edit contracts.');
    expect(screen.queryByTestId('ctd-conflict')).toBeNull();
  });
});

describe('Run now', () => {
  it('runs the contract and says how it went', async () => {
    open();
    await loaded();
    answers[`POST ${API}/runs`] = () => bff('run');
    const reads = writes('GET', `${API}/status`).length;
    fireEvent.click(screen.getByTestId('ctd-run'));
    expect(await screen.findByTestId('ctd-notice')).toHaveTextContent('Run #2 on 2.0.0: Failed 1 / 4 — 2 of 4 passed.');
    // SCT-6.5: the notice opens the run's page.
    expect(screen.getByTestId('ctd-notice-run')).toHaveAttribute('href', '/ade/dashboard/contracts/runs/mobile-checkout/2');
    expect(writes('POST', `${API}/runs`)[0].body).toEqual({});
    await waitFor(() => expect(writes('GET', `${API}/status`).length).toBe(reads + 1));
  });

  it('follows a large run until it ends', async () => {
    open();
    await loaded();
    const run = (recorded.run.body as Record<string, unknown>);
    answers[`POST ${API}/runs`] = () => ({ status: 202, body: { success: true, ...run, state: 'running', verdict: null, cases_done: 1 } });
    let asked = 0;
    answers[`GET ${API}/runs/2`] = () => {
      asked += 1;
      return bff('run-report');
    };
    const before = asked;
    jest.useFakeTimers({ now: Date.UTC(2026, 11, 1, 12) });
    fireEvent.click(screen.getByTestId('ctd-run'));
    await act(async () => {
      await jest.advanceTimersByTimeAsync(10);
    });
    expect(screen.getByTestId('ctd-run')).toHaveTextContent('Running… 1 / 4');
    expect(screen.getByTestId('ctd-run')).toBeDisabled();
    await act(async () => {
      await jest.advanceTimersByTimeAsync(2100);
    });
    jest.useRealTimers();
    expect(await screen.findByTestId('ctd-notice')).toHaveTextContent('Run #2 on 2.0.0: Failed 1 / 4');
    expect(asked).toBeGreaterThan(before);
    expect(screen.getByTestId('ctd-run')).toHaveTextContent('Run now');
  });

  it('runs against another version from the ⋯ menu', async () => {
    open();
    await loaded();
    answers[`POST ${API}/runs`] = () => bff('run');
    openMenu(screen.getByTestId('page-header-overflow'));
    fireEvent.click(await screen.findByTestId('page-header-overflow-run-against'));
    const dialog = await screen.findByTestId('ctd-run-dialog');
    expect(within(dialog).getByTestId('ctd-run-confirm')).toBeDisabled();
    fireEvent.change(within(dialog).getByTestId('ctd-run-version'), { target: { value: '1.0.0' } });
    expect(within(dialog).getByTestId('ctd-run-command')).toHaveTextContent('apiome contract test --contract mobile-checkout --version 1.0.0');
    fireEvent.click(within(dialog).getByTestId('ctd-run-confirm'));
    await waitFor(() => expect(writes('POST', `${API}/runs`)).toHaveLength(1));
    expect(writes('POST', `${API}/runs`)[0].body).toEqual({ version: '1.0.0' });
    await waitFor(() => expect(screen.queryByTestId('ctd-run-dialog')).toBeNull());
  });

  it('cannot run with no cases, or once the project is deleted', async () => {
    answers[`GET ${API}/cases`] = () => bff('cases', { items: [] });
    answers[`GET ${API}`] = () => bff('contract', { latest_run: null, latest_verdict: 'never-run' });
    answers[`GET ${API}/status`] = () => bff('status', { targets: [], verdict: 'never-run' });
    const { unmount } = open();
    expect(await screen.findByTestId('ctd-cases-empty')).toHaveTextContent('No cases yetAdd one, or save one from the Check page.');
    await waitFor(() => expect(screen.getByTestId('ctd-run')).toBeDisabled());
    expect(screen.getByTestId('ctd-run')).toHaveAttribute('title', 'Add a case first.');
    expect(screen.getByTestId('ctd-never-run')).toHaveTextContent('This contract has not run yet. Add a case first.');
    unmount();

    answers[`GET ${API}/cases`] = () => bff('cases');
    answers[`GET ${API}`] = () => bff('contract', { binding: 'project-deleted' });
    open();
    expect(await screen.findByTestId('ctd-project-deleted')).toHaveTextContent('Pets was deleted. This contract is kept but cannot run.');
    await waitFor(() => expect(screen.getByTestId('ctd-run')).toBeDisabled());
    expect(screen.getByTestId('ctd-fact-project')).toHaveTextContent('Project deleted');
  });
});

describe('Run live… (SCT-8.4)', () => {
  const TARGETS = {
    success: true,
    targets: [
      { slug: 'staging', name: 'Staging', base_url: 'https://staging.acme.dev', environment: 'staging', protocol: 'http', enabled: true, policy: { allow_mutating_methods: true } },
      { slug: 'prod', name: 'Production', base_url: 'https://api.acme.dev', environment: 'production', protocol: 'http', enabled: true, policy: { allow_mutating_methods: true } },
      { slug: 'rpc', name: 'Orders RPC', base_url: 'https://rpc.acme.dev', environment: 'staging', protocol: 'grpc', enabled: true, policy: {} },
    ],
  };
  const LIVE = { target: { slug: 'staging', name: 'Staging', environment: 'staging', protocol: 'http', base_url: 'https://staging.acme.dev' }, allow_mutating: false, outcome: null };

  async function openLive() {
    openMenu(screen.getByTestId('page-header-overflow'));
    fireEvent.click(await screen.findByTestId('page-header-overflow-run-live'));
    return screen.findByTestId('ctd-live-dialog');
  }

  it('sends the cases to the chosen target, with the command that does the same, and passes axe', async () => {
    answers['/api/verification-targets'] = () => ({ status: 200, body: TARGETS });
    answers[`POST ${API}/runs`] = () => bff('run', { live: LIVE });
    const { container } = open();
    await loaded();
    const dialog = await openLive();
    expect(within(dialog).getByTestId('ctd-live-confirm')).toBeDisabled();
    const select = within(dialog).getByTestId('ctd-live-target') as HTMLSelectElement;
    await waitFor(() => expect(within(select).getByRole('option', { name: 'Staging — https://staging.acme.dev' })).toBeInTheDocument());
    // A target that speaks gRPC is listed and cannot be chosen.
    expect(within(select).getByRole('option', { name: 'Orders RPC — https://rpc.acme.dev — grpc' })).toBeDisabled();
    expect(within(dialog).getByTestId('ctd-live-command')).toHaveTextContent('apiome contract test --contract mobile-checkout --live <target>');
    expect(within(dialog).getByRole('switch')).toBeDisabled();

    fireEvent.change(select, { target: { value: 'staging' } });
    expect(within(dialog).getByTestId('ctd-live-command')).toHaveTextContent('apiome contract test --contract mobile-checkout --live staging');
    expect(within(dialog).getByTestId('ctd-live-apart')).toHaveTextContent('It does not change the contract’s status or any gate.');
    expect(await axe(container.ownerDocument.body, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contract-run-live-dialog', bodyMarkup());

    fireEvent.click(within(dialog).getByTestId('ctd-live-confirm'));
    await waitFor(() => expect(writes('POST', `${API}/runs`)).toHaveLength(1));
    expect(writes('POST', `${API}/runs`)[0].body).toEqual({ live: { target: 'staging', allow_mutating: false } });
    await waitFor(() => expect(screen.queryByTestId('ctd-live-dialog')).toBeNull());
    expect(await screen.findByTestId('ctd-notice')).toHaveTextContent('Live · Staging — run #');
  });

  it('sends requests that change data only with the switch, and never to production', async () => {
    answers['/api/verification-targets'] = () => ({ status: 200, body: TARGETS });
    answers[`POST ${API}/runs`] = () => bff('run', { live: { ...LIVE, allow_mutating: true } });
    open();
    await loaded();
    const dialog = await openLive();
    const select = within(dialog).getByTestId('ctd-live-target');
    await waitFor(() => expect(within(select).getAllByRole('option').length).toBeGreaterThan(1));
    fireEvent.change(select, { target: { value: 'prod' } });
    expect(within(dialog).getByRole('switch')).toBeDisabled();
    expect(dialog).toHaveTextContent('Requests that change data are never sent to a production target.');
    fireEvent.change(select, { target: { value: 'staging' } });
    fireEvent.click(within(dialog).getByRole('switch'));
    expect(within(dialog).getByTestId('ctd-live-command')).toHaveTextContent('--live staging --allow-mutating');
    fireEvent.click(within(dialog).getByTestId('ctd-live-confirm'));
    await waitFor(() => expect(writes('POST', `${API}/runs`)).toHaveLength(1));
    expect(writes('POST', `${API}/runs`)[0].body).toEqual({ live: { target: 'staging', allow_mutating: true } });
  });

  it('keeps the dialog open with REST’s words when the run is refused, and says when there is no target', async () => {
    answers['/api/verification-targets'] = () => ({ status: 200, body: TARGETS });
    answers[`POST ${API}/runs`] = () => refusal(422, { detail: { code: 'contracts-run-live-auth', message: 'secret staging-token is missing; the runner cannot authorize' } });
    const { unmount } = open();
    await loaded();
    let dialog = await openLive();
    const select = within(dialog).getByTestId('ctd-live-target');
    await waitFor(() => expect(within(select).getAllByRole('option').length).toBeGreaterThan(1));
    fireEvent.change(select, { target: { value: 'staging' } });
    fireEvent.click(within(dialog).getByTestId('ctd-live-confirm'));
    expect(await within(dialog).findByTestId('ctd-live-error')).toHaveTextContent('secret staging-token is missing');
    expect(screen.getByTestId('ctd-live-dialog')).toBeInTheDocument();
    unmount();

    answers['/api/verification-targets'] = () => ({ status: 200, body: { success: true, targets: [] } });
    open();
    await loaded();
    dialog = await openLive();
    expect(await within(dialog).findByTestId('ctd-live-none')).toHaveTextContent('A verification target is a deployment, or the hosted mock');
    expect(within(dialog).getByTestId('ctd-live-confirm')).toBeDisabled();
  });

  it('says a target never answered, and marks live runs in the Runs tab', async () => {
    answers['/api/verification-targets'] = () => ({ status: 200, body: TARGETS });
    answers[`POST ${API}/runs`] = () =>
      bff('run', { state: 'error', verdict: null, error: 'Could not connect to target', live: { ...LIVE, outcome: 'could-not-connect' } });
    answers[`GET ${API}/runs?limit=10`] = () => {
      const page = recorded.runs.body as { items: Record<string, unknown>[] };
      return { status: 200, body: { success: true, items: [{ ...page.items[0], number: 9, state: 'error', verdict: null, live: { ...LIVE, outcome: 'could-not-connect' } }, ...page.items] } };
    };
    open();
    await loaded();
    const dialog = await openLive();
    const select = within(dialog).getByTestId('ctd-live-target');
    await waitFor(() => expect(within(select).getAllByRole('option').length).toBeGreaterThan(1));
    fireEvent.change(select, { target: { value: 'staging' } });
    fireEvent.click(within(dialog).getByTestId('ctd-live-confirm'));
    expect(await screen.findByTestId('ctd-notice')).toHaveTextContent('could not connect to its target, so no case was checked.');
    openTab('runs');
    const runs = await screen.findByTestId('ctd-runs');
    expect(await within(runs).findByTestId('ctd-run-live-9')).toHaveTextContent('Live · Staging');
    expect(within(runs).getByTestId('ctd-run-9')).toHaveTextContent('Could not connect');
    expect(within(runs).queryByTestId('ctd-run-live-2')).toBeNull();
  });

  it('is not offered to a role that cannot run', async () => {
    as(VIEWER);
    open();
    await screen.findByTestId(`ctd-row-${READ.id}`);
    openMenu(screen.getByTestId('page-header-overflow'));
    await screen.findByTestId('page-header-overflow-download');
    expect(screen.queryByTestId('page-header-overflow-run-live')).toBeNull();
  });
});

describe('the Runs and Revisions tabs', () => {
  it('lists the newest runs and keeps the tab in the address', async () => {
    open();
    await loaded();
    openTab('runs');
    const runs = await screen.findByTestId('ctd-runs');
    expect(await within(runs).findByTestId('ctd-run-2')).toHaveTextContent('#22.0.0r3Manual · ada@example.comFailed 1 / 42026-12-01 10:00 UTC');
    expect(within(runs).getByTestId('ctd-run-1')).toHaveTextContent('1.0.0');
    expect(within(runs).getByTestId('ctd-runs-count')).toHaveTextContent('2 runs · Every run of this contract');
    // SCT-6.5: a run's number opens its page; the foot opens the Runs page for the contract.
    expect(within(within(runs).getByTestId('ctd-run-2')).getByRole('link', { name: '#2' })).toHaveAttribute(
      'href',
      '/ade/dashboard/contracts/runs/mobile-checkout/2',
    );
    expect(within(runs).getByTestId('ctd-runs-all')).toHaveAttribute('href', '/ade/dashboard/contracts/runs?contract=mobile-checkout&date=any');
    expect(calls.some((call) => call.url === `${API}/runs?limit=10`)).toBe(true);
    expect(window.location.search).toBe('?tab=runs');
    openTab('cases');
    expect(window.location.search).toBe('');
  });

  it('shows who changed what, with a case diff', async () => {
    const { container } = open({ tab: 'revisions' });
    const revisions = await screen.findByTestId('ctd-revisions');
    expect(await within(revisions).findByTestId('ctd-revision-3')).toHaveTextContent('r3Disabled “Remove a pet”ada@example.com2026-12-01 10:00 UTC');
    expect(within(revisions).getByTestId('ctd-revision-1')).toHaveTextContent('First cases');
    // The newest revision opens against the one before it.
    expect(await screen.findByTestId('ctd-diff-summary')).toHaveTextContent('1 edited');
    expect(screen.getByTestId('ctd-diff-title')).toHaveTextContent('r2 → r3');
    expect(screen.getByTestId('ctd-diff-lines').textContent).toBe('  cases:\n    - name: Remove a pet\n-     enabled: true\n+     enabled: false\n');
    expect(within(revisions).getByTestId('ctd-revision-3')).toHaveAttribute('aria-selected', 'true');
    await screen.findByTestId('ctd-add');
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contract-revisions', liveMarkup(container.firstElementChild!));

    const first = recorded['revision-2'].body as Revision;
    answers[`GET ${API}/revisions/1`] = () => ({ status: 200, body: { success: true, ...first, number: 1, cases: first.cases.slice(0, 4) } });
    fireEvent.click(within(revisions).getByTestId('ctd-revision-open-2'));
    await waitFor(() => expect(screen.getByTestId('ctd-diff-title')).toHaveTextContent('r1 → r2'));
    expect(await screen.findByTestId('ctd-diff-summary')).toHaveTextContent('1 added');
    expect(screen.getByTestId('ctd-diff-lines').textContent).toContain('+   - name: Remove a pet\n');
  });

  it('says when the revisions cannot be read', async () => {
    answers[`GET ${API}/revisions?`] = () => ({ status: 502, body: { success: false, error: 'The revisions could not be read.' } });
    open({ tab: 'revisions' });
    expect(await screen.findByTestId('ctd-revisions-error')).toHaveTextContent('The revisions could not be read.');
  });
});

describe('Settings', () => {
  it('marks an expired ignore rule and says its findings count again', async () => {
    open({ tab: 'settings' });
    const settings = await screen.findByTestId('ctd-settings');
    const live = within(settings).getByTestId('ctd-rule-0');
    const expired = within(settings).getByTestId('ctd-rule-1');
    expect(live).toHaveTextContent('response.body.undeclared on GET /pets/{id} — “The gateway wraps the body” · until 31 Dec 2099');
    expect(live).not.toHaveClass('ctd-rule--expired');
    expect(expired).toHaveTextContent('request.query.undeclared everywhere — “analytics param” · expired 20 Nov 2026, findings count again');
    expect(expired).toHaveClass('ctd-rule--expired');
  });

  it('saves only the settings that changed', async () => {
    open({ tab: 'settings' });
    const settings = await screen.findByTestId('ctd-settings');
    await waitFor(() => expect(within(settings).getByTestId('ctd-settings-save')).toBeInTheDocument());
    expect(within(settings).getByTestId('ctd-set-name')).toHaveValue('Mobile checkout');
    expect(within(settings).getByTestId('ctd-set-policy')).toHaveValue('every-version');
    expect(within(settings).getByTestId('ctd-set-owner')).toHaveValue(CONTRACT.owner_team?.id);
    expect(within(settings).getByTestId('ctd-settings-save')).toBeDisabled();
    expect(within(settings).getByTestId('ctd-settings-why')).toHaveTextContent('No changes to save.');

    fireEvent.change(within(settings).getByTestId('ctd-set-name'), { target: { value: '' } });
    expect(within(settings).getByTestId('ctd-settings-why')).toHaveTextContent('Name the contract.');
    fireEvent.change(within(settings).getByTestId('ctd-set-name'), { target: { value: 'Mobile checkout v2' } });
    fireEvent.change(within(settings).getByTestId('ctd-set-profile'), { target: { value: 'strict' } });
    answers[`PATCH ${API}`] = () => {
      // The page reads the contract again after a save: the policy may name another version now.
      answers[`GET ${API}`] = () => bff('contract', { name: 'Mobile checkout v2', profile: 'strict' });
      return bff('settings-name');
    };
    fireEvent.click(within(settings).getByTestId('ctd-settings-save'));
    await waitFor(() => expect(within(settings).getByTestId('ctd-settings-why')).toHaveTextContent('Saved.'));
    expect(writes('PATCH', API)[0].body).toEqual({ name: 'Mobile checkout v2', profile: 'strict' });
    await waitFor(() => expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Mobile checkout v2'));
    expect(screen.getByTestId('ctd-fact-reading')).toHaveTextContent('Strict · provider reading');
  });

  it('pins a version, and changes the owner and the labels', async () => {
    open({ tab: 'settings' });
    const settings = await screen.findByTestId('ctd-settings');
    await waitFor(() => expect(within(settings).getByTestId('ctd-settings-save')).toBeInTheDocument());
    fireEvent.change(within(settings).getByTestId('ctd-set-policy'), { target: { value: 'pinned' } });
    expect(within(settings).getByTestId('ctd-settings-why')).toHaveTextContent('Pick the version to pin.');
    await waitFor(() => expect(within(settings).getByTestId('ctd-set-version')).toHaveTextContent('2.0.0 — draft'));
    fireEvent.change(within(settings).getByTestId('ctd-set-version'), { target: { value: '1.0.0' } });
    fireEvent.change(within(settings).getByTestId('ctd-set-owner'), { target: { value: '' } });
    fireEvent.change(within(settings).getByTestId('ctd-set-labels'), { target: { value: 'mobile, partner' } });
    await waitFor(() => expect(within(settings).getByTestId('ctd-set-consumer')).toHaveTextContent('iOS app'));
    fireEvent.change(within(settings).getByTestId('ctd-set-consumer'), { target: { value: 'c-ios' } });
    answers[`PATCH ${API}`] = () => bff('settings-name');
    fireEvent.click(within(settings).getByTestId('ctd-settings-save'));
    await waitFor(() => expect(writes('PATCH', API)).toHaveLength(1));
    expect(writes('PATCH', API)[0].body).toEqual({ version_policy: 'pinned:1.0.0', owner_team: null, consumer: 'c-ios', labels: ['mobile', 'partner'] });
  });

  it('adds an ignore rule with a reason and a last day, removes one, and shows a refusal', async () => {
    open({ tab: 'settings' });
    const settings = await screen.findByTestId('ctd-settings');
    fireEvent.click(await within(settings).findByTestId('ctd-rule-add'));
    const form = within(settings).getByTestId('ctd-rule-form');
    expect(within(form).getByTestId('ctd-rule-save')).toBeDisabled();
    expect(within(form).getByTestId('ctd-rule-why')).toHaveTextContent('Give the rule code to ignore');
    fireEvent.change(within(form).getByTestId('ctd-rule-code'), { target: { value: 'response.header.undeclared' } });
    expect(within(form).getByTestId('ctd-rule-why')).toHaveTextContent('Every rule needs a reason.');
    fireEvent.change(within(form).getByTestId('ctd-rule-scope'), { target: { value: 'operation' } });
    fireEvent.change(within(form).getByTestId('ctd-rule-where'), { target: { value: 'GET /pets/{id}' } });
    fireEvent.change(within(form).getByTestId('ctd-rule-reason'), { target: { value: 'CDN adds X-Cache' } });
    fireEvent.change(within(form).getByTestId('ctd-rule-expires'), { target: { value: '2026-11-30' } });
    expect(within(form).getByTestId('ctd-rule-why')).toHaveTextContent('That day has passed: the rule would ignore nothing.');
    fireEvent.change(within(form).getByTestId('ctd-rule-expires'), { target: { value: '2026-12-31' } });
    fireEvent.click(within(form).getByTestId('ctd-rule-save'));
    expect(within(settings).getByTestId('ctd-rule-2')).toHaveTextContent(
      'response.header.undeclared on GET /pets/{id} — “CDN adds X-Cache” · until 31 Dec 2026',
    );
    expect(within(settings).queryByTestId('ctd-rule-form')).toBeNull();

    // Remove the expired rule, then save: the whole list is sent.
    fireEvent.click(within(settings).getByTestId('ctd-rule-remove-1'));
    answers[`PATCH ${API}`] = () => bff('settings-refused');
    fireEvent.click(within(settings).getByTestId('ctd-settings-save'));
    expect(await within(settings).findByTestId('ctd-settings-error')).toHaveTextContent('ignore[0].reason is required: say why these findings are accepted');
    expect(writes('PATCH', API)[0].body).toEqual({
      ignore: [CONTRACT.ignore[0], { code: 'response.header.undeclared', operation: 'GET /pets/{id}', reason: 'CDN adds X-Cache', expires: '2026-12-31' }],
    });
  });

  it('deletes the contract and goes back to the list', async () => {
    open({ tab: 'settings' });
    const settings = await screen.findByTestId('ctd-settings');
    fireEvent.click(await within(settings).findByTestId('ctd-settings-delete'));
    const dialog = await screen.findByTestId('ctd-delete-dialog');
    expect(dialog).toHaveTextContent('Delete Mobile checkout?');
    expect(dialog).toHaveTextContent('Mobile checkout stops running. You can restore it from the Deleted view of All contracts.');
    expect(within(dialog).getByTestId('ctd-delete-command')).toHaveTextContent('apiome contract delete mobile-checkout');
    answers[`DELETE ${API}`] = () => ({ status: 200, body: { success: true, ...CONTRACT } });
    fireEvent.click(within(dialog).getByTestId('ctd-delete-confirm'));
    await waitFor(() => expect(push).toHaveBeenCalledWith('/ade/dashboard/contracts/contracts'));
    expect(writes('DELETE', API)).toHaveLength(1);
  });
});

describe('states', () => {
  it('says when no contract has the handle', async () => {
    answers[`GET ${API}`] = () => bff('not-found');
    open();
    const missing = await screen.findByTestId('ctd-missing');
    expect(missing).toHaveTextContent('No contract has the handle mobile-checkout.');
    expect(within(missing).getByTestId('ctd-back')).toHaveAttribute('href', '/ade/dashboard/contracts/contracts');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Contract not found');
  });

  it('draws skeletons while loading and one banner with Try again when the read fails', async () => {
    let fail = true;
    answers[`GET ${API}`] = () => (fail ? { status: 503, body: { success: false, error: 'Contracts are unavailable.' } } : bff('contract'));
    open();
    expect(screen.getByTestId('ctd-loading')).toBeInTheDocument();
    const banner = await screen.findByTestId('ctd-error');
    expect(banner).toHaveTextContent('Could not load the contract.');
    expect(banner).toHaveTextContent('Contracts are unavailable.');
    fail = false;
    fireEvent.click(within(banner).getByRole('button', { name: 'Try again' }));
    await loaded();
    expect(screen.queryByTestId('ctd-error')).toBeNull();
  });

  it('says a failed read of the cases in the tab, and a tab the address cannot use', async () => {
    answers[`GET ${API}/cases`] = () => ({ status: 502, body: { success: false, error: 'The cases could not be read.' } });
    open({ tab: 'history' });
    expect(await screen.findByTestId('ctd-cases-error')).toHaveTextContent('The cases could not be read.');
    expect(screen.getByTestId('ctd-problems')).toHaveTextContent('There is no tab called “history”, so Cases is shown.');
    // The verdicts still show.
    expect(screen.getByTestId('ctd-tile-2.0.0')).toBeInTheDocument();
  });
});
