/**
 * The model of **Check a payload** — SCT-6.2 (#7404): `lib/contracts-check.ts` and
 * `lib/contracts-check-payload.ts`.
 *
 * * the address keeps project, version, operation, strictness, reading and tab — and reports what
 *   it could not use;
 * * the payload readers: JSON by position, the Request and response form, Paste detection, and an
 *   uploaded HAR capture or exchange files (filtered, chosen, and rebuilt for the check);
 * * the check call's body, and how its report reads: tiles, groups, spec fragments, body marks;
 * * the command block never carries a payload.
 */

import fixture from './fixtures/contracts-check.json';
import {
  CHECK_ROUTE,
  bodyMarkers,
  caseOf,
  checkBody,
  checkCommandSurfaces,
  checkRoute,
  commandFile,
  defaultCaseName,
  groupFindings,
  ignoreRule,
  operationHint,
  operationProblem,
  operationsOf,
  readCheckQuery,
  readReport,
  resolutionText,
  resultTiles,
  specFragment,
  type CheckReport,
} from '../lib/contracts-check';
import {
  EMPTY_FORM,
  MAX_EXCHANGES,
  buildExchange,
  detectPaste,
  exchangesOf,
  filterEntries,
  formHasPayload,
  lintJson,
  locatePointer,
  parseHeaders,
  readPaste,
  readUpload,
  uploadPayload,
  withOperation,
  type ExchangeForm,
} from '../lib/contracts-check-payload';

const FORM = fixture.form as ExchangeForm;
const FAILED = readReport(fixture.failed) as CheckReport;

/** A HAR capture of `size` entries. */
function har(size: number): string {
  return JSON.stringify({
    log: {
      version: '1.2',
      creator: { name: 'test', version: '1' },
      entries: Array.from({ length: size }, (_, index) => ({
        startedDateTime: '2026-12-01T00:00:00Z',
        request: { method: index % 3 === 0 ? 'POST' : 'GET', url: `https://api.acme.dev/v3/payments/${index}`, headers: [] },
        response: { status: index % 5 === 0 ? 404 : 200, headers: [], content: { size: 0, mimeType: 'application/json' } },
      })),
    },
  });
}

describe('the address', () => {
  it('reads what names a check, with the defaults', () => {
    expect(readCheckQuery({})).toEqual({
      project: '',
      version: '',
      operation: '',
      profile: 'balanced',
      mode: 'provider',
      source: 'form',
      against: '',
      schema: '',
      problems: [],
    });
    expect(
      readCheckQuery({ project: 'payments-api', version: '3.1.0', operation: 'createPayment', profile: 'strict', mode: 'consumer', source: 'upload' }),
    ).toMatchObject({ project: 'payments-api', version: '3.1.0', operation: 'createPayment', profile: 'strict', mode: 'consumer', source: 'upload' });
  });

  it('reports what it could not use, and falls back', () => {
    const query = readCheckQuery({ profile: 'harsh', mode: ['consumer', 'provider'], source: 'fax', project: 'x'.repeat(400) });
    expect(query).toMatchObject({ profile: 'balanced', mode: 'consumer', source: 'form', project: '' });
    expect(query.problems).toEqual([
      'The project parameter is too long to use.',
      'There is no strictness called “harsh”, so balanced is used.',
      'The mode parameter was given more than once; the first one is used.',
      'There is no payload tab called “fax”, so form is used.',
    ]);
  });

  it('writes the address with the defaults left out, and never a version without its project', () => {
    expect(checkRoute()).toBe(CHECK_ROUTE);
    expect(checkRoute({ version: '3.1.0' })).toBe(CHECK_ROUTE);
    expect(checkRoute({ project: 'payments-api', version: '3.1.0', operation: 'POST /payments', profile: 'lenient', mode: 'consumer', source: 'paste' })).toBe(
      '/ade/dashboard/contracts/check?project=payments-api&version=3.1.0&operation=POST+%2Fpayments&profile=lenient&mode=consumer&source=paste',
    );
  });
});

