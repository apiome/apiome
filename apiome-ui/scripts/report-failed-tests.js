/**
 * Print the names of the failed tests of a Jest run (REL-7, #8094).
 *
 * The UI workflow runs Jest with `--json --outputFile=jest-results.json`. A red check used to
 * mean scrolling a log of 26,000 tests for the `●` lines; this script ends the job with just the
 * failures, in the log and in the job summary, so a red check can be read at a glance.
 *
 *   node scripts/report-failed-tests.js jest-results.json
 *
 * It always exits 0: the test step has already failed the job, and a missing or unreadable
 * results file (Jest killed, the step skipped) is reported, not turned into a second failure.
 */

'use strict';

/* eslint-disable @typescript-eslint/no-require-imports -- CommonJS on purpose: CI runs it with plain
   `node`, and the jest suite `require`s it (the package has no `"type": "module"`). */
const { appendFileSync, existsSync, readFileSync } = require('node:fs');
const { relative } = require('node:path');

/**
 * One failed test, as the report lists it.
 *
 * @typedef {object} FailedTest
 * @property {string} file The test file, relative to the working directory.
 * @property {string} name The test's full name: its `describe` titles and its own, joined by ` › `.
 */

/**
 * The failed tests of a Jest JSON result, and the suites that failed without running a test.
 *
 * @param {any} results The parsed `--json` output of Jest.
 * @param {string} [cwd] The directory test file paths are made relative to.
 * @returns {{ failed: FailedTest[], brokenSuites: { file: string, message: string }[] }}
 *   `failed` in file order; `brokenSuites` lists files that failed to run at all (a syntax
 *   error, a failing `beforeAll`), with the first line of their message.
 */
function collectFailures(results, cwd = process.cwd()) {
  const failed = [];
  const brokenSuites = [];
  for (const suite of results?.testResults ?? []) {
    const file = relative(cwd, suite.name ?? suite.testFilePath ?? '') || String(suite.name ?? '');
    const assertions = suite.assertionResults ?? suite.testResults ?? [];
    const failedHere = assertions.filter((test) => test.status === 'failed');
    for (const test of failedHere) {
      const name = test.fullName || [...(test.ancestorTitles ?? []), test.title].join(' › ');
      failed.push({ file, name });
    }
    if (failedHere.length === 0 && suite.status === 'failed') {
      const message = String(suite.message ?? suite.failureMessage ?? '').trim();
      brokenSuites.push({ file, message: firstLine(message) });
    }
  }
  return { failed, brokenSuites };
}

/**
 * The first non-blank line of a message, without terminal colour codes.
 *
 * @param {string} message A Jest failure message.
 * @returns {string} Its first meaningful line, or `(no message)`.
 */
function firstLine(message) {
  const plain = message.replace(/\u001b\[[0-9;]*m/g, '');
  const line = plain.split('\n').find((text) => text.trim().length > 0);
  return line ? line.trim() : '(no message)';
}

/**
 * The plain-text report printed at the end of the job log.
 *
 * @param {ReturnType<typeof collectFailures>} failures What {@link collectFailures} found.
 * @returns {string} One line per failure, under a heading with the counts.
 */
function formatLog({ failed, brokenSuites }) {
  if (failed.length === 0 && brokenSuites.length === 0) return 'No test failed.';
  const lines = [`${failed.length} failed test(s), ${brokenSuites.length} suite(s) that did not run:`];
  for (const { file, name } of failed) lines.push(`  ● ${file} › ${name}`);
  for (const { file, message } of brokenSuites) lines.push(`  ● ${file}: ${message}`);
  return lines.join('\n');
}

/**
 * The Markdown report appended to the job summary.
 *
 * @param {ReturnType<typeof collectFailures>} failures What {@link collectFailures} found.
 * @returns {string} A heading and a bullet list, or a line saying nothing failed.
 */
function formatSummary({ failed, brokenSuites }) {
  const lines = ['### apiome-ui failed tests', ''];
  if (failed.length === 0 && brokenSuites.length === 0) {
    lines.push('No test failed.');
  } else {
    for (const { file, name } of failed) lines.push(`- \`${file}\` › ${escapeMarkdown(name)}`);
    for (const { file, message } of brokenSuites) {
      lines.push(`- \`${file}\` did not run: ${escapeMarkdown(message)}`);
    }
  }
  return `${lines.join('\n')}\n`;
}

/**
 * Escape the characters that would turn a test name into Markdown markup.
 *
 * @param {string} text A test name or message.
 * @returns {string} The text, safe inside a list item.
 */
function escapeMarkdown(text) {
  return text.replace(/([\\`*_[\]<>|])/g, '\\$1');
}

/**
 * Read the results file and print the report; append it to `$GITHUB_STEP_SUMMARY` when set.
 *
 * @param {string} path The Jest `--outputFile`.
 * @returns {string} The log report, as printed.
 */
function main(path) {
  const summaryFile = process.env.GITHUB_STEP_SUMMARY;
  if (!path || !existsSync(path)) {
    const note = `No Jest results at ${path || '(no path given)'}: the test step did not finish.`;
    console.log(note);
    if (summaryFile) appendFileSync(summaryFile, `### apiome-ui failed tests\n\n${note}\n`);
    return note;
  }
  let failures;
  try {
    failures = collectFailures(JSON.parse(readFileSync(path, 'utf8')));
  } catch (error) {
    const note = `Could not read the Jest results at ${path}: ${error.message}`;
    console.log(note);
    if (summaryFile) appendFileSync(summaryFile, `### apiome-ui failed tests\n\n${note}\n`);
    return note;
  }
  const report = formatLog(failures);
  console.log(report);
  if (summaryFile) appendFileSync(summaryFile, formatSummary(failures));
  return report;
}

module.exports = { collectFailures, formatLog, formatSummary, main };

if (require.main === module) main(process.argv[2]);
