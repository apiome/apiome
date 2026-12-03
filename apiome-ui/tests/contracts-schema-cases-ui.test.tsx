/**
 * Schema cases in the workspace — SCT-9.8 (#7483).
 *
 * The contract page, the Check page's **Save as a contract case** and the run page, over REST answers
 * **recorded from the real routes** (`tests/fixtures/contracts-schema-answers.json`, see
 * `apiome-rest/tests/test_contract_schema_ui_answers_db.py`) and the validate answers of SCT-9.5:
 * * **create**: New case asks what it holds; a payload for a schema picks a schema of the bound version,
 *   generates, checks and is saved; every reason it cannot be saved is said;
 * * **edit**: a stored one opens with its schema and payload and sends only what changed; a schema the
 *   version does not have, a schema named by pointer and a payload kept as bytes each read as such;
 * * **save from a check**: the payload as it was checked, and the reason where there is nothing to save;
 * * **each run state**: passed, failed, unchecked, and a schema the version no longer has;
 * * **read-only** roles see the payload and no action.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `contract-case-schema` and
 * `contract-run-schema`.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import 'jest-axe/extend-expect';

jest.mock('next/navigation', () => {
  const router = { replace: jest.fn(), push: jest.fn() };
  return { useRouter: () => router };
});
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...props }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

/** Monaco as a textarea, so a payload can be read and typed. */
jest.mock('@monaco-editor/react', () => ({
  __esModule: true,
  default: (props: { value?: string; options?: { ariaLabel?: string }; onChange?: (value: string | undefined) => void }) => (
    <textarea
      className="ctk-mono ctk-editor__plain"
      aria-label={props.options?.ariaLabel ?? 'Editor'}
      rows={8}
      value={props.value ?? ''}
      onChange={(event) => props.onChange?.(event.target.value)}
    />
  ),
}));

const loadRevisionDocument = jest.fn();
jest.mock('@/app/utils/revision-document', () => ({
  loadRevisionDocument: (...args: unknown[]) => loadRevisionDocument(...args),
}));

import recordedAnswers from './fixtures/contracts-schema-answers.json';
import checkFixture from './fixtures/contracts-check.json';
import benchFixture from './fixtures/contracts-check-schema.json';
import ContractsCheckClient from '../src/app/components/ade/contractsCheck/ContractsCheckClient';
import ContractDetailClient from '../src/app/components/ade/contractsDetail/ContractDetailClient';
import { RunClient } from '../src/app/components/ade/contractsRuns/RunClient';
import { readCheckQuery } from '../lib/contracts-check';
import { readDetailQuery, type ContractCase } from '../lib/contracts-detail';
import { refusal } from '../lib/contracts-proxy';
import { pageGateViolations } from './helpers/page-gates';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const EDITOR = { is_admin: false, permissions: ['contracts:view', 'contracts:create', 'contracts:edit', 'contracts:delete'] };
const VIEWER = { is_admin: false, permissions: ['contracts:view'] };
const API = '/api/contracts/orders';
const VALIDATE = '/api/schemas/validate';

type Answer = { status: number; body: unknown };
type Call = { method: string; url: string; body: unknown };
const recorded = recordedAnswers as unknown as Record<string, Answer>;
const CASES = (recorded.cases.body as { items: ContractCase[] }).items;
const [READ, ORDER, TEXT_TOTAL, NO_ID] = CASES;

/** A recorded REST answer as the BFF answers it. */
const bff = (name: string, patch: Record<string, unknown> = {}): Answer => ({
  status: recorded[name].status,
  body: { success: true, ...(recorded[name].body as object), ...patch },
});

/** The bound version's schemas, with one type that is not in its OpenAPI document. */
const TARGETS = {
  success: true,
  schema_ref: 'project/shop/1.0.0',
  types: [
    { key: 'Order', name: 'Order', kind: 'record' },
    { key: 'Invoice', name: 'Invoice', kind: 'record' },
    { key: 'Hidden', name: 'Hidden', kind: 'record' },
  ],
  operation_bodies: [
    { operation_key: 'POST /orders', operation_name: 'createOrder', http_method: 'POST', http_path: '/orders', role: 'request', type_key: 'Order', type_name: 'Order' },
  ],
  component_schemas: [
    { name: 'Order', pointer: '/components/schemas/Order' },
    { name: 'Invoice', pointer: '/components/schemas/Invoice' },
  ],
};

