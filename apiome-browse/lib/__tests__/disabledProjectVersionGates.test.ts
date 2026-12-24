/**
 * RDB-16 (#7785): a disabled project or version (`enabled = false`) leaves Browse, the same as a
 * soft-deleted one. The pool is a recorder: each loader's SQL must pair every `p.deleted_at IS NULL`
 * with `p.enabled IS TRUE`, and every version gate (`<alias>.visibility = 'public'`) with
 * `<alias>.enabled IS TRUE`. That the fragments agree with the database's `apiome.is_publicly_listed`
 * for every flag combination is apiome-db's `public-listing-predicate` test.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

const { query } = vi.hoisted(() => ({ query: vi.fn() }));

vi.mock('../db/db', () => ({ default: { query }, isStatementTimeout: () => false }));

import { getFeedValidator, getPublicVersionChangelog } from '../db/changelogs';
import {
  LIVE_OWNER_GATES,
  LIVE_PROJECT_GATES,
  PUBLIC_VERSION_ROW_GATES,
  publicChangelogBaselineGate,
  publicVersionRowGates,
} from '../db/gates';
import {
  getMostVersionedProjects,
  getPublicProjectsForTenant,
  getRecentlyPublishedVersions,
} from '../db/helper';
import { getPublicProjectIdentity } from '../db/identity';
import { getPortalProduct } from '../db/products';
import { clearTryItCache, getTryItVersion } from '../db/tryIt';
import { clearBrowseCache } from '../db/ttlCache';
import { getPublicProjectWithFacts, getPublicVersionPage } from '../db/versions';
import { buildHitVersionsSql } from '../search/compare';
import type { CatalogSearchHit } from '../search/hits';
import { resolveSearchRequest } from '../search/params';
import { buildCatalogSearchSql } from '../search/sql';
import { buildSuggestSql } from '../search/suggestSql';

/** `p.deleted_at IS NULL` on the project alias `p` (not `lp.`, `f_p.` …). */
const PROJECT_DELETED = /(?<![\w.])p\.deleted_at IS NULL/g;
/** The full live-project gate, however it is indented. */
const PROJECT_LIVE = /(?<![\w.])p\.deleted_at IS NULL\s+AND p\.enabled IS TRUE/g;
/** A version gate: `<alias>.visibility = 'public'` written without the enum cast (endpoints use it). */
const VERSION_PUBLIC = /(?<![\w.])(\w+)\.visibility = 'public'(?!::)/g;

/**
 * Assert that a statement gates every project and version it gates at all on `enabled` too.
 *
 * @param text - The SQL text.
 * @param label - Names the statement in a failure.
 */
function expectEnabledGates(text: string, label: string): void {
  const deleted = text.match(PROJECT_DELETED)?.length ?? 0;
  const live = text.match(PROJECT_LIVE)?.length ?? 0;
  expect({ label, deleted, live }).toEqual({ label, deleted: live, live });
  for (const m of text.matchAll(VERSION_PUBLIC)) {
    const alias = m[1];
    // The enabled term sits in the same gate block, within a few lines of the visibility term.
    const block = text.slice(m.index, (m.index ?? 0) + 200);
    expect({ label, alias, enabled: block.includes(`${alias}.enabled IS TRUE`) }).toEqual({
      label,
      alias,
      enabled: true,
    });
  }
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
  it('a public version is enabled as well as published, public and not deleted', () => {
    expect(PUBLIC_VERSION_ROW_GATES.replace(/\s+/g, ' ')).toBe(
      "v.published = true AND v.visibility = 'public' AND v.enabled IS TRUE AND v.deleted_at IS NULL"
    );
    expect(publicVersionRowGates('lv')).toContain('lv.enabled IS TRUE');
  });

  it('a live project is neither deleted nor disabled, and the owner gates include it', () => {
    expect(LIVE_PROJECT_GATES.replace(/\s+/g, ' ')).toBe('p.deleted_at IS NULL AND p.enabled IS TRUE');
    expect(LIVE_OWNER_GATES).toContain(LIVE_PROJECT_GATES);
  });

  it('a changelog baseline must be an enabled version too', () => {
    expect(publicChangelogBaselineGate()).toContain('blg.enabled IS TRUE');
  });
});

describe('every public loader gates projects and versions on enabled', () => {
  const loaders: [string, () => Promise<unknown>][] = [
    ['getPublicProjectIdentity', () => getPublicProjectIdentity('acme', 'payments')],
    ['getPublicProjectsForTenant', () => getPublicProjectsForTenant('acme')],
    ['getPublicProjectWithFacts', () => getPublicProjectWithFacts('acme', 'payments')],
    ['getPublicVersionPage', () => getPublicVersionPage('acme', 'payments', '1.0.0', true)],
    ['getPublicVersionChangelog', () => getPublicVersionChangelog('acme', 'payments', '1.0.0')],
    ['getFeedValidator', () => getFeedValidator('acme', 'payments')],
    ['getTryItVersion', () => getTryItVersion('acme', 'payments', '1.0.0')],
    ['getRecentlyPublishedVersions', () => getRecentlyPublishedVersions()],
    ['getMostVersionedProjects', () => getMostVersionedProjects()],
    ['getPortalProduct', () => getPortalProduct('acme', 'gold')],
  ];

  it.each(loaders)('%s', async (label, load) => {
    await load().catch(() => undefined);
    const texts = recordedTexts();
    expect(texts.length).toBeGreaterThan(0);
    for (const text of texts) expectEnabledGates(text, label);
  });

  it('the recently published rail asks for an enabled version of an enabled project', async () => {
    await getRecentlyPublishedVersions();
    const [text] = recordedTexts();
    expect(text).toMatch(PROJECT_LIVE);
    expect(text).toContain('v.enabled IS TRUE');
  });
});

describe('the catalog search statements gate on enabled', () => {
  const request = (q: string) => resolveSearchRequest({ q });

  it('search', () => {
    const statement = buildCatalogSearchSql(request('payments'), { facets: true, otherKindCounts: true });
    expect(statement).not.toBeNull();
    expectEnabledGates(statement!.text, 'buildCatalogSearchSql');
    expect(statement!.text).toMatch(PROJECT_LIVE);
  });

  it('suggest', () => {
    const statement = buildSuggestSql(request('payments'));
    expect(statement).not.toBeNull();
    expectEnabledGates(statement!.text, 'buildSuggestSql');
    expect(statement!.text).toMatch(PROJECT_LIVE);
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
    expectEnabledGates(statement!.text, 'buildHitVersionsSql');
    expect(statement!.text).toMatch(PROJECT_LIVE);
    expect(statement!.text).toContain('v.enabled IS TRUE');
  });
});
