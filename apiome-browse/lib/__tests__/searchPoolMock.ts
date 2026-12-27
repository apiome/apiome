/**
 * A stand-in for the Browse pool in tests that run a search (#7615).
 *
 * `lib/db/searchQuery.ts` checks a client out and wraps the statement in a transaction with its own
 * time limit. This pool hands every statement to one recorder and leaves the wrapping out, so a test
 * sees the statements a loader wrote and nothing else.
 */

/** What answers a statement: a `vi.fn()`, or a real client. */
type Runner = (text: string, values?: unknown[]) => Promise<unknown>;

/** The statements `searchQuery` adds around a loader's own. */
const WRAPPING = /^(BEGIN|COMMIT|ROLLBACK)\b/;

/**
 * Build the default export of a mocked `lib/db/db.ts`.
 *
 * @param query - Runs a statement; both `pool.query` and a checked-out client use it.
 * @returns The stand-in pool, with the default size of 10.
 */
export function searchPoolMock(query: Runner) {
  const client = {
    query: async (text: string, values?: unknown[]) =>
      WRAPPING.test(text) ? [{ rows: [] }, { rows: [] }, { rows: [{ pid: 1 }] }] : query(text, values),
    on: () => undefined,
    off: () => undefined,
    release: () => undefined,
  };
  return { query, connect: async () => client, options: { max: 10 } };
}
