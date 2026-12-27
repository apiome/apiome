/**
 * Browse's public address comes from `BROWSE_PUBLIC_URL`, never from the request (RCB-9, #7588).
 *
 * Each route is called the way a production server behind a proxy sees it: `request.url` carries the
 * internal address, and the `Host` headers are whatever the client sent.
 */

import type { Metadata } from 'next';
import { NextRequest } from 'next/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { exchangeToken, signOutReader, requestHeaders } = vi.hoisted(() => ({
  exchangeToken: vi.fn(),
  signOutReader: vi.fn(),
  requestHeaders: { value: new Headers() },
}));

vi.mock('next/headers', () => ({ headers: async () => requestHeaders.value }));
vi.mock('../../../lib/portal/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../lib/portal/api')>()),
  exchangeToken,
  signOutReader,
}));
vi.mock('../../../lib/db/db', () => ({ default: { query: vi.fn() }, isStatementTimeout: () => false }));
vi.mock('../../../lib/db/identity', () => ({ getPublicProjectIdentity: async () => ({ name: 'Payments' }) }));
vi.mock('../../../lib/db/changelogs', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../lib/db/changelogs')>()),
  getFeedValidator: async () => ({ projectId: 'p-1', projectName: 'Payments', versionCount: 1, changedAt: null }),
  getFeedRows: async () => [],
}));

import { POST as postFeedback } from '../api/portal/feedback/[tenant]/[project]/[version]/threads/route';
import { POST as signIn } from '../portal/auth/session/route';
import { POST as signOut } from '../portal/sign-out/route';
import { GET as feedJson } from '../tenant/[tenantSlug]/[projectSlug]/changelog.json/route';
import { GET as feedXml } from '../tenant/[tenantSlug]/[projectSlug]/changelog.xml/route';
import { generateMetadata } from '../tenant/[tenantSlug]/[projectSlug]/changelog/page';
import { GET as agentsJson } from '../tenant/[tenantSlug]/agents.json/route';
import { GET as llmsTxt } from '../tenant/[tenantSlug]/llms.txt/route';

const INTERNAL = 'http://0.0.0.0:3003';
const PUBLIC_ORIGIN = 'https://apis.example.com';
const PUBLIC_URL = `${PUBLIC_ORIGIN}/browse`;
const FORGED = { host: 'evil.example', 'x-forwarded-host': 'evil.example', 'x-forwarded-proto': 'https' };
const SESSION = `acme:prs_${'a'.repeat(43)}`;

const project = { params: Promise.resolve({ tenantSlug: 'acme', projectSlug: 'payments' }) };
const tenant = { params: Promise.resolve({ tenantSlug: 'acme' }) };
const thread = { params: Promise.resolve({ tenant: 'acme', project: 'payments', version: '1.0.0' }) };

const upstream = vi.fn();

/** A GET with forged host headers. */
const get = (path: string) => new NextRequest(`${INTERNAL}/browse${path}`, { headers: FORGED });

/** A form POST from `origin`, with a signed-in reader's cookie. */
function post(path: string, origin: string | null, form: Record<string, string> = {}): NextRequest {
  return new NextRequest(`${INTERNAL}/browse${path}`, {
    method: 'POST',
    headers: { ...FORGED, ...(origin ? { origin } : {}), cookie: `apiome_reader_session=${SESSION}` },
    body: new URLSearchParams(form),
  });
}

const signInPost = (origin: string | null) =>
  signIn(post('/portal/auth/session', origin, { tenant: 'acme', token: 'x'.repeat(8) }));

/** Have the token exchange succeed and ask to land on `returnTo`. */
function grant(returnTo: string | null): void {
  exchangeToken.mockResolvedValue({
    ok: true,
    grant: { session_token: `prs_${'a'.repeat(43)}`, expires_at: '2099-01-01T00:00:00Z', return_to: returnTo },
  });
}

/** The `site_url` the last manifest request passed to the REST API. */
const siteUrlSent = () => new URL(String(upstream.mock.calls.at(-1)?.[0])).searchParams.get('site_url');

