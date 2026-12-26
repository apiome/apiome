/**
 * The cached routes behind `/` and `/mcp` (RCB-30, #7609): what each URL is rewritten to, and that the
 * numbers and values written twice stay equal.
 */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

import {
  CACHED_ROUTE_REWRITES,
  PAGE_EXPIRE_SECONDS,
  PAGE_REVALIDATE_SECONDS,
} from '../cached-routes';
import { PROJECT_RAIL_SORTS, PROJECT_RAIL_SORT_PARAM } from '../cardFacts';
import nextConfig from '../../next.config';

/** Where a URL is rewritten to: the first rule whose path and query match, as Next applies them. */
function rewritten(url: string): string | undefined {
  const { pathname, searchParams } = new URL(url, 'https://browse.example.com');
  for (const rule of CACHED_ROUTE_REWRITES) {
    if (rule.source !== pathname) continue;
    let destination = rule.destination;
    const matches = (rule.has ?? []).every(({ key, value }) => {
      const match = new RegExp(`^${value}$`).exec(searchParams.get(key) ?? '');
      for (const [name, text] of Object.entries(match?.groups ?? {})) {
        destination = destination.replace(`:${name}`, text);
      }
      return match !== null;
    });
    if (matches) return destination;
  }
  return undefined;
}

describe('cached route rewrites', () => {
  it.each([
    ['/', '/shared/home/versions'],
    ['/?utm_source=x', '/shared/home/versions'],
    ['/?projects=nonsense', '/shared/home/versions'],
    ['/mcp', '/shared/mcp/1'],
    ['/mcp?page=2', '/shared/mcp/2'],
    ['/mcp?page=0', '/shared/mcp/1'],
    ['/mcp?page=-3', '/shared/mcp/1'],
    ['/mcp?page=abc', '/shared/mcp/1'],
    ['/mcp?page=1234567890', '/shared/mcp/1'],
  ])('%s is served from %s', (url, destination) => {
    expect(rewritten(url)).toBe(destination);
  });

  it('gives every order of the project rail its own page', () => {
    for (const { value } of PROJECT_RAIL_SORTS) {
      expect(rewritten(`/?${PROJECT_RAIL_SORT_PARAM}=${value}`)).toBe(`/shared/home/${value}`);
    }
  });

  it('leaves every other address alone', () => {
    expect(rewritten('/tenant/acme')).toBeUndefined();
    expect(rewritten('/mcp/analytics')).toBeUndefined();
  });
});

describe('cache settings', () => {
  it('the root layout revalidates pages after PAGE_REVALIDATE_SECONDS', () => {
    // Next reads the literal from the source, so it cannot be imported from cached-routes.ts.
    const layout = readFileSync(path.resolve(__dirname, '../../src/app/layout.tsx'), 'utf8');
    expect(layout).toMatch(new RegExp(`^export const revalidate = ${PAGE_REVALIDATE_SECONDS};$`, 'm'));
  });

  it('next.config.ts bounds the age of a page, keeps pages in memory and applies the rewrites', async () => {
    expect(nextConfig.expireTime).toBe(PAGE_EXPIRE_SECONDS);
    expect(nextConfig.experimental?.isrFlushToDisk).toBe(false);
    expect(nextConfig.experimental?.staleTimes?.static).toBe(PAGE_REVALIDATE_SECONDS);
    expect(await nextConfig.rewrites?.()).toMatchObject({ beforeFiles: CACHED_ROUTE_REWRITES });
  });
});
