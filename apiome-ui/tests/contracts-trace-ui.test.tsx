/**
 * **Check a workflow trace** — SCT-6.6 (#7408), to `docs/mockups/contract-testing/workflow-trace.html`,
 * against REST answers **recorded from the real routes** (`tests/fixtures/contracts-trace-answers.json`,
 * `apiome-rest/tests/test_contract_trace_ui_answers.py`):
 *
 * * a **mapped** trace, an **unmapped** call with a missing step, a **failed criterion**, a **data-flow
 *   mismatch**; a step with a credential; a step fixed by hand;
 * * a HAR with its filter and inputs; the API version asked for when the workflow does not tell it;
 * * Save as a contract case, read-only, and the empty, loading and failed states.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `contracts-workflow-trace` and
 * `contracts-workflow-trace-result`.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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
jest.mock('@/app/utils/revision-document', () => ({
  loadRevisionDocument: async () => ({ text: '{"openapi":"3.0.3","paths":{}}', sha256: 'x', notModified: false }),
}));

import recordedAnswers from './fixtures/contracts-trace-answers.json';
import { WorkflowTraceClient } from '../src/app/components/ade/contractsTrace';
import { refusal } from '../lib/contracts-proxy';
import { readTraceQuery } from '../lib/contracts-trace';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';
import { countHeaderActions, pageGateViolations } from './helpers/page-gates';

type Answer = { status: number; body: unknown };
const recorded = recordedAnswers as unknown as Record<string, Answer & { trace: { steps: unknown[] } }> & { har: { capture: unknown } };
const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const EDITOR = ['contracts:view', 'contracts:edit'];
const CHOSEN = { project: 'checkout-flows', version: '1.0.0', workflow: 'checkout-flow' };

let answers: Record<string, () => Answer>;
let checks: Record<string, unknown>[];
let saves: { url: string; body: Record<string, unknown> }[];

function as(permissions: string[]) {
  answers['/api/access/permissions/me'] = () => ({ status: 200, body: { success: true, data: { is_admin: false, permissions } } });
}

beforeEach(() => {
  replace.mockReset();
  checks = [];
  saves = [];
  answers = {
    '/api/projects': () => ({
      status: 200,
      body: {
        projects: [
          { id: 'p-flows', slug: 'checkout-flows', name: 'Checkout flows' },
          { id: 'p-shop', slug: 'shop', name: 'Shop' },
        ],
      },
    }),
    '/api/versions?projectId=p-flows': () => ({ status: 200, body: { versions: [{ id: 'v-flows', versionId: '1.0.0', published: true }] } }),
    '/api/versions?projectId=p-shop': () => ({ status: 200, body: { versions: [{ id: 'v-shop', versionId: '2.0.0', published: false }] } }),
    '/api/workflows/versions/v-flows': () => ({ status: 200, body: { success: true, workflows: recorded.workflows.body } }),
    '/api/workflows/versions/v-shop': () => ({ status: 200, body: { success: true, workflows: { workflows: [] } } }),
    '/api/contracts/check-trace': () => recorded.mapped,
    '/api/contracts?': () => ({ status: 200, body: { items: [{ id: 'c1', slug: 'checkout', name: 'Checkout flow' }] } }),
    '/api/contracts/checkout/cases': () => ({ status: 200, body: { success: true } }),
  };
  as(EDITOR);
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as Record<string, unknown>) : null;
    if (url === '/api/contracts/check-trace' && body) checks.push(body);
    else if (init?.method === 'POST' && body) saves.push({ url, body });
    const key = Object.keys(answers)
      .filter((prefix) => url.startsWith(prefix))
      .sort((a, b) => b.length - a.length)[0];
    const answer = key ? answers[key]() : { status: 404, body: { success: false, error: 'not found' } };
    return { ok: answer.status < 400, status: answer.status, json: async () => answer.body } as Response;
  }) as unknown as typeof fetch;
});

const open = (query: Record<string, string> = CHOSEN) => render(<WorkflowTraceClient query={readTraceQuery(query)} />);
const paste = (value: unknown) => fireEvent.change(screen.getByTestId('ctt-paste'), { target: { value: typeof value === 'string' ? value : JSON.stringify(value) } });

/** Open the page on the recorded workflow, paste a recorded trace and check it. */
async function checked(name: string) {
  answers['/api/contracts/check-trace'] = () => recorded[name];
  const view = open();
  await waitFor(() => expect(screen.getByTestId('ctt-workflow')).toHaveValue('checkout-flow'));
  paste(recorded[name].trace);
  fireEvent.click(screen.getByTestId('ctt-check'));
  await screen.findByTestId('ctt-rail');
  return view;
}

