/**
 * RCB-2 (#7581): a disabled workspace (`tenants.enabled = false`) leaves Browse, run against a real
 * PostgreSQL. Set `BROWSE_TEST_DATABASE_URL` to a migrated scratch database
 * (`node apiome-db/dist/cli.js migrate --database-url …`); without it the suite is skipped.
 *
 * Seeds, inside one transaction that is rolled back, an organization with one public API (a
 * published public version) and one public MCP endpoint in a published collection. Every public
 * read finds them while the organization is enabled, and none does once it is disabled — the same
 * answer REST gives (`get_tenant_row_by_slug` requires `t.enabled IS TRUE`).
 */

import { Client } from 'pg';
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

const DATABASE_URL = process.env.BROWSE_TEST_DATABASE_URL;

const { holder } = vi.hoisted(() => ({ holder: { client: null as Client | null } }));

vi.mock('../db/db', async () => ({
  default: (await import('./searchPoolMock')).searchPoolMock((text, values) => holder.client!.query(text, values)),
  isStatementTimeout: () => false,
}));

import { getFeedValidator, getPublicVersionChangelog } from '../db/changelogs';
import {
  getDirectoryStats,
  getMostVersionedProjects,
  getNewestTenants,
  getPublicCatalogInsight,
  getPublicMcpCollection,
  getPublicMcpEndpointDetail,
  getPublicMcpEndpointsByHost,
  getPublicProjectsForTenant,
  getPublicTenants,
  getRecentlyPublishedVersions,
} from '../db/helper';
import { getPublicProjectIdentity, getPublicTenantIdentity } from '../db/identity';
import { runCatalogSearch } from '../db/search';
import { clearTryItCache, getTryItVersion } from '../db/tryIt';
import { clearBrowseCache } from '../db/ttlCache';
import { getPublicProjectWithFacts, getPublicVersionPage } from '../db/versions';
import { resolveSearchRequest } from '../search/params';

