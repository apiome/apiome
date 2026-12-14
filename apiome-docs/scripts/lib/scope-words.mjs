/**
 * The scope wordlist gate (SCP-5, #8022), run by `yarn docs:check`.
 *
 * Apiome manages **APIs**. Words that describe a data product (a data catalog, data quality, data
 * integration, a data pipeline, ETL, CDC) must not describe Apiome, and a score is always **API
 * quality**. The rule is per line, so a problem names the line to fix.
 *
 * The same list guards the app's copy: `apiome-ui/eslint-rules/scope-wording.js` (keep the two in
 * step). The product-name list stays in `private-suite` and is checked there.
 *
 * Third-party names and quoted standards are allowed through {@link ALLOWED}: the text matching
 * one is blanked before the phrases are looked for.
 */
import fs from 'node:fs';
import path from 'node:path';

import {listPages} from './pages.mjs';

/** The phrases that may not describe Apiome, each with the fix to suggest. */
export const BANNED = [
  {pattern: /\bdata\s+catalogs?\b/i, say: 'API Library (or "registry" for a third-party tool)'},
  {pattern: /\bdata\s+quality\b/i, say: 'API quality'},
  {pattern: /\bdata\s+integration\b/i, say: 'API integration'},
  {pattern: /\bdata\s+pipelines?\b/i, say: 'a workflow, or name the third-party tool'},
  {pattern: /\bETL\b/, say: 'name the third-party tool'},
  {pattern: /\bCDC\b/, say: 'name the third-party tool'},
];

/**
 * Text that is allowed to contain a banned phrase: third-party names and quoted standards.
 * Add a pattern here, with the reason, rather than rewording a standard.
 */
export const ALLOWED = [
  /\bchange[\s-]+data[\s-]+(?:capture|pipeline)\b/gi, // Debezium / Kafka Connect, a third-party format
  /\bKafka Connect\b[^.\n]*/gi, // the third-party format's own description
  /\bDebezium\b[^.\n]*/gi,
  /\bOpenDataContract\w*\b[^.\n]*/gi, // ODCS, a quoted standard
];

/** A line carrying this marker opts out of the check; write the reason beside it. */
const OPT_OUT = /scope-wording:allow/;

/**
 * Check one text against the wordlist.
 *
 * @param {string} text - The page's raw source.
 * @param {string} where - The name to put before each line number (the page's path).
 * @returns {string[]} One problem per offending line and phrase; empty when the text is clean.
 */
export function checkScopeText(text, where) {
  const problems = [];
  text.split('\n').forEach((line, index) => {
    if (OPT_OUT.test(line)) return;
    const visible = ALLOWED.reduce((rest, allowed) => rest.replace(allowed, ' '), line);
    for (const {pattern, say} of BANNED) {
      const hit = visible.match(pattern);
      if (hit) {
        problems.push(
          `${where}:${index + 1}: "${hit[0]}" describes Apiome as a data product — say ${say}; ` +
            'Apiome manages APIs (see Contribute to the docs, "Scope wording")',
        );
      }
    }
  });
  return problems;
}

/**
 * Run the wordlist over the pages and the release notes of a site.
 *
 * @param {object} options - Inputs.
 * @param {string} options.docsDir - Absolute path of the docs directory.
 * @param {string} [options.releaseNotesDir] - Absolute path of the release notes directory.
 * @returns {string[]} Every problem found; empty when the site is clean.
 */
export function checkScopeWords({docsDir, releaseNotesDir}) {
  const base = path.dirname(docsDir);
  return [docsDir, releaseNotesDir]
    .filter((dir) => dir && fs.existsSync(dir))
    .flatMap((dir) => listPages(dir))
    .flatMap((page) => checkScopeText(fs.readFileSync(page, 'utf8'), path.relative(base, page).split(path.sep).join('/')));
}
