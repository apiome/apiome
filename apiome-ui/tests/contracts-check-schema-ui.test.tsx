/**
 * **Check a payload → Against → A schema** — SCT-9.5 (#7480), `/ade/dashboard/contracts/check`
 * (`docs/mockups/contract-testing/check.html`, Notes → Against: A schema), and the same payload
 * test in the Test bench tab:
 *
 * * both choices of **Against**, the address that keeps them (never the payload), and a version
 *   without operations opening on **A schema** with the reason;
 * * every result state: passed, failed (Spec expects beside You sent, missing properties by name,
 *   marks in the editor), unchecked, a check that could not run, and a schema the contract rules do
 *   not read;
 * * what only the page has: several files, **Ignore with a reason**, the command card;
 * * both hosts: the page and the Test bench send the same call and draw the same result;
 * * every disabled action carries its reason; the first-row gate; axe.
 *
 * * **Suggest a schema** (SCT-9.12, #7487): ranked, marked, chosen only by the user, and dropped once
 *   what it was asked for changes.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `contracts-check-schema`,
 * `contracts-check-schema-result` and `contracts-check-schema-suggest`.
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

/** Monaco as a textarea that still takes markers and reveals, so a result can be read in the editor. */
jest.mock('@monaco-editor/react', () => {
  const React = jest.requireActual<typeof import('react')>('react');
  const setModelMarkers = jest.fn();
  const reveal = jest.fn();
  function MockMonaco(props: {
    value?: string;
    language?: string;
    options?: { ariaLabel?: string };
    onChange?: (value: string | undefined) => void;
    onMount?: (editor: unknown, monaco: unknown) => void;
  }) {
    const label = props.options?.ariaLabel ?? 'Editor';
    React.useEffect(() => {
      props.onMount?.(
        { getModel: () => ({ label }), revealLineInCenter: reveal, setPosition: jest.fn(), focus: jest.fn() },
        { editor: { setModelMarkers } },
      );
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);
    return (
      <textarea
        className="ctk-mono ctk-editor__plain"
        aria-label={label}
        data-language={props.language}
        rows={8}
        value={props.value ?? ''}
        onChange={(event) => props.onChange?.(event.target.value)}
      />
    );
  }
  return { __esModule: true, default: MockMonaco, __setModelMarkers: setModelMarkers, __reveal: reveal };
});

import checkFixture from './fixtures/contracts-check.json';
import fixture from './fixtures/contracts-check-schema.json';

const loadRevisionDocument = jest.fn();
jest.mock('@/app/utils/revision-document', () => ({
  loadRevisionDocument: (...args: unknown[]) => loadRevisionDocument(...args),
}));

import ContractsCheckClient from '../src/app/components/ade/contractsCheck/ContractsCheckClient';
import { SchemaTestBench } from '../src/app/components/ade/dashboard/test-bench/SchemaTestBench';
import { readCheckQuery } from '../lib/contracts-check';
import { stashExchange, takeExchange } from '../lib/contracts-handoff';
import { BENCH_MARKER_OWNER } from '../src/app/utils/schema-test-bench';
import { TEST_BENCH_PAYLOAD_MAX_BYTES } from '../src/app/utils/preview-budgets';
import { countHeaderActions, pageGateViolations } from './helpers/page-gates';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const { __setModelMarkers: setModelMarkers, __reveal: reveal } = jest.requireMock('@monaco-editor/react') as {
  __setModelMarkers: jest.Mock;
  __reveal: jest.Mock;
};

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const EDITOR = { is_admin: false, permissions: ['contracts:view', 'contracts:create', 'contracts:edit'] };
const VALIDATE = '/api/schemas/validate';
const AT = { project: 'payments-api', version: '3.1.0' };
const ON_SCHEMA = { ...AT, against: 'schema', schema: 'shop.Order' };
const ORDER_KEY = `type:${fixture.ref}`;

type Answer = { status: number; body: unknown };
let answers: Record<string, () => Answer | Promise<Answer>>;
let calls: { url: string; method: string; body: unknown }[];

/** REST through the proxies: the longest route key the URL starts with answers. */
function installFetch() {
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, method: init?.method ?? 'GET', body: typeof init?.body === 'string' ? JSON.parse(init.body) : undefined });
    const key = Object.keys(answers)
      .sort((a, b) => b.length - a.length)
      .find((candidate) => url.startsWith(candidate));
    const { status, body } = await (key ? answers[key]() : { status: 404, body: { success: false, error: 'not found' } });
    return { ok: status < 400, status, json: async () => body } as Response;
  }) as unknown as typeof fetch;
}

/** The bodies sent to the validate call, oldest first. */
const validations = () => calls.filter((call) => call.url === VALIDATE).map((call) => call.body as Record<string, unknown>);

/** A file whose text reads without a FileReader. */
function file(name: string, text: string, size?: number): File {
  const made = new File([text], name, { type: 'application/json' });
  Object.defineProperty(made, 'text', { value: async () => text });
  if (size !== undefined) Object.defineProperty(made, 'size', { value: size });
  return made;
}

beforeEach(() => {
  replace.mockReset();
  setModelMarkers.mockReset();
  reveal.mockReset();
  loadRevisionDocument.mockReset();
  loadRevisionDocument.mockResolvedValue({ text: JSON.stringify(fixture.document), sha256: 'x', notModified: false });
  calls = [];
  answers = {
    '/api/projects': () => ({ status: 200, body: { success: true, projects: checkFixture.projects } }),
    '/api/versions?': () => ({ status: 200, body: { success: true, versions: checkFixture.versions } }),
    '/api/access/permissions/me': () => ({ status: 200, body: { success: true, data: EDITOR } }),
    '/api/schemas/targets': () => ({ status: 200, body: fixture.targets }),
    '/api/primitives': () => ({ status: 200, body: fixture.primitives }),
    '/api/schemas/synthesize': () => ({ status: 200, body: fixture.synthesis }),
    [VALIDATE]: () => ({ status: 200, body: fixture.failed }),
  };
  installFetch();
});

