/**
 * Search never holds the whole connection pool (RCB-36, #7615): each statement has a short time
 * limit, only half the pool's connections run searches at once, and a search nobody waits for any
 * more is cancelled. The pool is a stand-in that counts the connections in use;
 * `searchLimits.db.test.ts` runs the same against a real PostgreSQL.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { pool } = vi.hoisted(() => {
  /** A statement that is running until the test (or a cancel) ends it. */
  interface Running {
    pid: number;
    text: string;
    resolve: () => void;
    reject: (err: Error) => void;
  }
  const pool = {
    options: { max: 10 },
    /** Connections in use now, and the most there were. */
    busy: 0,
    peak: 0,
    /** The searches running now, oldest first. */
    running: [] as Running[],
    /** Every statement sent, in order. */
    sent: [] as string[],
    /** What each client was released with. */
    released: [] as unknown[],
    /** Fails the next ROLLBACK, as a lost connection does. */
    rollbackError: null as Error | null,
    /** When set, `connect` waits for it. */
    connectGate: null as Promise<void> | null,
    nextPid: 100,
    take() {
      pool.busy += 1;
      pool.peak = Math.max(pool.peak, pool.busy);
    },
    /** Send one statement on the connection `pid`. */
    async send(pid: number, text: string, values?: unknown[]): Promise<unknown> {
      pool.sent.push(text);
      if (text.startsWith('BEGIN')) return [{ rows: [] }, { rows: [] }, { rows: [{ pid }] }];
      if (text === 'ROLLBACK' && pool.rollbackError) throw pool.rollbackError;
      if (text === 'COMMIT' || text === 'ROLLBACK') return { rows: [] };
      if (text.includes('pg_cancel_backend')) {
        pool.running
          .find((statement) => statement.pid === values?.[0])
          ?.reject(Object.assign(new Error('canceling statement due to user request'), { code: '57014' }));
        return { rows: [{}] };
      }
      return new Promise((resolve, reject) => {
        const statement: Running = {
          pid,
          text,
          resolve: () => {
            pool.running.splice(pool.running.indexOf(statement), 1);
            resolve({ rows: [{ total: 0, kind_facets: [], rows: [] }] });
          },
          reject: (err) => {
            pool.running.splice(pool.running.indexOf(statement), 1);
            reject(err);
          },
        };
        pool.running.push(statement);
      });
    },
    async query(text: string, values?: unknown[]) {
      pool.take();
      try {
        return await pool.send(0, text, values);
      } finally {
        pool.busy -= 1;
      }
    },
    async connect() {
      if (pool.connectGate) await pool.connectGate;
      pool.take();
      const pid = pool.nextPid++;
      return {
        query: (text: string, values?: unknown[]) => pool.send(pid, text, values),
        on: () => undefined,
        off: () => undefined,
        release: (err?: unknown) => {
          pool.busy -= 1;
          pool.released.push(err);
        },
      };
    },
  };
  return { pool };
});

vi.mock('../db/db', () => ({
  default: pool,
  isStatementTimeout: (err: unknown) => (err as { code?: string } | null)?.code === '57014',
}));

import { resetAvailability, shedReason } from '../db/availability';
import { searchPublicMcpCatalog } from '../db/helper';
import { runCatalogSearch, runCatalogSuggest } from '../db/search';
import { resolveSearchRequest } from '../search/params';
import { GET as hitVersionsRoute } from '../../src/app/api/search/hit-versions/route';
import { GET as suggestRoute } from '../../src/app/api/search/suggest/route';

const SUGGEST_URL = 'https://browse.example.test/api/search/suggest?q=order';
const HIT_VERSIONS_URL =
  'https://browse.example.test/api/search/hit-versions?id=v:1&type=version&tenant=acme&project=orders&version=1.0.0';

/** Let every pending promise callback run. */
const settle = () => vi.advanceTimersByTimeAsync(0);

/** End every running statement, and those that start in their place. */
async function finishAll(): Promise<void> {
  while (pool.running.length > 0) {
    for (const statement of [...pool.running]) statement.resolve();
    await settle();
  }
}

/** The transaction openers sent, which carry the time limit. */
const openers = () => pool.sent.filter((text) => text.startsWith('BEGIN'));

const cancels = () => pool.sent.filter((text) => text.includes('pg_cancel_backend'));

beforeEach(() => {
  vi.useFakeTimers();
  resetAvailability();
  pool.options.max = 10;
  pool.peak = 0;
  pool.sent = [];
  pool.released = [];
  pool.rollbackError = null;
  pool.connectGate = null;
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
});

