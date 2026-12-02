/**
 * The Contracts / Pacts naming gate (SCT-1.1, #7374), run by `yarn docs:check`.
 *
 * Apiome has two testing areas with names that are easy to mix up:
 *
 * - **Pacts** — the Pact Broker (`docs/ship/pact-broker/`, and any folder named `pact*`). Its
 *   pages may not name the area **Contracts**. The Pact terms *Provider Contracts* and *Consumer
 *   Contracts* are allowed, and so is a link into the Contracts area.
 * - **Contracts** — checking payloads against a spec (`docs/ship/contracts/`, and any folder named
 *   `contracts*`). Its pages may not mention pacts at all, except in the one explainer page
 *   ({@link EXPLAINER}) and in links to the Pacts area.
 *
 * The rule is per line, so a problem names the line to fix.
 */
import fs from 'node:fs';
import path from 'node:path';

import {listPages} from './pages.mjs';

/** The one page, relative to the docs directory, that may talk about both areas. */
export const EXPLAINER = 'ship/contracts/contracts-vs-pacts.mdx';

/** The area name a Pacts page must not use: "Contracts", unless it is a Pact term. */
const CONTRACTS_AREA = /(?<!\b(?:Provider|Consumer|provider|consumer) )\bContracts\b/;

/** Any mention of Pact a Contracts page must not make: pact, pacts, pacticipant, Pact Broker… */
const ANY_PACT = /\bpact/i;

/** A Markdown link `[text](target)`; group 1 is the target. */
const MARKDOWN_LINK = /\[[^\]]*\]\(([^)\s]*)[^)]*\)/g;

/** A link target inside the Contracts area: a `contracts/` folder. */
const TO_CONTRACTS = /(^|\/)contracts\//;

/** A link target inside the Pacts area: the Pact Broker docs or the Pacts screens. */
const TO_PACTS = /(^|\/)pact-broker(\/|$)|\/ade\/dashboard\/pacts\b/;

/** A link target a Contracts page may name pacts in: the Pacts area, or the {@link EXPLAINER} page. */
const FROM_CONTRACTS = new RegExp(`${TO_PACTS.source}|(^|\\/)contracts-vs-pacts(\\.mdx)?(#|$)`);

/**
 * Which area a page belongs to, from its folders.
 *
 * @param {string} relative - The page's path relative to the docs directory, `/`-separated.
 * @returns {'pacts' | 'contracts' | null} The area, or `null` for a page in neither.
 */
export function namingArea(relative) {
  const folders = relative.split('/').slice(0, -1);
  if (folders.some((folder) => folder === 'pact-broker' || folder.startsWith('pact'))) return 'pacts';
  if (folders.some((folder) => folder.startsWith('contracts'))) return 'contracts';
  return null;
}

/**
 * Remove the links that point into the other area, text and all, so naming that area there is fine.
 *
 * @param {string} line - One line of a page.
 * @param {RegExp} target - Matches a link target in the other area.
 * @returns {string} The line without those links.
 */
function withoutLinksTo(line, target) {
  return line.replace(MARKDOWN_LINK, (link, href) => (target.test(href) ? '' : link));
}

/**
 * Check one page's text against its area's naming rule.
 *
 * @param {object} page - The page.
 * @param {string} page.relative - Its path relative to the docs directory, `/`-separated.
 * @param {string} page.source - Its raw Markdown / MDX source, front matter included.
 * @returns {string[]} One problem per offending line; empty when the page follows the rule.
 */
export function checkPageNaming({relative, source}) {
  const area = namingArea(relative);
  if (area === null || relative === EXPLAINER) return [];
  const problems = [];
  source.split('\n').forEach((line, index) => {
    if (area === 'pacts' && CONTRACTS_AREA.test(withoutLinksTo(line, TO_CONTRACTS))) {
      problems.push(
        `${relative}:${index + 1}: a Pacts page names the area "Contracts" — say "Pacts" (or "pact"); ` +
          'Contracts is the spec payload-checking area',
      );
    }
    if (area === 'contracts' && ANY_PACT.test(withoutLinksTo(line, FROM_CONTRACTS))) {
      problems.push(
        `${relative}:${index + 1}: a Contracts page mentions pacts — link to the Pacts area or to ` +
          `${EXPLAINER} instead`,
      );
    }
  });
  return problems;
}

/**
 * Run the naming rule over every page of a docs directory.
 *
 * @param {string} docsDir - Absolute path of the docs directory.
 * @returns {string[]} Every problem found; empty when every page follows the rule.
 */
export function checkNaming(docsDir) {
  if (!fs.existsSync(docsDir)) return [];
  return listPages(docsDir).flatMap((page) =>
    checkPageNaming({
      relative: path.relative(docsDir, page).split(path.sep).join('/'),
      source: fs.readFileSync(page, 'utf8'),
    }),
  );
}
