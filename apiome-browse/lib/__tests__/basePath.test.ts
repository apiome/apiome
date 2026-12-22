/**
 * RCB-13 (#7592): Browse hosted under `NEXT_PUBLIC_BASE_PATH=/browse`.
 *
 * Every request and link the review found unprefixed is checked here with the base path set: the
 * ⌘K palette's suggest fetch, the Try It relay and sample fetches, the README badge link, the
 * changelog's alternate links, the navbar logo, plus the shared helper itself and the ESLint rule
 * that keeps a bare `fetch('/api/…')` from coming back.
 */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import { ESLint } from 'eslint';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { apiPath, basePath, normaliseBasePath, requestOrigin, withBasePath } from '../basePath';
import { suggestUrl } from '../search/params';
import { fetchGeneratedBodySample } from '../tryit/sample';
import { browseRelayPath, sendTryIt, type TryItRequest } from '../tryit/send';
import { badgeLinkUrl } from '../mcp/badge';
import { changelogAlternateTypes } from '../changelog/projectChangelog';

const BROWSE_ROOT = path.resolve(__dirname, '../..');

/** Headers stub over a plain record (lower-case names). */
function headersOf(values: Record<string, string>) {
  return { get: (name: string) => values[name.toLowerCase()] ?? null };
}

describe('normaliseBasePath', () => {
  it('maps empty and slash-only values to the root', () => {
    expect(normaliseBasePath(undefined)).toBe('');
    expect(normaliseBasePath(null)).toBe('');
    expect(normaliseBasePath('')).toBe('');
    expect(normaliseBasePath('/')).toBe('');
    expect(normaliseBasePath('  ')).toBe('');
  });

  it('adds a leading slash and drops trailing ones', () => {
    expect(normaliseBasePath('/browse')).toBe('/browse');
    expect(normaliseBasePath('/browse/')).toBe('/browse');
    expect(normaliseBasePath('browse')).toBe('/browse');
    expect(normaliseBasePath('/a/b//')).toBe('/a/b');
  });
});

describe('withBasePath / apiPath', () => {
  it('prefixes a root-relative path', () => {
    expect(withBasePath('/tenant/acme', '/browse')).toBe('/browse/tenant/acme');
    expect(withBasePath('/tenant/acme', '/browse/')).toBe('/browse/tenant/acme');
    expect(withBasePath('/tenant/acme', '')).toBe('/tenant/acme');
    expect(apiPath('/api/try-it', '/browse')).toBe('/browse/api/try-it');
  });

  it('refuses a relative, protocol-relative or absolute URL', () => {
    expect(() => withBasePath('api/x', '/browse')).toThrow(/root-relative/);
    expect(() => withBasePath('//evil.example.com/x', '/browse')).toThrow(/root-relative/);
    expect(() => withBasePath('https://x.example.com/', '/browse')).toThrow(/root-relative/);
  });
});

describe('with NEXT_PUBLIC_BASE_PATH=/browse', () => {
  beforeEach(() => {
    vi.stubEnv('NEXT_PUBLIC_BASE_PATH', '/browse');
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it('reads the configured base path', () => {
    expect(basePath()).toBe('/browse');
    expect(withBasePath('/portal/sign-out')).toBe('/browse/portal/sign-out');
  });

  it('the ⌘K palette asks /browse/api/search/suggest', () => {
    expect(suggestUrl('pets & cats')).toBe('/browse/api/search/suggest?q=pets%20%26%20cats');
  });

  it('"Generate sample" posts to /browse/api/try-it/sample', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ value: { id: 1 }, seed: 7 }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);

    const result = await fetchGeneratedBodySample({ schema: { type: 'object' }, spec: {}, seed: 7 });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect((fetchMock.mock.calls[0] as unknown[])[0]).toBe('/browse/api/try-it/sample');
    expect(result).toEqual({ value: { id: 1 }, seed: 7 });
  });

  it('a relayed Try It send posts to /browse/api/try-it', async () => {
    const calls: unknown[] = [];
    const fetchImpl = (async (input: RequestInfo | URL) => {
      calls.push(input);
      return new Response(
        JSON.stringify({ status: 200, statusText: 'OK', headers: {}, body: '', durationMs: 1, sizeBytes: 0, truncated: false }),
        { status: 200 }
      );
    }) as typeof fetch;
    const request: TryItRequest = {
      method: 'GET',
      url: 'https://mock.example.com/acme/petstore/1.2/pets',
      headers: {},
      body: null,
      target: { kind: 'mock' },
      context: { tenantSlug: 'acme', projectSlug: 'petstore', versionSlug: '1.2' },
    };

    await sendTryIt(request, { pageOrigin: 'https://example.com', relayPath: browseRelayPath(), fetchImpl });

    expect(browseRelayPath()).toBe('/browse/api/try-it');
    expect(calls).toEqual(['/browse/api/try-it']);
  });

  it('the copied README badge links under /browse', () => {
    expect(badgeLinkUrl('https://example.com/', 'acme', 'weather')).toBe(
      'https://example.com/browse/mcp/acme/weather'
    );
  });

  it("the changelog's alternate links carry /browse", () => {
    expect(changelogAlternateTypes('acme', 'pets')).toEqual({
      'text/markdown': '/browse/tenant/acme/pets/changelog.md',
      'application/rss+xml': '/browse/tenant/acme/pets/changelog.xml',
      'application/feed+json': '/browse/tenant/acme/pets/changelog.json',
    });
  });
});

