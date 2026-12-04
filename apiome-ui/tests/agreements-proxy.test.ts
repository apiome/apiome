/**
 * @jest-environment node
 */
/**
 * The agreements BFF — CAG-1.2 (#6976): what reaches apiome-rest, and how its answers come back.
 */

import {
  AGREEMENTS_UNAVAILABLE,
  listAgreements,
  pickListQuery,
  readAgreement,
  saveTerms,
} from '../lib/agreements-proxy';
import type { RestCall } from '../lib/contracts-proxy';

const ID = '00000000-0000-4000-8000-000000000001';

/** A REST double that records its calls and answers `answer`. */
function rest(answer: { status: number; body: unknown } | null) {
  const calls: { method: string; path: string; body: unknown; headers: unknown }[] = [];
  const call: RestCall = async (method, path, body, headers) => {
    calls.push({ method, path, body, headers });
    return answer;
  };
  return { call, calls };
}

describe('pickListQuery', () => {
  it('keeps the statuses, cursor and limit', () => {
    const picked = pickListQuery(
      new URLSearchParams('status=draft&status=active&limit=200&cursor=abc'),
    );
    expect(picked).toEqual({ ok: true, query: 'status=draft&status=active&cursor=abc&limit=200' });
  });

  it.each([
    ['party=Acme', 'party is not a parameter of this list.'],
    ['limit=0', 'limit is 1 to 200.'],
    ['limit=500', 'limit is 1 to 200.'],
    ['status=DROP%20TABLE', 'status is not a status.'],
    ['cursor=', 'cursor is empty or too long.'],
  ])('refuses %s', (query, error) => {
    expect(pickListQuery(new URLSearchParams(query))).toEqual({ ok: false, error });
  });
});

describe('the calls', () => {
  it('lists, reads and passes a success through with success: true', async () => {
    const { call, calls } = rest({ status: 200, body: { items: [], next_cursor: null } });
    expect(await listAgreements(call, 'limit=200')).toEqual({
      status: 200,
      body: { success: true, items: [], next_cursor: null },
    });
    await readAgreement(call, ID);
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([
      'GET agreements?limit=200',
      `GET agreements/${ID}`,
    ]);
  });

  it('saves the terms alone, with If-Match when the version is known', async () => {
    const { call, calls } = rest({ status: 200, body: { id: ID, version: 4 } });
    await saveTerms(call, ID, [{ type: 'uptime' }], 3);
    await saveTerms(call, ID, [], null);
    expect(calls).toEqual([
      {
        method: 'PATCH',
        path: `agreements/${ID}`,
        body: { terms: [{ type: 'uptime' }] },
        headers: { 'If-Match': '"v3"' },
      },
      { method: 'PATCH', path: `agreements/${ID}`, body: { terms: [] }, headers: undefined },
    ]);
  });

  it('passes a refusal through with REST’s status, message and code', async () => {
    const { call } = rest({
      status: 412,
      body: {
        detail: {
          code: 'precondition_failed',
          message: 'The agreement is at version 4.',
          current_version: 4,
        },
      },
    });
    expect(await saveTerms(call, ID, [], 3)).toEqual({
      status: 412,
      body: {
        success: false,
        error: 'The agreement is at version 4.',
        code: 'precondition_failed',
      },
    });
  });

  it('answers 503 when REST cannot be reached', async () => {
    const { call } = rest(null);
    expect(await readAgreement(call, ID)).toEqual({
      status: 503,
      body: { success: false, error: AGREEMENTS_UNAVAILABLE },
    });
  });
});
