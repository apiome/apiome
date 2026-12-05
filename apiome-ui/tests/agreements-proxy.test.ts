/**
 * @jest-environment node
 */
/**
 * The agreements BFF — CAG-1.2 (#6976): what reaches apiome-rest, and how its answers come back.
 */

import {
  AGREEMENTS_UNAVAILABLE,
  listAgreements,
  listConsent,
  listRenewals,
  listUsageLogs,
  listShareableSchemas,
  optOutRenewal,
  readRenewal,
  readUsage,
  readUsageCompliance,
  readUsageSettings,
  renewAgreement,
  saveRenewalConfig,
  saveUsageSettings,
  readConsentGrant,
  readConsentStatus,
  readDataSharing,
  recordConsent,
  revokeConsent,
  saveDataSharing,
  listRecallNotices,
  acknowledgeRecall,
  confirmRecallDeletion,
  pickListQuery,
  readDashboard,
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

  it('sends a dashboard view on, and leaves the default out (CAG-1.6)', () => {
    expect(pickListQuery(new URLSearchParams('view=expiring&limit=200'))).toEqual({
      ok: true,
      query: 'view=expiring&limit=200',
    });
    expect(pickListQuery(new URLSearchParams('view=violations&status=violated'))).toEqual({
      ok: true,
      query: 'status=violated&view=violations',
    });
    expect(pickListQuery(new URLSearchParams('view=all&limit=50'))).toEqual({
      ok: true,
      query: 'limit=50',
    });
  });

  it.each([
    ['party=Acme', 'party is not a parameter of this list.'],
    ['limit=0', 'limit is 1 to 200.'],
    ['limit=500', 'limit is 1 to 200.'],
    ['status=DROP%20TABLE', 'status is not a status.'],
    ['cursor=', 'cursor is empty or too long.'],
    ['view=drafts', 'view is all, expiring or violations.'],
    ['view=', 'view is all, expiring or violations.'],
  ])('refuses %s', (query, error) => {
    expect(pickListQuery(new URLSearchParams(query))).toEqual({ ok: false, error });
  });
});

