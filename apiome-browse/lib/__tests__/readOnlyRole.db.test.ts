/**
 * REL-8 (#8096): Browse signs in as `apiome_browse_ro` (migration V510), run against a real
 * PostgreSQL. Set `BROWSE_TEST_DATABASE_URL` to a migrated scratch database, as a superuser
 * (`node apiome-db/dist/cli.js migrate --database-url …`); without it the suite is skipped, unless
 * `BROWSE_DB_TESTS_REQUIRED` is set (CI), which makes that a failure.
 *
 * Every loader runs under `SET LOCAL ROLE apiome_browse_ro`, over rows seeded in a transaction that
 * is rolled back. PostgreSQL checks a statement's grants before it runs it, for every table it
 * names, so a statement that succeeds has all the grants it needs. Loaders swallow some failures, so
 * the queries themselves are watched.
 *
 * **Added a statement and this fails?** "permission denied": grant what it reads in a new migration,
 * column by column where V510 does. "was never run": call its loader in `runEveryLoader`.
 */

import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { Client } from 'pg';
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';

const DATABASE_URL = process.env.BROWSE_TEST_DATABASE_URL;
const ROLE = 'apiome_browse_ro';
const LIB_DIR = path.resolve(__dirname, '..');

/** What the loaders ran: every statement, every failure and every `dbQuery` or `searchQuery` scope. */
const { holder } = vi.hoisted(() => ({
  holder: {
    client: null as Client | null,
    tail: Promise.resolve() as Promise<unknown>,
    statements: [] as string[],
    failures: [] as string[],
    scopes: new Set<string>(),
  },
}));

vi.mock('../db/db', async () => {
  const { searchPoolMock } = await import('./searchPoolMock');
  /** Run one statement in a savepoint, so a refused one does not abort the seeded transaction. */
  const run = async (statement: string | { text: string; values?: unknown[] }, values?: unknown[]) => {
    const client = holder.client!;
    const text = typeof statement === 'string' ? statement : statement.text;
    const bound = typeof statement === 'string' ? values : statement.values;
    holder.statements.push(text);
    await client.query('SAVEPOINT one');
    try {
      return await client.query(text, bound);
    } catch (err) {
      await client.query('ROLLBACK TO SAVEPOINT one');
      holder.failures.push(`${(err as Error).message} — in: ${text.trim().slice(0, 200)}`);
      throw err;
    }
  };
  return {
    // One at a time: loaders that query in parallel would interleave their savepoints.
    default: searchPoolMock((statement, values) => {
      const result = holder.tail.then(() => run(statement, values));
      holder.tail = result.catch(() => undefined);
      return result;
    }),
    isStatementTimeout: () => false,
  };
});

vi.mock('../db/query', async (importActual) => {
  const actual = await importActual<typeof import('../db/query')>();
  return {
    ...actual,
    dbQuery: (scope: string, statement: string, values?: unknown[]) => {
      holder.scopes.add(scope);
      return actual.dbQuery(scope, statement, values);
    },
  };
});

vi.mock('../db/searchQuery', async (importActual) => {
  const actual = await importActual<typeof import('../db/searchQuery')>();
  return {
    searchQuery: (scope: string, text: string, values: unknown[], signal?: AbortSignal) => {
      holder.scopes.add(scope);
      return actual.searchQuery(scope, text, values, signal);
    },
  };
});

import { PROJECT_RAIL_SORTS } from '../cardFacts';
import {
  getChangelogPage,
  getChangelogPair,
  getFeedRows,
  getFeedValidator,
  getPublicVersionChangelog,
} from '../db/changelogs';
import * as helper from '../db/helper';
import { getPublicProjectIdentity, getPublicTenantIdentity } from '../db/identity';
import { getPortalProduct, getPortalProductsForTenant, getProductLifecycleForProject } from '../db/products';
import { ROLE_CAN_WRITE_SQL } from '../db/roleCheck';
import { runAllHitVersions, runCatalogSearch, runCatalogSuggest, runHitVersionsLookup } from '../db/search';
import { getTryItVersion } from '../db/tryIt';
import { getPublicProjectWithFacts, getPublicVersionPage, listProjectVersions, listVersionLabels } from '../db/versions';
import type { CatalogSearchHit } from '../search/hits';
import { HIT_KINDS } from '../search/kinds';
import { SEARCH_SORTS, resolveSearchRequest, type SearchUrlState } from '../search/params';