describe('operations', () => {
  const operations = operationsOf(fixture.document);

  it('lists the operations of a document, picked by operationId or by method and path', () => {
    expect(operations.map((operation) => [operation.value, operation.label])).toEqual([
      ['createPayment', 'POST /payments · createPayment'],
      ['getPayment', 'GET /payments/{paymentId} · getPayment'],
      ['POST /payments/{paymentId}/refunds', 'POST /payments/{paymentId}/refunds'],
    ]);
    expect(operationsOf(null)).toEqual([]);
    expect(operationsOf({ paths: 'no' })).toEqual([]);
  });

  it('does not let a shared operationId name either operation', () => {
    const twins = operationsOf({ paths: { '/a': { get: { operationId: 'same' } }, '/b': { get: { operationId: 'same' } } } });
    expect(twins.map((operation) => operation.value)).toEqual(['GET /a', 'GET /b']);
  });

  it('reads the picker as a hint, and says when the version has no such operation', () => {
    expect(operationHint('')).toBeNull();
    expect(operationHint(' createPayment ')).toEqual({ operationId: 'createPayment' });
    expect(operationHint('post /payments/{paymentId}/refunds')).toEqual({ method: 'POST', path: '/payments/{paymentId}/refunds' });
    expect(operationProblem('createPayment', operations)).toBeNull();
    expect(operationProblem('POST /payments', operations)).toBeNull();
    expect(operationProblem('nope', operations)).toContain('no operation called “nope”');
    // Before the operations are known, apiome-rest decides.
    expect(operationProblem('nope', null)).toBeNull();
  });
});

describe('JSON by position', () => {
  it('says where a text stops being JSON', () => {
    expect(lintJson('')).toBeNull();
    expect(lintJson('{"a": [1, 2, {"b": null}], "c": "é\\n"}')).toBeNull();
    expect(lintJson('{\n  "a": 1,\n  "b": \n}')).toEqual({ message: 'Expected a value', line: 4, column: 1 });
    expect(lintJson('{"a" 1}')).toMatchObject({ message: 'Expected a colon after the property name', line: 1, column: 6 });
    expect(lintJson('[1 2]')).toMatchObject({ message: 'Expected a comma or a closing bracket' });
    expect(lintJson('{} x')).toMatchObject({ message: 'Unexpected text after the JSON value' });
    expect(lintJson('"open')).toMatchObject({ message: 'This text is not closed with a quote' });
  });

  it('finds a pointer in the text, or its nearest parent', () => {
    expect(locatePointer(FORM.responseBody, '/amount')).toEqual({ startLine: 4, startColumn: 13, endLine: 4, endColumn: 19 });
    expect(locatePointer('{"items":[{"a/b":1},{"a/b":22}]}', '/items/1/a~1b')).toEqual({ startLine: 1, startColumn: 28, endLine: 1, endColumn: 30 });
    // A missing property marks the object that should hold it.
    expect(locatePointer(FORM.responseBody, '/currency')).toEqual({ startLine: 1, startColumn: 1, endLine: 6, endColumn: 2 });
    expect(locatePointer('not json', '/a')).toBeNull();
  });
});

