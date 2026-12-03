/**
 * Add cases from what you already have — SCT-3.6 (#7390).
 *
 * Pins: the model (the query of a review, the summary's wording, which candidates start ticked, the
 * Try-it call as exchange JSON); the BFF's checks (the query and the save body, the save's order
 * and `If-Match`); and the dialog — **Find cases** asks for a review and saves nothing, the review
 * lists every candidate with its operation, verdict and first finding and says what was skipped,
 * **Add cases** sends only the ticked ones with the review's revision hash, REST's refusal stays on
 * screen, and a capture read with field usage offers the consumer reading. Plus axe.
 *
 * The reviews are apiome-rest's own goldens (`apiome-rest/tests/golden/contract_seed/`), so the
 * dialog is tested against what REST answers.
 *
 * The docs screenshot fixtures (`contract-from-source`, `contract-from-suite`) are written when `CONTRACT_FROM_SOURCE_FIXTURE_DUMP=1`:
 *
 *     CONTRACT_FROM_SOURCE_FIXTURE_DUMP=1 npx jest tests/contracts-from-source.test.tsx
 */

import fs from 'fs';
import path from 'path';
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import 'jest-axe/extend-expect';

import { ContractFromSourceDialog } from '../src/app/components/ade/contracts/ContractFromSourceDialog';
import {
  SEED_SOURCES,
  candidateName,
  candidateNotes,
  candidateProblem,
  candidateSchema,
  counted,
  defaultSelection,
  filterValues,
  listSchemas,
  listSuites,
  requestBlocker,
  reviewHeadline,
  reviewQuery,
  saveBlocker,
  statusFilterProblem,
  tryItExchange,
  type SeedReview,
} from '../lib/contracts-from-source';
import {
  contractPath,
  isContractSlug,
  pickSaveRequest,
  pickSeedQuery,
  refusal,
  saveCases,
  type RestCall,
} from '../lib/contracts-proxy';
import { captureSessionChoices, captureSessionsPath } from '../lib/mock-capture-sessions';

const AXE_OPTIONS = {
  rules: { 'color-contrast': { enabled: false }, region: { enabled: false } },
} as const;

const GOLDEN = path.join(__dirname, '..', '..', 'apiome-rest', 'tests', 'golden', 'contract_seed');
const HASH = 'a'.repeat(64);

/** A review as REST answers it: the golden plus the fields the route adds. */
function golden(source: string): SeedReview {
  const review = JSON.parse(fs.readFileSync(path.join(GOLDEN, `${source}.review.json`), 'utf8')) as SeedReview;
  return {
    ...review,
    reference: 'project/petstore/latest-published',
    version: { revision_id: 'r1', version_label: '1.0.0' },
    revision_hash: HASH,
  };
}

const HAR = golden('har');
const EXAMPLES = golden('examples');
const CAPTURE = golden('capture');
const SUITE = golden('suite');
const SUITE_ID = '00000000-0000-4000-8000-00000000f001';
const SESSION = '00000000-0000-4000-8000-00000000c001';

// ---------------------------------------------------------------------------------------
// The model
// ---------------------------------------------------------------------------------------

