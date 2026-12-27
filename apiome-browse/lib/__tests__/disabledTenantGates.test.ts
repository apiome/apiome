/**
 * RCB-2 (#7581): every public Browse statement that names a tenant treats a disabled one
 * (`tenants.enabled = false`) as not there, as apiome-rest does. The pool is a recorder: each
 * loader's SQL must pair every `t.deleted_at IS NULL` with `t.enabled IS TRUE`, and the MCP reads
 * that used to skip the tenant must now join it. The behaviour against a real database is in
 * `disabledTenant.db.test.ts`.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

const { query } = vi.hoisted(() => ({ query: vi.fn() }));

vi.mock('../db/db', async () => ({
  default: (await import('./searchPoolMock')).searchPoolMock(query),
  isStatementTimeout: () => false,
}));

import { getFeedValidator, getPublicVersionChangelog } from '../db/changelogs';
import { LIVE_OWNER_GATES, LIVE_TENANT_GATES } from '../db/gates';
import {
  getMostVersionedProjects,
  getNewestTenants,
  getPublicCatalogInsight,
  getPublicMcpCollection,
  getPublicMcpEndpointDetail,
  getPublicMcpEndpointsByHost,
  getPublicProjectsForTenant,
  getPublicTenants,
  getRecentlyPublishedVersions,
  searchPublicMcpCatalog,
} from '../db/helper';
import { getPublicProjectIdentity, getPublicTenantIdentity } from '../db/identity';
import { getPortalProduct, getPortalProductsForTenant } from '../db/products';
import { clearTryItCache, getTryItVersion } from '../db/tryIt';
import { clearBrowseCache } from '../db/ttlCache';
import { getPublicProjectWithFacts, getPublicVersionPage } from '../db/versions';
import type { CatalogSearchHit } from '../search/hits';
import { buildHitVersionsSql } from '../search/compare';
import { resolveSearchRequest } from '../search/params';
import { buildCatalogSearchSql } from '../search/sql';
import { buildSuggestSql } from '../search/suggestSql';

/** `t.deleted_at IS NULL` on the tenant alias `t` (not `pt.`, `bt.` …). */
const TENANT_DELETED = /(?<![\w.])t\.deleted_at IS NULL/g;
/** The full live-tenant gate, however it is indented. */
const TENANT_LIVE = /(?<![\w.])t\.deleted_at IS NULL\s+AND t\.enabled IS TRUE/g;

/**
 * Assert that a statement gates its tenant on both halves wherever it gates it at all.
 *
 * @param text - The SQL text.
 * @param label - Names the statement in a failure.
 */
function expectLiveTenantGate(text: string, label: string): void {
  const deleted = text.match(TENANT_DELETED)?.length ?? 0;
  const live = text.match(TENANT_LIVE)?.length ?? 0;
  expect({ label, deleted, live }).toEqual({ label, deleted: live, live });
  if (/apiome\.tenants t\b/.test(text)) expect({ label, live: live > 0 }).toEqual({ label, live: true });
}

/** Every SQL text the recorder saw. */
function recordedTexts(): string[] {
  return query.mock.calls.map(([first]) => (typeof first === 'string' ? first : (first as { text: string }).text));
}

beforeEach(() => {
  query.mockReset();
  query.mockResolvedValue({ rows: [] });
  clearTryItCache();
  clearBrowseCache();
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
});

describe('the gates', () => {
  it('a live tenant is neither deleted nor disabled', () => {
    expect(LIVE_TENANT_GATES.replace(/\s+/g, ' ')).toBe('t.deleted_at IS NULL AND t.enabled IS TRUE');
    expect(LIVE_OWNER_GATES).toContain(LIVE_TENANT_GATES);
    expect(LIVE_OWNER_GATES).toContain('p.deleted_at IS NULL');
    expect(LIVE_OWNER_GATES).toContain('p.enabled IS TRUE');
  });
});