describe('the Request and response form', () => {
  it('reads headers line by line, naming a line that is not one', () => {
    expect(parseHeaders('Content-Type: application/json\n\nX-A:  b : c', 'request')).toEqual({
      pairs: [
        { name: 'Content-Type', value: 'application/json' },
        { name: 'X-A', value: 'b : c' },
      ],
      problems: [],
    });
    expect(parseHeaders('nope', 'response').problems).toEqual(['Line 1 of the response headers is not “Name: value”.']);
  });

  it('builds a request and its response', () => {
    expect(formHasPayload(EMPTY_FORM)).toBe(false);
    expect(formHasPayload(FORM)).toBe(true);
    const built = buildExchange(FORM, null);
    expect(built.problems).toEqual([]);
    expect(built.exchange).toEqual({
      request: {
        method: 'POST',
        url: 'https://api.acme.dev/v3/payments',
        headers: [{ name: 'Content-Type', value: 'application/json' }],
        body: { contentType: 'application/json', json: { amount: 1250, currency: 'EUR', customerId: 'cus_42' } },
      },
      response: {
        status: 201,
        headers: [
          { name: 'Content-Type', value: 'application/json' },
          { name: 'Location', value: '/v3/payments/pay_9f31' },
        ],
        body: {
          contentType: 'application/json',
          json: { id: 'pay_9f31', status: 'pending', amount: '1250', receiptUrl: 'https://r.acme.dev/9f31' },
        },
      },
    });
  });

  it('takes a path with its query, and a body on its own once the operation is picked', () => {
    expect(buildExchange({ ...EMPTY_FORM, url: '/payments?limit=2&cursor=a' }, null).exchange).toEqual({
      request: { method: 'GET', path: '/payments', query: [{ name: 'limit', value: '2' }, { name: 'cursor', value: 'a' }] },
    });
    expect(buildExchange({ ...EMPTY_FORM, requestBody: '{"amount": 1}' }, { operationId: 'createPayment' }).exchange).toEqual({
      operation: { operationId: 'createPayment' },
      request: { body: { contentType: 'application/json', json: { amount: 1 } } },
    });
    expect(buildExchange({ ...EMPTY_FORM, status: '200', responseBody: 'plain' }, { operationId: 'getPayment' }).exchange).toEqual({
      operation: { operationId: 'getPayment' },
      response: { status: 200, body: { text: 'plain' } },
    });
    expect(
      buildExchange({ ...EMPTY_FORM, url: '/a', requestHeaders: 'Content-Type: text/csv', requestBody: 'a,b' }, null).exchange,
    ).toMatchObject({ request: { body: { contentType: 'text/csv', text: 'a,b' } } });
  });

  it('says every reason a form cannot be checked', () => {
    expect(buildExchange(EMPTY_FORM, null).problems).toEqual(['Type a request or a response first.']);
    expect(buildExchange({ ...EMPTY_FORM, requestBody: '{}' }, null).problems).toEqual([
      'Give the request’s method and URL, or pick the operation it belongs to.',
    ]);
    expect(buildExchange({ ...EMPTY_FORM, url: 'api.acme.dev/x' }, null).problems).toEqual(['The URL must start with http://, https:// or a “/”.']);
    expect(buildExchange({ ...EMPTY_FORM, url: '/a', responseBody: '{}' }, null).problems).toEqual([
      'Give the response’s status, or clear the response to check the request only.',
    ]);
    expect(buildExchange({ ...EMPTY_FORM, url: '/a', status: '99' }, null).problems).toEqual(['The status must be a number from 100 to 599.']);
    expect(buildExchange({ ...EMPTY_FORM, status: '200' }, null).problems).toEqual(['Pick the operation: a response on its own names none.']);
    expect(
      buildExchange({ ...EMPTY_FORM, url: '/a', requestHeaders: 'Content-Type: application/json', requestBody: '{"a": }' }, null).problems,
    ).toEqual(['The request body is not JSON: Expected a value (line 1, column 7).']);
    expect(buildExchange({ ...EMPTY_FORM, url: '/a', requestBody: 'x'.repeat(2 * 1024 * 1024 + 1) }, null).problems).toEqual([
      'The request body is larger than 2 MiB.',
    ]);
  });
});

describe('Paste', () => {
  it('detects what apiome-rest would', () => {
    expect(detectPaste('{"log": {"entries": []}}')).toBe('har');
    expect(detectPaste('  [{"request": {}}]')).toBe('json');
    expect(detectPaste('$ curl -X POST https://a')).toBe('curl');
    expect(detectPaste('curl.exe https://a')).toBe('curl');
    expect(detectPaste('POST /payments HTTP/1.1\nHost: a')).toBe('http');
    expect(detectPaste('HTTP/1.1 201 Created')).toBe('http');
    expect(detectPaste('POST /payments')).toBeNull();
    expect(detectPaste('hello')).toBeNull();
  });

  it('reads exchange JSON here, and leaves raw text to the check', () => {
    expect(readPaste('')).toMatchObject({ source: null, problem: 'Paste a request, a response or both.' });
    expect(readPaste('hello').problem).toBe('This is not exchange JSON, a HAR capture, raw HTTP or a curl command.');
    expect(readPaste('curl https://a')).toMatchObject({ source: 'curl', exchanges: null, problem: null });
    expect(readPaste('{"request": {"method": "GET", "url": "https://a"}}')).toMatchObject({ source: 'json', problem: null, note: '1 exchange.' });
    expect(readPaste('{"amount": 1}').problem).toContain('is not an exchange');
    expect(readPaste('{"request": ').problem).toContain('This is not JSON');
    const many = JSON.stringify(Array.from({ length: MAX_EXCHANGES + 1 }, () => ({ request: { method: 'GET', url: 'https://a' } })));
    expect(readPaste(many).problem).toBe('A check takes at most 5,000 exchanges.');
  });

  it('reads a document, an exchange or a list, and sets the picked operation where none is named', () => {
    expect(exchangesOf({ format: 'x', exchanges: [{ request: {} }] })).toHaveLength(1);
    expect(exchangesOf([{ response: { status: 200 } }, { request: {} }])).toHaveLength(2);
    expect(exchangesOf({ exchanges: [] })).toBeNull();
    expect(exchangesOf([1])).toBeNull();
    const named = { operation: { operationId: 'own' }, request: {} };
    expect(withOperation([{ request: {} }, named], { operationId: 'picked' })).toEqual([
      { request: {}, operation: { operationId: 'picked' } },
      named,
    ]);
    expect(withOperation([named], null)).toEqual([named]);
    const graphql = { protocol: 'graphql', request: { body: { json: { query: '{ me }' } } } };
    expect(exchangesOf(graphql)).toEqual([graphql]);
    expect(withOperation([graphql], { operationId: 'picked' })).toEqual([graphql]);
  });
});

