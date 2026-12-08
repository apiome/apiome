/**
 * Real-PostgreSQL Jest suites (RCU-67, #7871).
 *
 * A suite that needs a migrated database names the variable that holds its URL. Locally the suite
 * is skipped when that variable is unset, so `yarn test` still runs on a laptop with no database.
 * In CI the workflow migrates its PostgreSQL container with apiome-db, sets every suite's variable
 * and sets `APIOME_UI_REQUIRE_DB_SUITES=1`; a suite whose variable is then missing *fails* instead
 * of being skipped, so a renamed variable or a dropped workflow line cannot turn the database
 * suites into a silent no-op again.
 *
 * `tests/ci-gates.test.ts` checks that every variable named here is set in
 * `.github/workflows/apiome-ui.yml`.
 */

import { describe } from '@jest/globals';

/** Set by the CI workflow: a missing database URL is a failure, not a skip. */
export const REQUIRE_DB_SUITES_VARIABLE = 'APIOME_UI_REQUIRE_DB_SUITES';

/** What a database suite needs to start. */
export interface DatabaseSuite {
  /** The migrated database's URL, or `undefined` when the suite is skipped. */
  url: string | undefined;
  /** `describe` when the database is available, `describe.skip` otherwise. */
  describeDb: typeof describe | typeof describe.skip;
}

/**
 * Resolve a real-database suite's URL and its `describe`.
 *
 * @param variable The environment variable that names the suite's migrated database
 *   (for example `IMPORT_STAGING_TEST_DATABASE_URL`).
 * @param env The environment to read; defaults to `process.env` (a parameter so it can be tested).
 * @returns The URL (trimmed) and `describe` / `describe.skip`.
 * @throws Error when `APIOME_UI_REQUIRE_DB_SUITES=1` and the variable is unset or blank.
 */
export function databaseSuite(variable: string, env: NodeJS.ProcessEnv = process.env): DatabaseSuite {
  const url = env[variable]?.trim() || undefined;
  if (!url && env[REQUIRE_DB_SUITES_VARIABLE] === '1') {
    throw new Error(
      `${variable} is not set, but ${REQUIRE_DB_SUITES_VARIABLE}=1 requires every database suite to run. ` +
        'Set it to a database migrated with apiome-db (see .github/workflows/apiome-ui.yml).',
    );
  }
  return { url, describeDb: url ? describe : describe.skip };
}
