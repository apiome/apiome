import { describe, expect, it, vi } from 'vitest';
import { checkPublicPayload, initialForm, operationExchange, publicCheckFailure, publicCheckUrl, schemaPayload } from '../publicCheck';
import { groupFindings, specFragment } from '../report';

const COORDS = { tenantSlug: 'acme corp', projectSlug: 'pets', versionSlug: '1.0.0+b' };

/** A check report with one failed exchange, as apiome-rest answers it. */
const REPORT = {
  format: 'apiome.contract.check-report/v1',
  spec: { versionLabel: '1.0.0' },
  verdict: 'failed',
  exchanges: [
    {
      index: 0,
      verdict: 'failed',
      resolution: { outcome: 'matched', source: 'hint', operation: { method: 'POST', path: '/pets' } },
      findings: [
        {
          code: 'request.body.schema',
          severity: 'error',
          part: 'body',
          exchangePointer: '/request/body/json/name',
          specPointer: '/components/schemas/Pet/properties/name/type',
          message: 'expected a string',
          expected: 'string',
          actual: 7,
        },
      ],
      unchecked: [],
    },
  ],
};

const answer = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  vi.fn(async () => new Response(JSON.stringify(body), { status, headers })) as unknown as typeof fetch;

describe('the public payload check', () => {
  it('escapes the slugs into the address', () => {
    expect(publicCheckUrl('https://rest.example/v1/', COORDS)).toBe(
      'https://rest.example/v1/browse/tenants/acme%20corp/projects/pets/versions/1.0.0%2Bb/check'
    );
  });

  it('starts empty, and says so when nothing was typed', () => {
    expect(initialForm('post')).toMatchObject({ method: 'POST', url: '', status: '' });
    expect(operationExchange(initialForm('post'), '/pets')).toEqual({
      exchange: null,
      problems: ['Type a request or a response first.'],
    });
  });

  it('names the operation on the exchange, so a response on its own can be checked', () => {
    const { exchange, problems } = operationExchange(
      { ...initialForm('get'), status: '200', responseBody: '{"id":1}' },
      '/pets/{petId}'
    );
    expect(problems).toEqual([]);
    expect(exchange).toEqual({
      operation: { method: 'GET', path: '/pets/{petId}' },
      response: { status: 200, body: { contentType: 'application/json', json: { id: 1 } } },
    });
  });

  it('says what is wrong with a form before anything is sent', () => {
    const form = { ...initialForm('post'), requestHeaders: 'Content-Type: application/json', requestBody: '{' };
    const { exchange, problems } = operationExchange(form, '/pets');
    expect(exchange).toBeNull();
    expect(problems[0]).toMatch(/The request body is not JSON/);
  });

  it('posts one exchange without credentials and reads its result', async () => {
    const send = answer(200, REPORT);
    const outcome = await checkPublicPayload('https://rest.example/v1', COORDS, { exchange: { request: {} } }, send);
    const [, init] = vi.mocked(send).mock.calls[0];
    expect(JSON.parse(String(init?.body))).toEqual({ exchange: { request: {} } });
    expect(init?.headers).toEqual({ 'Content-Type': 'application/json' });
    if (!outcome.ok) throw new Error(outcome.message);
    expect(groupFindings(outcome.entry.findings).map((group) => group.title)).toEqual(['Request · body']);
    expect(
      specFragment(
        { components: { schemas: { Pet: { properties: { name: { type: 'string' } } } } } },
        outcome.entry.findings[0].specPointer
      )
    ).toContain('"name"');
  });

  it('builds a payload for a schema, or says everything that is missing', () => {
    expect(schemaPayload('Pet', ' {"id":1} ')).toEqual({ payload: { schema: 'Pet', body: { json: { id: 1 } } }, problems: [] });
    expect(schemaPayload('Pet', 'null').payload).toEqual({ schema: 'Pet', body: { json: null } });
    expect(schemaPayload('', '')).toEqual({ payload: null, problems: ['Choose a schema first.', 'Type a payload first.'] });
    const broken = schemaPayload('Pet', '{');
    expect(broken.payload).toBeNull();
    expect(broken.problems[0]).toMatch(/^The payload is not JSON: /);
  });

  it('posts one payload for a schema and reads the schema it was checked against', async () => {
    const target = { name: 'Pet', pointer: '/components/schemas/Pet' };
    const entry = { index: 0, kind: 'schema', target, verdict: 'failed', findings: [], unchecked: [] };
    const send = answer(200, { ...REPORT, exchanges: [entry] });
    const payload = { schema: 'Pet', body: { json: {} } };
    const outcome = await checkPublicPayload('https://rest.example/v1', COORDS, { payload }, send);
    expect(JSON.parse(String(vi.mocked(send).mock.calls[0][1]?.body))).toEqual({ payload });
    expect(outcome).toMatchObject({ ok: true, entry: { schema: target, verdict: 'failed' } });
  });

  it('words each refusal', async () => {
    const off = { detail: { code: 'contracts-public-check-disabled', message: 'The publisher turned this off.' } };
    expect(publicCheckFailure(403, off, null)).toBe('The publisher turned this off.');
    expect(publicCheckFailure(413, { detail: { code: 'contracts-check-too-large', message: '262144 bytes' } }, null)).toMatch(/too large/);
    expect(publicCheckFailure(429, null, '1')).toBe('Too many checks. Try again in 1 second.');
    expect(publicCheckFailure(429, null, null)).toMatch(/Wait a minute/);
    expect(publicCheckFailure(500, { detail: { message: 'internal' } }, null)).toMatch(/could not run/);
    expect(await checkPublicPayload('x', COORDS, { exchange: {} }, answer(200, { verdict: 'nope' }))).toMatchObject({ ok: false });
    const down = vi.fn(async () => Promise.reject(new Error('offline'))) as unknown as typeof fetch;
    expect(await checkPublicPayload('x', COORDS, { exchange: {} }, down)).toMatchObject({ ok: false });
  });
});
