/**
 * How long a database statement may run, from the environment. Imports no other `lib/db` module, so both the
 * pool (`db.ts`) and the search limits (`searchQuery.ts`) read it.
 */

import 'server-only';

/** Longest time one search statement may run, in milliseconds (RCB-36, #7615). */
const SEARCH_STATEMENT_TIMEOUT_MS = 3000;

/**
 * The limit of every statement on the pool.
 *
 * @returns Milliseconds from `DB_STATEMENT_TIMEOUT_MS` (default 30000); `0` means no limit.
 */
export function statementTimeoutMs(): number {
  const parsed = parseInt(process.env.DB_STATEMENT_TIMEOUT_MS || '', 10);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : 30000;
}

/**
 * The limit of a search statement.
 *
 * @returns 3000 ms, or the pool's own limit when that is shorter. Never `0`: a search always has one.
 */
export function searchStatementTimeoutMs(): number {
  return Math.min(statementTimeoutMs() || SEARCH_STATEMENT_TIMEOUT_MS, SEARCH_STATEMENT_TIMEOUT_MS);
}
