/**
 * @jest-environment node
 */
/**
 * The apiome-ui CI gates, held without running them (RCU-67, #7871).
 *
 * Each of these once reported success without checking anything: the OLO sign-in journey ran only
 * `actions/checkout`, ESLint ran nowhere, most Playwright specs ran nowhere, the database suites
 * were skipped because the workflow never set their variables, and every server test ran signed out
 * through a blanket `server-session` mapper. This suite fails when one of them is switched off again.
 */

import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { parse as parseYaml } from 'yaml';

import jestConfig from '../jest.config';
import { A11Y_SPEC_FILES } from '../e2e/a11y/routes';
import {
  FAILING_SIGNED_OUT_SPEC_FILES,
  NEEDS_BACKEND_SPEC_FILES,
  SIGNED_OUT_SPEC_FILES,
} from '../e2e/signed-out-specs';
import { databaseSuite, REQUIRE_DB_SUITES_VARIABLE } from './helpers/database-suite';

const ROOT = join(__dirname, '..');
const WORKFLOWS = join(ROOT, '..', '.github', 'workflows');

/** One step of a GitHub Actions job, as far as these checks read it. */
interface Step {
  name?: string;
  uses?: string;
  run?: string;
  env?: Record<string, string>;
  'working-directory'?: string;
}

/**
 * Read a workflow's steps.
 *
 * @param file The workflow file under `.github/workflows/`.
 * @param job The job id.
 * @returns The workflow text and the job's steps.
 */
function workflow(file: string, job: string): { text: string; steps: Step[] } {
  const text = readFileSync(join(WORKFLOWS, file), 'utf8');
  const parsed = parseYaml(text) as { jobs: Record<string, { steps: Step[] }> };
  return { text, steps: parsed.jobs[job].steps };
}

/**
 * The step whose `run` contains `command`.
 *
 * @param steps The job's steps.
 * @param command A fragment of the command.
 * @returns The step, or `undefined`.
 */
function stepRunning(steps: Step[], command: string): Step | undefined {
  return steps.find((step) => step.run?.includes(command));
}