const open = (query: Record<string, string> = AT) => render(<ContractsCheckClient query={readCheckQuery(query)} />);

/** Wait for the pickers and the version's document. */
async function ready() {
  await waitFor(() => expect(screen.getByTestId('ctk-version')).toHaveValue('3.1.0'));
  await waitFor(() => expect(loadRevisionDocument).toHaveBeenCalled());
}

/** Wait for the schema picker to hold the version's schemas. */
async function schemasListed() {
  await waitFor(() => expect(within(screen.getByTestId('test-bench-schema-select')).getByRole('option', { name: 'Order (record)' })).toBeInTheDocument());
}

/** Open on **A schema** with `Order` picked and the fixture's payload typed. */
async function openWithPayload(query: Record<string, string> = ON_SCHEMA) {
  const view = open(query);
  await ready();
  await waitFor(() => expect(screen.getByTestId('ctk-schema-ref')).toHaveTextContent(fixture.ref));
  fireEvent.change(screen.getByLabelText('Payload editor'), { target: { value: fixture.payload } });
  return view;
}

/** Press Check and wait for a result (or the error banner). */
async function pressCheck() {
  fireEvent.click(screen.getByTestId('ctk-check'));
  await waitFor(() => expect(validations().length).toBeGreaterThan(0));
  await waitFor(() => expect(screen.queryByTestId('ctk-result-checking')).toBeNull());
}

describe('opened from where a schema is shown (SCT-9.9)', () => {
  const FROM = 'ab'.repeat(16);

  it('fills in the schema and the payload another page handed over, once', async () => {
    stashExchange(FROM, fixture.payload);
    open({ ...ON_SCHEMA, from: FROM });
    await ready();
    await waitFor(() => expect(screen.getByTestId('ctk-schema-ref')).toHaveTextContent(fixture.ref));
    expect(screen.getByLabelText('Payload editor')).toHaveValue(fixture.payload);
    expect(takeExchange(FROM)).toBeNull();
    expect(replace).toHaveBeenCalledWith('/ade/dashboard/contracts/check?project=payments-api&version=3.1.0&against=schema&schema=shop.Order');
    expect(validations()).toEqual([]);
    await pressCheck();
    expect(validations()[0]).toMatchObject({ ref: fixture.ref, instance_text: fixture.payload });
  });

  it('keeps a payload that is not JSON as it is', async () => {
    stashExchange(FROM, '{"id": ');
    open({ ...ON_SCHEMA, from: FROM });
    await ready();
    expect(await screen.findByLabelText('Payload editor')).toHaveValue('{"id": ');
    expect(screen.getByTestId('ctk-against-schema')).toHaveAttribute('aria-checked', 'true');
  });

  it('says so when the payload is no longer there', async () => {
    open({ ...ON_SCHEMA, from: FROM });
    await ready();
    expect(screen.getByTestId('ctk-notices')).toHaveTextContent('The payload that was to be filled in is no longer here.');
  });

  it('picks a schema by the name the spec gives it', async () => {
    open({ ...AT, against: 'schema', schema: 'Order' });
    await ready();
    await waitFor(() => expect(screen.getByTestId('ctk-schema-ref')).toHaveTextContent(fixture.ref));
    expect(screen.queryByTestId('ctk-notices')).toBeNull();
    await waitFor(() =>
      expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/check?project=payments-api&version=3.1.0&against=schema&schema=shop.Order'),
    );
  });
});

