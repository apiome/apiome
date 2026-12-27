/**
 * The search limits (RCB-36, #7615) against a real PostgreSQL: the time limit holds for a search and
 * for nothing after it, and an aborted search stops in the database. Set `BROWSE_TEST_DATABASE_URL`
 * (any database: no table is read); without it the suite is skipped. `searchLimits.test.ts` covers
 * the rest on a stand-in pool.
 */

import type { Pool } from 'pg';
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';

const DATABASE_URL = process.env.BROWSE_TEST_DATABASE_URL;

describe.skipIf(!DATABASE_URL)('search limits (real PG)', () => {
  let pool: Pool;
  let searchQuery: typeof import('../db/searchQuery').searchQuery;

  /** How long the pool's sessions let a statement run, asked outside a search. */
  const poolTimeout = async () => (await pool.query('SHOW statement_timeout')).rows[0].statement_timeout;

  beforeAll(async () => {
    vi.stubEnv('DATABASE_URL', DATABASE_URL!);
    vi.stubEnv('DB_POOL_MAX', '2');
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    pool = (await import('../db/db')).default;
    searchQuery = (await import('../db/searchQuery')).searchQuery;
  });

  afterAll(async () => {
    await pool?.end();
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
  });

  it('gives a search 3 s, and leaves the pool its own limit', async () => {
    const inside = await searchQuery<{ statement_timeout: string }>('test', 'SHOW statement_timeout', []);
    expect(inside.rows[0].statement_timeout).toBe('3s');
    expect(await poolTimeout()).toBe('30s');
  });

  it('stops a search at its limit, and uses the connection again', async () => {
    const started = performance.now();
    await expect(searchQuery('test', 'SELECT pg_sleep(20)', [])).rejects.toMatchObject({ cause: { code: '57014' } });
    expect(performance.now() - started).toBeLessThan(10_000);
    expect(await poolTimeout()).toBe('30s');
    expect(pool.totalCount).toBe(pool.idleCount);
  }, 15_000);

  it('cancels an aborted search in the database, and uses the connection again', async () => {
    const visitor = new AbortController();
    const search = searchQuery('test', 'SELECT pg_sleep(2.5)', [], visitor.signal);
    const failure = search.catch((err) => err);
    await new Promise((resolve) => setTimeout(resolve, 300));
    const aborted = performance.now();
    visitor.abort();
    expect(await failure).toMatchObject({ name: 'DatabaseUnavailableError', cause: { code: '57014' } });
    expect(performance.now() - aborted).toBeLessThan(1_500);
    expect((await pool.query("SELECT 1 FROM pg_stat_activity WHERE state = 'active' AND query LIKE 'SELECT pg_sleep%'")).rows).toEqual([]);
    expect((await searchQuery('test', 'SELECT 1 AS n', [])).rows).toEqual([{ n: 1 }]);
  });
});