afterEach(async () => {
  await finishAll();
  // Every connection is given back, whatever the test did.
  expect(pool.busy).toBe(0);
  delete process.env.DB_STATEMENT_TIMEOUT_MS;
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('searches running at once', () => {
  it('leave half the pool to the other pages, and all of them finish', async () => {
    const responses = Promise.all(Array.from({ length: 12 }, () => suggestRoute(new Request(SUGGEST_URL))));
    await settle();
    expect(pool.busy).toBe(5);
    await finishAll();
    expect((await responses).map((response) => response.status)).toEqual(Array(12).fill(200));
    expect(pool.peak).toBe(5);
  });

  it('share one limit, whichever kind of search they are', async () => {
    const request = resolveSearchRequest({ q: 'order' });
    const searches = Promise.all([
      ...Array.from({ length: 4 }, () => runCatalogSearch(request)),
      ...Array.from({ length: 4 }, () => runCatalogSuggest(request)),
      ...Array.from({ length: 4 }, () => searchPublicMcpCatalog('order', 'relevance')),
    ]);
    await settle();
    expect(pool.busy).toBe(5);
    await finishAll();
    await searches;
  });

  it('still run, one at a time, on a pool of one', async () => {
    pool.options.max = 1;
    const responses = Promise.all([suggestRoute(new Request(SUGGEST_URL)), suggestRoute(new Request(SUGGEST_URL))]);
    await settle();
    expect(pool.busy).toBe(1);
    await finishAll();
    expect((await responses).map((response) => response.status)).toEqual([200, 200]);
  });

  it('answer 503 with Retry-After after 3 s without a free place, and refuse no other page', async () => {
    const running = Promise.all(Array.from({ length: 5 }, () => suggestRoute(new Request(SUGGEST_URL))));
    await settle();
    const late = suggestRoute(new Request(SUGGEST_URL));
    await vi.advanceTimersByTimeAsync(3_000);
    const response = await late;
    expect(response.status).toBe(503);
    expect(response.headers.get('Retry-After')).toBe('5');
    expect(shedReason()).toBeNull();
    await finishAll();
    await running;
    // The one that gave up left the queue: the next search gets a place.
    const next = suggestRoute(new Request(SUGGEST_URL));
    await settle();
    expect(pool.running).toHaveLength(1);
    await finishAll();
    expect((await next).status).toBe(200);
  });
});

describe('the time limit of a search statement', () => {
  it('is 3 s, set for its own transaction only', async () => {
    const response = suggestRoute(new Request(SUGGEST_URL));
    await settle();
    expect(openers()).toHaveLength(1);
    expect(openers()[0]).toContain('SET LOCAL statement_timeout = 3000;');
    await finishAll();
    await response;
    expect(pool.sent.at(-1)).toBe('COMMIT');
  });

  it.each([
    ['1000', 1000],
    ['60000', 3000],
    ['0', 3000],
  ])('with DB_STATEMENT_TIMEOUT_MS=%s is %i ms', async (configured, expected) => {
    process.env.DB_STATEMENT_TIMEOUT_MS = configured;
    const response = suggestRoute(new Request(SUGGEST_URL));
    await settle();
    expect(openers()[0]).toContain(`SET LOCAL statement_timeout = ${expected};`);
    await finishAll();
    await response;
  });

  it('ends the transaction when it is reached, and the connection is used again', async () => {
    const response = suggestRoute(new Request(SUGGEST_URL));
    await settle();
    pool.running[0].reject(Object.assign(new Error('canceling statement due to statement timeout'), { code: '57014' }));
    expect((await response).status).toBe(503);
    expect(pool.sent.at(-1)).toBe('ROLLBACK');
    expect(pool.released).toEqual([undefined]);
  });

  it('drops the connection when the transaction cannot be ended', async () => {
    pool.rollbackError = new Error('Connection terminated unexpectedly');
    const response = suggestRoute(new Request(SUGGEST_URL));
    await settle();
    pool.running[0].reject(Object.assign(new Error('read ECONNRESET'), { code: 'ECONNRESET' }));
    expect((await response).status).toBe(503);
    expect(pool.released).toEqual([pool.rollbackError]);
    expect(shedReason()).toBe('unavailable');
  });
});

describe('a request that is given up', () => {
  it.each([
    ['suggestion', suggestRoute, SUGGEST_URL],
    ['version menu', hitVersionsRoute, HIT_VERSIONS_URL],
  ])('cancels its %s statement', async (_name, route, url) => {
    const visitor = new AbortController();
    const response = route(new Request(url, { signal: visitor.signal }));
    await settle();
    expect(pool.running).toHaveLength(1);
    visitor.abort();
    await settle();
    expect(cancels()).toHaveLength(1);
    expect(pool.running).toHaveLength(0);
    expect((await response).status).toBe(499);
    // It is no failure: nothing is logged, and no other request is refused.
    expect(console.error).not.toHaveBeenCalled();
    expect(shedReason()).toBeNull();
  });

  it('leaves the queue without running anything', async () => {
    const running = Promise.all(Array.from({ length: 5 }, () => suggestRoute(new Request(SUGGEST_URL))));
    await settle();
    const visitor = new AbortController();
    const response = suggestRoute(new Request(SUGGEST_URL, { signal: visitor.signal }));
    await settle();
    visitor.abort();
    expect((await response).status).toBe(499);
    await finishAll();
    await running;
    expect(openers()).toHaveLength(5);
    expect(cancels()).toHaveLength(0);
  });

  it('runs nothing when it was given up before it began', async () => {
    const response = await suggestRoute(new Request(SUGGEST_URL, { signal: AbortSignal.abort() }));
    expect(response.status).toBe(499);
    expect(pool.sent).toEqual([]);
  });

  it('never cancels the statement that comes next on the same connection', async () => {
    const visitor = new AbortController();
    const response = suggestRoute(new Request(SUGGEST_URL, { signal: visitor.signal }));
    await settle();
    // The pool has no connection for the cancel until after the statement has ended.
    let open = () => undefined as void;
    pool.connectGate = new Promise((resolve) => (open = resolve));
    visitor.abort();
    await finishAll();
    await response;
    open();
    await settle();
    expect(cancels()).toHaveLength(0);
  });

  it('has no effect once the search has answered', async () => {
    const visitor = new AbortController();
    const response = suggestRoute(new Request(SUGGEST_URL, { signal: visitor.signal }));
    await settle();
    await finishAll();
    expect((await response).status).toBe(200);
    visitor.abort();
    await settle();
    expect(cancels()).toHaveLength(0);
  });
});
