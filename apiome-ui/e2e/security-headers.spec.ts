import { test, expect } from '@playwright/test';

/**
 * Security response headers E2E (RCU-15, #7819).
 *
 * The Jest suite (`tests/security-headers.test.ts`) checks what `lib/security-headers.ts` builds
 * and that `next.config.ts` hands it to `headers()`. This suite checks the half Jest cannot see:
 * that a running app really sends the headers, and no longer sends `X-Powered-By`.
 *
 * Requires the app to be running (`PLAYWRIGHT_BASE_URL`, default `http://localhost:3000`). It
 * needs no session: `/login` renders signed out, and the API probe only reads response headers.
 */

/** Signed-out routes to probe: a page and an API route. */
const ROUTES = ['/login', '/api/auth/get-session'];

for (const route of ROUTES) {
  test(`${route} sends the security headers`, async ({ request }) => {
    const response = await request.get(route, { maxRedirects: 0 });
    const headers = response.headers();

    expect(headers['content-security-policy']).toBe("frame-ancestors 'none'");
    expect(headers['content-security-policy-report-only']).toContain("default-src 'self'");
    expect(headers['x-frame-options']).toBe('DENY');
    expect(headers['strict-transport-security']).toContain('max-age=');
    expect(headers['x-content-type-options']).toBe('nosniff');
    expect(headers['referrer-policy']).toBe('strict-origin-when-cross-origin');
    expect(headers['permissions-policy']).toContain('camera=()');
    expect(headers['x-robots-tag']).toBe('noindex, nofollow');
    expect(headers['x-powered-by']).toBeUndefined();
  });
}

test('the test-drive viewer keeps its own same-origin framing policy', async ({ request }) => {
  const response = await request.get('/test-drive/openapi?viewer=swagger-ui');
  const headers = response.headers();

  expect(headers['content-security-policy']).toContain("frame-ancestors 'self'");
  expect(headers['x-frame-options']).toBeUndefined();
  expect(headers['referrer-policy']).toBe('no-referrer');
  expect(headers['x-robots-tag']).toBe('noindex, nofollow');
});

test('/robots.txt asks every crawler to stay out, signed out', async ({ request }) => {
  const response = await request.get('/robots.txt', { maxRedirects: 0 });

  expect(response.status()).toBe(200);
  expect(response.headers()['content-type']).toContain('text/plain');
  expect(await response.text()).toMatch(/User-Agent: \*\nDisallow: \/\n/i);
});