/** The non-test TypeScript files under a directory. */
function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    if (entry.name === '__tests__' || entry.name === 'node_modules') return [];
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) return sourceFiles(full);
    return /\.tsx?$/.test(entry.name) ? [full] : [];
  });
}

describe('the read-only role test database', () => {
  it.runIf(process.env.BROWSE_DB_TESTS_REQUIRED)('is configured', () => {
    expect(DATABASE_URL, 'BROWSE_TEST_DATABASE_URL is empty: the database tests are skipped').toBeTruthy();
  });
});

describe.skipIf(!DATABASE_URL)('Browse as apiome_browse_ro (real PG)', () => {
  const tag = `rel8${Date.now().toString(36)}`;
  const ids: Record<string, string> = {};
  let client: Client;

  /** Seed one of everything a second statement hangs off, as the owner. */
  async function seed(): Promise<void> {
    const one = async (sql: string, values: unknown[]) => (await client.query(sql, values)).rows[0].id as string;
    ids.user = await one(`INSERT INTO apiome.users (name, email, password) VALUES ('REL8', $1, 'x') RETURNING id`, [
      `${tag}@example.test`,
    ]);
    ids.tenant = await one(`INSERT INTO apiome.tenants (name, slug) VALUES ($1, $1) RETURNING id`, [tag]);
    ids.project = await one(
      `INSERT INTO apiome.projects (tenant_id, creator_id, name, slug) VALUES ($1, $2, $3, 'zephyr') RETURNING id`,
      [ids.tenant, ids.user, `Zephyr ${tag}`]
    );
    ids.version = await one(
      `INSERT INTO apiome.versions (project_id, creator_id, version_id, visibility, published, published_at)
       VALUES ($1, $2, '1.0.0', 'public', true, now()) RETURNING id`,
      [ids.project, ids.user]
    );
    ids.endpoint = await one(
      `INSERT INTO apiome.mcp_endpoints (tenant_id, creator_id, name, slug, endpoint_url, transport, visibility, published, enabled)
       VALUES ($1, $2, 'Zephyr MCP', 'zephyr-mcp', $3, 'streamable_http', 'public', true, true) RETURNING id`,
      [ids.tenant, ids.user, `https://${tag}.example.test/mcp`]
    );
    ids.endpointVersion = await one(
      `INSERT INTO apiome.mcp_endpoint_versions (endpoint_id, version_seq, version_tag) VALUES ($1, 1, 'v1') RETURNING id`,
      [ids.endpoint]
    );
    await client.query('UPDATE apiome.mcp_endpoints SET current_version_id = $2 WHERE id = $1', [
      ids.endpoint,
      ids.endpointVersion,
    ]);
    ids.collection = await one(
      `INSERT INTO apiome.mcp_collections (tenant_id, created_by, name, slug, is_published)
       VALUES ($1, $2, 'Zephyr tools', 'zephyr-tools', true) RETURNING id`,
      [ids.tenant, ids.user]
    );
    ids.product = await one(
      `INSERT INTO apiome.api_products (tenant_id, slug, name, visibility, state)
       VALUES ($1, 'zephyr-suite', 'Zephyr Suite', 'portal', 'published') RETURNING id`,
      [ids.tenant]
    );
    await client.query(
      `INSERT INTO apiome.api_product_members (tenant_id, product_id, member_kind, member_ref)
       VALUES ($1, $2, 'project_latest', $3)`,
      [ids.tenant, ids.product, ids.project]
    );
  }

  /** Call every function that reads the database, with each input that changes its SQL. */
  async function runEveryLoader(): Promise<void> {
    await helper.getPublicTenants();
    await helper.getNewestTenants();
    await helper.getDirectoryStats();
    await helper.getRecentlyPublishedVersions();
    for (const { value } of PROJECT_RAIL_SORTS) await helper.getMostVersionedProjects(8, value);
    await helper.getPublicProjectsForTenant(tag);
    await getPublicTenantIdentity(tag);
    await getPublicProjectIdentity(tag, 'zephyr');
    await getPublicProjectWithFacts(tag, 'zephyr');
    await listProjectVersions(ids.project);
    await listVersionLabels(ids.project);
    await getPublicVersionPage(tag, 'zephyr', '1.0.0', true);
    await getPublicVersionPage(tag, 'zephyr', '1.0.0', false);

    await getPublicVersionChangelog(tag, 'zephyr', '1.0.0');
    await getChangelogPage(ids.project, { severity: 'breaking', pathGroup: '/x', since: '1.0.0', before: '1.0.0' });
    await getChangelogPair(ids.project, '0.9.0', '1.0.0');
    await getFeedValidator(tag, 'zephyr');
    await getFeedRows(ids.project);
    await getTryItVersion(tag, 'zephyr', '1.0.0');

    await helper.getPublicMcpEndpointsByHost(1);
    await helper.getPublicCatalogInsight();
    await helper.getPublicMcpEndpointDetail(tag, 'zephyr-mcp');
    await helper.getPublicMcpCollection(tag, 'zephyr-tools');
    await helper.searchPublicMcpCatalog('zephyr', 'relevance');
    await helper.searchPublicMcpCatalog('zephyr', 'top_graded');
    vi.stubGlobal('fetch', async () => Response.json({ servers: [{ server: { name: 'test/zephyr' } }] }));
    try {
      await helper.searchRegistryForPublicCatalog('zephyr', [ids.endpoint]);
    } finally {
      vi.unstubAllGlobals();
    }

    await getPortalProductsForTenant(tag);
    await getPortalProduct(tag, 'zephyr-suite');
    await getProductLifecycleForProject(tag, ids.project);

    // Search: every kind, every order, and every filter (a filter rules kinds out, so one at a time).
    const searches: SearchUrlState[] = [
      ...SEARCH_SORTS.map((sort) => ({ q: 'zephyr', sort })),
      ...HIT_KINDS.map((type) => ({ q: 'zephyr', type })),
      { q: 'zephyr', all: '1' },
      { q: 'zephyr', org: tag },
      { q: `zephyr project:zephyr` },
      { q: 'zephyr version:1.0' },
      { q: 'zephyr tag:stable' },
      { q: 'zephyr path:/pets', method: 'GET' },
      { q: 'zephyr', format: 'openapi', paradigm: 'rest', after: '2026-01-01', before: '2027-01-01' },
      { q: 'zephyr', severity: 'breaking' },
      { q: 'zephyr', page: '2' },
      // One value as text and as a date, and filters without a word (RCB-22, #7601).
      { q: '2026-01-01', after: '2026-01-01' },
      { q: '2026-01-01 before:2026-01-01' },
      { q: `org:${tag}` },
    ];
    for (const search of searches) {
      const request = resolveSearchRequest(search);
      await runCatalogSearch(request);
      await runCatalogSuggest(request);
    }
    const hits = (['version', 'operation', 'schema'] as const).map((hit_type) => ({
      hit_id: `${hit_type}:1`,
      hit_type,
      tenant_slug: tag,
      project_slug: 'zephyr',
      version_slug: '1.0.0',
      method: 'GET',
      path: '/pets',
      anchor_key: 'Pet',
    })) as unknown as CatalogSearchHit[];
    await runHitVersionsLookup(hits);
    await runAllHitVersions(hits[0]);
  }

  /** The SQLSTATE a statement is refused with as the role, or null when it is allowed. */
  async function refusal(sql: string): Promise<string | null> {
    await client.query('SAVEPOINT probe');
    try {
      await client.query(sql);
      return null;
    } catch (err) {
      return (err as { code: string }).code;
    } finally {
      await client.query('ROLLBACK TO SAVEPOINT probe');
    }
  }

  beforeAll(async () => {
    // Cache nothing: every loader must reach the database.
    vi.stubEnv('BROWSE_CACHE_TTL_SECONDS', '0');
    vi.stubEnv('MCP_REGISTRY_SEARCH_URL', 'https://registry.example.test');
    client = new Client({ connectionString: DATABASE_URL });
    await client.connect();
    holder.client = client;
    await client.query('BEGIN');
    await seed();
    await client.query(`SET LOCAL ROLE ${ROLE}`);
    await runEveryLoader();
  }, 60_000);

  afterAll(async () => {
    vi.unstubAllEnvs();
    await client?.query('ROLLBACK');
    await client?.end();
  });

  it('is allowed every statement Browse runs', () => {
    expect(holder.statements.length).toBeGreaterThan(50);
    expect(holder.failures).toEqual([]);
  });

  it('ran every statement in the source', () => {
    const direct: string[] = [];
    const scopes: string[] = [];
    for (const file of [...sourceFiles(LIB_DIR), ...sourceFiles(path.resolve(LIB_DIR, '../src'))]) {
      const source = readFileSync(file, 'utf8');
      const name = path.relative(LIB_DIR, file).split(path.sep).join('/');
      // The wrappers pass their caller's scope on; every other call names its own.
      if (name !== 'db/query.ts') {
        const calls = [...source.matchAll(/(?<!function )\b(?:dbQuery|searchQuery|queryPrepared)(?:<[^(]*>)?\(\s*(?:'([^']+)'|(\w+))/g)];
        for (const call of calls) {
          if (call[1]) scopes.push(call[1]);
          else expect(`${name}: ${call[0]}`).toBe('db/helper.ts: dbQuery(scope');
        }
      }
      direct.push(...[...source.matchAll(/\bconnectionPool\s*\.\s*(?:query|connect)\b/g)].map(() => name));
    }
    expect(scopes.length).toBeGreaterThan(20);
    expect(scopes.filter((scope) => !holder.scopes.has(scope)), 'was never run by this test').toEqual([]);
    // Statements sent to the pool directly have no scope to look for: these are the known ones
    // (`dbQuery` and `searchQuery` themselves; the start-up check, below).
    expect(direct.sort()).toEqual(['db/query.ts', 'db/query.ts', 'db/roleCheck.ts', 'db/searchQuery.ts']);
  });

  it('holds no grant on a table Browse does not read', async () => {
    const { rows } = await client.query(
      `SELECT c.relname FROM pg_class c
        WHERE c.relnamespace = 'apiome'::regnamespace AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
          AND has_any_column_privilege($1, c.oid, 'SELECT') ORDER BY 1`,
      [ROLE]
    );
    const read = new Set(holder.statements.flatMap((sql) => [...sql.matchAll(/\bapiome\.([a-z_0-9]+)/g)].map((m) => m[1])));
    expect(rows.length).toBeGreaterThan(10);
    expect(rows.map((r) => r.relname).filter((name) => !read.has(name))).toEqual([]);
  });

  it('is refused writes, DDL and private reads', async () => {
    const INSUFFICIENT_PRIVILEGE = '42501';
    for (const sql of [
      `INSERT INTO apiome.tenants (name, slug) VALUES ('x', 'x')`,
      `UPDATE apiome.tenants SET name = 'x'`,
      `DELETE FROM apiome.version_tags`,
      `TRUNCATE apiome.browse_public_projects`,
      `CREATE TABLE apiome.x (id int)`,
      `ALTER TABLE apiome.tenants ADD COLUMN x int`,
      `DROP TABLE apiome.version_tags`,
      `SELECT * FROM apiome.api_keys`,
      `SELECT email FROM apiome.users`,
      // Tables Browse reads in part: the other columns stay closed.
      `SELECT * FROM apiome.tenants`,
      `SELECT creator_id FROM apiome.projects`,
      `SELECT * FROM apiome.mcp_endpoints`,
    ]) {
      expect({ sql, code: await refusal(sql) }).toEqual({ sql, code: INSUFFICIENT_PRIVILEGE });
    }
  });

  it('is told apart from a role that can write by the start-up check', async () => {
    expect((await client.query(ROLE_CAN_WRITE_SQL)).rows).toEqual([{ role: ROLE, can_write: false }]);
    await client.query('RESET ROLE');
    try {
      expect((await client.query(ROLE_CAN_WRITE_SQL)).rows[0].can_write).toBe(true);
    } finally {
      await client.query(`SET LOCAL ROLE ${ROLE}`);
    }
  });

  it("refuses to write in the pool's own sessions, even as the owner", async () => {
    vi.stubEnv('DATABASE_URL', DATABASE_URL!);
    const { default: pool } = await vi.importActual<typeof import('../db/db')>('../db/db');
    try {
      expect((await pool.query('SELECT count(*) FROM apiome.api_keys')).rows).toHaveLength(1);
      const READ_ONLY_TRANSACTION = '25006';
      await expect(pool.query('DELETE FROM apiome.version_tags WHERE false')).rejects.toMatchObject({
        code: READ_ONLY_TRANSACTION,
      });
      await expect(pool.query('CREATE TABLE apiome.x (id int)')).rejects.toMatchObject({ code: READ_ONLY_TRANSACTION });
    } finally {
      await pool.end();
    }
  });
});
