/**
 * A stalled apiome-rest does not hang Browse (RCB-24, #7603).
 *
 * Before the fix the server-side calls had no deadline, so each request waited minutes for a REST API
 * that accepted the connection and never answered. These tests drive the real handlers against a real
 * server that stalls, either before its headers or in the middle of the body. `AbortSignal.timeout`
 * is shortened, so a call that sets a deadline answers at once and one that does not runs into the
 * test's own time limit.
 */

import { createServer, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { NextRequest } from 'next/server';
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

const SESSION = `acme:prs_${'a'.repeat(43)}`;

vi.mock('next/headers', () => ({ cookies: async () => ({ get: () => ({ value: SESSION }) }) }));

import { forwardFeedback } from '../../src/app/api/portal/feedback/proxy';
import { POST as exchangeSession } from '../../src/app/portal/auth/session/route';
import { getReaderSession } from '../../src/app/portal/readerSession';
import { POST as signOut } from '../../src/app/portal/sign-out/route';
import { GET as changelog } from '../../src/app/tenant/[tenantSlug]/[projectSlug]/changelog.md/route';
import { GET as agentsJson } from '../../src/app/tenant/[tenantSlug]/agents.json/route';
import { GET as llmsTxt } from '../../src/app/tenant/[tenantSlug]/llms.txt/route';
import { READER_SESSION_COOKIE } from '../portal/session';

const SITE = 'https://browse.example.com';
/** The longest a test may take: far above the shortened deadline, far below undici's own. */
const TEST_LIMIT_MS = 3_000;

let server: Server;
let stallAt: 'headers' | 'body';
let received: string[];

beforeAll(async () => {
  server = createServer((request, response) => {
    received.push(`${request.method} ${request.url?.split('?')[0]}`);
    if (stallAt === 'body') {
      response.writeHead(200, { 'Content-Type': 'application/json' });
      response.write('{"partial":');
    }
    // Never ended: the connection stays open until the caller gives up.
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
});

afterAll(async () => {
  server.closeAllConnections();
  await new Promise((resolve) => server.close(resolve));
});

beforeEach(() => {
  received = [];
  const { port } = server.address() as AddressInfo;
  vi.stubEnv('APIOME_REST_INTERNAL_BASE_URL', `http://127.0.0.1:${port}/v1`);
  const timeout = AbortSignal.timeout.bind(AbortSignal);
  vi.spyOn(AbortSignal, 'timeout').mockImplementation(() => timeout(100));
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
});

/** A same-origin form post from a signed-in reader. */
function readerPost(path: string, body?: BodyInit): NextRequest {
  return new NextRequest(`${SITE}${path}`, {
    method: 'POST',
    headers: { origin: SITE, cookie: `${READER_SESSION_COOKIE}=${SESSION}` },
    body,
  });
}

describe.each(['headers', 'body'] as const)('apiome-rest stalls before the end of its %s', (stage) => {
  beforeEach(() => {
    stallAt = stage;
  });

  it('reads the visitor as signed out', { timeout: TEST_LIMIT_MS }, async () => {
    expect(await getReaderSession('acme')).toBeNull();
    expect(received).toEqual(['GET /v1/portal/acme/auth/me']);
  });

  it('sends a sign-in to the error page', { timeout: TEST_LIMIT_MS }, async () => {
    const form = new URLSearchParams({ tenant: 'acme', token: 'pml_x' });
    const response = await exchangeSession(readerPost('/portal/auth/session', form));
    expect(response.status).toBe(303);
    expect(response.headers.get('location')).toBe(`${SITE}/portal/auth/error?tenant=acme&reason=invalid`);
    expect(received).toEqual(['POST /v1/portal/acme/auth/exchange']);
  });

  it('answers a feedback call with 502', { timeout: TEST_LIMIT_MS }, async () => {
    const response = await forwardFeedback(
      readerPost('/api/portal/feedback/acme/payments/1.0.0', '{}'),
      { tenant: 'acme', project: 'payments', version: '1.0.0' },
      'POST',
    );
    expect(response.status).toBe(502);
    expect((await response.json()).detail.code).toBe('feedback-unavailable');
    expect(received).toHaveLength(1);
  });

  it.each([
    ['agents.json', agentsJson],
    ['llms.txt', llmsTxt],
  ])('answers %s with 502', { timeout: TEST_LIMIT_MS }, async (kind, GET) => {
    const response = await GET(new Request(`${SITE}/tenant/acme/${kind}`), {
      params: Promise.resolve({ tenantSlug: 'acme' }),
    });
    expect(response.status).toBe(502);
    expect(response.headers.get('cache-control')).toBeNull();
    expect(received).toEqual([`GET /v1/browse/tenants/acme/${kind}`]);
  });

  it('answers changelog.md with 502', { timeout: TEST_LIMIT_MS }, async () => {
    const response = await changelog(new Request(`${SITE}/tenant/acme/payments/changelog.md`), {
      params: Promise.resolve({ tenantSlug: 'acme', projectSlug: 'payments' }),
    });
    expect(response.status).toBe(502);
    expect(received).toHaveLength(1);
  });
});

describe('sign-out while apiome-rest stalls', () => {
  it('clears the cookie and returns to the portal', { timeout: TEST_LIMIT_MS }, async () => {
    stallAt = 'headers';
    const response = await signOut(readerPost('/portal/sign-out'));
    expect(response.status).toBe(303);
    expect(response.headers.get('location')).toBe(`${SITE}/tenant/acme`);
    expect(response.cookies.get(READER_SESSION_COOKIE)).toMatchObject({ value: '', expires: new Date(0) });
    expect(received).toEqual(['POST /v1/portal/acme/auth/sign-out']);
  });
});