describe('at the root (no base path)', () => {
  it('leaves every URL unprefixed', () => {
    expect(suggestUrl('x', '')).toBe('/api/search/suggest?q=x');
    expect(browseRelayPath('')).toBe('/api/try-it');
    expect(badgeLinkUrl('https://example.com', 'acme', 'weather', '')).toBe('https://example.com/mcp/acme/weather');
    expect(changelogAlternateTypes('acme', 'pets', '')['application/rss+xml']).toBe('/tenant/acme/pets/changelog.xml');
  });
});

describe('requestOrigin (metadataBase)', () => {
  it('prefers the forwarded host and protocol', () => {
    const origin = requestOrigin(
      headersOf({ 'x-forwarded-host': 'apis.example.com, proxy.local', 'x-forwarded-proto': 'https', host: 'internal:3000' })
    );
    expect(origin?.href).toBe('https://apis.example.com/');
  });

  it('falls back to Host over http, keeping the port', () => {
    expect(requestOrigin(headersOf({ host: 'localhost:3000' }))?.href).toBe('http://localhost:3000/');
  });

  it('ignores an unknown protocol', () => {
    expect(requestOrigin(headersOf({ host: 'a.example.com', 'x-forwarded-proto': 'javascript' }))?.href).toBe(
      'http://a.example.com/'
    );
  });

  it('returns undefined without a usable host', () => {
    expect(requestOrigin(headersOf({}))).toBeUndefined();
    expect(requestOrigin(headersOf({ host: 'a.example.com/evil' }))).toBeUndefined();
    expect(requestOrigin(headersOf({ host: 'user@a.example.com' }))).toBeUndefined();
  });
});

describe('navbar logo', () => {
  it('imports its images statically instead of an unprefixed string src', () => {
    const source = readFileSync(path.join(BROWSE_ROOT, 'src/app/components/Navbar.tsx'), 'utf8');
    expect(source).not.toMatch(/src="\/[^"]*"/);
    expect(source).toMatch(/import logoLight from '[^']*\/public\/Apiome-02\.png'/);
    expect(source).toMatch(/import logoDark from '[^']*\/public\/Apiome-05\.png'/);
  });
});

describe('ESLint: no bare fetch of an /api/ route', () => {
  const eslint = new ESLint({ cwd: BROWSE_ROOT });

  /** The `no-restricted-syntax` messages ESLint reports for a snippet linted as a lib file. */
  async function restricted(code: string): Promise<string[]> {
    const [result] = await eslint.lintText(code, { filePath: path.join(BROWSE_ROOT, 'lib/__lint_fixture__.ts') });
    return result.messages.filter((m) => m.ruleId === 'no-restricted-syntax').map((m) => m.message);
  }

  it('rejects a string-literal or template fetch of /api/…', async () => {
    expect(await restricted("export const r = fetch('/api/try-it/sample');\n")).toHaveLength(1);
    expect(await restricted('export const r = (q: string) => fetch(`/api/search/suggest?q=${q}`);\n')).toHaveLength(1);
  }, 30_000);

  it('accepts apiPath() and non-/api/ URLs', async () => {
    expect(
      await restricted(
        "import { apiPath } from './basePath';\nexport const r = fetch(apiPath('/api/try-it/sample'));\nexport const s = fetch('https://x.example.com/api/y');\n"
      )
    ).toEqual([]);
  }, 30_000);

  it('passes on the files this fix touched', async () => {
    const files = [
      'src/app/components/search/SearchPalette.tsx',
      'lib/tryit/sample.ts',
      'src/app/search/SearchClient.tsx',
    ].map((f) => path.join(BROWSE_ROOT, f));
    const results = await eslint.lintFiles(files);
    const hits = results.flatMap((r) => r.messages.filter((m) => m.ruleId === 'no-restricted-syntax'));
    expect(hits).toEqual([]);
  }, 60_000);
});
