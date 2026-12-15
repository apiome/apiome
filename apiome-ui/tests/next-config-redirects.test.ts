/**
 * Redirects for renamed screens (`next.config.ts`).
 *
 * SCP-2 (#8021): Catalog became API Library, so bookmarks and links to `/ade/dashboard/catalog…`
 * must land on `/ade/dashboard/api-library…`. ENF-1.3 (#7989) did the same for Connectors.
 *
 * @jest-environment node
 */
import fs from 'node:fs';
import path from 'node:path';

/**
 * Read the rules `redirects()` returns, from the config's source.
 *
 * `next.config.ts` is an ES module that reads `import.meta`, which Jest's CommonJS transform
 * cannot load, so the array literal is taken from the file and evaluated on its own.
 *
 * @returns The redirect rules, in order.
 */
function readRules(): Redirect[] {
  const source = fs.readFileSync(path.join(__dirname, '..', 'next.config.ts'), 'utf8');
  const literal = source.match(/async redirects\(\)\s*\{\s*return (\[[\s\S]*?\]);/);
  if (!literal) throw new Error('next.config.ts has no redirects() returning an array literal');
  return new Function(`return ${literal[1]};`)() as Redirect[];
}

/** One redirect rule, as Next.js takes it. */
type Redirect = { source: string; destination: string; permanent: boolean };

/**
 * Resolve a pathname against the redirect rules, the way Next.js matches `:path*`.
 *
 * @param rules The rules `redirects()` returns.
 * @param pathname The requested path, without a query string.
 * @returns The path to redirect to, or `null` when no rule matches.
 */
function resolve(rules: Redirect[], pathname: string): string | null {
  for (const { source, destination } of rules) {
    if (source.endsWith('/:path*')) {
      const prefix = source.slice(0, -'/:path*'.length);
      if (pathname.startsWith(`${prefix}/`)) {
        return destination.replace(':path*', pathname.slice(prefix.length + 1));
      }
    } else if (source === pathname) {
      return destination;
    }
  }
  return null;
}

describe('next.config redirects', () => {
  let rules: Redirect[];

  beforeAll(() => {
    rules = readRules();
  });

  it.each([
    ['/ade/dashboard/catalog', '/ade/dashboard/api-library'],
    ['/ade/dashboard/catalog/7c9e6679-7425-40de-944b-e07fc1f90ae7', '/ade/dashboard/api-library/7c9e6679-7425-40de-944b-e07fc1f90ae7'],
    ['/ade/dashboard/catalog/imports', '/ade/dashboard/api-library/imports'],
    ['/ade/dashboard/catalog/imports/42', '/ade/dashboard/api-library/imports/42'],
    ['/ade/dashboard/catalog/agents/billing-bot', '/ade/dashboard/api-library/agents/billing-bot'],
    ['/ade/dashboard/catalog/components/checkout', '/ade/dashboard/api-library/components/checkout'],
    ['/ade/dashboard/catalog/models/gpt', '/ade/dashboard/api-library/models/gpt'],
    ['/ade/dashboard/connectors', '/ade/dashboard/api-sources'],
    ['/ade/dashboard/connectors/abc/environments/prod', '/ade/dashboard/api-sources/abc/environments/prod'],
  ])('%s redirects to %s', (from, to) => {
    expect(resolve(rules, from)).toBe(to);
  });

  it('redirects permanently', () => {
    expect(rules.every((rule) => rule.permanent)).toBe(true);
  });

  it('leaves other routes alone', () => {
    expect(resolve(rules, '/ade/dashboard/api-library')).toBeNull();
    expect(resolve(rules, '/ade/dashboard/repositories/catalog')).toBeNull();
    expect(resolve(rules, '/ade/dashboard/catalog-archive')).toBeNull();
  });

  it('redirects to routes that exist in the app', () => {
    const app = path.join(__dirname, '..', 'src', 'app');
    for (const { source, destination } of rules) {
      const folder = destination.replace('/:path*', '');
      expect(fs.existsSync(path.join(app, folder, 'page.tsx'))).toBe(true);
      expect(fs.existsSync(path.join(app, source.replace('/:path*', '')))).toBe(false);
    }
  });
});