describe('before a check', () => {
  it('reads the choices from the address, says what is missing, and passes axe', async () => {
    const { container } = open();
    await waitFor(() => expect(screen.getByTestId('ctt-workflow')).toHaveValue('checkout-flow'));
    await screen.findByTestId('ctt-save');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Check a workflow trace');
    expect(within(screen.getByTestId('contracts-tabs')).getByRole('link', { name: /Workflows/ })).toHaveAttribute('aria-current', 'page');
    expect(countHeaderActions(container)).toMatchObject({ primary: 1, secondary: 1 });
    expect(pageGateViolations(container)).toEqual([]);
    expect(screen.getByTestId('ctt-check')).toBeDisabled();
    expect(screen.getByTestId('ctt-why')).toHaveTextContent('Pick a workflow and add a trace.');
    expect(screen.getByTestId('ctt-save')).toHaveAttribute('title', 'Check a trace first.');
    expect(screen.getByTestId('ctt-empty')).toHaveTextContent('Upload a trace or a HAR, then Check trace.');
    expect(screen.getByTestId('ctt-unsupported')).toHaveTextContent('sendReceipt calls another workflow (notify). Steps like it are not supported yet and are left out of the verdict.');

    const file = new File([JSON.stringify(recorded.har.capture)], 'checkout-run.har');
    Object.defineProperty(file, 'text', { value: async () => JSON.stringify(recorded.har.capture) });
    fireEvent.change(screen.getByTestId('ctt-file'), { target: { files: [file] } });
    expect(await screen.findByTestId('ctt-source')).toHaveTextContent('checkout-run.har · 5 calls');
    fireEvent.change(screen.getByTestId('ctt-filter'), { target: { value: 'post' } });
    expect(screen.getByTestId('ctt-source')).toHaveTextContent('5 calls, 3 kept by the filter');
    fireEvent.change(screen.getByTestId('ctt-inputs'), { target: { value: '{"sku": "A-1"}' } });
    expect(screen.getByTestId('ctt-cli')).toHaveTextContent('apiome contract trace checkout-run.har');
    expect(screen.getByTestId('ctt-check')).toBeEnabled();
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contracts-workflow-trace', liveMarkup(container.firstElementChild!));

    fireEvent.click(screen.getByTestId('ctt-check'));
    await waitFor(() => expect(checks).toHaveLength(1));
    expect(checks[0]).toMatchObject({ workflow: 'project/checkout-flows/1.0.0', workflow_id: 'checkout-flow', inputs: { sku: 'A-1' } });
    expect((JSON.parse(checks[0].input as string) as { log: { entries: unknown[] } }).log.entries).toHaveLength(3);
  });

  it('changes project without borrowing the other project’s version', async () => {
    open();
    await waitFor(() => expect(screen.getByTestId('ctt-workflow')).toHaveValue('checkout-flow'));
    fireEvent.change(screen.getByTestId('ctt-project'), { target: { value: 'shop' } });
    expect(await screen.findByTestId('ctt-no-workflow')).toHaveTextContent('This version has no Arazzo workflow. Import one with the spec.');
    expect(screen.getByTestId('ctt-version')).toHaveValue('2.0.0');
    expect(screen.queryByTestId('ctt-notices')).toBeNull();
    expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/workflows?project=shop&version=2.0.0');
  });

  it('refuses text that is no trace, and a trace of another workflow', async () => {
    open();
    await waitFor(() => expect(screen.getByTestId('ctt-workflow')).toHaveValue('checkout-flow'));
    paste('{');
    expect(screen.getByTestId('ctt-source-problem')).toHaveTextContent('Pasted trace is not JSON');
    paste({ workflow: 'refund', steps: [{ request: { method: 'GET', path: '/x' } }] });
    expect(screen.getByTestId('ctt-why')).toHaveTextContent('This trace ran “refund”. Pick that workflow.');
  });

  it('says what in the address it does not know', async () => {
    open({ project: 'checkout-flows', version: '1.0.0', workflow: 'nope' });
    expect(await screen.findByTestId('ctt-notices')).toHaveTextContent('This version stores no workflow called “nope”.');
    await waitFor(() => expect(screen.getByTestId('ctt-workflow')).toHaveValue('checkout-flow'));
  });
});

