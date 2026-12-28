/**
 * @jest-environment node
 *
 * The API Library import proxy at the plan's limit (REL-24, #8118): REST refuses the sixth library
 * item before the import starts, and the person importing reads which limit was reached.
 */

import { beforeEach, describe, expect, jest, test } from '@jest/globals';

jest.mock('@lib/rest-auth', () => ({
  createRestAuthHeaders: jest.fn(() => ({ Authorization: 'Bearer test-token' })),
  REST_API_BASE_URL: 'http://rest.test/v1',
}));

jest.mock('@lib/primitives-api-proxy', () => ({
  ...(jest.requireActual('@lib/primitives-api-proxy') as object),
  getAuthenticatedTenantContext: jest.fn(async () => ({
    ok: true,
    user: { user_id: 'u-1', email: 'ada@example.com' },
    tenantSlug: 'acme-corp',
  })),
}));

import { NextRequest } from 'next/server';
import { POST } from '@/app/api/catalog/import/route';

const MESSAGE =
  'You have 5 API Library items, and your free plan allows 5. Projects are not counted. ' +
  'Delete a library item you no longer need, or upgrade your plan, to add another.';
const REMEDIATION = 'Everything you have stays, and you can still add new versions to it.';

let upstream: string[] = [];

beforeEach(() => {
  upstream = [];
  global.fetch = jest.fn(async (input: RequestInfo | URL) => {
    upstream.push(String(input));
    return new Response(
      JSON.stringify({
        detail: {
          code: 'PLAN_LIMIT_REACHED',
          category: 'policy',
          message: MESSAGE,
          remediation: REMEDIATION,
          retriable: false,
        },
      }),
      { status: 403, headers: { 'content-type': 'application/json' } },
    );
  }) as unknown as typeof fetch;
});

describe('POST /api/catalog/import at the plan limit', () => {
  test('keeps REST’s 403 and names the limit that was reached', async () => {
    const response = await POST(
      new NextRequest('http://ui.test/api/catalog/import', {
        method: 'POST',
        body: JSON.stringify({ metadata: { source_kind: 'graphql' }, document_base64: 'dHlwZQ==' }),
      }),
    );
    expect(upstream).toEqual(['http://rest.test/v1/tenants/acme-corp/imports']);
    expect(response.status).toBe(403);
    expect(await response.json()).toEqual({ success: false, error: `${MESSAGE} ${REMEDIATION}` });
  });
});