describe('every public loader that names a tenant gates on enabled', () => {
  const loaders: [string, () => Promise<unknown>][] = [
    ['getPublicTenantIdentity', () => getPublicTenantIdentity('acme')],
    ['getPublicProjectIdentity', () => getPublicProjectIdentity('acme', 'payments')],
    ['getPublicProjectsForTenant', () => getPublicProjectsForTenant('acme')],
    ['getPublicProjectWithFacts', () => getPublicProjectWithFacts('acme', 'payments')],
    ['getPublicVersionPage', () => getPublicVersionPage('acme', 'payments', '1.0.0', true)],
    ['getPublicVersionChangelog', () => getPublicVersionChangelog('acme', 'payments', '1.0.0')],
    ['getFeedValidator', () => getFeedValidator('acme', 'payments')],
    ['getTryItVersion', () => getTryItVersion('acme', 'payments', '1.0.0')],
    ['getPublicTenants', () => getPublicTenants()],
    ['getNewestTenants', () => getNewestTenants()],
    ['getRecentlyPublishedVersions', () => getRecentlyPublishedVersions()],
    ['getMostVersionedProjects', () => getMostVersionedProjects()],
    ['getPortalProductsForTenant', () => getPortalProductsForTenant('acme')],
    ['getPortalProduct', () => getPortalProduct('acme', 'gold')],
    ['getPublicMcpEndpointsByHost', () => getPublicMcpEndpointsByHost(1)],
    ['getPublicMcpEndpointDetail', () => getPublicMcpEndpointDetail('acme', 'docs')],
    ['getPublicMcpCollection', () => getPublicMcpCollection('acme', 'tools')],
    ['searchPublicMcpCatalog', () => searchPublicMcpCatalog('weather', 'relevance')],
  ];

  it.each(loaders)('%s', async (label, load) => {
    await load().catch(() => undefined);
    const texts = recordedTexts();
    expect(texts.length).toBeGreaterThan(0);
    expect(texts.some((t) => /apiome\.tenants t\b/.test(t))).toBe(true);
    for (const text of texts) expectLiveTenantGate(text, label);
  });

  it('the MCP analytics roll-up joins the tenant, so a disabled one moves no tile', async () => {
    await getPublicCatalogInsight();
    const [text] = recordedTexts();
    expect(text).toContain('JOIN apiome.tenants t ON t.id = e.tenant_id AND t.deleted_at IS NULL');
    expectLiveTenantGate(text, 'getPublicCatalogInsight');
  });
});

describe('the catalog search statements gate on enabled', () => {
  const request = (q: string) => resolveSearchRequest({ q });

  it('search', () => {
    const statement = buildCatalogSearchSql(request('payments'), { facets: true, otherKindCounts: true });
    expect(statement).not.toBeNull();
    expectLiveTenantGate(statement!.text, 'buildCatalogSearchSql');
    expect(statement!.text).toMatch(TENANT_LIVE);
  });

  it('suggest', () => {
    const statement = buildSuggestSql(request('payments'));
    expect(statement).not.toBeNull();
    expectLiveTenantGate(statement!.text, 'buildSuggestSql');
    expect(statement!.text).toMatch(TENANT_LIVE);
  });

  it('the versions of a hit', () => {
    const hit = {
      hit_id: 'op:1',
      hit_type: 'operation',
      tenant_slug: 'acme',
      tenant_name: 'Acme',
      project_slug: 'orders',
      project_name: 'Orders',
      version_slug: '1.0.0',
      published_at: '2026-01-01T00:00:00Z',
      title: 'Create order',
      snippet: '',
      subtitle: null,
      method: 'POST',
      path: '/orders',
      anchor_key: null,
      source_format: null,
      paradigm: null,
      rank: 0,
      name_key: '/orders',
      severity: null,
    } as CatalogSearchHit;
    const statement = buildHitVersionsSql([hit]);
    expect(statement).not.toBeNull();
    expectLiveTenantGate(statement!.text, 'buildHitVersionsSql');
    expect(statement!.text).toMatch(TENANT_LIVE);
  });
});