describe('Against: An operation or A schema', () => {
  it('opens on An operation, and A schema swaps the operation for the schema picker', async () => {
    const { container } = open();
    await ready();
    expect(screen.getByTestId('ctk-against-operation')).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('ctk-operation')).toBeInTheDocument();
    expect(screen.queryByTestId('test-bench-schema-select')).toBeNull();
    expect(screen.queryByTestId('ctk-against-note')).toBeNull();
    // Nothing of the schema side is read until it is chosen.
    expect(calls.some((call) => call.url.startsWith('/api/schemas/'))).toBe(false);

    fireEvent.click(screen.getByTestId('ctk-against-schema'));
    expect(screen.getByTestId('ctk-against-schema')).toHaveAttribute('aria-checked', 'true');
    expect(screen.queryByTestId('ctk-operation')).toBeNull();
    expect(screen.queryByTestId('ctk-source-form')).toBeNull();
    await schemasListed();
    expect(calls.find((call) => call.url.startsWith('/api/schemas/targets'))?.url).toBe('/api/schemas/targets?ref=project%2Fpayments-api%2F3.1.0');
    const picker = screen.getByTestId('test-bench-schema-select');
    expect(picker).toHaveClass('ppub-select');
    expect(within(picker).getByRole('option', { name: 'POST /orders — request body (Order)' })).toBeInTheDocument();
    expect(within(picker).getByRole('option', { name: 'std/v0/primitives/email' })).toBeInTheDocument();
    await waitFor(() => expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/check?project=payments-api&version=3.1.0&against=schema'));

    // Disabled actions carry their reason: on the control and beside it.
    expect(screen.getByTestId('ctk-check')).toBeDisabled();
    expect(screen.getByTestId('ctk-check')).toHaveAttribute('title', 'Choose a schema first.');
    expect(screen.getByTestId('ctk-why')).toHaveTextContent('Choose a schema first.');
    expect(screen.getByTestId('test-bench-generate')).toBeDisabled();
    expect(screen.getByTestId('test-bench-generate')).toHaveAttribute('title', 'Choose a schema first.');
    expect(screen.getByTestId('ctk-result-empty')).toHaveTextContent('Pick a schema, add a payload, then Check.');
    expect(screen.getByTestId('ctk-cli')).toHaveTextContent("apiome schema test \\ --schema 'project/<project>/<version>/<schema>'");

    fireEvent.change(picker, { target: { value: ORDER_KEY } });
    expect(screen.getByTestId('ctk-schema-ref')).toHaveTextContent(fixture.ref);
    expect(screen.getByTestId('ctk-check')).toHaveAttribute('title', 'Type, paste or upload a payload first.');
    await waitFor(() =>
      expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/check?project=payments-api&version=3.1.0&against=schema&schema=shop.Order'),
    );
    expect(screen.getByTestId('ctk-schema-preview')).toHaveTextContent('Preview of Order');
    expect(screen.getByTestId('ctk-schema-preview')).toHaveTextContent('"minimum": 0');

    const save = await screen.findByTestId('ctk-save');
    expect(save).toBeDisabled();
    expect(save).toHaveAttribute('title', 'Check a payload first.');
    expect(screen.getByTestId('ctk-save-why-line')).toHaveTextContent('Check a payload first.');

    fireEvent.change(screen.getByLabelText('Payload editor'), { target: { value: fixture.payload } });
    expect(screen.getByTestId('ctk-check')).toBeEnabled();
    expect(screen.queryByTestId('ctk-why')).toBeNull();
    expect(screen.getByTestId('ctk-cli')).toHaveTextContent(
      `apiome schema test \\ --schema ${fixture.ref} \\ --payload payload.json \\ --profile balanced --mode provider`,
    );

    const header = container.querySelector('[data-testid="page-header"]')!;
    expect(countHeaderActions(header)).toMatchObject({ primary: 1, secondary: 1 });
    expect(pageGateViolations(container)).toEqual([]);
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contracts-check-schema', liveMarkup(container.firstElementChild!));
    // The payload is in no address and no command.
    expect(replace.mock.calls.flat().join(' ')).not.toContain('12.50');
    expect(screen.getByTestId('ctk-cli')).not.toHaveTextContent('12.50');
    expect(validations()).toEqual([]);

    // Back to An operation: the operation box and the three tabs, and the address as it was.
    fireEvent.click(screen.getByTestId('ctk-against-operation'));
    expect(screen.getByTestId('ctk-operation')).toBeInTheDocument();
    expect(screen.getByTestId('ctk-source-form')).toBeInTheDocument();
    await waitFor(() => expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/check?project=payments-api&version=3.1.0'));
    expect(screen.getByTestId('ctk-cli')).toHaveTextContent('apiome contract check exchange.json');
  });

  it('opens an address that names a schema with it picked, its strictness and its reading', async () => {
    open({ ...ON_SCHEMA, profile: 'strict', mode: 'consumer' });
    await ready();
    await waitFor(() => expect(screen.getByTestId('ctk-schema-ref')).toHaveTextContent(fixture.ref));
    // The schema itself is shown as picked, not an operation body of the same type.
    expect(screen.getByTestId('test-bench-schema-select')).toHaveValue(ORDER_KEY);
    expect(screen.getByTestId('ctk-profile-strict')).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('ctk-mode-consumer')).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('ctk-mode-consumer')).toHaveAttribute('title', 'The payload lists the fields you rely on; missing optional fields are fine');
    expect(screen.getByText('Read the payload as')).toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
  });

  it('opens a registry type by its whole reference', async () => {
    open({ ...AT, against: 'schema', schema: 'registry/std/v0/primitives/email' });
    await ready();
    await waitFor(() => expect(screen.getByTestId('ctk-schema-ref')).toHaveTextContent('registry/std/v0/primitives/email'));
    expect(screen.queryByTestId('ctk-notices')).toBeNull();
    // Only a JSON schema of the version has a preview.
    expect(screen.queryByTestId('ctk-schema-preview')).toBeNull();
  });

  it('says so when the version has no schema the address names', async () => {
    open({ ...AT, against: 'schema', schema: 'Nope' });
    await ready();
    await waitFor(() => expect(screen.getByTestId('ctk-notices')).toHaveTextContent('This version has no schema called “Nope”.'));
    expect(screen.queryByTestId('ctk-schema-ref')).toBeNull();
    await waitFor(() => expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/check?project=payments-api&version=3.1.0&against=schema'));
  });

  it('says what the address asked to check against when it is neither', async () => {
    open({ ...AT, against: 'table' });
    await ready();
    expect(screen.getByTestId('ctk-notices')).toHaveTextContent('A payload is checked against an operation or a schema, not “table”.');
    expect(screen.getByTestId('ctk-against-operation')).toHaveAttribute('aria-checked', 'true');
  });

  it('opens a version without operations on A schema, and says why', async () => {
    loadRevisionDocument.mockResolvedValue({ text: JSON.stringify(fixture.documentWithoutOperations), sha256: 'x', notModified: false });
    open();
    await ready();
    await waitFor(() => expect(screen.getByTestId('ctk-against-schema')).toHaveAttribute('aria-checked', 'true'));
    expect(screen.getByTestId('ctk-against-note')).toHaveTextContent('This version has no HTTP operations, so the payload is checked against a schema.');
    await waitFor(() => expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/check?project=payments-api&version=3.1.0&against=schema'));

    // The choice is still the user's, and the address keeps it.
    fireEvent.click(screen.getByTestId('ctk-against-operation'));
    expect(screen.queryByTestId('ctk-against-note')).toBeNull();
    expect(screen.getByTestId('ctk-operation')).toBeInTheDocument();
    await waitFor(() => expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/check?project=payments-api&version=3.1.0&against=operation'));
  });

  it('keeps an address made for an operation on An operation, even for a version without operations', async () => {
    loadRevisionDocument.mockResolvedValue({ text: JSON.stringify(fixture.documentWithoutOperations), sha256: 'x', notModified: false });
    open({ ...AT, source: 'paste' });
    await ready();
    await screen.findByTestId('ctk-paste-box');
    expect(screen.getByTestId('ctk-against-operation')).toHaveAttribute('aria-checked', 'true');
    expect(screen.queryByTestId('ctk-against-note')).toBeNull();
  });

  it('says a failed read of the version’s schemas, and reads again', async () => {
    answers['/api/schemas/targets'] = () => ({ status: 404, body: { success: false, detail: { message: 'No such revision.' } } });
    open({ ...AT, against: 'schema' });
    await ready();
    const banner = await screen.findByTestId('ctk-schema-targets-error');
    expect(banner).toHaveTextContent('Could not list this version’s schemas.');
    expect(banner).toHaveTextContent('No such revision.');
    answers['/api/schemas/targets'] = () => ({ status: 200, body: fixture.targets });
    fireEvent.click(within(banner).getByRole('button', { name: 'Try again' }));
    await schemasListed();
    expect(screen.queryByTestId('ctk-schema-targets-error')).toBeNull();
  });
});

describe('Suggest a schema (SCT-9.12)', () => {
  const type = (name: string) => ({ key: `shop.${name}`, name, kind: 'record' });
  const ask = () => screen.getByTestId('ctk-suggest-ask');
  const rows = () => screen.getAllByTestId('ctk-suggestion');

  /** Open with no schema picked and a payload typed; validate answers with the recorded suggestions. */
  async function openUnnamed() {
    answers['/api/schemas/targets'] = () => ({
      status: 200,
      body: { ...fixture.targets, types: ['Metadata', 'Order', 'OrderLine', 'OrderPatch'].map(type) },
    });
    answers[VALIDATE] = () => ({ status: 200, body: fixture.detected });
    const view = open({ ...AT, against: 'schema' });
    await ready();
    await schemasListed();
    return view;
  }

  const typePayload = (text: string) => fireEvent.change(screen.getByLabelText('Payload editor'), { target: { value: text } });

  it('says why it cannot ask yet', async () => {
    await openUnnamed();
    expect(ask()).toBeDisabled();
    expect(ask()).toHaveAttribute('title', 'Type, paste or upload a payload first.');
    expect(screen.getByTestId('ctk-suggest')).toHaveTextContent('Type, paste or upload a payload first.');
    typePayload(fixture.detectPayload);
    expect(ask()).toBeEnabled();
  });

  it('lists the schemas best first, picks none, and uses the one the user chooses', async () => {
    const { container } = await openUnnamed();
    typePayload(fixture.detectPayload);
    fireEvent.click(ask());
    expect(ask()).toBeDisabled();
    await waitFor(() => expect(rows()).toHaveLength(4));
    expect(validations()).toEqual([
      expect.objectContaining({ ref: 'project/payments-api/3.1.0', instance_text: fixture.detectPayload, detect: true, profile: 'balanced', mode: 'provider' }),
    ]);

    expect(rows().map((row) => row.textContent)).toEqual([
      'OrderLikelyDeclares 2 of 3 propertiesUse this schema',
      'OrderPatchNo errorsDeclares 1 of 3 propertiesUse this schema',
      'OrderLine2 errorsDeclares 0 of 3 propertiesUse this schema',
      'MetadataNo errorsAccepts nearly anythingDeclares 0 of 3 propertiesUse this schema',
    ]);
    expect(screen.getByTestId('ctk-suggest-reason')).toHaveTextContent('the payload fits \'Order\'');
    expect(screen.getByTestId('ctk-suggest-command')).toHaveTextContent(
      'apiome schema test --schema project/payments-api/3.1.0 --payload payload.json --profile balanced --mode provider --detect',
    );
    // Nothing was picked and nothing has a verdict.
    expect(screen.queryByTestId('ctk-schema-ref')).toBeNull();
    expect(screen.getByTestId('ctk-check')).toHaveAttribute('title', 'Choose a schema first.');
    expect(screen.getByTestId('ctk-result-empty')).toBeInTheDocument();
    expect(pageGateViolations(container)).toEqual([]);
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contracts-check-schema-suggest', liveMarkup(container.firstElementChild!));

    fireEvent.click(screen.getByRole('button', { name: 'Use this schema: Order' }));
    expect(screen.getByTestId('ctk-schema-ref')).toHaveTextContent(fixture.ref);
    expect(screen.getByRole('button', { name: 'Order is chosen' })).toBeDisabled();
    expect(validations()).toHaveLength(1);
    answers[VALIDATE] = () => ({ status: 200, body: fixture.passed });
    fireEvent.click(screen.getByTestId('ctk-check'));
    await waitFor(() => expect(validations()).toHaveLength(2));
    expect(validations()[1]).toMatchObject({ ref: fixture.ref });
    expect(validations()[1]).not.toHaveProperty('detect');
  });

  it('drops the list when the payload or the strictness changes', async () => {
    await openUnnamed();
    typePayload(fixture.detectPayload);
    fireEvent.click(ask());
    await waitFor(() => expect(rows()).toHaveLength(4));
    fireEvent.click(screen.getByTestId('ctk-profile-strict'));
    expect(screen.queryByTestId('ctk-suggestion')).toBeNull();
    fireEvent.click(ask());
    await waitFor(() => expect(rows()).toHaveLength(4));
    expect(validations()[1]).toMatchObject({ profile: 'strict' });
    typePayload('{}');
    expect(screen.queryByTestId('ctk-suggestion')).toBeNull();
  });

  it('drops an answer to a payload that changed while the schemas were tried', async () => {
    await openUnnamed();
    let answer: (value: Answer) => void = () => undefined;
    answers[VALIDATE] = () => new Promise<Answer>((resolve) => (answer = resolve));
    typePayload(fixture.detectPayload);
    fireEvent.click(ask());
    expect(ask()).toHaveTextContent('Trying the schemas…');
    typePayload('{"id": 1}');
    answer({ status: 200, body: fixture.detected });
    await waitFor(() => expect(ask()).toBeEnabled());
    expect(screen.queryByTestId('ctk-suggestion')).toBeNull();
  });

  it('says a refusal in apiome-rest’s words, and tries again', async () => {
    await openUnnamed();
    const message = 'The payload was not tried against all 1,000 schemas within 25 seconds; nothing is answered.';
    answers[VALIDATE] = () => ({ status: 413, body: { success: false, detail: { code: 'contracts-check-over-time-budget', message } } });
    typePayload(fixture.detectPayload);
    fireEvent.click(ask());
    const banner = await screen.findByTestId('ctk-suggest-error');
    expect(banner).toHaveTextContent(message);
    answers[VALIDATE] = () => ({ status: 200, body: fixture.detected });
    fireEvent.click(within(banner).getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(rows()).toHaveLength(4));
  });

  it('says how many schemas are not listed, and does not offer one the version’s list lacks', async () => {
    await openUnnamed();
    const [first] = fixture.detected.suggestions.schemas;
    answers[VALIDATE] = () => ({
      status: 200,
      body: { ...fixture.detected, suggestions: { tried: 1200, schemas: [{ ...first, name: 'Inner', ref: null }] } },
    });
    typePayload(fixture.detectPayload);
    fireEvent.click(ask());
    expect(await screen.findByTestId('ctk-suggest-more')).toHaveTextContent('The best 1 of 1,200 schemas are listed.');
    expect(screen.getByTestId('ctk-suggestion-use')).toHaveAttribute('title', 'The Schema list of this version does not have it.');
  });
});

describe('A schema: every result', () => {
  it('shows a failed payload: Spec expects beside You sent, the missing properties by name, and marks in the editor', async () => {
    const { container } = await openWithPayload({ ...ON_SCHEMA, profile: 'strict' });
    await pressCheck();
    expect(validations()).toEqual([
      { ref: fixture.ref, instance_text: fixture.payload, media_type: 'application/json', max_findings: expect.any(Number), profile: 'strict', mode: 'provider' },
    ]);

    const result = screen.getByTestId('ctk-result');
    expect(within(result).getByTestId('schema-verdict')).toHaveTextContent('Failed');
    expect(within(result).getByTestId('schema-verdict-line')).toHaveTextContent('schema Order');
    expect(within(result).getByTestId('schema-verdict-line')).toHaveTextContent('strict · provider reading');
    expect(within(result).getByTestId('schema-tiles')).toHaveTextContent('Errors3Warnings0Unchecked0Ignored0');
    expect(within(result).getByTestId('schema-missing')).toHaveTextContent('Required, and missing: id');

    const findings = within(result).getAllByTestId('ctk-finding');
    expect(findings).toHaveLength(3);
    expect(findings[0]).toHaveTextContent('the payload leaves out \'id\' (integer), which the schema requires');
    expect(findings[0]).toHaveTextContent('at /id · spec #/components/schemas/Order/required');
    expect(findings[0]).toHaveTextContent('Spec expects"id": { "type": "integer" }');
    expect(findings[0]).toHaveTextContent('You sentRequired, and missing');
    expect(findings[2]).toHaveTextContent('payload.schema');
    expect(findings[2]).toHaveTextContent('Spec expects"total": { "type": "number", "minimum": 0 }');
    expect(findings[2]).toHaveTextContent('You sent"12.50"');
    expect(within(findings[1]).getByRole('button', { name: /Ignore with a reason/ })).toBeInTheDocument();

    // The findings are marked in the payload editor; one about a missing property, on what holds it.
    const marked = setModelMarkers.mock.calls.filter((call) => call[1] === BENCH_MARKER_OWNER).pop()!;
    expect(marked[2]).toHaveLength(3);
    expect(marked[2][2]).toMatchObject({ startLineNumber: 2, message: expect.stringContaining('(payload.schema)') });
    expect(marked[2][0]).toMatchObject({ startLineNumber: 1, startColumn: 1 });

    // A finding's place is a button that shows it in the editor.
    fireEvent.click(within(findings[2]).getByTestId('ctk-finding-reveal'));
    expect(reveal).toHaveBeenCalledWith(2);

    expect(screen.getByTestId('ctk-schema-status')).toHaveTextContent('The payload failed: 3 errors.');
    expect(pageGateViolations(container)).toEqual([]);
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contracts-check-schema-result', liveMarkup(container.firstElementChild!));
  });

  it('shows a passed payload', async () => {
    answers[VALIDATE] = () => ({ status: 200, body: fixture.passed });
    await openWithPayload();
    await pressCheck();
    expect(screen.getByTestId('schema-verdict')).toHaveTextContent('Passed');
    expect(screen.getByTestId('schema-passed')).toHaveTextContent('The payload fits Order.');
    expect(screen.getByTestId('schema-tiles')).toHaveTextContent('Errors0Warnings0Unchecked0Ignored0');
    expect(screen.queryByTestId('ctk-finding')).toBeNull();
    expect(screen.queryByTestId('schema-missing')).toBeNull();
  });

  it('shows a payload that could not be checked as unchecked, with why', async () => {
    answers[VALIDATE] = () => ({ status: 200, body: fixture.unchecked });
    await openWithPayload();
    fireEvent.change(screen.getByLabelText('Payload editor'), { target: { value: '{ total' } });
    await pressCheck();
    expect(screen.getByTestId('schema-verdict')).toHaveTextContent('Unchecked');
    expect(screen.getByTestId('schema-unchecked-part')).toHaveTextContent('The instance text is not valid JSON');
    expect(screen.getByTestId('schema-tiles')).toHaveTextContent('Unchecked1');
    expect(screen.queryByTestId('ctk-result-error')).toBeNull();
  });

  it('shows a check that could not run as one banner with apiome-rest’s sentence, and tries again', async () => {
    answers[VALIDATE] = () => ({ status: 422, body: { success: false, detail: { message: 'Ignore rule 1 has no reason.' } } });
    await openWithPayload();
    await pressCheck();
    const banner = screen.getByTestId('ctk-result-error');
    expect(banner).toHaveTextContent('The check could not run.');
    expect(banner).toHaveTextContent('Ignore rule 1 has no reason.');
    expect(screen.queryByTestId('test-bench-findings')).toBeNull();
    answers[VALIDATE] = () => ({ status: 200, body: fixture.passed });
    fireEvent.click(within(banner).getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(screen.getByTestId('schema-verdict')).toHaveTextContent('Passed'));
    expect(validations()).toHaveLength(2);
  });

  it('says a network failure as a check that could not run', async () => {
    answers[VALIDATE] = () => Promise.reject(new Error('Failed to fetch'));
    await openWithPayload();
    await pressCheck();
    expect(screen.getByTestId('ctk-result-error')).toHaveTextContent('Failed to fetch');
  });

  it('judges a registry type as it judges a schema of the spec', async () => {
    answers[VALIDATE] = () => ({ status: 200, body: fixture.registry });
    open({ ...AT, against: 'schema', schema: 'registry/std/v0/primitives/email' });
    await ready();
    await waitFor(() => expect(screen.getByTestId('ctk-schema-ref')).toHaveTextContent('registry/'));
    fireEvent.change(screen.getByLabelText('Payload editor'), { target: { value: '"not-an-email"' } });
    await pressCheck();
    expect(validations()[0].ref).toBe('registry/std/v0/primitives/email');
    expect(screen.getByTestId('schema-verdict')).toHaveTextContent('Failed');
    expect(screen.getByTestId('schema-entry-result')).toHaveTextContent('payload.schema');
    expect(screen.queryByTestId('test-bench-status')).toBeNull();
  });

  it('never shows a payload as passed when part of its schema constrained nothing', async () => {
    answers[VALIDATE] = () => ({ status: 200, body: fixture.heldBack });
    await openWithPayload();
    await pressCheck();
    expect(screen.getByTestId('schema-verdict')).toHaveTextContent('Unchecked');
    expect(screen.getByTestId('schema-entry-result')).toHaveTextContent('GraphQL: These source scalar types have no JSON Schema equivalent');
    expect(screen.queryByTestId('schema-passed')).toBeNull();
  });

  it('draws skeleton tiles while the check runs, and forgets the result when the schema changes', async () => {
    let release: (answer: Answer) => void = () => undefined;
    answers[VALIDATE] = () => new Promise<Answer>((resolve) => (release = resolve));
    await openWithPayload();
    fireEvent.click(screen.getByTestId('ctk-check'));
    await screen.findByTestId('ctk-result-checking');
    expect(screen.getByTestId('ctk-check')).toBeDisabled();
    expect(screen.getByTestId('ctk-check')).toHaveTextContent('Checking…');
    release({ status: 200, body: fixture.failed });
    await waitFor(() => expect(screen.getByTestId('schema-verdict')).toHaveTextContent('Failed'));

    fireEvent.change(screen.getByTestId('test-bench-schema-select'), { target: { value: `type:project/payments-api/3.1.0/shop.OrderLine` } });
    expect(screen.queryByTestId('schema-entry-result')).toBeNull();
    expect(screen.getByTestId('ctk-result-empty')).toBeInTheDocument();
  });

  it('checks with the strictness and reading chosen on the page', async () => {
    await openWithPayload();
    fireEvent.click(screen.getByTestId('ctk-profile-lenient'));
    fireEvent.click(screen.getByTestId('ctk-mode-consumer'));
    await pressCheck();
    expect(validations()[0]).toMatchObject({ profile: 'lenient', mode: 'consumer' });
    await waitFor(() =>
      expect(replace).toHaveBeenLastCalledWith(
        '/ade/dashboard/contracts/check?project=payments-api&version=3.1.0&against=schema&schema=shop.Order&profile=lenient&mode=consumer',
      ),
    );
    expect(screen.getByTestId('ctk-cli')).toHaveTextContent('--profile lenient --mode consumer');
  });

  it('loads a generated payload into the editor, labelled synthetic', async () => {
    await openWithPayload();
    fireEvent.click(screen.getByTestId('test-bench-generate'));
    fireEvent.click(await screen.findByTestId('test-bench-load-minimal'));
    expect(screen.getByLabelText('Payload editor')).toHaveValue('{\n  "id": 1\n}');
    expect(screen.getByTestId('test-bench-synthetic-badge')).toBeInTheDocument();
    expect(calls.find((call) => call.url === '/api/schemas/synthesize')?.body).toEqual({ ref: fixture.ref });
  });
});

describe('A schema: what only the Contracts page has', () => {
  it('checks several files one by one, lists each verdict, and shows the one picked', async () => {
    const order = [fixture.passed, fixture.failed, fixture.unchecked];
    answers[VALIDATE] = () => ({ status: 200, body: order[validations().length - 1] });
    await openWithPayload();
    fireEvent.change(screen.getByTestId('ctk-schema-file'), {
      target: { files: [file('order-1.json', '{"id": 1}'), file('order-2.json', fixture.payload), file('order-3.json', '{ id')] },
    });
    await screen.findByTestId('ctk-schema-files');
    expect(screen.getAllByTestId('ctk-schema-file-chip').map((chip) => chip.textContent)).toEqual(['order-1.json', 'order-2.json', 'order-3.json']);
    expect(screen.getByLabelText('Payload editor')).toHaveValue('{"id": 1}');
    // Generating would replace a file: it waits until the files are removed.
    expect(screen.getByTestId('test-bench-generate')).toBeDisabled();
    expect(screen.getByTestId('test-bench-generate')).toHaveAttribute('title', 'Remove the files to generate a payload.');
    expect(screen.getByTestId('ctk-cli')).toHaveTextContent('--payload order-1.json \\ --payload order-2.json \\ --payload order-3.json');

    fireEvent.click(screen.getByTestId('ctk-check'));
    await waitFor(() => expect(validations()).toHaveLength(3));
    await waitFor(() => expect(screen.queryByTestId('ctk-result-checking')).toBeNull());
    expect(validations().map((body) => body.instance_text)).toEqual(['{"id": 1}', fixture.payload, '{ id']);
    expect(screen.getByTestId('ctk-batch-summary')).toHaveTextContent('3 files: 1 passed · 1 failed · 1 unchecked');
    const rows = screen.getAllByTestId('ctk-batch-row');
    expect(rows.map((row) => row.textContent)).toEqual([
      expect.stringContaining('Passed'),
      expect.stringContaining('Failed'),
      expect.stringContaining('Unchecked'),
    ]);

    // It opens on the first file that failed, in the editor and in the result.
    expect(rows[1]).toHaveAttribute('aria-current', 'true');
    expect(screen.getByLabelText('Payload editor')).toHaveValue(fixture.payload);
    expect(screen.getByTestId('schema-verdict')).toHaveTextContent('Failed');

    fireEvent.click(within(rows[0]).getByRole('button'));
    expect(screen.getByLabelText('Payload editor')).toHaveValue('{"id": 1}');
    expect(screen.getByTestId('schema-verdict')).toHaveTextContent('Passed');
    fireEvent.click(screen.getAllByTestId('ctk-schema-file-chip')[2]);
    expect(screen.getByTestId('schema-verdict')).toHaveTextContent('Unchecked');

    // An edited file is no longer the file that was checked.
    fireEvent.change(screen.getByLabelText('Payload editor'), { target: { value: '{"id": 3}' } });
    expect(screen.getAllByTestId('ctk-batch-row')[2]).toHaveTextContent('Not checked');

    fireEvent.click(screen.getByTestId('ctk-schema-files-clear'));
    expect(screen.queryByTestId('ctk-schema-files')).toBeNull();
    expect(screen.queryByTestId('ctk-batch')).toBeNull();
    expect(screen.getByTestId('ctk-result-empty')).toBeInTheDocument();
    expect(screen.getByLabelText('Payload editor')).toHaveValue('{"id": 3}');
  });

  it('refuses more files than one check takes, and a file too large, with the reason', async () => {
    await openWithPayload();
    fireEvent.change(screen.getByTestId('ctk-schema-file'), {
      target: { files: Array.from({ length: 51 }, (_, index) => file(`p${index}.json`, '{}')) },
    });
    expect(await screen.findByTestId('ctk-schema-upload-problem')).toHaveTextContent('A check takes at most 50 files; 51 were chosen.');
    fireEvent.change(screen.getByTestId('ctk-schema-file'), {
      target: { files: [file('big.json', '{}', TEST_BENCH_PAYLOAD_MAX_BYTES + 1)] },
    });
    await waitFor(() => expect(screen.getByTestId('ctk-schema-upload-problem')).toHaveTextContent('big.json is larger than'));
    expect(screen.queryByTestId('ctk-schema-files')).toBeNull();
    expect(screen.getByLabelText('Payload editor')).toHaveValue(fixture.payload);
  });

  it('ignores a finding with a required reason — here, in this schema or everywhere — and checks again', async () => {
    await openWithPayload();
    await pressCheck();
    fireEvent.click(within(screen.getAllByTestId('ctk-finding')[1]).getByRole('button', { name: /Ignore with a reason/ }));
    const dialog = await screen.findByTestId('ctk-ignore-dialog');
    expect(within(dialog).getByLabelText('Rule')).toHaveValue('payload.undeclared');
    const where = within(dialog).getByTestId('ctk-ignore-where');
    expect(within(where).getAllByRole('option').map((option) => option.textContent)).toEqual(['Only at /note', 'Anywhere in the schema Order', 'Everywhere']);
    expect(within(dialog).getByTestId('ctk-ignore-confirm')).toBeDisabled();
    expect(within(dialog).getByTestId('ctk-ignore-why')).toHaveTextContent('A reason is required.');

    fireEvent.change(within(dialog).getByTestId('ctk-ignore-reason'), { target: { value: 'Old clients send it.' } });
    fireEvent.change(where, { target: { value: 'schema' } });
    const withIgnored = JSON.parse(JSON.stringify(fixture.failed));
    withIgnored.report.findings[1].ignored = { reason: 'Old clients send it.', rule: 0 };
    answers[VALIDATE] = () => ({ status: 200, body: withIgnored });
    fireEvent.click(within(dialog).getByTestId('ctk-ignore-confirm'));
    await waitFor(() => expect(validations()).toHaveLength(2));
    expect(validations()[1].ignore).toEqual([{ code: 'payload.undeclared', schema: 'Order', reason: 'Old clients send it.' }]);
    await waitFor(() => expect(screen.getByTestId('schema-tiles')).toHaveTextContent('Errors2Warnings0Unchecked0Ignored1'));
    expect(screen.getAllByTestId('ctk-finding')[1]).toHaveTextContent('Ignored for this check: Old clients send it.');
    expect(screen.getByTestId('ctk-cli')).toHaveTextContent("--ignore 'payload.undeclared:Old clients send it.'");
    // An ignored finding leaves no mark in the editor.
    expect(setModelMarkers.mock.calls.filter((call) => call[1] === BENCH_MARKER_OWNER).pop()![2]).toHaveLength(2);

    answers[VALIDATE] = () => ({ status: 200, body: fixture.failed });
    fireEvent.click(screen.getByRole('button', { name: 'Stop ignoring' }));
    await waitFor(() => expect(validations()).toHaveLength(3));
    expect(validations()[2]).not.toHaveProperty('ignore');
  });
});

describe('both hosts: the Contracts page and the Test bench tab', () => {
  const bench = () =>
    render(
      <SchemaTestBench
        surface="project"
        artifact="payments-api"
        artifactName="Payments API"
        versionOptions={[{ value: '3.1.0', label: '3.1.0' }]}
        tenantId="tenant-1"
        active
      />,
    );

  /** Pick `Order` in the bench, type the payload and validate. */
  async function validateInBench() {
    await schemasListed();
    fireEvent.change(screen.getByTestId('test-bench-schema-select'), { target: { value: `op:${fixture.ref}:POST /orders:request:` } });
    fireEvent.change(screen.getByLabelText('Payload editor'), { target: { value: fixture.payload } });
    fireEvent.click(screen.getByTestId('test-bench-validate'));
    await screen.findByTestId('schema-entry-result');
  }

  it('gives the same payload the same result in the tab and on the page', async () => {
    const page = await openWithPayload();
    await pressCheck();
    const onPage = { sent: validations()[0], result: screen.getByTestId('schema-entry-result').textContent };
    page.unmount();
    calls = [];

    bench();
    await validateInBench();
    expect(validations()[0]).toEqual(onPage.sent);
    // The same result, but for what only the page offers.
    expect(screen.getByTestId('schema-entry-result').textContent).toBe(onPage.result?.replace(/Ignore with a reason/g, ''));
  });

  it('gives the Test bench Strictness and Provider / Consumer, Spec expects beside You sent, and no ignoring', async () => {
    const { container } = bench();
    await schemasListed();
    expect(screen.getByTestId('test-bench-profile-balanced')).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('test-bench-mode-provider')).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('test-bench-validate')).toBeDisabled();
    expect(screen.getByTestId('test-bench-validate')).toHaveAttribute('title', 'Select a schema first.');
    fireEvent.click(screen.getByTestId('test-bench-profile-strict'));
    fireEvent.click(screen.getByTestId('test-bench-mode-consumer'));
    await validateInBench();
    expect(validations()[0]).toMatchObject({ ref: fixture.ref, profile: 'strict', mode: 'consumer' });
    expect(validations()[0]).not.toHaveProperty('ignore');

    expect(screen.getByTestId('schema-verdict')).toHaveTextContent('Failed');
    expect(screen.getByTestId('schema-missing')).toHaveTextContent('Required, and missing: id');
    const findings = screen.getAllByTestId('ctk-finding');
    expect(findings[2]).toHaveTextContent('Spec expects"total": { "type": "number", "minimum": 0 }');
    expect(findings[2]).toHaveTextContent('You sent"12.50"');
    expect(screen.queryByRole('button', { name: /Ignore with a reason/ })).toBeNull();
    // The plain validation rows give way to the judged result.
    expect(screen.queryByTestId('test-bench-status')).toBeNull();
    expect(screen.queryByTestId('test-bench-finding-0')).toBeNull();
    fireEvent.click(within(findings[2]).getByTestId('ctk-finding-reveal'));
    expect(reveal).toHaveBeenCalledWith(2);
    expect(screen.getByTestId('test-bench-status-live')).toHaveTextContent('The payload failed: 3 errors.');
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
  });

  it('shows every result state in the Test bench', async () => {
    answers[VALIDATE] = () => ({ status: 200, body: fixture.passed });
    bench();
    await validateInBench();
    expect(screen.getByTestId('schema-passed')).toHaveTextContent('The payload fits Order.');

    answers[VALIDATE] = () => ({ status: 200, body: fixture.unchecked });
    fireEvent.click(screen.getByTestId('test-bench-validate'));
    await waitFor(() => expect(screen.getByTestId('schema-verdict')).toHaveTextContent('Unchecked'));

    answers[VALIDATE] = () => ({ status: 200, body: fixture.registry });
    fireEvent.click(screen.getByTestId('test-bench-validate'));
    await waitFor(() => expect(screen.getByTestId('schema-verdict')).toHaveTextContent('Failed'));

    answers[VALIDATE] = () => ({ status: 200, body: fixture.heldBack });
    fireEvent.click(screen.getByTestId('test-bench-validate'));
    await waitFor(() => expect(screen.getByTestId('schema-verdict')).toHaveTextContent('Unchecked'));

    answers[VALIDATE] = () => ({ status: 404, body: { success: false, detail: { message: 'No such schema.' } } });
    fireEvent.click(screen.getByTestId('test-bench-validate'));
    await waitFor(() => expect(screen.getByTestId('test-bench-status')).toHaveTextContent('No such schema.'));
  });
});