describe('the model', () => {
  it('offers the five sources', () => {
    expect(SEED_SOURCES.map((option) => option.id)).toEqual(['examples', 'har', 'capture', 'suite', 'tryit']);
  });

  it('splits typed filters and refuses a status that is not one', () => {
    expect(filterValues(' GET, post  GET')).toEqual(['GET', 'post']);
    expect(filterValues(undefined)).toEqual([]);
    expect(statusFilterProblem('2xx, 404')).toBeNull();
    expect(statusFilterProblem('ok')).toContain('"ok" is not a status');
  });

  it('builds the query of a review', () => {
    expect(reviewQuery({ source: 'examples', urls: 'ignored' }).toString()).toBe('source=examples');
    expect(reviewQuery({ source: 'har', urls: '*/v1/*', methods: 'get post', statuses: '2XX' }).toString()).toBe(
      'source=har&url=*%2Fv1%2F*&method=GET&method=POST&status=2xx',
    );
    expect(reviewQuery({ source: 'capture', session: SESSION }).toString()).toBe(`source=capture&session=${SESSION}`);
    expect(reviewQuery({ source: 'suite', suite: SUITE_ID, schema: ' Order ' }).toString()).toBe(`source=suite&suite=${SUITE_ID}&schema=Order`);
    expect(reviewQuery({ source: 'suite', suite: SUITE_ID, schema: '' }).toString()).toBe(`source=suite&suite=${SUITE_ID}`);
  });

  it('says what a request still needs', () => {
    expect(requestBlocker({ source: 'examples' })).toBeNull();
    expect(requestBlocker({ source: 'har' })).toBe('Choose a HAR file');
    expect(requestBlocker({ source: 'har', body: '{}', statuses: 'nope' })).toContain('not a status');
    expect(requestBlocker({ source: 'capture' })).toBe('Choose a capture session');
    expect(requestBlocker({ source: 'suite' })).toBe('Choose a suite');
    expect(requestBlocker({ source: 'suite', suite: SUITE_ID })).toBeNull();
    expect(requestBlocker({ source: 'tryit' })).toBe('There is no call to read');
    expect(requestBlocker({ source: 'tryit', body: '{}' })).toBeNull();
  });

  it('words the summary', () => {
    expect(counted(1, 'case')).toBe('1 case');
    expect(counted(4812, 'HAR entry', 'HAR entries')).toBe('4,812 HAR entries');
    expect(reviewHeadline(HAR)).toBe('5 candidate cases from 10 HAR entries · 4 passed, 1 failed');
    expect(reviewHeadline(SUITE)).toBe('5 candidate cases from 6 payloads · 3 passed, 1 failed, 1 unchecked');
    expect(reviewHeadline(golden('tryit'))).toBe('1 candidate case from 1 call · 1 passed');
  });

  it('ticks the candidates that pass and are not in the contract yet', () => {
    expect(defaultSelection(HAR)).toEqual([0, 1, 2, 3]);
    const held = { ...HAR, candidates: HAR.candidates.map((c) => (c.index === 0 ? { ...c, in_contract: true } : c)) };
    expect(defaultSelection(held)).toEqual([1, 2, 3]);
  });

  it('explains a candidate that did not pass, and what was done to one', () => {
    expect(candidateProblem(HAR.candidates[0])).toBeNull();
    expect(candidateProblem(HAR.candidates[4])).toContain('none of the credentials');
    expect(candidateNotes(HAR.candidates[0])).toEqual(['2 calls', '1 value redacted']);
    expect(candidateNotes(CAPTURE.candidates[1])).toContain('3 fields not read, removed');
    // A placeholder credential is not worth a note; a part built from the schema is.
    expect(candidateNotes(EXAMPLES.candidates[0]).join(' ')).not.toContain('built from the schema');
    const built = { ...EXAMPLES.candidates[0], origin: { kind: 'example', synthesized: ['path parameter `id`'] } };
    expect(candidateNotes(built)).toContain('built from the schema: path parameter `id`');
    expect(candidateNotes({ ...HAR.candidates[1], in_contract: true })).toContain('already in this contract');
  });

  it('reads a schema case’s name, schema and expectation from its payload', () => {
    expect(SUITE.candidates.map(candidateName)).toEqual(['A cat', 'A pet without a name', 'A negative age', 'A pet that should fit', 'Cut off']);
    expect(SUITE.candidates.map(candidateSchema)).toEqual(['Pet', 'Pet', 'Pet', 'Pet', 'Pet']);
    expect(candidateSchema(HAR.candidates[0])).toBeNull();
    expect(candidateNotes(SUITE.candidates[2])).toEqual(['must be rejected', 'generated']);
    expect(candidateNotes(SUITE.candidates[0])).toEqual([]);
    expect(candidateProblem(SUITE.candidates[4])).toContain('not JSON');
  });

  it('lists the suites with the contract’s project first, and the schemas to suggest', async () => {
    const calls = mockFetch({
      '/api/schemas/suites': { body: SUITES },
      '/api/schemas/targets': { body: { success: true, component_schemas: [{ name: 'Order', pointer: '/x' }, { name: 'Pet', pointer: '/y' }] } },
    });
    expect((await listSuites('petstore')).map((option) => option.label)).toEqual([
      'Pets · project/petstore/Pet · 6 payloads',
      'Billing · catalog/billing · 1 payload',
      'Store two · project/petstore-two · 2 payloads',
    ]);
    expect(await listSchemas('petstore', '1.0.0')).toEqual(['Order', 'Pet']);
    expect(calls[1].url).toBe('/api/schemas/targets?ref=project%2Fpetstore%2F1.0.0');
    mockFetch({ '/api/schemas': { status: 403, body: { success: false, error: 'Permission denied: types:view' } } });
    await expect(listSuites('petstore')).rejects.toThrow('types:view');
    expect(await listSchemas('petstore', '1.0.0')).toEqual([]);
  });

  it('blocks a save with nothing ticked', () => {
    expect(saveBlocker(0, false)).toBe('Tick at least one case');
    expect(saveBlocker(2, true)).toBe('Wait for the request to finish');
    expect(saveBlocker(2, false)).toBeUndefined();
  });

  it('writes a Try-it call as one exchange', () => {
    const exchange = JSON.parse(
      tryItExchange({
        name: 'Get pet 7',
        method: 'get',
        url: 'https://api.example.com/v1/pets/7',
        requestHeaders: { Accept: 'application/json' },
        status: 200,
        responseHeaders: { 'Content-Type': 'application/json' },
        responseBody: '{"id":7}',
      }),
    );
    expect(exchange).toEqual({
      name: 'Get pet 7',
      request: {
        method: 'GET',
        url: 'https://api.example.com/v1/pets/7',
        headers: [{ name: 'Accept', value: 'application/json' }],
      },
      response: {
        status: 200,
        headers: [{ name: 'Content-Type', value: 'application/json' }],
        body: { contentType: 'application/json', json: { id: 7 } },
      },
    });
    const text = JSON.parse(
      tryItExchange({
        method: 'POST',
        url: 'https://x.test/a',
        requestHeaders: { 'content-type': 'application/json' },
        requestBody: '{not json',
        status: 204,
      }),
    );
    expect(text.request.body).toEqual({ contentType: 'application/json', text: '{not json' });
    expect(text.response.body).toBeUndefined();
  });
});

