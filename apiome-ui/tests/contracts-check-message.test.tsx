/**
 * Event messages on **Check a payload** — SCT-8.1 (#7418).
 *
 * A message (a channel or topic, maybe a key and headers, a payload) is pasted or uploaded the way
 * people write it, read into `protocol: message` exchanges exactly as apiome-rest's `message` source
 * reads it, and checked against the version's AsyncAPI channels. The result names the message, not
 * an operation; a message that lands on no single message of the version is *Unchecked*.
 *
 * `fixtures/contracts-check-message.json` is the engine's own output for the messages it holds
 * (`messages` as written, `exchanges` as apiome-rest reads them, `reports` as it answers).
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

/** Monaco as a textarea that still takes markers, so the marks a finding leaves can be read. */
jest.mock('@monaco-editor/react', () => {
  const React = jest.requireActual<typeof import('react')>('react');
  const setModelMarkers = jest.fn();
  function MockMonaco(props: {
    value?: string;
    language?: string;
    options?: { ariaLabel?: string };
    onChange?: (value: string | undefined) => void;
    onMount?: (editor: unknown, monaco: unknown) => void;
  }) {
    const label = props.options?.ariaLabel ?? 'Editor';
    React.useEffect(() => {
      props.onMount?.({ getModel: () => ({ label }) }, { editor: { setModelMarkers } });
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
  return { __esModule: true, default: MockMonaco, __setModelMarkers: setModelMarkers };
});


import base from './fixtures/contracts-check.json';
import fixture from './fixtures/contracts-check-message.json';

const loadRevisionDocument = jest.fn();
jest.mock('@/app/utils/revision-document', () => ({
  loadRevisionDocument: (...args: unknown[]) => loadRevisionDocument(...args),
}));

import ContractsCheckClient from '../src/app/components/ade/contractsCheck/ContractsCheckClient';
import { checkCommandSurfaces, commandFile, defaultCaseName, readCheckQuery, readReport } from '../lib/contracts-check';
import { groupFindings, resolutionText, sideOf } from '../lib/contracts-check-report';
import { exchangesOf, isMessageExchange, messagesOf, readPaste, readUpload, withOperation } from '../lib/contracts-check-payload';
import { caseOperation, exchangeForm, type ContractCase } from '../lib/contracts-detail';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const EDITOR = { is_admin: false, permissions: ['contracts:view', 'contracts:create', 'contracts:edit'] };
const CHECK = '/api/contracts/check';
const AT = { project: 'payments-api', version: '3.1.0', source: 'paste' };

type Answer = { status: number; body: unknown };
let answers: Record<string, () => Answer>;
let calls: { url: string; method: string; body: unknown }[];

beforeEach(() => {
  replace.mockReset();
  loadRevisionDocument.mockReset();
  loadRevisionDocument.mockResolvedValue({ text: JSON.stringify(base.document), sha256: 'x', notModified: false });
  calls = [];
  answers = {
    '/api/projects': () => ({ status: 200, body: { success: true, projects: base.projects } }),
    '/api/versions?': () => ({ status: 200, body: { success: true, versions: base.versions } }),
    '/api/contracts?': () => ({ status: 200, body: base.contracts }),
    '/api/contracts/mobile-checkout/cases': () => ({ status: 200, body: { success: true } }),
    '/api/access/permissions/me': () => ({ status: 200, body: { success: true, data: EDITOR } }),
    [CHECK]: () => ({ status: 200, body: fixture.reports.failed }),
  };
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, method: init?.method ?? 'GET', body: typeof init?.body === 'string' ? JSON.parse(init.body) : undefined });
    const key = Object.keys(answers)
      .sort((a, b) => b.length - a.length)
      .find((candidate) => url.startsWith(candidate));
    const { status, body } = key ? answers[key]() : { status: 404, body: { success: false, error: 'not found' } };
    return { ok: status < 400, status, json: async () => body } as Response;
  }) as unknown as typeof fetch;
});

const checks = () => calls.filter((call) => call.url === CHECK).map((call) => call.body as Record<string, unknown>);
const open = () => render(<ContractsCheckClient query={readCheckQuery(AT)} />);

/** Paste text on the Paste tab once the page has loaded. */
async function paste(text: string) {
  await waitFor(() => expect(screen.getByTestId('ctk-operation-hint')).toHaveTextContent('3 operations'));
  fireEvent.change(screen.getByTestId('ctk-paste-box'), { target: { value: text } });
}

/** Press Check and wait for a result. */
async function pressCheck() {
  fireEvent.click(screen.getByTestId('ctk-check'));
  await waitFor(() => expect(screen.queryByTestId('ctk-result-checking')).toBeNull());
}

