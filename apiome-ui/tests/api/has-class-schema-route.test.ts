/**
 * @jest-environment node
 *
 * `POST /api/database/versions/has-class-schema` — which revisions have a frozen schema, with the
 * ids in the body (RCU-55, #7859). The GET form put every id in one query string, which exceeds
 * the header limits at a few hundred revisions.
 *
 * Runs under the node environment: `next/server` needs the WHATWG `Request`/`Response` globals.
 *
 * The route is a direct database read, so what it refuses matters as much as what it returns:
 *
 *   1. **A signed-out or tenant-less caller is refused** before the database is touched.
 *   2. **The tenant comes from the session**, never from the body — a revision of another tenant
 *      reads as `false`, because the query joins on the session's tenant.
 *   3. **A body that is not `{ versionIds: string[] }` is a 400**, and an id that is not a UUID
 *      answers `false` without reaching the `::uuid[]` cast, which would abort the statement.
 *   4. A thrown read is a 500, and GET still answers as before.
 */

import { describe, test, expect, jest, beforeEach } from '@jest/globals';

jest.mock('@lib/auth/server-session', () => ({
  getAuthSession: jest.fn(),
}));

jest.mock('@lib/db/helper-database', () => ({
  getVersionHasClassSchemaMap: jest.fn(),
}));

import { NextRequest } from 'next/server';
import { getAuthSession } from '@lib/auth/server-session';
import { getVersionHasClassSchemaMap } from '@lib/db/helper-database';
import { GET, POST } from '@/app/api/database/versions/has-class-schema/route';

const mockSession = getAuthSession as unknown as jest.Mock;
const mockMap = getVersionHasClassSchemaMap as unknown as jest.Mock;

const TENANT = '550e8400-e29b-41d4-a716-446655440000';
const FROZEN = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const DRAFT = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const USER = { user_id: '660e8400-e29b-41d4-a716-446655440001', current_tenant_id: TENANT };
const URL = 'http://localhost/api/database/versions/has-class-schema';

/** Call the POST handler with a JSON body (or a raw string, to send something unparseable). */
function post(body: unknown): Promise<Response> {
  return POST(
    new NextRequest(URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: typeof body === 'string' ? body : JSON.stringify(body),
    })
  ) as unknown as Promise<Response>;
}

beforeEach(() => {
  jest.clearAllMocks();
  jest.spyOn(console, 'error').mockImplementation(() => {});
  mockSession.mockResolvedValue({ user: USER } as never);
  mockMap.mockImplementation((async (ids: string[]) =>
    Object.fromEntries(ids.map((id) => [id, id === FROZEN]))) as never);
});

describe('POST /api/database/versions/has-class-schema', () => {
  test('answers the map for the ids in the body, within the session tenant', async () => {
    const response = await post({ versionIds: [FROZEN, DRAFT] });
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ success: true, map: { [FROZEN]: true, [DRAFT]: false } });
    expect(mockMap).toHaveBeenCalledWith([FROZEN, DRAFT], TENANT);
  });

  test('takes a list far longer than a query string could carry', async () => {
    const ids = Array.from({ length: 2000 }, (_, i) => `cccccccc-cccc-4ccc-8ccc-${String(i).padStart(12, '0')}`);
    const response = await post({ versionIds: ids });
    expect(response.status).toBe(200);
    expect(Object.keys((await response.json()).map)).toHaveLength(2000);
  });

  test('takes the tenant from the session, not from the body (wrong tenant)', async () => {
    await post({ versionIds: [FROZEN], tenantId: '99999999-9999-4999-8999-999999999999' });
    expect(mockMap).toHaveBeenCalledWith([FROZEN], TENANT);
  });

  test('refuses a signed-out caller before reading anything', async () => {
    mockSession.mockResolvedValue(null as never);
    const response = await post({ versionIds: [FROZEN] });
    expect(response.status).toBe(401);
    expect(mockMap).not.toHaveBeenCalled();
  });

  test('refuses a caller with no tenant selected', async () => {
    mockSession.mockResolvedValue({ user: { user_id: USER.user_id } } as never);
    const response = await post({ versionIds: [FROZEN] });
    expect(response.status).toBe(400);
    expect(mockMap).not.toHaveBeenCalled();
  });

  test.each([
    ['no versionIds', {}],
    ['versionIds that is a string', { versionIds: FROZEN }],
    ['a non-string id', { versionIds: [FROZEN, 7] }],
    ['a body that is not JSON', 'not json'],
  ])('answers 400 for %s', async (_name, body) => {
    const response = await post(body);
    expect(response.status).toBe(400);
    expect((await response.json()).success).toBe(false);
    expect(mockMap).not.toHaveBeenCalled();
  });

  test('answers false for an id that is not a UUID, without sending it to the database', async () => {
    const response = await post({ versionIds: [FROZEN, 'not-a-uuid', ` ${FROZEN} `, ''] });
    expect(await response.json()).toEqual({ success: true, map: { [FROZEN]: true, 'not-a-uuid': false } });
    expect(mockMap).toHaveBeenCalledWith([FROZEN], TENANT);
  });

  test('answers 500 when the read throws', async () => {
    mockMap.mockRejectedValue(new Error('connection reset') as never);
    const response = await post({ versionIds: [FROZEN] });
    expect(response.status).toBe(500);
    expect(await response.json()).toEqual({ success: false, error: 'connection reset' });
  });
});

describe('GET /api/database/versions/has-class-schema', () => {
  test('still answers a short list from the query string', async () => {
    const response = (await GET(new NextRequest(`${URL}?versionIds=${FROZEN},${DRAFT}`))) as unknown as Response;
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ success: true, map: { [FROZEN]: true, [DRAFT]: false } });
    expect(mockMap).toHaveBeenCalledWith([FROZEN, DRAFT], TENANT);
  });

  test('refuses a signed-out caller', async () => {
    mockSession.mockResolvedValue(null as never);
    const response = (await GET(new NextRequest(`${URL}?versionIds=${FROZEN}`))) as unknown as Response;
    expect(response.status).toBe(401);
    expect(mockMap).not.toHaveBeenCalled();
  });
});