// ---------------------------------------------------------------------------------------
// The BFF
// ---------------------------------------------------------------------------------------

describe('the BFF', () => {
  it('accepts a contract handle and nothing else in the path', () => {
    expect(isContractSlug('checkout-flow')).toBe(true);
    expect(isContractSlug('../settings')).toBe(false);
    expect(isContractSlug('Checkout')).toBe(false);
    expect(contractPath('checkout', '/cases')).toBe('contracts/checkout/cases');
  });

  it('reads the query of a review and names what it refuses', () => {
    const pick = (query: string) => pickSeedQuery(new URLSearchParams(query));
    expect(pick('source=examples')).toEqual({ ok: true, query: 'source=examples' });
    expect(pick('source=har&url=*api*&method=GET&status=2xx')).toEqual({
      ok: true,
      query: 'source=har&url=*api*&method=GET&status=2xx',
    });
    expect(pick(`source=capture&session=${SESSION}`)).toEqual({ ok: true, query: `source=capture&session=${SESSION}` });
    expect(pick('source=postman')).toMatchObject({ ok: false });
    expect(pick('source=examples&commit=true')).toEqual({ ok: false, error: 'commit is not a parameter of this request.' });
    expect(pick('source=examples&url=x')).toEqual({ ok: false, error: 'url filters a HAR file only.' });
    expect(pick('source=capture')).toEqual({ ok: false, error: 'source=capture needs a session.' });
    expect(pick('source=capture&session=nope')).toMatchObject({ ok: false });
    expect(pick(`source=har&session=${SESSION}`)).toMatchObject({ ok: false });
    expect(pick(`source=suite&suite=${SUITE_ID}&schema=Order`)).toEqual({ ok: true, query: `source=suite&suite=${SUITE_ID}&schema=Order` });
    expect(pick('source=suite')).toEqual({ ok: false, error: 'source=suite needs a suite id.' });
    expect(pick(`source=suite&suite=${SUITE_ID}&schema=`)).toEqual({ ok: false, error: 'schema is empty or too long.' });
    expect(pick('source=examples&schema=Order')).toMatchObject({ ok: false });
  });

  it('reads the save body and names what it refuses', () => {
    const cases = [{ name: 'a', request: { method: 'GET', path: '/a' } }];
    expect(pickSaveRequest({ cases, message: ' From a HAR ', ifMatch: HASH, mode: 'consumer' })).toEqual({
      ok: true,
      request: { cases, message: 'From a HAR', ifMatch: HASH, consumerReading: true },
    });
    expect(pickSaveRequest({ cases })).toEqual({
      ok: true,
      request: { cases, message: null, ifMatch: null, consumerReading: false },
    });
    expect(pickSaveRequest({ cases: [] })).toEqual({ ok: false, error: 'Send at least one case.' });
    expect(pickSaveRequest({ cases, position: 0 })).toEqual({ ok: false, error: 'position is not a field of this request.' });
    expect(pickSaveRequest({ cases, ifMatch: 'latest' })).toMatchObject({ ok: false });
    expect(pickSaveRequest({ cases, mode: 'provider' })).toMatchObject({ ok: false });
    expect(pickSaveRequest({ cases: ['x'] })).toMatchObject({ ok: false });
    expect(pickSaveRequest(null)).toMatchObject({ ok: false });
  });

  it('saves the cases under If-Match, after the reading when asked', async () => {
    const calls: unknown[][] = [];
    const call: RestCall = async (...args) => {
      calls.push(args);
      return { status: args[0] === 'PATCH' ? 200 : 201, body: { cases: [{ id: 'c1' }], revision_created: true } };
    };
    const cases = [{ name: 'a' }];
    const answer = await saveCases(call, 'checkout', { cases, message: 'm', ifMatch: HASH, consumerReading: true });
    expect(calls).toEqual([
      ['PATCH', 'contracts/checkout', { mode: 'consumer' }],
      ['POST', 'contracts/checkout/cases', { cases, message: 'm' }, { 'If-Match': `"${HASH}"` }],
    ]);
    expect(answer).toEqual({ status: 200, body: { success: true, cases: [{ id: 'c1' }], revision_created: true } });
  });

  it('passes a stale review on as REST refused it, and saves nothing after a refused reading', async () => {
    const stale: RestCall = async () => ({
      status: 412,
      body: { detail: { code: 'contracts-contract-precondition-failed', message: 'The cases changed.' } },
    });
    expect(await saveCases(stale, 'checkout', { cases: [{}], message: null, ifMatch: HASH, consumerReading: false })).toEqual({
      status: 412,
      body: { success: false, error: 'The cases changed.', code: 'contracts-contract-precondition-failed' },
    });
    const seen: string[] = [];
    const denied: RestCall = async (method) => {
      seen.push(method);
      return { status: 403, body: { detail: 'Permission denied: contracts:edit' } };
    };
    const answer = await saveCases(denied, 'checkout', { cases: [{}], message: null, ifMatch: null, consumerReading: true });
    expect(answer.status).toBe(403);
    expect(seen).toEqual(['PATCH']);
    expect((await saveCases(async () => null, 'c', { cases: [{}], message: null, ifMatch: null, consumerReading: false })).status).toBe(503);
    expect(refusal(200, {}).status).toBe(502);
  });

  it('lists a project’s capture sessions as picker choices', () => {
    expect(captureSessionsPath('pet store')).toContain('sessions?project=pet+store&limit=50');
    expect(
      captureSessionChoices({
        sessions: [
          { id: SESSION, consumer: 'orders-ui', consumer_version: '3.4.0', version: '1.0.0', call_count: 8 },
          { id: 's2', consumer: 'web', consumer_version: '1', version: '2.0.0', call_count: 1 },
          { consumer: 'no-id' },
        ],
      }),
    ).toEqual([
      { id: SESSION, label: 'orders-ui@3.4.0 · 1.0.0 · 8 calls' },
      { id: 's2', label: 'web@1 · 2.0.0 · 1 call' },
    ]);
    expect(captureSessionChoices(null)).toEqual([]);
  });
});

