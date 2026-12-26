/**
 * Public pages must stay cacheable (RCB-30, #7609).
 *
 * Next caches a page only when nothing in it asks for the request: no `force-dynamic`, no `noStore()`, no
 * cookie or header, no `searchParams`. One such call anywhere in a page's tree brings back a render and
 * its statements for every visitor, so each public page is rendered here with all of them watched.
 */

import type { ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { query, noStore, cookies, headers } = vi.hoisted(() => ({
  query: vi.fn(),
  noStore: vi.fn(),
  cookies: vi.fn(async () => ({ get: () => undefined })),
  headers: vi.fn(async () => new Headers()),
}));

vi.mock('../../../lib/db/db', () => ({ default: { query }, isStatementTimeout: () => false }));
vi.mock('next/cache', () => ({ unstable_noStore: noStore }));
vi.mock('next/headers', () => ({ cookies, headers }));

import * as layout from '../layout';
import * as mcpCollection from '../mcp/[tenantSlug]/collections/[collectionSlug]/page';
import * as mcpEndpoint from '../mcp/[tenantSlug]/[endpointSlug]/page';
import * as home from '../shared/home/[rail]/page';
import * as mcpIndex from '../shared/mcp/[page]/page';
import * as project from '../tenant/[tenantSlug]/[projectSlug]/page';
import * as version from '../tenant/[tenantSlug]/[projectSlug]/[versionSlug]/page';
import * as organization from '../tenant/[tenantSlug]/page';
import * as product from '../tenant/[tenantSlug]/products/[productSlug]/page';
import { getPublicCatalogInsight } from '../../../lib/db/helper';
import { clearBrowseCache } from '../../../lib/db/ttlCache';

/** One row with the columns the loaders read, so every page finds what it shows. */
const ROW = {
  id: 'id-1',
  name: 'Payments',
  slug: 'payments',
  tenant_id: 'tenant-1',
  tenant_slug: 'acme',
  tenant_name: 'Acme',
  state: 'published',
  version_id: '2.0.0',
  version_count: 1,
  sidebar_versions: [],
  kind: 'project_latest',
  ref: 'id-1',
  project_slug: 'payments',
  current_version_id: 'snapshot-1',
  item_type: 'tool',
  label: '2.0.0',
  total_endpoints: 1,
  total_hosts: 1,
  host: 'mcp.example.com',
};

const params = {
  tenantSlug: 'acme',
  projectSlug: 'payments',
  versionSlug: '2.0.0',
  productSlug: 'gold',
  endpointSlug: 'docs',
  collectionSlug: 'starter',
  rail: 'grade',
  page: '2',
};

interface PageModule {
  default: (props: never) => Promise<ReactNode>;
  generateMetadata?: (props: never) => Promise<unknown>;
  generateStaticParams?: () => unknown[];
}

const PAGES: [string, PageModule][] = [
  ['home', home],
  ['organization', organization],
  ['project', project],
  ['version', version],
  ['API product', product],
  ['MCP index', mcpIndex],
  ['MCP server', mcpEndpoint],
  ['MCP collection', mcpCollection],
];

beforeEach(() => {
  clearBrowseCache();
  query.mockReset();
  query.mockResolvedValue({ rows: [ROW] });
  for (const mock of [noStore, cookies, headers]) mock.mockClear();
});

afterEach(() => vi.unstubAllEnvs());

/** Fail when anything asked for the request. */
function expectCacheable(): void {
  expect(noStore).not.toHaveBeenCalled();
  expect(cookies).not.toHaveBeenCalled();
  expect(headers).not.toHaveBeenCalled();
}

describe('public pages are cacheable', () => {
  it('the root layout caches pages for a short while and does not force them dynamic', async () => {
    expect(layout).not.toHaveProperty('dynamic');
    expect(layout).not.toHaveProperty('generateMetadata');
    expect(layout.revalidate).toBe(60);
    await layout.default({ children: null });
    expectCacheable();
  });

  it.each(PAGES)('%s page', async (_name, page) => {
    expect(page).not.toHaveProperty('dynamic');
    // Without this export Next renders a route with parameters for every request.
    expect(page.generateStaticParams?.()).toEqual([]);

    const readsQuery = vi.fn();
    const props = {
      params: Promise.resolve(params),
      get searchParams() {
        readsQuery();
        return Promise.resolve({});
      },
    } as never;
    await page.generateMetadata?.(props);
    await page.default(props);

    expect(query).toHaveBeenCalled();
    expect(readsQuery).not.toHaveBeenCalled();
    expectCacheable();
  });
});

describe('during next build', () => {
  it('a page is made dynamic instead of being stored without its data', async () => {
    vi.stubEnv('NEXT_PHASE', 'phase-production-build');
    await layout.default({ children: null });
    expect(noStore).toHaveBeenCalled();
  });
});

describe('MCP analytics', () => {
  it('reads its numbers once per refresh interval', async () => {
    await getPublicCatalogInsight();
    await getPublicCatalogInsight();
    expect(query).toHaveBeenCalledTimes(1);
  });

  it('does not keep a failed read', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    query.mockRejectedValueOnce(new Error('down'));
    expect((await getPublicCatalogInsight()).endpoint_count).toBe(0);
    await getPublicCatalogInsight();
    expect(query).toHaveBeenCalledTimes(2);
  });
});
