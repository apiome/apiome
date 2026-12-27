/**
 * How Browse runs a search statement (RCB-36, #7615).
 *
 * Search is public, the palette asks while a visitor types, and it shares one connection pool with
 * every page. {@link searchQuery} is `dbQuery` with three limits, so slow searches cannot take the
 * site down with them:
 *
 *   - **Time.** The statement runs in a transaction of its own with a short `statement_timeout`
 *     (`searchStatementTimeoutMs`), not the pool's 30 s.
 *   - **Connections.** At most half the pool's connections run searches at once. A search beyond that
 *     waits its turn, and fails after {@link SLOT_WAIT_MS}.
 *   - **Interest.** When the request is aborted, the search leaves the queue, or PostgreSQL is told to
 *     cancel its statement.
 */

import 'server-only';
import type { PoolClient, QueryResult, QueryResultRow } from 'pg';
import { isConnectionFailure } from './availability';
import connectionPool from './db';
import { DatabaseUnavailableError } from './errors';
import { databaseFailure } from './query';
import { searchStatementTimeoutMs } from './statementTimeout';

/** How long a search waits for its turn, in milliseconds. */
const SLOT_WAIT_MS = 3000;

/** Searches running now, in this process. */
let running = 0;

/** The searches waiting for their turn, first come first served; calling one gives it its turn. */
const waiting: (() => void)[] = [];

/** How many searches may run at once: half the pool, and at least one. */
function maxRunning(): number {
  return Math.max(1, Math.floor((connectionPool.options.max ?? 10) / 2));
}

/**
 * Wait for a turn. Whoever gets one must call {@link releaseSlot} afterwards.
 *
 * @param signal - The request's signal.
 * @throws The signal's reason when the request is aborted, or an error after {@link SLOT_WAIT_MS}.
 */
async function acquireSlot(signal?: AbortSignal): Promise<void> {
  signal?.throwIfAborted();
  if (running < maxRunning()) {
    running += 1;
    return;
  }
  await new Promise<void>((resolve, reject) => {
    const stopWaiting = () => {
      clearTimeout(timer);
      signal?.removeEventListener('abort', onAbort);
    };
    const take = () => {
      stopWaiting();
      resolve();
    };
    const giveUp = (reason: unknown) => {
      waiting.splice(waiting.indexOf(take), 1);
      stopWaiting();
      reject(reason);
    };
    const onAbort = () => giveUp(signal?.reason);
    const timer = setTimeout(() => giveUp(new Error('too many searches are running')), SLOT_WAIT_MS);
    signal?.addEventListener('abort', onAbort, { once: true });
    waiting.push(take);
  });
}

/** Give the turn to the search that has waited longest, or back. */
function releaseSlot(): void {
  const next = waiting.shift();
  if (next) next();
  else running -= 1;
}

/**
 * Use one pooled connection and give it back.
 *
 * @param work - What to do with it. It calls `discard` when the connection must not be used again.
 * @returns What `work` returns.
 */
async function withClient<T>(work: (client: PoolClient, discard: (err: Error) => void) => Promise<T>): Promise<T> {
  const client = await connectionPool.connect();
  let broken: Error | undefined;
  const discard = (err: Error) => {
    broken = err;
  };
  // A checked-out client whose connection drops emits `error`; unhandled, it would end the process.
  client.on('error', discard);
  try {
    return await work(client, discard);
  } finally {
    client.off('error', discard);
    client.release(broken);
  }
}

/**
 * Cancel a connection's statement when the request is aborted. This needs a second connection; when
 * the pool has none before the statement ends, nothing is sent and the time limit does the work.
 *
 * @param pid - The connection's PostgreSQL process.
 * @param signal - The request's signal.
 * @returns Call it when the statement has ended, before the connection is used for anything else: it
 *   waits for a cancel already sent, which could otherwise hit the next statement.
 */
function cancelOnAbort(pid: number, signal?: AbortSignal): () => Promise<void> {
  let ended = false;
  let sent: Promise<unknown> | undefined;
  const cancel = () => {
    withClient(async (client) => {
      if (ended) return;
      sent = client.query('SELECT pg_cancel_backend($1)', [pid]);
      await sent;
    }).catch((err) => console.error('[db] could not cancel a search:', (err as Error).message));
  };
  signal?.addEventListener('abort', cancel, { once: true });
  return async () => {
    ended = true;
    signal?.removeEventListener('abort', cancel);
    await sent?.catch(() => undefined);
  };
}

/** Run one statement in a read-only transaction with the search time limit. */
function runLimited<R extends QueryResultRow>(
  text: string,
  values: unknown[],
  signal?: AbortSignal
): Promise<QueryResult<R>> {
  return withClient(async (client, discard) => {
    signal?.throwIfAborted();
    try {
      // One round trip; `pg` answers several statements with one result each.
      const opened = (await client.query(
        `BEGIN READ ONLY; SET LOCAL statement_timeout = ${searchStatementTimeoutMs()}; SELECT pg_backend_pid() AS pid`
      )) as unknown as QueryResult<{ pid: number }>[];
      signal?.throwIfAborted();
      const statementEnded = cancelOnAbort(opened[2].rows[0].pid, signal);
      const result = await client.query<R>(text, values).finally(statementEnded);
      await client.query('COMMIT');
      return result;
    } catch (err) {
      await client.query('ROLLBACK').catch(discard);
      throw err;
    }
  });
}

/**
 * Run one search statement within the limits above.
 *
 * @param scope - The loader's name, for the log line.
 * @param text - The SQL text.
 * @param values - The statement's parameters.
 * @param signal - The request's signal; aborting it cancels the search.
 * @returns The query result.
 * @throws DatabaseUnavailableError When the statement failed, ran too long, did not get its turn in
 *   time, or was aborted (which is not logged as a failure).
 */
export async function searchQuery<R extends QueryResultRow>(
  scope: string,
  text: string,
  values: unknown[],
  signal?: AbortSignal
): Promise<QueryResult<R>> {
  try {
    await acquireSlot(signal);
    try {
      return await runLimited<R>(text, values, signal);
    } finally {
      releaseSlot();
    }
  } catch (err) {
    if (signal?.aborted && !isConnectionFailure(err)) throw new DatabaseUnavailableError(scope, err);
    throw databaseFailure(scope, err);
  }
}