describe('reading event messages', () => {
  it.each(Object.keys(fixture.messages) as (keyof typeof fixture.messages)[])('reads “%s” the way apiome-rest does', (name) => {
    expect(messagesOf(fixture.messages[name])).toEqual(fixture.exchanges[name]);
    expect(messagesOf({ messages: fixture.messages[name] })).toEqual(fixture.exchanges[name]);
  });

  it('reads one message, a text or a binary payload, and header pairs as they are', () => {
    expect(messagesOf({ topic: 'orders', contentType: 'text/plain', payload: 'hello' })).toEqual([
      { protocol: 'message', expect: 'valid', message: { channel: 'orders', headers: [], payload: { contentType: 'text/plain', text: 'hello' } } },
    ]);
    expect(messagesOf({ messageId: 'OrderShipped', expect: 'invalid', payloadBase64: 'AAE=', headers: [{ name: 'a', value: 'b' }] })).toEqual([
      { protocol: 'message', expect: 'invalid', message: { messageId: 'OrderShipped', headers: [{ name: 'a', value: 'b' }], payload: { base64: 'AAE=' } } },
    ]);
    expect(messagesOf({ channel: 'c', contentType: 'application/json', payload: '{"id": 1}' })).toEqual([
      { protocol: 'message', expect: 'valid', message: { channel: 'c', headers: [], payload: { contentType: 'application/json', json: { id: 1 } } } },
    ]);
    expect(messagesOf({ channel: 'c', headers: { n: 2, ok: true } })).toEqual([
      { protocol: 'message', expect: 'valid', message: { channel: 'c', headers: [{ name: 'n', value: '2' }, { name: 'ok', value: 'true' }] } },
    ]);
  });

  it('tells messages from exchanges, and says what is wrong with a message', () => {
    expect(messagesOf({ request: { method: 'GET', url: 'https://a' } })).toBeNull();
    expect(messagesOf({ protocol: 'message', message: { channel: 'c' } })).toBeNull();
    expect(messagesOf([])).toBeNull();
    expect(messagesOf({ amount: 1 })).toBeNull();
    expect(messagesOf({ channel: 'c', partition: 3 })).toBe('This message cannot be read: unknown field “partition”.');
    expect(messagesOf([{ channel: 'c' }, { channel: 'c', topic: 't' }])).toBe('Message 2: give “channel” or “topic”, not both: they name the same thing.');
    expect(messagesOf({ channel: 'c', payload: 1, payloadBase64: 'AA==' })).toContain('not both');
    expect(messagesOf({ channel: 'c', contentType: 'text/plain' })).toContain('the message has none');
    expect(messagesOf({ channel: 'c', headers: { a: [1] } })).toContain('the header “a” must be a string, a number or a boolean');
    expect(messagesOf({ channel: 'c', headers: 'a=b' })).toContain('a map of header names');
    expect(messagesOf({ channel: 7 })).toContain('“channel” must be text');
  });

  it('reads pasted messages, canonical message exchanges and uploads', () => {
    const pasted = readPaste(JSON.stringify(fixture.messages.failed));
    expect(pasted).toMatchObject({ source: 'message', problem: null, note: '1 message, checked against the version’s AsyncAPI channels.' });
    expect(pasted.exchanges).toEqual(fixture.exchanges.failed);
    expect(readPaste('{"channel": "c", "partition": 3}')).toMatchObject({ source: 'message', exchanges: null, problem: expect.stringContaining('partition') });
    expect(readPaste('{"amount": 1}').problem).toContain('for an event message, a “channel”');

    // Exchange JSON that holds a message stays exchange JSON.
    const canonical = { format: 'apiome.contract.exchange/v1', exchanges: fixture.exchanges.passed };
    expect(readPaste(JSON.stringify(canonical))).toMatchObject({ source: 'json', problem: null, note: '1 exchange.' });
    expect(exchangesOf(canonical)).toEqual(fixture.exchanges.passed);
    expect(isMessageExchange(fixture.exchanges.passed[0])).toBe(true);

    const { upload, problem } = readUpload([
      { name: 'messages.json', text: JSON.stringify({ messages: [...fixture.messages.failed, ...fixture.messages.noChannel] }) },
      { name: 'exchange.json', text: '{"request": {"method": "GET", "url": "https://a/x"}}' },
    ]);
    expect(problem).toBeNull();
    expect(upload!.entries).toEqual([
      { index: 0, method: 'MESSAGE', target: 'orders.eu.created', status: null },
      { index: 1, method: 'MESSAGE', target: 'payments.refunded', status: null },
      { index: 2, method: 'GET', target: 'https://a/x', status: null },
    ]);
    expect(readUpload([{ name: 'bad.json', text: '{"channel": "c", "partition": 3}' }]).problem).toBe(
      'bad.json: This message cannot be read: unknown field “partition”.',
    );
  });

  it('leaves the picked operation off a message', () => {
    const message = fixture.exchanges.passed[0];
    expect(withOperation([message, { request: {} }], { operationId: 'getPayment' })).toEqual([message, { request: {}, operation: { operationId: 'getPayment' } }]);
  });

  it('names the command for a file of messages', () => {
    expect(commandFile('message', null)).toBe('messages.json');
    const [apiome, curl] = checkCommandSurfaces({
      project: 'orders-events',
      version: '1.0.0',
      operation: '',
      profile: 'balanced',
      mode: 'provider',
      ignore: [],
      file: 'messages.json',
      from: 'message',
    });
    expect(apiome.text).toContain('apiome contract check messages.json');
    expect(apiome.text).toContain('--from message');
    expect(JSON.stringify(curl)).toContain('\\"source\\":\\"message\\"');
  });
});