describe('the OLO sign-in journey (e2e-journey.yml)', () => {
  const { text, steps } = workflow('e2e-journey.yml', 'journey');

  test('runs the journey, not only a checkout', () => {
    expect(steps.length).toBeGreaterThan(1);
    expect(stepRunning(steps, 'docker compose up')).toBeDefined();
    expect(stepRunning(steps, 'yarn test:e2e:journey')).toBeDefined();
    expect(stepRunning(steps, 'tests/test_journey_olo.py')).toBeDefined();
  });

  test('has no step left commented out', () => {
    expect(text).not.toMatch(/^\s*#\s*-\s*name:/m);
    expect(text).not.toMatch(/^\s*#\s*(uses|run):/m);
  });
});

/** A whole workflow, as far as the end-to-end checks below read it. */
interface Workflow {
  on: Record<string, unknown>;
  concurrency?: { group: string };
  jobs: Record<
    string,
    { if?: string; needs?: string[]; uses?: string; with?: Record<string, string>; env?: Record<string, string>; steps?: Step[] }
  >;
}

/**
 * Parse a whole workflow file.
 *
 * @param file The workflow file under `.github/workflows/`.
 * @returns The parsed workflow.
 */
function parsedWorkflow(file: string): Workflow {
  return parseYaml(readFileSync(join(WORKFLOWS, file), 'utf8')) as Workflow;
}

/** Every host port `docker compose up rest` publishes: postgres, REST and MinIO's two. */
const STACK_PORTS = [
  'POSTGRES_PUBLISH_PORT',
  'APIOME_REST_HTTP_PORT',
  'MINIO_API_PUBLISH_PORT',
  'MINIO_CONSOLE_PUBLISH_PORT',
];

// The end-to-end runs (REL-13, #8103): the golden path and the OLO journey run every night on main
// and by hand, and a failed night opens or updates one issue; a stack on the shared runner
// publishes only ports it picked free.
describe.each([
  ['golden-path.yml', 'golden-path'],
  ['e2e-journey.yml', 'journey'],
])('the nightly end-to-end run %s', (file, job) => {
  const parsed = parsedWorkflow(file);

  test('runs every night and by hand', () => {
    expect(parsed.on).toHaveProperty('schedule');
    expect(parsed.on).toHaveProperty('workflow_dispatch');
  });

  test('reports a failed night as an issue', () => {
    const report = parsed.jobs['report-nightly-failure'];
    expect(report).toBeDefined();
    expect(report.uses).toBe('./.github/workflows/report-nightly-failure.yml');
    expect(report.needs).toEqual([job]);
    expect(report.if).toBe("failure() && github.event_name == 'schedule'");
    expect(report.with?.workflow).toBe(file);
    expect(report.with?.title).toMatch(/^Nightly .+ failed$/);
  });
});

describe('the OLO journey stack (e2e-journey.yml)', () => {
  const { steps } = workflow('e2e-journey.yml', 'journey');

  test('picks every published port free, MinIO included, and names its compose project per run', () => {
    const pick = stepRunning(steps, 'scripts/pick_free_ports.py');
    for (const port of STACK_PORTS) expect(pick?.run).toContain(port);
    expect(parsedWorkflow('e2e-journey.yml').jobs.journey.env?.COMPOSE_PROJECT_NAME).toContain('github.run_id');
  });
});

describe('the golden path (golden-path.yml)', () => {
  test('shares one concurrency group with the docs screenshots, which publish the same ports', () => {
    const golden = parsedWorkflow('golden-path.yml').concurrency?.group;
    expect(golden).toBeTruthy();
    expect(parsedWorkflow('apiome-docs-screenshots.yml').concurrency?.group).toBe(golden);
  });
});

describe('the Catalog Journey (e2e-catalog-journey.yml)', () => {
  const parsed = parsedWorkflow('e2e-catalog-journey.yml');

  test.each(['journey', 'exporter'])('job %s picks its own ports, so both can run on one machine', (job) => {
    const pick = stepRunning(parsed.jobs[job].steps ?? [], 'scripts/pick_free_ports.py');
    for (const port of [...STACK_PORTS, 'JOURNEY_UI_PORT', 'MOCK_OAUTH_PORT']) expect(pick?.run).toContain(port);
    expect(parsed.jobs[job].env?.COMPOSE_PROJECT_NAME).toContain('github.run_id');
  });

  test('the two jobs name different compose projects', () => {
    expect(parsed.jobs.journey.env?.COMPOSE_PROJECT_NAME).not.toBe(parsed.jobs.exporter.env?.COMPOSE_PROJECT_NAME);
  });
});

describe('the Jest workflow (apiome-ui.yml)', () => {
  const { steps } = workflow('apiome-ui.yml', 'test');
  const index = (command: string) => steps.findIndex((step) => step.run?.includes(command));

  test('installs exactly what yarn.lock pins', () => {
    for (const step of steps.filter((s) => /\byarn install\b/.test(s.run ?? ''))) {
      expect(step.run).toMatch(/yarn install --immutable/);
    }
    expect(index('yarn install --immutable')).toBeGreaterThanOrEqual(0);
  });

  test('lints with no warning allowed', () => {
    expect(stepRunning(steps, 'yarn lint --max-warnings=0')).toBeDefined();
  });

  test('migrates the database before the tests run', () => {
    const migrate = index('apiome-db/dist/cli.js migrate');
    expect(migrate).toBeGreaterThanOrEqual(0);
    expect(migrate).toBeLessThan(index('yarn test:coverage'));
  });

  test('requires every database suite and sets the variable each one names', () => {
    const env = stepRunning(steps, 'yarn test:coverage')?.env ?? {};
    expect(env[REQUIRE_DB_SUITES_VARIABLE]).toBe('1');
    const named = new Set<string>();
    const files = (readdirSync(join(ROOT, 'tests'), { recursive: true }) as string[]).filter(
      (file) => /\.test\.tsx?$/.test(file) && !file.endsWith('ci-gates.test.ts'),
    );
    for (const file of files) {
      const source = readFileSync(join(ROOT, 'tests', file), 'utf8');
      for (const match of source.matchAll(/databaseSuite\(\s*'([A-Z0-9_]+)'/g)) named.add(match[1]);
      // A suite that reads a database URL directly would be skipped in CI without anyone noticing.
      expect({ file, direct: /process\.env\.[A-Z0-9_]*TEST_DATABASE_URL/.test(source) }).toEqual({
        file,
        direct: false,
      });
    }
    expect([...named]).toEqual(
      expect.arrayContaining([
        'ACTION_GUARD_TEST_DATABASE_URL',
        'IMPORT_STAGING_TEST_DATABASE_URL',
        'TENANT_SCOPE_TEST_DATABASE_URL',
        'PLAN_LIMITS_TEST_DATABASE_URL',
        'PROJECT_WRITES_TEST_DATABASE_URL',
        'HOME_MEMBERSHIP_TEST_DATABASE_URL',
      ]),
    );
    for (const variable of named) expect(env[variable]).toBeTruthy();
  });

  test('builds with the production configuration', () => {
    const build = stepRunning(steps, 'yarn build');
    expect(build).toBeDefined();
    expect(build?.env?.NODE_ENV).toBeUndefined();
  });
});

describe('the Playwright specs (e2e/signed-out-specs.ts)', () => {
  const topLevel = readdirSync(join(ROOT, 'e2e')).filter((file) => file.endsWith('.spec.ts'));
  /** Where each spec runs; the a11y config also runs `login-a11y.spec.ts` by name. */
  const homes: Record<string, readonly string[]> = {
    'signed out (every pull request)': SIGNED_OUT_SPEC_FILES,
    'accessibility gate': [...A11Y_SPEC_FILES, 'login-a11y.spec.ts'],
    'needs a backend (on demand)': NEEDS_BACKEND_SPEC_FILES,
    'failing, to fix': FAILING_SIGNED_OUT_SPEC_FILES,
  };

  test('every top-level spec has exactly one place to run', () => {
    const placed = topLevel.map((file) => ({
      file,
      homes: Object.entries(homes)
        .filter(([, files]) => files.includes(file))
        .map(([home]) => home),
    }));
    expect(placed.filter((entry) => entry.homes.length !== 1)).toEqual([]);
  });

  test('every listed spec exists', () => {
    const listed = [...SIGNED_OUT_SPEC_FILES, ...NEEDS_BACKEND_SPEC_FILES, ...FAILING_SIGNED_OUT_SPEC_FILES];
    expect(listed.filter((file) => !topLevel.includes(file))).toEqual([]);
  });

  test('the signed-out specs run on pull requests', () => {
    const { text, steps } = workflow('apiome-ui-e2e.yml', 'signed-out');
    expect(parseYaml(text).on).toHaveProperty('pull_request');
    expect(stepRunning(steps, 'yarn test:e2e:signed-out')).toBeDefined();
    const config = readFileSync(join(ROOT, 'playwright.signed-out.config.ts'), 'utf8');
    expect(config).toMatch(/testMatch:\s*\[\.\.\.SIGNED_OUT_SPEC_FILES\]/);
  });
});

describe('ESLint (eslint.config.mjs)', () => {
  const config = readFileSync(join(ROOT, 'eslint.config.mjs'), 'utf8');
  const suppressions = JSON.parse(readFileSync(join(ROOT, 'eslint-suppressions.json'), 'utf8')) as Record<
    string,
    Record<string, { count: number }>
  >;

  test('reports stale disable comments and raises the hook rules to errors', () => {
    expect(config).toMatch(/reportUnusedDisableDirectives:\s*"error"/);
    expect(config).toMatch(/"react-hooks\/exhaustive-deps":\s*"error"/);
  });

  test('the suppressions baseline never covers the rules the gate exists for', () => {
    const guarded = ['react-hooks/rules-of-hooks', 'hive/no-px-typography', 'hive/no-native-dialog'];
    const offenders = Object.entries(suppressions).flatMap(([file, rules]) =>
      Object.keys(rules)
        .filter((rule) => guarded.includes(rule))
        // Playwright fixtures call their parameter `use`, which the hooks rule mistakes for React's.
        .filter((rule) => !(rule === 'react-hooks/rules-of-hooks' && file.startsWith('e2e/')))
        .map((rule) => `${file}: ${rule}`),
    );
    expect(offenders).toEqual(['tests/guide-editor-custom-rules.test.tsx: react-hooks/rules-of-hooks']);
  });
});

describe('Jest configuration', () => {
  test('has a coverage floor', () => {
    const floor = jestConfig.coverageThreshold?.global;
    expect(floor).toEqual(
      expect.objectContaining({
        statements: expect.any(Number),
        branches: expect.any(Number),
        functions: expect.any(Number),
        lines: expect.any(Number),
      }),
    );
  });

  test('does not map lib/auth/server-session to a stub for every suite', () => {
    const mapped = Object.keys(jestConfig.moduleNameMapper ?? {}).filter((pattern) =>
      new RegExp(pattern).test('../lib/auth/server-session'),
    );
    expect(mapped).toEqual([]);
  });

  test('a server test reaches the real session reader', () => {
    const actual = jest.requireActual<typeof import('../lib/auth/server-session')>('../lib/auth/server-session');
    expect(actual.getAuthSession).not.toHaveProperty('mock');
  });
});

describe('databaseSuite', () => {
  test('skips a suite whose variable is unset', () => {
    expect(databaseSuite('X_TEST_DATABASE_URL', {})).toEqual({ url: undefined, describeDb: describe.skip });
  });

  test('runs a suite whose variable is set', () => {
    expect(databaseSuite('X_TEST_DATABASE_URL', { X_TEST_DATABASE_URL: ' postgresql://db ' })).toEqual({
      url: 'postgresql://db',
      describeDb: describe,
    });
  });

  test('fails a suite whose variable is unset when CI requires the database suites', () => {
    expect(() => databaseSuite('X_TEST_DATABASE_URL', { [REQUIRE_DB_SUITES_VARIABLE]: '1', X_TEST_DATABASE_URL: ' ' })).toThrow(
      /X_TEST_DATABASE_URL is not set/,
    );
  });
});