// ---------------------------------------------------------------------------------------
// The dialog
// ---------------------------------------------------------------------------------------

interface FetchCall {
  url: string;
  init?: RequestInit;
}

/** Answer each fetch by URL; record the calls. */
function mockFetch(answers: Record<string, { status?: number; body: unknown }>): FetchCall[] {
  const calls: FetchCall[] = [];
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    const key = Object.keys(answers).find((prefix) => url.startsWith(prefix));
    const answer = key ? answers[key] : { status: 500, body: { error: `unexpected ${url}` } };
    const status = answer.status ?? 200;
    return { ok: status < 400, status, json: async () => answer.body } as Response;
  }) as unknown as typeof fetch;
  return calls;
}

/** The workspace's suites, as the BFF lists them. */
const SUITES = {
  success: true,
  items: [
    { id: 's2', name: 'Billing', ref: 'catalog/billing', payload_count: 1 },
    { id: 's3', name: 'Store two', ref: 'project/petstore-two', payload_count: 2 },
    { id: SUITE_ID, name: 'Pets', ref: 'project/petstore/Pet', payload_count: 6 },
  ],
};

const FROM = '/api/contracts/checkout/cases/from';
const SAVE = '/api/contracts/checkout/cases';

function renderDialog(props: Partial<React.ComponentProps<typeof ContractFromSourceDialog>> = {}) {
  const onOpenChange = jest.fn();
  const onSaved = jest.fn();
  render(
    <ContractFromSourceDialog
      open
      onOpenChange={onOpenChange}
      contractSlug="checkout"
      contractName="Checkout flow"
      projectSlug="petstore"
      onSaved={onSaved}
      {...props}
    />,
  );
  return { onOpenChange, onSaved };
}