describe('reading a message report', () => {
  const failed = readReport(fixture.reports.failed)!.entries[0];

  it('reads a message entry and groups its findings under the message', () => {
    expect(failed).toMatchObject({ message: true, method: 'MESSAGE', target: 'orders.eu.created', verdict: 'failed' });
    expect(failed.resolution.operation).toEqual({ method: 'MESSAGE', path: 'orders.{region}.created', operationId: 'OrderCreated' });
    expect(resolutionText(failed.resolution)).toBe('matched by its channel, correlation id or payload');
    expect(resolutionText({ ...failed.resolution, source: 'hint' })).toBe('the message it names');
    expect(groupFindings(failed.findings).map((group) => [group.side, group.title, group.findings.length])).toEqual([
      ['message', 'Message · headers', 3],
      ['message', 'Message · payload', 2],
    ]);
    expect(sideOf('/message/key')).toBe('message');
    expect(sideOf('/messages')).toBe('request');
    expect(defaultCaseName(failed)).toBe('Order created');
    expect(readReport(base.failed)!.entries[0].message).toBe(false);
  });

  it('reads an unresolved message with the messages it could be', () => {
    const ambiguous = readReport(fixture.reports.ambiguous)!.entries[0];
    expect(ambiguous).toMatchObject({ message: true, verdict: 'unchecked' });
    expect(ambiguous.resolution.outcome).toBe('ambiguous');
    expect(ambiguous.resolution.candidates.map((candidate) => candidate.operationId)).toEqual(['OrderPaid', 'OrderRefunded']);
    expect(readReport(fixture.reports.noChannel)!.entries[0].resolution).toMatchObject({ outcome: 'no-channel', operation: null });
  });
});

describe('a message case of a saved contract', () => {
  const stored = { id: 'c1', name: 'Order created', exchange: fixture.exchanges.passed[0] } as unknown as ContractCase;

  it('shows its channel and message on the case row, and opens read-only in the editor', () => {
    expect(caseOperation(stored, null)).toEqual({ method: 'MESSAGE', path: 'orders.eu.created', operationId: null });
    expect(caseOperation(stored, { method: 'MESSAGE', path: 'orders.{region}.created', operationId: 'OrderCreated' })).toEqual({
      method: 'MESSAGE',
      path: 'orders.{region}.created',
      operationId: 'OrderCreated',
    });
    // The Request and response form cannot hold a message: the editor shows it read-only.
    expect(exchangeForm(fixture.exchanges.passed[0])).toBeNull();
  });
});