describe.skipIf(!DATABASE_URL)('a disabled organization leaves Browse (real PG)', () => {
  const tag = `rcb2${Date.now().toString(36)}`;
  const ids: Record<string, string> = {};
  /** The API's name: unique, so a catalog search for it finds this project only. */
  const apiName = `Zephyr ${tag}`;

  beforeAll(async () => {
    // Cache nothing: each read below must reach the database.
    process.env.BROWSE_CACHE_TTL_SECONDS = '0';
    const client = new Client({ connectionString: DATABASE_URL });
    await client.connect();
    holder.client = client;
    await client.query('BEGIN');
    const one = async (sql: string, values: unknown[]) => (await client.query(sql, values)).rows[0].id as string;
    ids.user = await one(`INSERT INTO apiome.users (name, email, password) VALUES ('RCB', $1, 'x') RETURNING id`, [
      `${tag}@example.test`,
    ]);
    ids.tenant = await one(`INSERT INTO apiome.tenants (name, slug) VALUES ($1, $1) RETURNING id`, [tag]);
    ids.project = await one(
      `INSERT INTO apiome.projects (tenant_id, creator_id, name, slug) VALUES ($1, $2, $3, 'zephyr') RETURNING id`,
      [ids.tenant, ids.user, apiName]
    );
    ids.version = await one(
      `INSERT INTO apiome.versions (project_id, creator_id, version_id, visibility, published, published_at, mock_enabled)
       VALUES ($1, $2, '1.0.0', 'public', true, now() + interval '1 day', true) RETURNING id`,
      [ids.project, ids.user]
    );
    ids.endpoint = await one(
      `INSERT INTO apiome.mcp_endpoints (tenant_id, creator_id, name, slug, endpoint_url, transport, visibility, published, enabled)
       VALUES ($1, $2, 'Zephyr MCP', 'zephyr-mcp', $3, 'streamable_http', 'public', true, true) RETURNING id`,
      [ids.tenant, ids.user, `https://${tag}.example.test/mcp`]
    );
    ids.collection = await one(
      `INSERT INTO apiome.mcp_collections (tenant_id, created_by, name, slug, is_published)
       VALUES ($1, $2, 'Zephyr tools', 'zephyr-tools', true) RETURNING id`,
      [ids.tenant, ids.user]
    );
    await client.query(
      `INSERT INTO apiome.mcp_collection_members (tenant_id, collection_id, endpoint_id, position) VALUES ($1, $2, $3, 0)`,
      [ids.tenant, ids.collection, ids.endpoint]
    );
  });

  afterAll(async () => {
    delete process.env.BROWSE_CACHE_TTL_SECONDS;
    if (!holder.client) return;
    await holder.client.query('ROLLBACK');
    await holder.client.end();
  });

  beforeEach(() => {
    clearTryItCache();
    clearBrowseCache();
  });

  /** Turn the organization on or off, as an operator's disable does. */
  async function setEnabled(enabled: boolean): Promise<void> {
    await holder.client!.query('UPDATE apiome.tenants SET enabled = $2 WHERE id = $1', [ids.tenant, enabled]);
  }

  /** The catalog-wide totals a disable must lower by one: directory counters and MCP tiles. */
  async function totals(): Promise<number[]> {
    const stats = await getDirectoryStats();
    if (!stats) throw new Error('the directory counts could not be read');
    return [
      stats.tenant_count,
      stats.project_count,
      stats.version_count,
      (await getPublicMcpEndpointsByHost(1)).totalEndpoints,
      (await getPublicCatalogInsight()).endpoint_count,
    ];
  }

  /** What every public read answers for the seeded organization, as plain booleans. */
  async function visibility(): Promise<Record<string, boolean>> {
    const search = await runCatalogSearch(resolveSearchRequest({ q: apiName }));
    const has = (rows: { slug?: string; tenant_slug?: string }[]) =>
      rows.some((r) => r.slug === tag || r.tenant_slug === tag);
    return {
      organization: (await getPublicTenantIdentity(tag)) !== null,
      organizationProjects: (await getPublicProjectsForTenant(tag)).length > 0,
      project: (await getPublicProjectIdentity(tag, 'zephyr')) !== null,
      projectFacts: (await getPublicProjectWithFacts(tag, 'zephyr')) != null,
      version: (await getPublicVersionPage(tag, 'zephyr', '1.0.0', true)) != null,
      changelog: (await getPublicVersionChangelog(tag, 'zephyr', '1.0.0')) != null,
      feed: (await getFeedValidator(tag, 'zephyr')) !== null,
      tryIt: (await getTryItVersion(tag, 'zephyr', '1.0.0')) !== null,
      organizationsRail: has(await getPublicTenants()),
      newestOrganizations: has(await getNewestTenants(1000)),
      recentVersions: has(await getRecentlyPublishedVersions(1000)),
      projectRail: has(await getMostVersionedProjects(1000)),
      search: search.rows.some((r) => r.tenant_slug === tag),
      mcpEndpoint: (await getPublicMcpEndpointDetail(tag, 'zephyr-mcp')) !== null,
      mcpCollection: (await getPublicMcpCollection(tag, 'zephyr-tools')) !== null,
    };
  }

  it('is served everywhere while enabled', async () => {
    const seen = await visibility();
    for (const [read, visible] of Object.entries(seen)) expect({ read, visible }).toEqual({ read, visible: true });
  });

  it('is served nowhere once disabled, and comes back when enabled again', async () => {
    const before = await totals();
    await setEnabled(false);
    try {
      for (const [read, visible] of Object.entries(await visibility())) {
        expect({ read, visible }).toEqual({ read, visible: false });
      }
      // One organization, one project, one version and one MCP endpoint fewer.
      expect(await totals()).toEqual(before.map((n) => n - 1));
    } finally {
      await setEnabled(true);
    }
    expect(await getPublicTenantIdentity(tag)).not.toBeNull();
  });
});