let answers: Record<string, (call: Call) => Answer>;
let calls: Call[];

/** Answer as a role. */
const as = (role: typeof EDITOR) => {
  answers['/api/access/permissions/me'] = () => ({ status: 200, body: { success: true, data: role } });
};
const sent = (method: string, prefix: string) => calls.filter((call) => call.method === method && call.url.startsWith(prefix)).map((call) => call.body);

beforeEach(() => {
  calls = [];
  window.localStorage.clear();
  loadRevisionDocument.mockReset();
  loadRevisionDocument.mockResolvedValue({ text: JSON.stringify(benchFixture.document), sha256: 'x', notModified: false });
  answers = {
    [`GET ${API}`]: () => bff('contract'),
    [`GET ${API}/cases`]: () => bff('cases'),
    [`GET ${API}/status`]: () => bff('status'),
    [`GET ${API}/runs/1`]: () => bff('run-failed'),
    [`GET ${API}/runs/2`]: () => bff('run-missing'),
    [`GET ${API}/runs/3`]: () => bff('run-unchecked'),
    [`GET ${API}/runs/4`]: () => bff('run-failed'),
    [`GET ${API}/runs?`]: () => ({ status: 200, body: { success: true, items: [], next_before: null } }),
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
    '/api/schemas/targets': () => ({ status: 200, body: TARGETS }),
    '/api/primitives': () => ({ status: 200, body: benchFixture.primitives }),
    '/api/schemas/synthesize': () => ({ status: 200, body: benchFixture.synthesis }),
    [VALIDATE]: () => ({ status: 200, body: benchFixture.failed }),
  };
  as(EDITOR);
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? 'GET').toUpperCase();
    const call = { method, url, body: typeof init?.body === 'string' ? JSON.parse(init.body) : null };
    calls.push(call);
    const key = Object.keys(answers)
      .filter((candidate) => {
        const [verb, prefix] = candidate.includes(' ') ? candidate.split(' ', 2) : [null, candidate];
        return (verb === null || verb === method) && url.startsWith(prefix);
      })
      .sort((a, b) => b.length - a.length)[0];
    const answer = key ? answers[key](call) : { status: 404, body: { success: false, error: 'not found' } };
    return { ok: answer.status < 400, status: answer.status, json: async () => answer.body } as Response;
  }) as unknown as typeof fetch;
});

const openContract = () => render(<ContractDetailClient slug="orders" query={readDetailQuery({})} />);

/** Wait for the cases and the newest run's verdicts. */
async function loaded() {
  await waitFor(() => expect(screen.getByTestId(`ctd-verdict-${TEXT_TOTAL.id}`)).toHaveTextContent('Failed'));
}

/** Open the editor on a case, or on a new one. */
async function openEditor(item: ContractCase | null = null) {
  fireEvent.click(item ? screen.getByTestId(`ctd-open-${item.id}`) : await screen.findByTestId('ctd-add'));
  return screen.findByTestId('ctd-editor');
}

/** The schema picker, once the bound version's schemas are in it. */
async function picker(editor: HTMLElement) {
  const select = await within(editor).findByTestId('test-bench-schema-select');
  await waitFor(() => expect(within(select).getByRole('option', { name: 'Order (record)' })).toBeInTheDocument());
  return select;
}