describe('the dashboard counts (CAG-1.6)', () => {
  const COUNTS = {
    total: 12,
    active: 7,
    expiring_this_month: 2,
    expiring_soon: 4,
    violations: 1,
    as_of: '2026-12-04',
  };

  it('reads them from REST', async () => {
    const { call, calls } = rest({ status: 200, body: COUNTS });
    expect(await readDashboard(call)).toEqual({ status: 200, body: { success: true, ...COUNTS } });
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual(['GET agreements/dashboard']);
  });

  it('passes a refusal and an unreachable REST through', async () => {
    const refused = rest({ status: 403, body: { detail: 'Missing permission agreements:view.' } });
    const answer = await readDashboard(refused.call);
    expect(answer.status).toBe(403);
    expect(answer.body).toMatchObject({ success: false });
    expect(await readDashboard(rest(null).call)).toEqual({
      status: 503,
      body: { success: false, error: AGREEMENTS_UNAVAILABLE },
    });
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

describe('data sharing (CAG-2.1)', () => {
  it('lists the shareable schemas with the checked query', async () => {
    const { call, calls } = rest({ status: 200, body: { items: [], next_cursor: null } });
    const answer = await listShareableSchemas(call, 'q=cust');
    expect(calls).toEqual([
      { method: 'GET', path: 'agreements/shareable-schemas?q=cust', body: undefined, headers: undefined },
    ]);
    expect(answer).toEqual({ status: 200, body: { success: true, items: [], next_cursor: null } });
    await listShareableSchemas(call, '');
    expect(calls[1].path).toBe('agreements/shareable-schemas');
  });

  it('reads the definition and replaces it under If-Match', async () => {
    const { call, calls } = rest({ status: 200, body: { agreement_id: ID, version: 4, elements: [] } });
    await readDataSharing(call, ID);
    await saveDataSharing(call, ID, [], 3);
    await saveDataSharing(call, ID, [], null);
    expect(calls).toEqual([
      { method: 'GET', path: `agreements/${ID}/data-sharing`, body: undefined, headers: undefined },
      { method: 'PUT', path: `agreements/${ID}/data-sharing`, body: { elements: [] }, headers: { 'If-Match': '"v3"' } },
      { method: 'PUT', path: `agreements/${ID}/data-sharing`, body: { elements: [] }, headers: undefined },
    ]);
  });

  it('passes an unknown property refusal through with its names', async () => {
    const { call } = rest({
      status: 422,
      body: { detail: { code: 'unknown_properties', message: 'Customer has no properties named ssn.', names: ['ssn'] } },
    });
    const answer = await saveDataSharing(call, ID, [], 3);
    expect(answer.status).toBe(422);
    expect(answer.body).toMatchObject({ success: false, code: 'unknown_properties', names: ['ssn'] });
  });
});

describe('consent (CAG-2.2)', () => {
  const GRANT = 'c0a50000-0000-4000-8000-000000000001';

  it('lists, reads the status and one grant at their REST paths', async () => {
    const { call, calls } = rest({ status: 200, body: { items: [], next_cursor: null } });
    await listConsent(call, ID, 'status=active');
    await listConsent(call, ID, '');
    await readConsentStatus(call, ID);
    await readConsentGrant(call, ID, GRANT);
    expect(calls.map((entry) => `${entry.method} ${entry.path}`)).toEqual([
      `GET agreements/${ID}/consent?status=active`,
      `GET agreements/${ID}/consent`,
      `GET agreements/${ID}/consent/status`,
      `GET agreements/${ID}/consent/${GRANT}`,
    ]);
  });

  it('records and revokes with their bodies', async () => {
    const { call, calls } = rest({ status: 201, body: { id: GRANT } });
    const answer = await recordConsent(call, ID, { granting_party: 'Northwind' });
    expect(answer).toEqual({ status: 201, body: { success: true, id: GRANT } });
    await revokeConsent(call, ID, GRANT, { reason: 'Withdrawn', recall_deadline_days: 14 });
    expect(calls[0]).toEqual({
      method: 'POST',
      path: `agreements/${ID}/consent`,
      body: { granting_party: 'Northwind' },
      headers: undefined,
    });
    expect(calls[1]).toEqual({
      method: 'POST',
      path: `agreements/${ID}/consent/${GRANT}/revoke`,
      body: { reason: 'Withdrawn', recall_deadline_days: 14 },
      headers: undefined,
    });
  });

  it('passes a refusal and an unreachable REST through', async () => {
    const refused = await revokeConsent(
      rest({ status: 409, body: { detail: { code: 'consent_not_active', message: 'Already revoked.' } } }).call,
      ID,
      GRANT,
      { reason: 'x' },
    );
    expect(refused.status).toBe(409);
    const down = await readConsentStatus(rest(null).call, ID);
    expect(down).toEqual({ status: 503, body: { success: false, error: AGREEMENTS_UNAVAILABLE } });
  });
});

describe('recall (CAG-2.5)', () => {
  const NOTICE = '70000000-0000-4000-8000-000000000001';
  const GRANT = 'c0a50000-0000-4000-8000-000000000001';

  it('reaches the recall routes with their bodies', async () => {
    const { call, calls } = rest({ status: 200, body: { id: NOTICE } });
    await listRecallNotices(call, ID, 'state=all&limit=200');
    await listRecallNotices(call, ID, '');
    await acknowledgeRecall(call, ID, NOTICE, { party: 'Globex' });
    await confirmRecallDeletion(call, ID, GRANT, { party: 'Globex', evidence_url: 'https://x.example/1' });
    expect(calls.map((entry) => `${entry.method} ${entry.path}`)).toEqual([
      `GET agreements/${ID}/recall-notices?state=all&limit=200`,
      `GET agreements/${ID}/recall-notices`,
      `POST agreements/${ID}/recall-notices/${NOTICE}/acknowledge`,
      `POST agreements/${ID}/consent/${GRANT}/confirm-deletion`,
    ]);
    expect(calls[2].body).toEqual({ party: 'Globex' });
    expect(calls[3].body).toEqual({ party: 'Globex', evidence_url: 'https://x.example/1' });
  });

  it('passes a refusal through', async () => {
    const refused = await acknowledgeRecall(
      rest({ status: 422, body: { detail: { code: 'unknown_consumer_party', message: 'No.' } } }).call,
      ID,
      NOTICE,
      { party: 'Acme' },
    );
    expect(refused.status).toBe(422);
  });
});

describe('renewal (CAG-2.3)', () => {
  it('reaches the renewal routes with their bodies', async () => {
    const { call, calls } = rest({ status: 200, body: { mode: 'auto' } });
    await readRenewal(call, ID);
    await saveRenewalConfig(call, ID, { mode: 'auto', notice_days: [30], decision_days: 14 });
    await renewAgreement(call, ID, { reason: 'New year' });
    await optOutRenewal(call, ID, { party: 'Globex' });
    await listRenewals(call, ID, 'limit=20');
    await listRenewals(call, ID, '');
    expect(calls.map((entry) => `${entry.method} ${entry.path}`)).toEqual([
      `GET agreements/${ID}/renewal-config`,
      `PUT agreements/${ID}/renewal-config`,
      `POST agreements/${ID}/renew`,
      `POST agreements/${ID}/opt-out-renewal`,
      `GET agreements/${ID}/renewals?limit=20`,
      `GET agreements/${ID}/renewals`,
    ]);
    expect(calls[1].body).toEqual({ mode: 'auto', notice_days: [30], decision_days: 14 });
    expect(calls[3].body).toEqual({ party: 'Globex' });
  });

  it('passes a refusal and an unreachable REST through', async () => {
    const refused = await optOutRenewal(
      rest({ status: 409, body: { detail: { code: 'not_auto_renewing', message: 'Manual.' } } }).call,
      ID,
      { party: 'Globex' },
    );
    expect(refused.status).toBe(409);
    const down = await readRenewal(rest(null).call, ID);
    expect(down).toEqual({ status: 503, body: { success: false, error: AGREEMENTS_UNAVAILABLE } });
  });
});

describe('usage (CAG-2.4)', () => {
  it('reaches the usage routes with their queries and body', async () => {
    const { call, calls } = rest({ status: 200, body: { status: 'green' } });
    await readUsage(call, ID, 'from=2026-11-05&to=2026-12-04');
    await readUsage(call, ID, '');
    await readUsageCompliance(call, ID, 'to=2026-12-04');
    await listUsageLogs(call, ID, 'access_type=export&limit=25');
    await readUsageSettings(call, ID);
    await saveUsageSettings(call, ID, { archive_days: 90 });
    expect(calls.map((entry) => `${entry.method} ${entry.path}`)).toEqual([
      `GET agreements/${ID}/usage?from=2026-11-05&to=2026-12-04`,
      `GET agreements/${ID}/usage`,
      `GET agreements/${ID}/usage/compliance?to=2026-12-04`,
      `GET agreements/${ID}/usage/logs?access_type=export&limit=25`,
      `GET agreements/${ID}/usage/settings`,
      `PUT agreements/${ID}/usage/settings`,
    ]);
    expect(calls[5].body).toEqual({ archive_days: 90 });
  });

  it('passes a refusal and an unreachable REST through', async () => {
    const refused = await readUsage(
      rest({ status: 422, body: { detail: { code: 'invalid_range', message: 'Too long.' } } }).call,
      ID,
      'from=2020-01-01',
    );
    expect(refused.status).toBe(422);
    const down = await readUsageSettings(rest(null).call, ID);
    expect(down).toEqual({ status: 503, body: { success: false, error: AGREEMENTS_UNAVAILABLE } });
  });
});
