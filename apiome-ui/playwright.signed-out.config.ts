import { defineConfig, devices } from '@playwright/test';
import { dotEnvValues } from './e2e/journey/support/env';
import { SIGNED_OUT_SPEC_FILES } from './e2e/signed-out-specs';

/**
 * Playwright configuration for the signed-out specs (RCU-67, #7871).
 *
 * Runs the top-level `e2e/*.spec.ts` files listed in `SIGNED_OUT_SPEC_FILES`
 * (`e2e/signed-out-specs.ts`): the ones that need no session, no REST API and no Postgres, because
 * they drive the `/design-system` galleries, fixture pages mounted into `GET /login`, or the monitor
 * site with its batch route answered in the browser. CI runs it
 * on every pull request in `.github/workflows/apiome-ui-e2e.yml`.
 *
 * The app under test gets the same pinned login environment as the accessibility gate (GitHub +
 * GitLab SSO on with dummy credentials, the beta background off), so fixture pages render the same
 * everywhere.
 *
 * Run with: `yarn test:e2e:signed-out` (starts `next dev` on :3400 unless one is running there).
 */
const UI_PORT = Number(process.env.SIGNED_OUT_UI_PORT || 3400);
const BASE_URL = `http://localhost:${UI_PORT}`;

/** Env for the app under test: `.env` values, then the pins that make rendering deterministic. */
function signedOutServerEnv(): Record<string, string> {
  return {
    ...dotEnvValues(),
    // Stop scripts/run.sh from re-sourcing .env over these pins.
    APIOME_LOAD_DOTENV: '0',
    BETTER_AUTH_URL: BASE_URL,
    BETTER_AUTH_SECRET:
      process.env.BETTER_AUTH_SECRET || dotEnvValues().BETTER_AUTH_SECRET || 'signed-out-e2e-secret',
    GITHUB_ID: 'mock-github-client',
    GITHUB_SECRET: 'mock-github-secret',
    GITLAB_CLIENT_ID: 'mock-gitlab-client',
    GITLAB_CLIENT_SECRET: 'mock-gitlab-secret',
    NEXT_PUBLIC_BETA_MODE: '',
    // The monitor site is off without a password; `monitor-operations.spec.ts` signs in with this one.
    MONITOR_PASSWORD: 'apiome-monitor-dev',
  };
}

export default defineConfig({
  testDir: './e2e',
  testMatch: [...SIGNED_OUT_SPEC_FILES],
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  // One worker on the shared self-hosted runner; locally, half the cores at most.
  workers: process.env.CI ? 1 : '50%',

  reporter: [['html', { outputFolder: 'playwright-report-signed-out', open: 'never' }], ['list']],

  use: {
    baseURL: BASE_URL,
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
    video: 'on-first-retry',
  },

  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],

  webServer: {
    // CI (`SIGNED_OUT_USE_BUILD=1`) serves the production build it has just made: `next dev` can
    // serve a stale CSS chunk, and several specs measure computed styles.
    command: process.env.SIGNED_OUT_USE_BUILD ? `npx next start -p ${UI_PORT}` : `yarn dev --port ${UI_PORT}`,
    url: `${BASE_URL}/login`,
    env: signedOutServerEnv(),
    reuseExistingServer: !process.env.CI,
    timeout: 240 * 1000,
  },

  timeout: 60 * 1000,
  expect: {
    timeout: 10 * 1000,
  },
});
