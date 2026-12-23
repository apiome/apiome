/**
 * @jest-environment node
 *
 * The end of the UI workflow names the tests that failed (REL-7, #8094):
 * `scripts/report-failed-tests.js` reads Jest's `--json` output and prints one line per failure.
 */

import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

// eslint-disable-next-line @typescript-eslint/no-require-imports
const report = require('../scripts/report-failed-tests.js') as {
  collectFailures: (results: unknown, cwd?: string) => {
    failed: { file: string; name: string }[];
    brokenSuites: { file: string; message: string }[];
  };
  formatLog: (failures: ReturnType<typeof report.collectFailures>) => string;
  formatSummary: (failures: ReturnType<typeof report.collectFailures>) => string;
  main: (path: string) => string;
};

/** A Jest `--json` result with one failing test, one passing test and one suite that did not run. */
const RESULTS = {
  numFailedTests: 1,
  testResults: [
    {
      name: '/repo/apiome-ui/tests/z-index-scale.test.tsx',
      status: 'failed',
      message: 'expect(received).toEqual(expected)',
      assertionResults: [
        {
          ancestorTitles: ['no literal z-index'],
          title: 'appears in any declaration in globals.css',
          fullName: 'no literal z-index appears in any declaration in globals.css',
          status: 'failed',
        },
        { ancestorTitles: ['no literal z-index'], title: 'passes', fullName: 'x passes', status: 'passed' },
      ],
    },
    {
      name: '/repo/apiome-ui/tests/action-guard-db.test.ts',
      status: 'failed',
      message: '\u001b[1m\n  ● Test suite failed to run\u001b[22m\n\n  TypeError: x is not a function',
      assertionResults: [],
    },
    { name: '/repo/apiome-ui/tests/ok.test.ts', status: 'passed', assertionResults: [] },
  ],
};

describe('report-failed-tests', () => {
  const failures = report.collectFailures(RESULTS, '/repo/apiome-ui');

  it('lists each failed test by file and full name, and leaves passing ones out', () => {
    expect(failures.failed).toEqual([
      {
        file: 'tests/z-index-scale.test.tsx',
        name: 'no literal z-index appears in any declaration in globals.css',
      },
    ]);
  });

  it('lists a suite that failed without running a test, with the first line of its message', () => {
    expect(failures.brokenSuites).toEqual([
      { file: 'tests/action-guard-db.test.ts', message: '● Test suite failed to run' },
    ]);
  });

  it('builds the full name from the describe titles when Jest gives none', () => {
    const { failed } = report.collectFailures(
      { testResults: [{ name: '/r/a.test.ts', status: 'failed', assertionResults: [{ ancestorTitles: ['outer', 'inner'], title: 'it', status: 'failed' }] }] },
      '/r'
    );
    expect(failed).toEqual([{ file: 'a.test.ts', name: 'outer › inner › it' }]);
  });

  it('prints a log line per failure under the counts', () => {
    expect(report.formatLog(failures)).toBe(
      [
        '1 failed test(s), 1 suite(s) that did not run:',
        '  ● tests/z-index-scale.test.tsx › no literal z-index appears in any declaration in globals.css',
        '  ● tests/action-guard-db.test.ts: ● Test suite failed to run',
      ].join('\n')
    );
  });

  it('says so when nothing failed', () => {
    const none = report.collectFailures({ testResults: [] });
    expect(report.formatLog(none)).toBe('No test failed.');
    expect(report.formatSummary(none)).toContain('No test failed.');
  });

  it('escapes Markdown in the job summary', () => {
    const summary = report.formatSummary({ failed: [{ file: 'a.ts', name: 'reads `*literal*` <b>' }], brokenSuites: [] });
    expect(summary).toContain('- `a.ts` › reads \\`\\*literal\\*\\` \\<b\\>');
  });

  describe('main', () => {
    let dir: string;
    const ORIGINAL = process.env.GITHUB_STEP_SUMMARY;

    beforeEach(() => {
      dir = mkdtempSync(join(tmpdir(), 'failed-tests-'));
      process.env.GITHUB_STEP_SUMMARY = join(dir, 'summary.md');
      jest.spyOn(console, 'log').mockImplementation(() => undefined);
    });

    afterEach(() => {
      rmSync(dir, { recursive: true, force: true });
      if (ORIGINAL === undefined) delete process.env.GITHUB_STEP_SUMMARY;
      else process.env.GITHUB_STEP_SUMMARY = ORIGINAL;
      jest.restoreAllMocks();
    });

    it('reads the results file, prints the report and appends the job summary', () => {
      const path = join(dir, 'jest-results.json');
      writeFileSync(path, JSON.stringify(RESULTS));
      const printed = report.main(path);
      expect(printed).toContain('1 failed test(s)');
      expect(readFileSync(join(dir, 'summary.md'), 'utf8')).toContain('### apiome-ui failed tests');
    });

    it('reports a missing results file instead of failing', () => {
      expect(report.main(join(dir, 'missing.json'))).toMatch(/^No Jest results at .*: the test step did not finish\.$/);
      expect(readFileSync(join(dir, 'summary.md'), 'utf8')).toContain('did not finish');
    });

    it('reports an unreadable results file instead of failing', () => {
      const path = join(dir, 'broken.json');
      writeFileSync(path, '{ not json');
      expect(report.main(path)).toMatch(/^Could not read the Jest results at /);
    });
  });
});