describe('the Cases tab', () => {
  it('shows the schema where the others show their operation, and filters by kind', async () => {
    const { container } = openContract();
    await loaded();
    expect(screen.getByRole('columnheader', { name: 'Operation or schema' })).toBeInTheDocument();
    expect(screen.getByTestId(`ctd-schema-${ORDER.id}`)).toHaveTextContent('SchemaOrder');
    expect(screen.getByTestId(`ctd-row-${ORDER.id}`)).toHaveTextContent('payload for a schema · tags: order');
    expect(screen.queryByTestId(`ctd-unresolved-${ORDER.id}`)).toBeNull();
    expect(screen.getByTestId(`ctd-row-${READ.id}`)).toHaveTextContent('/orders/{id}');

    const names = () => screen.getAllByTestId(/^ctd-open-/).map((button) => button.textContent);
    fireEvent.change(screen.getByTestId('ctd-kind'), { target: { value: 'schema' } });
    expect(names()).toEqual([ORDER.name, TEXT_TOTAL.name, NO_ID.name]);
    expect(screen.getByTestId('ctd-count')).toHaveTextContent('3 of 4 cases · clear the filters to reorder');
    fireEvent.change(screen.getByTestId('ctd-kind'), { target: { value: 'trace' } });
    fireEvent.click(screen.getByTestId('ctd-clear'));
    expect(names()).toHaveLength(4);
    expect(pageGateViolations(container)).toEqual([]);
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
  });

  it('says a schema the version does not have, and opens the case to pick another', async () => {
    answers[`GET ${API}/runs/4`] = () => bff('run-missing');
    openContract();
    await waitFor(() => expect(screen.getByTestId(`ctd-verdict-${ORDER.id}`)).toHaveTextContent('Failed · schema missing'));
    expect(screen.getByTestId(`ctd-unresolved-${ORDER.id}`)).toHaveTextContent("Schema not in 2.0.0: this version has no schema 'Order'; did you mean 'Orders'");
    fireEvent.click(await screen.findByTestId(`ctd-pick-${ORDER.id}`));
    expect(await screen.findByTestId('ctd-payload')).toBeInTheDocument();
  });
});

