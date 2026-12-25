/**
 * Run a transaction on one pooled client.
 *
 * `pool.query()` checks a client out for a single statement and puts it straight back, so
 * `pool.query('BEGIN')` followed by more `pool.query()` calls does not make a transaction: under
 * concurrent requests the statements land on different clients, the `BEGIN` leaves its client in
 * an open transaction, and whatever unrelated request picks that client up next runs inside it —
 * holding its row locks until some `COMMIT` or `ROLLBACK` happens to reach the same client. Every
 * statement of a transaction has to run on the client that began it.
 */

// `./db` exports the pool with `module.exports`, like the other lib/db consumers it is `require`d.
// eslint-disable-next-line @typescript-eslint/no-require-imports
const connectionPool = require('./db');

/** The client a transaction's statements run on. */
export type TransactionClient = {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  query: (text: string, params?: any[]) => Promise<any>;
};

/** A result to return after undoing the transaction; made with {@link rollbackWith}. */
class RolledBack<T> {
  constructor(readonly value: T) {}
}

/**
 * End a transaction without keeping its writes, and still return a result: `work` returns
 * `rollbackWith(answer)` where it refuses rather than fails.
 *
 * @param value What {@link withTransaction} should return.
 * @returns A marker for `work` to return.
 */
export function rollbackWith<T>(value: T): RolledBack<T> {
  return new RolledBack(value);
}

/**
 * Check out one client, run `work` between `BEGIN` and `COMMIT` on it, and release it.
 *
 * @param work The statements of the transaction. They must go through the client it is given.
 * @param heldClient A client the caller already holds and is not using in a transaction. The
 *   transaction runs on it and leaves it checked out; omitted, one is taken from the pool.
 * @returns Whatever `work` returns, once the transaction has committed — or, for
 *   {@link rollbackWith}, once it has been rolled back.
 * @throws Whatever `work` throws, after the transaction has been rolled back.
 */
export async function withTransaction<T>(
  work: (client: TransactionClient) => Promise<T | RolledBack<T>>,
  heldClient?: TransactionClient,
): Promise<T> {
  const pooledClient = heldClient ? null : await connectionPool.connect();
  const client: TransactionClient = heldClient ?? pooledClient;
  let unusable: Error | undefined;
  try {
    await client.query('BEGIN');
    const result = await work(client);
    if (result instanceof RolledBack) {
      await client.query('ROLLBACK');
      return result.value;
    }
    await client.query('COMMIT');
    return result;
  } catch (error) {
    try {
      await client.query('ROLLBACK');
    } catch (rollbackError) {
      // The transaction could not be ended, so the client must not go back into the pool.
      unusable = rollbackError instanceof Error ? rollbackError : new Error(String(rollbackError));
    }
    throw error;
  } finally {
    pooledClient?.release(unusable);
  }
}