describe('a checked trace', () => {
  it('mapped: every call is a step and the rail passes', async () => {
    await checked('mapped');
    expect(checks[0].input).toBe(JSON.stringify(recorded.mapped.trace));
    expect(screen.getByTestId('ctt-verdict')).toHaveTextContent('Passed');
    expect(screen.getByTestId('ctt-call-1')).toHaveTextContent('/carts/7/items');
    expect(screen.getByTestId('ctt-step-of-1')).toHaveDisplayValue('addItem (detected)');
    expect(screen.queryByTestId('ctt-missing')).toBeNull();
    fireEvent.click(screen.getByTestId('ctt-rail-sendReceipt'));
    expect(screen.getByTestId('ctt-step-none')).toHaveTextContent('sendReceipt calls another workflow (notify). Steps like it are not supported yet');
  });

  it('unmapped: the call says why, the missing step is named, and a step fixed by hand is checked again', async () => {
    await checked('unmapped');
    expect(screen.getByTestId('ctt-call-1')).toHaveTextContent('No step expects this call here.');
    expect(screen.getByTestId('ctt-missing')).toHaveTextContent('No call reached checkout.');
    expect(screen.getByTestId('ctt-order')).toHaveTextContent('workflow.step.missing');
    expect(screen.getByTestId('ctt-step')).toHaveTextContent('No call of the trace reached this step.');

    fireEvent.change(screen.getByTestId('ctt-step-of-1'), { target: { value: 'checkout' } });
    await waitFor(() => expect(checks).toHaveLength(2));
    expect(checks[1].input).toBeUndefined();
    expect((checks[1].trace as { steps: { stepId?: string }[] }).steps.map((step) => step.stepId)).toEqual([undefined, 'checkout', undefined]);
    expect(await screen.findByTestId('ctt-step-of-1')).toHaveValue('checkout');
    fireEvent.change(screen.getByTestId('ctt-step-of-1'), { target: { value: '' } });
    await waitFor(() => expect(checks).toHaveLength(3));
    expect(checks[2].trace).toBeUndefined();
  });

  it('failed criterion: expected beside actual, on the step it opens', async () => {
    await checked('criterion');
    expect(screen.getByTestId('ctt-rail-checkout')).toHaveAttribute('aria-current', 'step');
    expect(screen.getByTestId('ctt-criteria')).toHaveTextContent('jsonpath $.order on $response.body{}Does not hold');
    expect(screen.getByTestId('ctt-criteria')).toHaveTextContent('$statusCode == 201201 == 201Holds');
    expect(screen.getByTestId('ctt-findings')).toHaveTextContent('workflow.outputs.unresolved');
  });

  it('data-flow mismatch: the expression, what earlier steps gave and what was sent; passes axe', async () => {
    const { container } = await checked('dataflow');
    expect(screen.getByTestId('ctt-verdict')).toHaveTextContent('Failed — 1 of 4 steps');
    const table = screen.getByTestId('ctt-dataflow');
    expect(table).toHaveTextContent('path parameter id$steps.createCart.outputs.cartId"7""8"Differs');
    expect(table).toHaveTextContent('body value /sku$inputs.sku"A-1""A-1"Same');
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    expect(pageGateViolations(container)).toEqual([]);
    writeA11yFixture('contracts-workflow-trace-result', liveMarkup(container.firstElementChild!));
  });

  it('never shows a credential, and says what was not sent or not worked out', async () => {
    const body = JSON.parse(JSON.stringify(recorded.dataflow.body)) as { steps: { dataflow: unknown[] }[] };
    const row = { target: 'header parameter X', expression: '$inputs.x', specPointer: '', exchangePointer: '' };
    body.steps[1].dataflow = [
      { ...row, outcome: 'passed', sent: true, credential: true },
      { ...row, outcome: 'failed', sent: false, expected: 't-1' },
      { ...row, outcome: 'unchecked', message: 'no input named x' },
    ];
    answers['/api/contracts/check-trace'] = () => ({ status: 200, body });
    open();
    await waitFor(() => expect(screen.getByTestId('ctt-workflow')).toHaveValue('checkout-flow'));
    paste(recorded.dataflow.trace);
    fireEvent.click(screen.getByTestId('ctt-check'));
    const rows = within(await screen.findByTestId('ctt-dataflow')).getAllByRole('row').slice(1);
    expect(rows.map((item) => item.textContent)).toEqual([
      'header parameter X$inputs.xNot shownNot shownSame',
      'header parameter X$inputs.x"t-1"—Not sent',
      'header parameter X$inputs.x——Uncheckedno input named x',
    ]);
  });

  it('shows every attempt of a retried step, the one that counts first', async () => {
    await checked('retried');
    fireEvent.click(screen.getByTestId('ctt-rail-createCart'));
    const step = screen.getByTestId('ctt-step');
    expect(within(step).getAllByTestId(/^ctt-attempt-/).map((item) => item.dataset.testid)).toEqual(['ctt-attempt-1', 'ctt-attempt-0']);
    expect(screen.getByTestId('ctt-attempt-0')).toHaveTextContent('Retried: the next attempt counts.');
    expect(screen.getByTestId('ctt-step-of-1')).toHaveValue('createCart');
  });
});