describe('Upload', () => {
  it('lists a HAR capture’s entries, filters them and rebuilds the capture for the chosen ones', () => {
    const { upload, problem } = readUpload([{ name: 'checkout.har', text: har(12) }]);
    expect(problem).toBeNull();
    expect(upload).toMatchObject({ kind: 'har', label: 'checkout.har' });
    expect(upload!.entries).toHaveLength(12);
    expect(upload!.entries[0]).toEqual({ index: 0, method: 'POST', target: 'https://api.acme.dev/v3/payments/0', status: 404 });

    expect(filterEntries(upload!.entries, '')).toHaveLength(12);
    expect(filterEntries(upload!.entries, 'post').map((entry) => entry.index)).toEqual([0, 3, 6, 9]);
    expect(filterEntries(upload!.entries, '4xx').map((entry) => entry.index)).toEqual([0, 5, 10]);
    expect(filterEntries(upload!.entries, 'get 200 payments/1').map((entry) => entry.index)).toEqual([1, 11]);
    expect(filterEntries(upload!.entries, 'nothing')).toEqual([]);

    const payload = uploadPayload(upload!, new Set([1, 3]), { operationId: 'ignored-for-a-har' });
    expect(payload).toMatchObject({ source: 'har' });
    const sent = JSON.parse((payload as { input: string }).input);
    expect(sent.log.version).toBe('1.2');
    expect(sent.log.entries.map((entry: { request: { url: string } }) => entry.request.url)).toEqual([
      'https://api.acme.dev/v3/payments/1',
      'https://api.acme.dev/v3/payments/3',
    ]);
  });

  it('lists exchange files together, and sends the chosen ones as exchanges', () => {
    const { upload } = readUpload([
      { name: 'a.json', text: '{"name": "Create", "request": {"method": "post", "path": "/payments"}, "response": {"status": 201}}' },
      { name: 'b.json', text: '[{"name": "Just a response", "response": {"status": 204}}]' },
    ]);
    expect(upload).toMatchObject({ kind: 'exchanges', label: '2 files' });
    expect(upload!.entries).toEqual([
      { index: 0, method: 'POST', target: '/payments', status: 201 },
      { index: 1, method: null, target: 'Just a response', status: 204 },
    ]);
    expect(uploadPayload(upload!, new Set([1]), { operationId: 'deletePayment' })).toEqual({
      exchanges: [{ name: 'Just a response', response: { status: 204 }, operation: { operationId: 'deletePayment' } }],
    });
  });

  it('says why files cannot be used, naming the file', () => {
    expect(readUpload([])).toEqual({ upload: null, problem: null });
    expect(readUpload([{ name: 'notes.txt', text: 'hello' }]).problem).toBe(
      'notes.txt is not JSON: Expected a value (line 1, column 1). Upload a HAR capture or exchange files.',
    );
    expect(readUpload([{ name: 'empty.har', text: '{"log": {"entries": []}}' }]).problem).toBe('empty.har has no entries.');
    expect(readUpload([{ name: 'a.har', text: har(1) }, { name: 'b.har', text: har(1) }]).problem).toContain('one HAR capture at a time');
    expect(readUpload([{ name: 'spec.json', text: '{"openapi": "3.1.0"}' }]).problem).toContain('spec.json is not a HAR capture, an exchange file or event messages');
    expect(readUpload([{ name: 'big.json', text: `"${'x'.repeat(20 * 1024 * 1024)}"` }]).problem).toContain('larger than 20 MiB');
  });
});