beforeEach(() => {
  vi.stubEnv('NODE_ENV', 'production');
  vi.stubEnv('NEXT_PUBLIC_BASE_PATH', '/browse');
  vi.stubEnv('BROWSE_PUBLIC_URL', PUBLIC_URL);
  vi.stubEnv('NEXT_PUBLIC_REST_API_BASE_URL', 'https://api.example.com/v1');
  vi.stubGlobal('fetch', upstream);
  upstream.mockReset();
  upstream.mockImplementation(async () => new Response('{}', { status: 200 }));
  exchangeToken.mockReset();
  signOutReader.mockReset();
  requestHeaders.value = new Headers(FORGED);
  grant('/tenant/acme/payments?tab=feedback');
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe('with BROWSE_PUBLIC_URL set', () => {
  it('asks for manifests whose links start at the public address, whatever the Host', async () => {
    expect((await llmsTxt(get('/tenant/acme/llms.txt'), tenant)).status).toBe(200);
    expect(siteUrlSent()).toBe(PUBLIC_URL);
    await agentsJson(get('/tenant/acme/agents.json'), tenant);
    expect(siteUrlSent()).toBe(PUBLIC_URL);
  });

  it('writes feeds that link to the public address, whatever the Host', async () => {
    const xml = await (await feedXml(get('/tenant/acme/payments/changelog.xml'), project)).text();
    expect(xml).toContain(`href="${PUBLIC_URL}/tenant/acme/payments/changelog.xml"`);
    expect(xml).toContain(`<link>${PUBLIC_URL}/tenant/acme/payments</link>`);
    const json = await (await feedJson(get('/tenant/acme/payments/changelog.json'), project)).json();
    expect(json.feed_url).toBe(`${PUBLIC_URL}/tenant/acme/payments/changelog.json`);
    expect(json.home_page_url).toBe(`${PUBLIC_URL}/tenant/acme/payments`);
  });

  it('resolves the changelog page metadata against the public origin, whatever the Host', async () => {
    const metadata: Metadata = await generateMetadata(project);
    expect(String(metadata.metadataBase)).toBe(`${PUBLIC_ORIGIN}/`);
  });

  it('accepts sign-in, sign-out and feedback posts from the public origin behind a proxy', async () => {
    expect((await signInPost(PUBLIC_ORIGIN)).status).toBe(303);
    expect((await signOut(post('/portal/sign-out', PUBLIC_ORIGIN))).status).toBe(303);
    const feedback = post('/api/portal/feedback/acme/payments/1.0.0/threads', PUBLIC_ORIGIN);
    expect((await postFeedback(feedback, thread)).status).toBe(200);
  });

  it.each([null, 'https://evil.example', INTERNAL])('refuses posts from %s', async (origin) => {
    expect((await signInPost(origin)).status).toBe(403);
    expect((await signOut(post('/portal/sign-out', origin))).status).toBe(403);
    const feedback = post('/api/portal/feedback/acme/payments/1.0.0/threads', origin);
    expect((await postFeedback(feedback, thread)).status).toBe(403);
    expect(exchangeToken).not.toHaveBeenCalled();
    expect(signOutReader).not.toHaveBeenCalled();
  });

  it('redirects with a relative Location under the base path', async () => {
    expect((await signInPost(PUBLIC_ORIGIN)).headers.get('location')).toBe(
      '/browse/tenant/acme/payments?tab=feedback'
    );
    expect((await signOut(post('/portal/sign-out', PUBLIC_ORIGIN))).headers.get('location')).toBe(
      '/browse/tenant/acme'
    );
    exchangeToken.mockResolvedValue({ ok: false, reason: 'expired' });
    expect((await signInPost(PUBLIC_ORIGIN)).headers.get('location')).toBe(
      '/browse/portal/auth/error?tenant=acme&reason=expired'
    );
  });

  it.each([
    ['/..//evil.example', '/evil.example'],
    ['/../..//evil.example/x', '/evil.example/x'],
    ['/tenant/acmé?q=a b', '/browse/tenant/acm%C3%A9?q=a%20b'],
    ['//evil.example', '/browse/tenant/acme'],
  ])('keeps a return_to of %s on this site', async (returnTo, location) => {
    grant(returnTo);
    expect((await signInPost(PUBLIC_ORIGIN)).headers.get('location')).toBe(location);
  });

  it('still sets and clears the reader cookie on the redirect', async () => {
    expect((await signInPost(PUBLIC_ORIGIN)).cookies.get('apiome_reader_session')?.value).toBe(SESSION);
    expect((await signOut(post('/portal/sign-out', PUBLIC_ORIGIN))).cookies.get('apiome_reader_session')?.value).toBe('');
  });
});

describe('in production without BROWSE_PUBLIC_URL', () => {
  beforeEach(() => vi.stubEnv('BROWSE_PUBLIC_URL', ''));

  it('never names the request host: site-relative feeds, no site_url, no alternates', async () => {
    const xml = await (await feedXml(get('/tenant/acme/payments/changelog.xml'), project)).text();
    expect(xml).toContain('<link>/browse/tenant/acme/payments</link>');
    expect(xml).not.toContain('evil.example');
    expect(xml).not.toContain('0.0.0.0');
    await llmsTxt(get('/tenant/acme/llms.txt'), tenant);
    expect(siteUrlSent()).toBeNull();
    const metadata = await generateMetadata(project);
    expect(metadata.metadataBase).toBeUndefined();
    expect(metadata.alternates).toBeUndefined();
  });

  it('refuses portal posts, even from the forged host', async () => {
    expect((await signInPost('https://evil.example')).status).toBe(403);
    expect((await signInPost(PUBLIC_ORIGIN)).status).toBe(403);
  });
});

describe('in development without BROWSE_PUBLIC_URL', () => {
  beforeEach(() => {
    vi.stubEnv('NODE_ENV', 'development');
    vi.stubEnv('BROWSE_PUBLIC_URL', '');
  });

  it('uses the address the request was sent to', async () => {
    const local = new NextRequest('http://127.0.0.1:3001/browse/tenant/acme/llms.txt', {
      headers: { host: 'localhost:3001' },
    });
    await llmsTxt(local, tenant);
    expect(siteUrlSent()).toBe('http://localhost:3001/browse');
  });
});