describe('the dialog', () => {
  it('finds cases from the spec examples and saves nothing by doing so', async () => {
    const calls = mockFetch({ [FROM]: { body: EXAMPLES } });
    renderDialog();
    expect(screen.queryByTestId('contract-from-source-add')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('contract-from-source-find'));
    expect(await screen.findByTestId('contract-from-source-headline')).toHaveTextContent(
      '8 candidate cases from 11 examples · 7 passed, 1 failed',
    );
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe(`${FROM}?source=examples`);
    expect(calls[0].init?.method).toBe('POST');
    expect(calls[0].init?.body).toBeUndefined();
    // The failed candidate is listed with its finding and left unticked.
    const failed = screen.getByTestId('contract-from-source-row-3');
    expect(within(failed).getByText('failed')).toBeInTheDocument();
    expect(within(failed).getByRole('checkbox')).not.toBeChecked();
    expect(screen.getByTestId('contract-from-source-add')).toHaveTextContent('Add 7 cases');
    expect(screen.getByTestId('contract-from-source-skipped')).toHaveTextContent('names no status to record');
    // The review replaces the source step; Change source brings it back and drops the review.
    expect(screen.queryByTestId('contract-from-source-find')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('contract-from-source-change'));
    expect(screen.getByTestId('contract-from-source-find')).toBeInTheDocument();
    expect(screen.queryByTestId('contract-from-source-review')).not.toBeInTheDocument();
    expect(calls).toHaveLength(1);
  });

  it('adds only the ticked cases, with the review’s revision hash', async () => {
    const calls = mockFetch({ [FROM]: { body: HAR }, [SAVE]: { body: { success: true, cases: [{}, {}, {}] } } });
    const { onSaved } = renderDialog({ initialReview: HAR });
    expect(calls).toHaveLength(0);
    fireEvent.click(within(screen.getByTestId('contract-from-source-row-0')).getByRole('checkbox'));
    expect(screen.getByTestId('contract-from-source-add')).toHaveTextContent('Add 3 cases');
    fireEvent.click(screen.getByTestId('contract-from-source-add'));
    expect(await screen.findByTestId('contract-from-source-saved')).toHaveTextContent('Added 3 cases to the contract.');
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe(SAVE);
    const sent = JSON.parse(String(calls[0].init?.body));
    expect(sent.cases.map((item: { name: string }) => item.name)).toEqual([
      'POST /pets · 201',
      'GET /pets/{petId} · 200',
      'GET /pets/{petId} · 404',
    ]);
    expect(sent.ifMatch).toBe(HASH);
    expect(sent.message).toBe('Add 3 cases from har file');
    expect(sent.mode).toBeUndefined();
    expect(onSaved).toHaveBeenCalledWith({ added: 3, modeChanged: false });
    expect(screen.queryByTestId('contract-from-source-add')).not.toBeInTheDocument();
  });

  it('ticks and unticks every case from the header box', () => {
    mockFetch({});
    renderDialog({ initialReview: HAR });
    fireEvent.click(screen.getByTestId('contract-from-source-all'));
    expect(screen.getByTestId('contract-from-source-add')).toHaveTextContent('Add 5 cases');
    fireEvent.click(screen.getByTestId('contract-from-source-all'));
    const add = screen.getByTestId('contract-from-source-add');
    expect(add).toBeDisabled();
    expect(add).toHaveAttribute('title', 'Tick at least one case');
  });

  it('sends a HAR file as the body, with its filters in the query', async () => {
    const calls = mockFetch({ [FROM]: { body: HAR } });
    renderDialog({ initialSource: 'har' });
    const find = screen.getByTestId('contract-from-source-find');
    expect(find).toBeDisabled();
    expect(find).toHaveAttribute('title', 'Choose a HAR file');
    const file = new File(['{"log":{"entries":[]}}'], 'session.har', { type: 'application/json' });
    fireEvent.change(screen.getByTestId('contract-from-source-file'), { target: { files: [file] } });
    fireEvent.change(screen.getByTestId('contract-from-source-urls'), { target: { value: '*/v1/*' } });
    fireEvent.change(screen.getByTestId('contract-from-source-statuses'), { target: { value: 'ok' } });
    expect(find).toBeDisabled();
    fireEvent.change(screen.getByTestId('contract-from-source-statuses'), { target: { value: '2xx' } });
    fireEvent.click(find);
    await screen.findByTestId('contract-from-source-headline');
    expect(calls[0].url).toBe(`${FROM}?source=har&url=*%2Fv1%2F*&status=2xx`);
    expect(calls[0].init?.body).toBe(file);
    expect(screen.getByTestId('contract-from-source-skipped')).toHaveTextContent('2 skipped');
    expect(screen.getByText(/2 calls land on no operation/)).toBeInTheDocument();
  });

  it('offers the consumer reading for a capture read with field usage', async () => {
    const calls = mockFetch({
      '/api/contracts/capture-sessions': { body: { sessions: [{ id: SESSION, label: 'orders-ui@3.4.0 · 1.0.0 · 8 calls' }] } },
      [SAVE]: { body: { success: true, cases: [{}, {}, {}] } },
    });
    renderDialog({ initialReview: CAPTURE });
    await waitFor(() => expect(calls.some((call) => call.url.includes('capture-sessions?project=petstore'))).toBe(true));
    expect(screen.getByTestId('contract-from-source-consumer')).toBeChecked();
    expect(screen.getByText(/read as a consumer/)).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('contract-from-source-add'));
    expect(await screen.findByTestId('contract-from-source-saved')).toHaveTextContent('and set its reading to consumer');
    const save = calls.find((call) => call.url === SAVE);
    expect(JSON.parse(String(save?.init?.body)).mode).toBe('consumer');
  });

  it('offers the Try-it source only with a call, and sends the call as the body', async () => {
    const calls = mockFetch({ [FROM]: { body: golden('tryit') } });
    renderDialog();
    expect(screen.queryByText('Try-it call')).not.toBeInTheDocument();
    render(
      <ContractFromSourceDialog
        open
        onOpenChange={() => undefined}
        contractSlug="checkout"
        projectSlug="petstore"
        initialSource="tryit"
        tryItCall='{"request":{"method":"GET","url":"https://x.test/a"}}'
      />,
    );
    expect(screen.getByText('Try-it call')).toBeInTheDocument();
    fireEvent.click(screen.getAllByTestId('contract-from-source-find')[1]);
    await screen.findByTestId('contract-from-source-headline');
    expect(calls[0].url).toBe(`${FROM}?source=tryit`);
    expect(calls[0].init?.body).toBe('{"request":{"method":"GET","url":"https://x.test/a"}}');
  });

  it('imports a Test bench suite: names, expectations and what could not be brought', async () => {
    const calls = mockFetch({
      '/api/schemas/suites': { body: SUITES },
      '/api/schemas/targets': { body: { success: true, component_schemas: [{ name: 'Pet', pointer: '/p' }] } },
      [FROM]: { body: SUITE },
      [SAVE]: { body: { success: true, cases: [{}, {}, {}, {}, {}] } },
    });
    const { onSaved } = renderDialog({ initialSource: 'suite', versionLabel: '1.0.0' });
    expect(screen.getByTestId('contract-from-source-find')).toHaveAttribute('title', 'Choose a suite');
    await waitFor(() => expect(screen.getByTestId('contract-from-source-suite')).toBeEnabled());
    fireEvent.keyDown(screen.getByTestId('contract-from-source-suite'), { key: 'ArrowDown' });
    fireEvent.click(await screen.findByRole('option', { name: /^Pets/ }));
    expect(screen.getByLabelText('Schema')).toHaveAttribute('list');
    fireEvent.change(screen.getByLabelText('Schema'), { target: { value: 'Pet' } });
    fireEvent.click(screen.getByTestId('contract-from-source-find'));
    expect(await screen.findByTestId('contract-from-source-headline')).toHaveTextContent('5 candidate cases from 6 payloads');
    expect(calls.some((call) => call.url === `${FROM}?source=suite&suite=${SUITE_ID}&schema=Pet`)).toBe(true);
    expect(screen.getByRole('columnheader', { name: 'Schema' })).toBeInTheDocument();
    expect(screen.getByTestId('contract-from-source-skipped')).toHaveTextContent('1 skippedAn XML payload.');
    const negative = screen.getByTestId('contract-from-source-row-1');
    expect(negative).toHaveTextContent('A pet without a name');
    expect(negative).toHaveTextContent('must be rejected');
    expect(negative).toHaveTextContent('Pet');

    // Only what passes starts ticked; the rest can be brought too.
    expect(screen.getByTestId('contract-from-source-add')).toHaveTextContent('Add 3 cases');
    fireEvent.click(screen.getByTestId('contract-from-source-all'));
    fireEvent.click(screen.getByTestId('contract-from-source-add'));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith({ added: 5, modeChanged: false }));
    const sent = JSON.parse(String(calls[calls.length - 1].init?.body)) as { cases: unknown[]; message: string };
    expect(sent.cases).toEqual(SUITE.candidates.map((candidate) => candidate.case));
    expect(sent.message).toBe('Add 5 cases from test bench suite');
  });

  it('says why a suite on something else gives no case', async () => {
    renderDialog({
      initialReview: {
        ...SUITE,
        candidates: [],
        summary: { ...SUITE.summary, candidates: 0, by_verdict: {}, skipped: [{ reason: 'registry-type', count: 6, message: 'The suite is on a type of the registry.' }] },
      },
    });
    expect(screen.getByTestId('contract-from-source-skipped')).toHaveTextContent('6 skippedThe suite is on a type of the registry.');
    expect(screen.getByTestId('contract-from-source-empty')).toBeInTheDocument();
    expect(screen.getByTestId('contract-from-source-add')).toBeDisabled();
  });

  it('keeps REST’s refusal on screen and the review in place', async () => {
    mockFetch({ [SAVE]: { status: 412, body: { success: false, error: 'The contract’s cases changed since they were read.' } } });
    const { onSaved } = renderDialog({ initialReview: HAR });
    fireEvent.click(screen.getByTestId('contract-from-source-add'));
    expect(await screen.findByTestId('contract-from-source-error')).toHaveTextContent('cases changed since they were read');
    expect(screen.getByTestId('contract-from-source-candidates')).toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
  });

  it('says so when a source gives no case', async () => {
    mockFetch({
      [FROM]: {
        body: {
          ...EXAMPLES,
          candidates: [],
          summary: { read: 0, candidates: 0, by_verdict: {}, trimmed: 0, skipped: [] },
          notes: ['The bound version has no request, parameter or response examples to build cases from.'],
        },
      },
    });
    renderDialog();
    fireEvent.click(screen.getByTestId('contract-from-source-find'));
    expect(await screen.findByTestId('contract-from-source-empty')).toBeInTheDocument();
    expect(screen.getByText(/has no request, parameter or response examples/)).toBeInTheDocument();
    expect(screen.getByTestId('contract-from-source-add')).toBeDisabled();
  });

  it('has no axe violations with a review', async () => {
    mockFetch({});
    renderDialog({ initialReview: HAR });
    expect(await axe(screen.getByTestId('contract-from-source-dialog'), AXE_OPTIONS)).toHaveNoViolations();
  });

  it('has no axe violations while a suite is chosen', async () => {
    mockFetch({ '/api/schemas/suites': { body: SUITES }, '/api/schemas/targets': { body: { success: true, component_schemas: [{ name: 'Pet', pointer: '/p' }] } } });
    renderDialog({ initialSource: 'suite' });
    await waitFor(() => expect(screen.getByTestId('contract-from-source-suite')).toBeEnabled());
    expect(await axe(screen.getByTestId('contract-from-source-dialog'), AXE_OPTIONS)).toHaveNoViolations();
  });

  it.each([
    ['contract-from-source', HAR],
    ['contract-from-suite', SUITE],
  ])('renders the docs fixture %s from a given review (and writes it on request)', (name, review) => {
    global.fetch = jest.fn() as unknown as typeof fetch;
    renderDialog({ initialReview: review });
    const dialog = screen.getByTestId('contract-from-source-dialog');
    expect(global.fetch).not.toHaveBeenCalled();
    expect(within(dialog).getByTestId('contract-from-source-headline')).toBeInTheDocument();
    if (process.env.CONTRACT_FROM_SOURCE_FIXTURE_DUMP !== '1') return;
    const out = path.join(__dirname, '..', 'e2e', 'fixtures', 'hive-contracts');
    fs.mkdirSync(out, { recursive: true });
    // Radix portals the overlay and the dialog straight into <body>: keep just those two, as siblings
    // (a wrapper around two fixed boxes has no size, so the screenshot would never see it).
    const overlay = document.querySelector('.hive-overlay') as HTMLElement;
    fs.writeFileSync(path.join(out, `${name}.html`), overlay.outerHTML + dialog.outerHTML);
  });
});