describe('refusals', () => {
  it('asks for the API version when the workflow’s steps do not tell it', async () => {
    const refused = recorded['spec-required'];
    answers['/api/contracts/check-trace'] = () => refusal(refused.status, refused.body);
    open();
    await waitFor(() => expect(screen.getByTestId('ctt-workflow')).toHaveValue('checkout-flow'));
    expect(screen.queryByTestId('ctt-spec')).toBeNull();
    paste(recorded.mapped.trace);
    fireEvent.click(screen.getByTestId('ctt-check'));
    expect(await screen.findByTestId('ctt-error')).toHaveTextContent('Name the OpenAPI version');
    fireEvent.change(screen.getByTestId('ctt-api-project'), { target: { value: 'shop' } });
    expect(screen.getByTestId('ctt-why')).toHaveTextContent('Pick the version of the API project.');
    await waitFor(() => expect(screen.getByTestId('ctt-api-version')).toBeEnabled());
    fireEvent.change(screen.getByTestId('ctt-api-version'), { target: { value: '2.0.0' } });
    answers['/api/contracts/check-trace'] = () => recorded.mapped;
    fireEvent.click(screen.getByTestId('ctt-check'));
    await screen.findByTestId('ctt-rail');
    expect(checks[1].spec).toBe('project/shop/2.0.0');
  });

  it('retries a failed read of the workflows', async () => {
    const good = answers['/api/workflows/versions/v-flows'];
    answers['/api/workflows/versions/v-flows'] = () => ({ status: 503, body: { success: false, error: 'down' } });
    open();
    expect(await screen.findByTestId('ctt-workflows-error')).toHaveTextContent('down');
    answers['/api/workflows/versions/v-flows'] = good;
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(screen.getByTestId('ctt-workflow')).toHaveValue('checkout-flow'));
  });
});

describe('Save as a contract case', () => {
  it('saves the whole trace to a contract of the API’s project', async () => {
    await checked('mapped');
    fireEvent.click(screen.getByTestId('ctt-save'));
    const dialog = await screen.findByTestId('ctk-save-dialog');
    expect(dialog).toHaveTextContent('The whole trace becomes one case, checked step by step.');
    expect(within(dialog).queryByText('Expect')).toBeNull();
    fireEvent.change(within(dialog).getByTestId('ctk-save-name'), { target: { value: 'Checkout works' } });
    await waitFor(() => expect(within(dialog).getByTestId('ctk-save-confirm')).toBeEnabled());
    fireEvent.click(within(dialog).getByTestId('ctk-save-confirm'));
    expect(await screen.findByTestId('ctt-saved')).toHaveTextContent('Saved “Checkout works” as a case of Checkout flow.');
    expect((global.fetch as jest.Mock).mock.calls.some(([url]) => url === '/api/contracts?project=shop&limit=100')).toBe(true);
    expect(saves).toEqual([
      {
        url: '/api/contracts/checkout/cases',
        body: {
          message: 'Saved from Check a workflow trace',
          cases: [{ kind: 'trace', name: 'Checkout works', trace: { ...recorded.mapped.trace, workflow: { id: 'checkout-flow', revision: 'project/checkout-flows/1.0.0' } } }],
        },
      },
    ]);
  });

  it('is hidden without contracts:edit', async () => {
    as(['contracts:view']);
    await checked('mapped');
    expect(screen.queryByTestId('ctt-save')).toBeNull();
  });
});