describe('the check call', () => {
  const target = { project: 'payments-api', version: '3.1.0', profile: 'strict' as const, mode: 'consumer' as const, ignore: [] };

  it('sends exchanges as a document, or raw text with its source', () => {
    expect(checkBody(target, { exchanges: [{ request: {} }] })).toEqual({
      spec: 'project/payments-api/3.1.0',
      exchanges: { format: 'apiome.contract.exchange/v1', exchanges: [{ request: {} }] },
      profile: 'strict',
      mode: 'consumer',
    });
    expect(checkBody(target, { input: 'curl https://a', source: 'curl' })).toMatchObject({ input: 'curl https://a', source: 'curl' });
    expect(checkBody(target, { input: 'x', source: null })).not.toHaveProperty('source');
  });

  it('sends this check’s ignore rules', () => {
    const rule = { code: 'response.body.schema', pointer: '/response/body/json/amount', reason: 'Strings in v4.' };
    expect(checkBody({ ...target, ignore: [rule] }, { exchanges: [] }).ignore).toEqual([rule]);
  });
});

describe('reading the report', () => {
  const entry = FAILED.entries[0];

  it('reads the verdict, the resolution and the findings', () => {
    expect(readReport({})).toBeNull();
    expect(readReport({ verdict: 'odd', exchanges: [] })).toBeNull();
    expect(FAILED).toMatchObject({ verdict: 'failed', versionLabel: '3.1.0', byVerdict: { passed: 0, failed: 1, unchecked: 0 } });
    expect(entry.resolution.operation).toEqual({ operationId: 'createPayment', method: 'POST', path: '/payments' });
    expect(resolutionText(entry.resolution)).toBe('matched by path and method');
    expect(resolutionText({ ...entry.resolution, source: 'hint' })).toBe('the operation you picked');
    const graphql = { operationId: 'Query.user', method: 'QUERY', path: 'user' };
    expect(resolutionText({ ...entry.resolution, operation: graphql })).toBe('the first field the document calls');
    expect(resultTiles(entry)).toEqual({ errors: 2, warnings: 1, unchecked: 0, ignored: 0 });
    const ambiguous = readReport(fixture.ambiguous)!.entries[0];
    expect(ambiguous.resolution.candidates.map((candidate) => candidate.operationId)).toEqual(['getPayment', 'getLatestPayment']);
    expect(readReport(fixture.noMethod)!.entries[0].resolution.methods).toEqual(['POST']);
    expect(resultTiles(readReport(fixture.unchecked)!.entries[0]).unchecked).toBe(1);
  });

  it('groups findings by part, the request first', () => {
    expect(groupFindings(entry.findings).map((group) => [group.title, group.findings.length])).toEqual([
      ['Request · headers', 1],
      ['Response · body', 2],
    ]);
  });

  it('counts an ignored finding as ignored only', () => {
    const ignored = { ...entry, findings: entry.findings.map((finding, index) => (index === 1 ? { ...finding, ignored: { reason: 'r', rule: 0 } } : finding)) };
    expect(resultTiles(ignored)).toEqual({ errors: 1, warnings: 1, unchecked: 0, ignored: 1 });
  });

  it('shows the spec fragment a finding points at, a keyword with its schema', () => {
    expect(specFragment(fixture.document, '/components/schemas/Payment/properties/amount/type')).toBe(
      '"amount": {\n  "type": "integer",\n  "minimum": 1\n}',
    );
    expect(specFragment(fixture.document, '/paths/~1payments/post/parameters/0')).toContain('"Idempotency-Key"');
    expect(specFragment(fixture.document, '/components/schemas/Missing/type')).toBeNull();
    expect(specFragment(null, '/a')).toBeNull();
    expect(specFragment(fixture.document, null)).toBeNull();
  });

  it('marks body findings where they are in the body', () => {
    expect(bodyMarkers(FORM.responseBody, entry.findings, 'response')).toEqual([
      expect.objectContaining({ startLine: 4, startColumn: 13, severity: 'error', message: expect.stringContaining('(response.body.schema)') }),
      expect.objectContaining({ startLine: 5, severity: 'error' }),
    ]);
    expect(bodyMarkers(FORM.requestBody, entry.findings, 'request')).toEqual([]);
    expect(bodyMarkers('not json', entry.findings, 'response')).toEqual([]);
  });

  it('builds an ignore rule for a scope', () => {
    const finding = entry.findings[2];
    const operation = entry.resolution.operation;
    expect(ignoreRule(finding, 'pointer', operation, ' Draft only. ')).toEqual({
      code: 'response.body.undeclared-property',
      pointer: '/response/body/json/receiptUrl',
      reason: 'Draft only.',
    });
    expect(ignoreRule(finding, 'operation', operation, 'r')).toEqual({ code: finding.code, operation: 'createPayment', reason: 'r' });
    expect(ignoreRule(finding, 'everywhere', operation, 'r')).toEqual({ code: finding.code, reason: 'r' });
  });

  it('names a case and builds it from the exchange that was sent', () => {
    expect(defaultCaseName(entry)).toBe('createPayment');
    expect(defaultCaseName({ ...entry, name: 'Create a card payment' })).toBe('Create a card payment');
    expect(caseOf({ request: { method: 'GET', url: 'https://a' } }, ' A case ', 'invalid')).toEqual({
      request: { method: 'GET', url: 'https://a' },
      name: 'A case',
      expect: 'invalid',
    });
  });
});