describe('a new case', () => {
  it('asks what it holds; a payload for a schema is picked, generated, checked and saved', async () => {
    openContract();
    await loaded();
    const editor = await openEditor();
    expect(within(editor).getByTestId('ctd-kind-exchange')).toHaveTextContent('A request or response');
    expect(within(editor).getByTestId('ctd-kind-exchange')).toHaveAttribute('aria-checked', 'true');
    expect(within(editor).getByTestId('ctd-case-operation')).toBeInTheDocument();
    expect(calls.some((call) => call.url.startsWith('/api/schemas/'))).toBe(false);

    fireEvent.click(within(editor).getByTestId('ctd-kind-schema'));
    expect(within(editor).getByTestId('ctd-kind-schema')).toHaveTextContent('A payload for a schema');
    expect(within(editor).queryByTestId('ctd-case-operation')).toBeNull();
    expect(within(editor).queryByTestId('ctk-url')).toBeNull();
    const select = await picker(editor);
    expect(calls.find((call) => call.url.startsWith('/api/schemas/targets'))?.url).toBe('/api/schemas/targets?ref=project%2Fshop%2F1.0.0');
    // Only what a run can read: no registry types, and no type that is not in the OpenAPI document.
    expect(within(select).queryByRole('option', { name: 'Hidden (record)' })).toBeNull();
    expect(within(select).queryByRole('group', { name: 'Registry types' })).toBeNull();

    // Every reason it cannot be saved, in turn.
    const why = () => within(editor).getByTestId('ctd-editor-why').textContent;
    expect(why()).toBe('Name the case.');
    fireEvent.change(within(editor).getByTestId('ctd-case-name'), { target: { value: 'Two lines' } });
    expect(why()).toBe('Choose a schema.');
    expect(within(editor).getByTestId('ctd-payload-check')).toHaveAttribute('title', 'Choose a schema first.');
    fireEvent.change(select, { target: { value: 'type:project/shop/1.0.0/Order' } });
    expect(why()).toBe('Type a payload.');
    fireEvent.change(within(editor).getByLabelText('Payload editor'), { target: { value: '{nope' } });
    expect(why()).toMatch(/^The payload is not JSON/);

    // A generated payload fills the editor and the case.
    fireEvent.click(within(editor).getByTestId('test-bench-generate'));
    const generated = await within(editor).findAllByTestId(/^test-bench-load-/);
    fireEvent.click(generated[0]);
    expect(within(editor).queryByTestId('ctd-editor-why')).toBeNull();

    fireEvent.change(within(editor).getByLabelText('Payload editor'), { target: { value: '{"total": "12.50", "note": 1}' } });
    fireEvent.click(within(editor).getByTestId('ctd-expect-invalid'));
    fireEvent.click(within(editor).getByTestId('ctd-payload-check'));
    expect(await within(editor).findByTestId('ctd-payload-result')).toHaveTextContent('This case expects the schema to reject the payload');
    expect(within(editor).getByTestId('schema-missing')).toHaveTextContent('Required, and missing: id');
    expect(sent('POST', VALIDATE)[0]).toMatchObject({ ref: 'project/shop/1.0.0/Order', profile: 'balanced', mode: 'provider' });
    expect(sent('POST', `${API}/cases`)).toEqual([]);
    expect(await axe(editor, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contract-case-schema', liveMarkup(document.body).replace(/^<body[^>]*>|<\/body>$/g, ''));

    answers[`POST ${API}/cases`] = () => bff('case-add');
    fireEvent.click(within(editor).getByTestId('ctd-editor-save'));
    expect(await screen.findByTestId('ctd-notice')).toHaveTextContent('Saved “Two lines” as revision');
    expect(sent('POST', `${API}/cases`)[0]).toMatchObject({
      cases: [
        { kind: 'schema', payload: { name: 'Two lines', schema: 'Order', body: { json: { total: '12.50', note: 1 } }, expect: 'invalid' } },
      ],
    });
    expect(screen.getAllByTestId(/^ctd-open-/)).toHaveLength(5);
  });

  it('keeps what was typed when the kind is changed and changed back', async () => {
    openContract();
    await loaded();
    const editor = await openEditor();
    fireEvent.click(within(editor).getByTestId('ctd-kind-schema'));
    fireEvent.change(await within(editor).findByLabelText('Payload editor'), { target: { value: '[1]' } });
    fireEvent.click(within(editor).getByTestId('ctd-kind-exchange'));
    fireEvent.click(within(editor).getByTestId('ctd-kind-schema'));
    await waitFor(() => expect(within(editor).getByLabelText('Payload editor')).toHaveValue('[1]'));
  });

  it('says a failed read of the schemas, and a version without any', async () => {
    answers['/api/schemas/targets'] = () => ({ status: 403, body: { success: false, detail: { message: 'You cannot view types.' } } });
    openContract();
    await loaded();
    const editor = await openEditor();
    fireEvent.click(within(editor).getByTestId('ctd-kind-schema'));
    expect(await within(editor).findByTestId('ctd-payload-targets-error')).toHaveTextContent('You cannot view types.');
    answers['/api/schemas/targets'] = () => ({ status: 200, body: { ...TARGETS, component_schemas: [] } });
    fireEvent.click(within(editor).getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(within(editor).getByTestId('ctd-payload-hint')).toHaveTextContent('1.0.0 has no schemas a contract can name.'));
    expect(within(editor).getByTestId('test-bench-schema-select')).toBeDisabled();
  });
});

describe('a stored schema case', () => {
  it('opens with its schema and payload, and sends only what changed', async () => {
    openContract();
    await loaded();
    const editor = await openEditor(TEXT_TOTAL);
    expect(within(editor).queryByTestId('ctd-kind-schema')).toBeNull();
    const select = await picker(editor);
    await waitFor(() => expect(select).toHaveValue('type:project/shop/1.0.0/Order'));
    expect(within(editor).getByLabelText('Payload editor')).toHaveValue('{\n  "id": 1,\n  "total": "12.50"\n}');
    expect(within(editor).getByTestId('ctd-editor-why')).toHaveTextContent('No changes to save.');

    fireEvent.change(within(editor).getByLabelText('Payload editor'), { target: { value: '{"id": 1, "total": 12.5}' } });
    answers[`PATCH ${API}/cases/`] = () => bff('case-update');
    fireEvent.click(within(editor).getByTestId('ctd-editor-save'));
    await screen.findByTestId('ctd-notice');
    const body = sent('PATCH', `${API}/cases/${TEXT_TOTAL.id}`)[0] as Record<string, unknown>;
    expect(body.payload).toEqual({ schema: 'Order', body: { json: { id: 1, total: 12.5 } } });
    expect(Object.keys(body).sort()).toEqual(['ifMatch', 'message', 'payload']);
  });

  it('is duplicated with its payload', async () => {
    openContract();
    await loaded();
    const editor = await openEditor(ORDER);
    answers[`POST ${API}/cases`] = () => bff('case-add');
    fireEvent.click(await within(editor).findByTestId('ctd-editor-duplicate'));
    expect(await screen.findByTestId('ctd-notice')).toHaveTextContent('Added “One order (copy)” at the end.');
    expect(sent('POST', `${API}/cases`)[0]).toMatchObject({
      cases: [{ kind: 'schema', payload: { name: 'One order (copy)', schema: 'Order', body: { json: { id: 1, total: 12.5 } } }, tags: ['order'] }],
    });
  });

  it.each([
    ['a schema the version does not have', { schema: 'Ordr', body: { json: {} } }, 'ctd-payload-absent', 'Schema not in 1.0.0: Ordr.'],
    ['a schema named by its pointer', { schema: '/paths/~1orders/post', body: { json: {} } }, 'ctd-payload-pointer', '/paths/~1orders/post'],
  ])('reads %s as such, and keeps it', async (_what, payload, testId, words) => {
    const items = CASES.map((item) => (item.id === ORDER.id ? { ...item, payload: { name: item.name, expect: 'valid', ...payload } } : item));
    answers[`GET ${API}/cases`] = () => bff('cases', { items });
    openContract();
    await loaded();
    const editor = await openEditor(ORDER);
    await picker(editor);
    expect(await within(editor).findByTestId(testId)).toHaveTextContent(words);
    expect(within(editor).getByTestId('ctd-payload-check')).toBeDisabled();
    // Nothing is changed by opening it, and a rename still saves.
    expect(within(editor).getByTestId('ctd-editor-why')).toHaveTextContent('No changes to save.');
    fireEvent.change(within(editor).getByTestId('ctd-case-name'), { target: { value: 'Renamed' } });
    expect(within(editor).getByTestId('ctd-editor-save')).toBeEnabled();
  });

  it('shows a payload kept as bytes as it is stored', async () => {
    const items = CASES.map((item) => (item.id === ORDER.id ? { ...item, payload: { ...item.payload, body: { base64: 'e30=' } } } : item));
    answers[`GET ${API}/cases`] = () => bff('cases', { items });
    openContract();
    await loaded();
    const editor = await openEditor(ORDER);
    expect(within(editor).getByTestId('ctd-editor-stored')).toHaveTextContent('This payload is kept as bytes');
    expect(within(editor).getByTestId('ctd-editor-stored')).toHaveTextContent('"base64": "e30="');
    expect(within(editor).queryByTestId('ctd-payload')).toBeNull();
  });

  it('shows a read-only role the payload and no action', async () => {
    as(VIEWER);
    openContract();
    await loaded();
    expect(screen.queryByTestId('ctd-add')).toBeNull();
    expect(screen.queryByTestId(`ctd-menu-${ORDER.id}`)).toBeNull();
    const editor = await openEditor(ORDER);
    expect(within(editor).getByTestId('ctd-editor-readonly')).toBeInTheDocument();
    expect(within(editor).getByTestId('ctd-editor-stored')).toHaveTextContent('"schema": "Order"');
    for (const action of ['ctd-payload', 'ctd-payload-check', 'ctd-editor-save', 'ctd-editor-duplicate']) {
      expect(within(editor).queryByTestId(action)).toBeNull();
    }
    expect(calls.some((call) => call.url.startsWith('/api/schemas/'))).toBe(false);
  });
});

describe('Save as a contract case, for a schema check', () => {
  const ON_SCHEMA = { project: 'payments-api', version: '3.1.0', against: 'schema', schema: 'shop.Order' };

  beforeEach(() => {
    answers['/api/projects'] = () => ({ status: 200, body: { success: true, projects: checkFixture.projects } });
    answers['/api/versions'] = () => ({ status: 200, body: { success: true, versions: checkFixture.versions } });
    answers['/api/schemas/targets'] = () => ({ status: 200, body: benchFixture.targets });
    answers['GET /api/contracts?'] = () => ({
      status: 200,
      body: { items: [{ id: 'c-1', slug: 'orders', name: 'Orders' }], next_cursor: null },
    });
  });

  /** Open the page on `Order`, type a payload and check it. */
  async function checked(payload: string, query: Record<string, string> = ON_SCHEMA) {
    render(<ContractsCheckClient query={readCheckQuery(query)} />);
    await screen.findByTestId('ctk-schema-ref');
    fireEvent.change(screen.getByLabelText('Payload editor'), { target: { value: payload } });
    fireEvent.click(screen.getByTestId('ctk-check'));
    await waitFor(() => expect(screen.queryByTestId('ctk-result-empty')).toBeNull());
    await waitFor(() => expect(screen.queryByTestId('ctk-result-checking')).toBeNull());
    return screen.findByTestId('ctk-save');
  }

  it('saves the payload as it was checked, with its schema', async () => {
    const save = await checked(benchFixture.payload);
    expect(save).toBeEnabled();
    // An edit after the check has no verdict: it must be checked again before it is kept.
    fireEvent.change(screen.getByLabelText('Payload editor'), { target: { value: '{}' } });
    expect(save).toHaveAttribute('title', 'The payload changed since it was checked. Check it again.');
    fireEvent.change(screen.getByLabelText('Payload editor'), { target: { value: benchFixture.payload } });

    fireEvent.click(save);
    const dialog = await screen.findByTestId('ctk-save-dialog');
    expect(dialog).toHaveTextContent('Add this payload and its schema to a contract');
    expect(dialog).toHaveTextContent('secrets in the payload are replaced with a placeholder');
    await waitFor(() => expect(within(dialog).getByTestId('ctk-save-contract')).toHaveValue('orders'));
    expect(within(dialog).getByTestId('ctk-save-name')).toHaveValue('Payload for Order');
    fireEvent.click(within(dialog).getByRole('radio', { name: 'Invalid' }));
    answers[`POST ${API}/cases`] = () => bff('case-add');
    fireEvent.click(within(dialog).getByTestId('ctk-save-confirm'));
    await waitFor(() => expect(screen.queryByTestId('ctk-save-dialog')).toBeNull());
    expect(sent('POST', `${API}/cases`)[0]).toEqual({
      cases: [{ kind: 'schema', payload: { name: 'Payload for Order', schema: 'Order', body: { json: JSON.parse(benchFixture.payload) }, expect: 'invalid' } }],
      message: 'Saved from Check a payload',
    });
  });

  it('says why there is nothing to save: a registry type, and a check that could not run', async () => {
    answers[VALIDATE] = () => ({ status: 200, body: benchFixture.registry });
    const save = await checked('{}');
    expect(save).toBeDisabled();
    expect(screen.getByTestId('ctk-save-why-line')).toHaveTextContent('A registry type belongs to no version, so no contract can follow it. It can be checked, not saved as a case.');
    answers[VALIDATE] = () => ({ status: 200, body: benchFixture.heldBack });
    fireEvent.click(screen.getByTestId('ctk-check'));
    await waitFor(() => expect(screen.getByTestId('ctk-save-why-line')).toHaveTextContent('Only a payload checked against a schema of the version’s OpenAPI document can be saved.'));
    answers[VALIDATE] = () => refusal(503, { detail: 'apiome-rest is not answering.' }) as Answer;
    fireEvent.click(screen.getByTestId('ctk-check'));
    await screen.findByTestId('ctk-result-error');
    expect(save).toBeDisabled();
  });

  it('keeps a Catalog item check-only, with the reason', async () => {
    const item = { id: 'cat-1', slug: 'legacy-api', name: 'Legacy API', publishable: false };
    answers['/api/projects?include_catalog=true'] = () => ({ status: 200, body: { success: true, projects: [...checkFixture.projects, item] } });
    const save = await checked(benchFixture.payload, { ...ON_SCHEMA, project: 'legacy-api' });
    expect(save).toBeDisabled();
    expect(save).toHaveAttribute('title', 'A contract belongs to a project. A Catalog item can be checked, not saved as a case.');
  });

  it('offers a read-only role no save', async () => {
    as(VIEWER);
    render(<ContractsCheckClient query={readCheckQuery(ON_SCHEMA)} />);
    await screen.findByTestId('ctk-schema-ref');
    expect(screen.queryByTestId('ctk-save')).toBeNull();
    expect(screen.queryByTestId('ctk-keep-save')).toBeNull();
  });
});

describe('a run', () => {
  const openRun = (number: number, caseIndex: number | null = null) => render(<RunClient slug="orders" number={number} caseIndex={caseIndex} />);

  it('groups schema cases by schema and opens the failed one as the payload test does', async () => {
    const { container } = openRun(1);
    await screen.findByTestId('crn-case-result');
    const groups = screen.getAllByTestId('crn-group').map((group) => group.textContent);
    expect(groups).toEqual(['Schema Order · 1 of 3 failed', 'Requests, responses and traces · 1 passed']);
    expect(screen.getByTestId('crn-case-result')).toHaveTextContent('A total as text');
    const result = screen.getByTestId('schema-entry-result');
    expect(result).toHaveTextContent('schema Order');
    expect(result).toHaveTextContent('balanced · provider reading');
    expect(result).toHaveTextContent('Case has');
    expect(result).not.toHaveTextContent('You sent');
    expect(within(result).queryByRole('button')).toBeNull();
    expect(screen.queryByTestId('crn-missing-schema')).toBeNull();
    // The chips narrow the groups too.
    fireEvent.click(screen.getByTestId('crn-chip-failed'));
    expect(screen.getAllByTestId('crn-group')).toHaveLength(1);
    expect(pageGateViolations(container)).toEqual([]);
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
  });

  it('shows a passed schema case, and an exchange beside it as before', async () => {
    const { unmount } = openRun(1, 1);
    expect(await screen.findByTestId('schema-passed')).toHaveTextContent('The payload fits Order.');
    unmount();
    openRun(1, 0);
    await screen.findByTestId('crn-case-result');
    expect(screen.queryByTestId('schema-entry-result')).toBeNull();
    expect(screen.getByTestId('crn-case-result')).toHaveTextContent('Read an order');
  });

  it('says a schema the version no longer has, with the names it does have', async () => {
    const { container } = openRun(2);
    const note = await screen.findByTestId('crn-missing-schema');
    expect(note).toHaveTextContent('Schema not in this version');
    expect(note).toHaveTextContent('2.0.0 has these schemas:');
    expect(within(note).getAllByRole('listitem').map((name) => name.textContent)).toEqual(['OrderLine', 'Orders']);
    expect(screen.getAllByTestId('crn-group')[0]).toHaveTextContent('Schema Order · 3 of 3 failed · Schema not in this version');
    expect(screen.getByTestId('crn-case-1')).toHaveTextContent('schema not in this version');
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contract-run-schema', liveMarkup(container.firstElementChild!));
  });

  it('says why a payload could not be checked', async () => {
    openRun(3);
    expect(await screen.findByTestId('schema-unchecked-part')).toHaveTextContent('not JSON');
    expect(screen.getByTestId('crn-case-result')).toHaveTextContent('Unchecked');
  });

  it('offers a read-only role no Run again', async () => {
    as(VIEWER);
    openRun(1);
    await screen.findByTestId('crn-case-result');
    expect(screen.queryByTestId('crn-run-again')).toBeNull();
  });
});
