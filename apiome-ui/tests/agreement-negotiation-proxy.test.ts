/**
 * @jest-environment node
 */
/**
 * The negotiation BFF — CAG-1.4 (#6978): what reaches apiome-rest, and how its answers come back.
 */

import {
  AGREEMENTS_UNAVAILABLE,
  approveVersion,
  createComment,
  listComments,
  listEvents,
  moveAgreement,
  proposeRevision,
  readApprovals,
  readVersion,
} from '../lib/agreements-proxy';
import type { RestCall } from '../lib/contracts-proxy';

const ID = '00000000-0000-4000-8000-000000000001';

/** A REST double that records its calls and answers `answer`. */
function rest(answer: { status: number; body: unknown } | null) {
  const calls: {
    method: string;
    path: string;
    body: unknown;
    headers: unknown;
  }[] = [];
  const call: RestCall = async (method, path, body, headers) => {
    calls.push({ method, path, body, headers });
    return answer;
  };
  return { call, calls };
}

describe('the negotiation calls', () => {
  it('lists comments with the checked query', async () => {
    const { call, calls } = rest({
      status: 200,
      body: { items: [], next_cursor: null },
    });
    const answer = await listComments(call, ID, 'limit=200&term_id=term-1');
    expect(calls).toEqual([
      {
        method: 'GET',
        path: `agreements/${ID}/comments?limit=200&term_id=term-1`,
        body: undefined,
        headers: undefined,
      },
    ]);
    expect(answer).toEqual({
      status: 200,
      body: { success: true, items: [], next_cursor: null },
    });
    await listComments(call, ID, '');
    expect(calls[1].path).toBe(`agreements/${ID}/comments`);
  });

  it('posts a comment and passes 201 through', async () => {
    const { call, calls } = rest({
      status: 201,
      body: { id: 'c1', body: 'Hi' },
    });
    const answer = await createComment(call, ID, {
      body: 'Hi',
      term_id: 'term-1',
    });
    expect(calls[0]).toMatchObject({
      method: 'POST',
      path: `agreements/${ID}/comments`,
      body: { body: 'Hi', term_id: 'term-1' },
    });
    expect(answer).toEqual({
      status: 201,
      body: { success: true, id: 'c1', body: 'Hi' },
    });
  });

  it('proposes under If-Match when the version is known', async () => {
    const { call, calls } = rest({ status: 200, body: { id: ID, version: 4 } });
    await proposeRevision(call, ID, { terms: [], summary: 'Why' }, 3);
    await proposeRevision(call, ID, { terms: [] }, null);
    expect(calls[0]).toEqual({
      method: 'POST',
      path: `agreements/${ID}/propose`,
      body: { terms: [], summary: 'Why' },
      headers: { 'If-Match': '"v3"' },
    });
    expect(calls[1].headers).toBeUndefined();
  });

  it('records an approval and reads the checklist', async () => {
    const { call, calls } = rest({
      status: 200,
      body: { version: 3, complete: false },
    });
    await approveVersion(call, ID, { party: 'Globex', version: 3 });
    await readApprovals(call, ID);
    expect(calls.map((entry) => [entry.method, entry.path, entry.body])).toEqual([
      ['POST', `agreements/${ID}/approve`, { party: 'Globex', version: 3 }],
      ['GET', `agreements/${ID}/approvals`, undefined],
    ]);
  });

  it('moves the agreement with or without a reason', async () => {
    const { call, calls } = rest({
      status: 200,
      body: { id: ID, status: 'in_review' },
    });
    await moveAgreement(call, ID, 'submit', null);
    await moveAgreement(call, ID, 'activate', { reason: 'Signed off' });
    expect(calls.map((entry) => [entry.path, entry.body])).toEqual([
      [`agreements/${ID}/submit`, undefined],
      [`agreements/${ID}/activate`, { reason: 'Signed off' }],
    ]);
  });

  it('reads the events and one version', async () => {
    const { call, calls } = rest({ status: 200, body: { items: [] } });
    await listEvents(call, ID);
    await readVersion(call, ID, 2);
    expect(calls.map((entry) => entry.path)).toEqual([
      `agreements/${ID}/events?limit=200`,
      `agreements/${ID}/versions/2`,
    ]);
  });
});

describe('refusals', () => {
  it('keeps the parties an activation is waiting for', async () => {
    const { call } = rest({
      status: 409,
      body: {
        detail: {
          code: 'approvals_incomplete',
          message: 'Version 2 is not approved by every required party; waiting for Globex.',
          status: 'in_review',
          missing: ['Globex'],
          version: 2,
        },
      },
    });
    const answer = await moveAgreement(call, ID, 'activate', null);
    expect(answer.status).toBe(409);
    expect(answer.body).toMatchObject({
      success: false,
      code: 'approvals_incomplete',
      error: 'Version 2 is not approved by every required party; waiting for Globex.',
      missing: ['Globex'],
    });
  });

  it('passes a stale proposal through as 412 and a refused comment as 422', async () => {
    const stale = rest({
      status: 412,
      body: {
        detail: {
          code: 'precondition_failed',
          message: 'Reload.',
          current_version: 5,
        },
      },
    });
    expect((await proposeRevision(stale.call, ID, { terms: [] }, 4)).status).toBe(412);
    const unknown = rest({
      status: 422,
      body: {
        detail: { code: 'unknown_term', message: 'No clause with that id.' },
      },
    });
    const answer = await createComment(unknown.call, ID, {
      body: 'Hi',
      term_id: 'x',
    });
    expect(answer).toEqual({
      status: 422,
      body: {
        success: false,
        code: 'unknown_term',
        error: 'No clause with that id.',
      },
    });
  });

  it('answers 503 when REST is unreachable', async () => {
    const { call } = rest(null);
    expect(await readApprovals(call, ID)).toEqual({
      status: 503,
      body: { success: false, error: AGREEMENTS_UNAVAILABLE },
    });
  });
});