describe('the same, from anywhere', () => {
  const state = {
    project: 'payments-api',
    version: '3.1.0',
    operation: 'createPayment',
    profile: 'balanced' as const,
    mode: 'provider' as const,
    ignore: [],
    file: 'exchange.json',
    from: null,
  };

  it('prints the check as a command, a curl and an action step', () => {
    const [apiome, curl, action] = checkCommandSurfaces(state);
    expect(apiome.text).toBe(
      'apiome contract check exchange.json \\\n  --project payments-api --version 3.1.0 \\\n  --operation createPayment \\\n  --profile balanced --mode provider',
    );
    expect(apiome.notes).toEqual(['Exit 0 passed · 9 failed · 8 unchecked with --fail-on-unchecked.']);
    expect(curl.text).toContain('curl -X POST "$APIOME_BASE_URL/v1/tenants/$APIOME_TENANT_ID/contracts/check"');
    expect(curl.text).toContain('-d @check.json');
    expect(curl.notes?.[0]).toBe(
      'check.json: {"spec":"project/payments-api/3.1.0","exchanges":<the contents of exchange.json>,"profile":"balanced","mode":"provider"}',
    );
    expect(action.text).toContain('uses: apiome/apiome/contract-action@main');
    expect(action.text).toContain('version: 3.1.0');
  });

  it('names the source of raw text, quotes what a shell would split, and says what --ignore cannot scope', () => {
    const [apiome, curl] = checkCommandSurfaces({
      ...state,
      project: '',
      version: '',
      operation: 'POST /payments',
      file: 'request.curl',
      from: 'curl',
      ignore: [{ code: 'response.body.schema', pointer: '/response/body/json/amount', reason: "It's a string in v4" }],
    });
    expect(apiome.text).toContain("--project '<project>' --version '<version>'");
    expect(apiome.text).toContain('--from curl');
    expect(apiome.text).toContain("--operation 'POST /payments'");
    expect(apiome.text).toContain(`--ignore 'response.body.schema:It'\\''s a string in v4'`);
    expect(apiome.notes?.[1]).toContain('ignores the rule everywhere');
    expect(curl.notes?.[0]).toContain('"input":<the text of request.curl, as a JSON string>,"source":"curl"');
  });

  it('names the file a payload tab stands for', () => {
    expect(commandFile(null, null)).toBe('exchange.json');
    expect(commandFile('curl', null)).toBe('request.curl');
    expect(commandFile('http', null)).toBe('exchange.http');
    expect(commandFile('har', null)).toBe('capture.har');
    expect(commandFile('har', 'checkout.har')).toBe('checkout.har');
    expect(commandFile(null, '2 files')).toBe('exchange.json');
  });
});