describe('Check a payload: event messages', () => {
  it('detects pasted messages, checks them as message exchanges and shows the result as a message', async () => {
    const { container } = open();
    const text = JSON.stringify(fixture.messages.failed, null, 2);
    await paste(text);
    expect(screen.getByTestId('ctk-paste-note')).toHaveTextContent('Detected: event messages');
    expect(screen.getByTestId('ctk-paste-note')).toHaveTextContent('1 message, checked against the version’s AsyncAPI channels.');
    expect(screen.getByTestId('ctk-cli')).toHaveTextContent('apiome contract check messages.json');
    expect(screen.getByTestId('ctk-cli')).toHaveTextContent('--from message');

    await pressCheck();
    expect(checks()).toEqual([
      {
        spec: 'project/payments-api/3.1.0',
        exchanges: { format: 'apiome.contract.exchange/v1', exchanges: fixture.exchanges.failed },
        profile: 'balanced',
        mode: 'provider',
      },
    ]);

    expect(screen.getByTestId('ctk-verdict')).toHaveTextContent('Failed');
    const resolved = screen.getByTestId('ctk-resolved');
    expect(resolved).toHaveTextContent('MESSAGE');
    expect(resolved).toHaveTextContent('orders.{region}.created');
    expect(resolved).toHaveTextContent('OrderCreated · matched by its channel, correlation id or payload');
    expect(screen.getByRole('region', { name: 'Message · headers' })).toBeInTheDocument();
    const payload = screen.getByRole('region', { name: 'Message · payload' });
    expect(within(payload).getAllByTestId('ctk-finding')).toHaveLength(2);
    expect(payload).toHaveTextContent('message.payload.schema');
    expect(payload).toHaveTextContent('at /message/payload/json/orderId');
    // The spec side comes from the finding, never from the version's OpenAPI document.
    expect(within(payload).getAllByText('Spec expects')).toHaveLength(2);
    expect(payload).toHaveTextContent('"integer"');
    // The docs screenshot `contracts-check-message` is drawn from this markup.
    writeA11yFixture('contracts-check-message', liveMarkup(container.firstElementChild!));
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
  });

  it('says a passed message fits its message, and keeps a picked operation off it', async () => {
    answers[CHECK] = () => ({ status: 200, body: fixture.reports.passed });
    open();
    await paste(JSON.stringify(fixture.messages.passed));
    // An operation picked under Against is for HTTP exchanges: not put on the message, nor in the command.
    fireEvent.change(screen.getByTestId('ctk-operation'), { target: { value: 'getPayment' } });
    expect(screen.getByTestId('ctk-cli')).not.toHaveTextContent('--operation');
    await pressCheck();
    expect((checks()[0].exchanges as { exchanges: unknown[] }).exchanges).toEqual(fixture.exchanges.passed);
    expect(screen.getByTestId('ctk-verdict')).toHaveTextContent('Passed');
    expect(screen.getByTestId('ctk-passed')).toHaveTextContent('Every part of the message fits OrderCreated.');
  });

  it('shows an unresolved message as unchecked, with why and what it could be — and no operation to pick', async () => {
    answers[CHECK] = () => ({ status: 200, body: fixture.reports.ambiguous });
    open();
    await paste(JSON.stringify(fixture.messages.ambiguous));
    await pressCheck();
    expect(screen.getByTestId('ctk-verdict')).toHaveTextContent('Unchecked');
    const unresolved = screen.getByTestId('ctk-unresolved');
    expect(unresolved).toHaveTextContent('No message was checked: 2 messages could be this one');
    expect(unresolved).not.toHaveTextContent('..');
    expect(screen.getByTestId('ctk-message-candidates')).toHaveTextContent('It could be OrderPaid, OrderRefunded. Add “messageId” to the message to name one.');
    expect(within(unresolved).queryByRole('button')).toBeNull();
    expect(unresolved).not.toHaveTextContent('Pick the operation');
  });

  it('says a message on a channel the version does not have was not checked', async () => {
    answers[CHECK] = () => ({ status: 200, body: fixture.reports.noChannel });
    open();
    await paste(JSON.stringify(fixture.messages.noChannel));
    await pressCheck();
    expect(screen.getByTestId('ctk-verdict')).toHaveTextContent('Unchecked');
    expect(screen.getByTestId('ctk-unresolved')).toHaveTextContent("No message was checked: No channel of the spec has the id or an address matching 'payments.refunded'.");
  });

  it('refuses a message it cannot read, with the reason', async () => {
    open();
    await paste('{"channel": "orders", "partition": 3}');
    expect(screen.getByTestId('ctk-check')).toBeDisabled();
    expect(screen.getByTestId('ctk-why')).toHaveTextContent('This message cannot be read: unknown field “partition”.');
  });

  it('saves a checked message as a contract case', async () => {
    answers[CHECK] = () => ({ status: 200, body: fixture.reports.passed });
    open();
    await paste(JSON.stringify(fixture.messages.passed));
    await pressCheck();
    await waitFor(() => expect(screen.getByTestId('ctk-save')).toBeEnabled());
    fireEvent.click(screen.getByTestId('ctk-save'));
    const dialog = await screen.findByTestId('ctk-save-dialog');
    await waitFor(() => expect(within(dialog).getByTestId('ctk-save-contract')).toHaveValue('mobile-checkout'));
    expect(within(dialog).getByTestId('ctk-save-name')).toHaveValue('Order created');
    fireEvent.click(within(dialog).getByTestId('ctk-save-confirm'));
    await screen.findByTestId('ctk-saved');
    const write = calls.find((call) => call.url === '/api/contracts/mobile-checkout/cases')!;
    expect(write.body).toEqual({
      cases: [{ ...fixture.exchanges.passed[0], name: 'Order created', expect: 'valid' }],
      message: 'Saved from Check a payload',
    });
  });
});
