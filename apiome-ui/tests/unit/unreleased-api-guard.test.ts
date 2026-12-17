/**
 * @jest-environment node
 */
/**
 * The API half of the release gate — SCP-7 (#8042): while Contract Agreements are held back,
 * every agreement BFF proxy (`/api/agreements/…`, `/api/agreement-templates/…`) answers `404`
 * from the middleware, and `NEXT_PUBLIC_APIOME_PREVIEW_FEATURES=agreements` re-opens them.
 */

import { readdirSync } from 'node:fs';
import { join, relative, sep } from 'node:path';

import { NextRequest } from 'next/server';

import { UNRELEASED_API_PREFIXES, unreleasedApiFeature } from '@lib/unreleased-api-guard';
import { middleware } from '../../src/middleware';

/** The app's API directory. */
const API_DIR = join(__dirname, '..', '..', 'src', 'app', 'api');

/**
 * Every route file under a directory, as the URL path it serves (dynamic segments filled in).
 *
 * @param dir - A directory under {@link API_DIR}.
 * @returns e.g. `/api/agreements/x/consent/x/revoke`.
 */
function routePaths(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) out.push(...routePaths(full));
    else if (entry.name === 'route.ts') {
      const segments = relative(API_DIR, dir)
        .split(sep)
        .map((segment) => (segment.startsWith('[') ? 'x' : segment));
      out.push(`/api/${segments.join('/')}`);
    }
  }
  return out;
}

const AGREEMENT_ROUTES = [
  ...routePaths(join(API_DIR, 'agreements')),
  ...routePaths(join(API_DIR, 'agreement-templates')),
];

const ORIGINAL = process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;

afterEach(() => {
  if (ORIGINAL === undefined) delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
  else process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = ORIGINAL;
});

describe('unreleasedApiFeature', () => {
  it('finds every agreement proxy the app has', () => {
    expect(AGREEMENT_ROUTES.length).toBeGreaterThan(30);
    expect(AGREEMENT_ROUTES).toContain('/api/agreements');
    expect(AGREEMENT_ROUTES).toContain('/api/agreement-templates/x/instantiate');
  });

  it('closes every agreement proxy while Contract Agreements are held back', () => {
    for (const path of AGREEMENT_ROUTES) expect(unreleasedApiFeature(path, '')).toBe('agreements');
    expect(unreleasedApiFeature('/api/agreements/', '')).toBe('agreements');
  });

  it('opens them with the preview variable set to the id or to all', () => {
    for (const path of AGREEMENT_ROUTES) {
      expect(unreleasedApiFeature(path, 'agreements')).toBeNull();
      expect(unreleasedApiFeature(path, 'all')).toBeNull();
    }
    expect(unreleasedApiFeature('/api/agreements', 'products')).toBe('agreements');
  });

  it('reads the build variable by default', () => {
    delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
    expect(unreleasedApiFeature('/api/agreements')).toBe('agreements');
    process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = 'agreements';
    expect(unreleasedApiFeature('/api/agreements')).toBeNull();
  });

  it('leaves every other path open, including look-alike siblings', () => {
    for (const path of [
      '/api/contracts',
      '/api/pacts/x',
      '/api/agreements-archive',
      '/api/agreement-templatesx',
      '/api/projects/agreements',
      '/ade/dashboard/agreements',
    ]) {
      expect(unreleasedApiFeature(path, '')).toBeNull();
    }
  });

  it('names only features the release gate lists', () => {
    expect(Object.keys(UNRELEASED_API_PREFIXES)).toEqual(['agreements']);
  });
});

describe('middleware', () => {
  it('answers 404 for an agreement proxy while Contract Agreements are held back', async () => {
    delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
    for (const [path, method] of [
      ['/api/agreements', 'GET'],
      ['/api/agreements/x/sign', 'POST'],
      ['/api/agreement-templates', 'GET'],
    ]) {
      const response = await middleware(new NextRequest(`http://x${path}`, { method }));
      expect(response.status).toBe(404);
      expect(await response.json()).toMatchObject({ success: false, error: 'Not found' });
    }
  });

  it('passes an agreement proxy through with the preview variable set', async () => {
    process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = 'agreements';
    const response = await middleware(new NextRequest('http://x/api/agreements'));
    expect(response.status).toBe(200);
    expect(response.headers.get('x-middleware-next')).toBe('1');
  });

  it('passes the pages and other API routes through', async () => {
    delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
    for (const path of ['/ade/dashboard/agreements', '/api/contracts']) {
      const response = await middleware(new NextRequest(`http://x${path}`));
      expect(response.headers.get('x-middleware-next')).toBe('1');
    }
  });
});
