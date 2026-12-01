/**
 * The Contracts / Pacts naming gate — SCT-1.1 (#7374).
 *
 * Apiome has two testing areas with names that are easy to mix up, and this test keeps them apart
 * in the app's source:
 *
 * - **Pacts** (the Pact Broker): files under a `pact*` folder (`components/ade/pactSetup/`,
 *   `ade/dashboard/pacts/`, `api/pact/` …) and the `lib/pact-*` modules may not name the area
 *   **Contracts**. The Pact terms *Provider Contracts* / *Consumer Contracts* are fine, and so is a
 *   line that links to the Contracts screens.
 * - **Contracts** (checking payloads against a spec): files under a `contracts*` folder and the
 *   `lib/contracts-*` modules may not mention pacts at all, except on a line that links to the Pacts
 *   screens. The two areas share patterns, never names.
 *
 * The same rule runs over the docs site in `apiome-docs/scripts/lib/naming.mjs`.
 */

import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';

const ROOT = join(__dirname, '..');

/** Where the app's source lives: route folders and components under `src/`, modules in `lib/`. */
const SOURCE_DIRS = ['src', 'lib'];

/** The area name a Pacts file must not use: "Contracts", unless it is a Pact term. */
const CONTRACTS_AREA = /(?<!\b(?:Provider|Consumer|provider|consumer) )\bContracts\b/;

/** Any mention of Pact a Contracts file must not make: pact, pacts, Pacts, pacticipant… */
const ANY_PACT = /\bpact/i;

/** A line that links to the Contracts screens, where naming them is the point. */
const LINKS_TO_CONTRACTS = /\/ade\/dashboard\/contracts\b/;

/** A line that links to the Pacts screens. */
const LINKS_TO_PACTS = /\/ade\/dashboard\/pacts\b/;

type Area = 'pacts' | 'contracts';

/**
 * Which area a source file belongs to.
 *
 * @param file - Path relative to apiome-ui, `/`-separated.
 * @returns The area, or `null` for a file in neither.
 */
export function namingArea(file: string): Area | null {
  const parts = file.split('/');
  const folders = parts.slice(1, -1);
  const name = parts[parts.length - 1];
  const inLib = parts[0] === 'lib' && parts.length === 2;
  if (folders.some((folder) => /^pact/i.test(folder)) || (inLib && name.startsWith('pact-'))) {
    return 'pacts';
  }
  if (folders.some((folder) => /^contracts/i.test(folder)) || (inLib && name.startsWith('contracts-'))) {
    return 'contracts';
  }
  return null;
}

/**
 * Check one file's text against its area's naming rule.
 *
 * @param file - Path relative to apiome-ui, `/`-separated.
 * @param source - The file's text.
 * @returns One `file:line: …` problem per offending line; empty when the file follows the rule.
 */
export function namingProblems(file: string, source: string): string[] {
  const area = namingArea(file);
  if (area === null) return [];
  const problems: string[] = [];
  source.split('\n').forEach((line, index) => {
    if (area === 'pacts' && CONTRACTS_AREA.test(line) && !LINKS_TO_CONTRACTS.test(line)) {
      problems.push(`${file}:${index + 1}: a Pacts file names the area "Contracts" — say "Pacts" or "pact"`);
    }
    if (area === 'contracts' && ANY_PACT.test(line) && !LINKS_TO_PACTS.test(line)) {
      problems.push(`${file}:${index + 1}: a Contracts file mentions pacts — the areas share patterns, not names`);
    }
  });
  return problems;
}

/** Every `.ts` / `.tsx` / `.css` file under a directory, relative to apiome-ui. */
function sources(directory: string): string[] {
  return readdirSync(directory).flatMap((entry) => {
    const path = join(directory, entry);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.(tsx?|css)$/.test(entry) ? [relative(ROOT, path).split(sep).join('/')] : [];
  });
}

describe('which area a file is in', () => {
  it('reads Pacts from pact* folders and lib/pact-* modules', () => {
    expect(namingArea('src/app/components/ade/pactSetup/SetupClient.tsx')).toBe('pacts');
    expect(namingArea('src/app/ade/dashboard/pacts/page.tsx')).toBe('pacts');
    expect(namingArea('src/app/api/pact/setup/route.ts')).toBe('pacts');
    expect(namingArea('lib/pact-setup.ts')).toBe('pacts');
  });

  it('reads Contracts from contracts* folders and lib/contracts-* modules', () => {
    expect(namingArea('src/app/ade/dashboard/contracts/page.tsx')).toBe('contracts');
    expect(namingArea('src/app/components/ade/contractsCheck/CheckClient.tsx')).toBe('contracts');
    expect(namingArea('lib/contracts-check.ts')).toBe('contracts');
  });

  it('leaves every other file alone', () => {
    expect(namingArea('src/app/components/ade/dashboard/PactsPublishGatePanel.tsx')).toBeNull();
    expect(namingArea('src/app/components/ade/help/helpCatalog.ts')).toBeNull();
    expect(namingArea('lib/consumer-contracts.ts')).toBeNull();
  });
});

describe('a seeded violation fails, in each direction', () => {
  it('fails a Pacts file that names the area Contracts', () => {
    expect(
      namingProblems('src/app/components/ade/pactSetup/SetupClient.tsx', "const title = 'Set up';\n<h1>Contracts</h1>")
    ).toEqual([
      'src/app/components/ade/pactSetup/SetupClient.tsx:2: a Pacts file names the area "Contracts" — say "Pacts" or "pact"',
    ]);
  });

  it('fails a Contracts file that mentions pacts', () => {
    expect(namingProblems('src/app/ade/dashboard/contracts/page.tsx', "<p>Publish a pact first.</p>")).toEqual([
      'src/app/ade/dashboard/contracts/page.tsx:1: a Contracts file mentions pacts — the areas share patterns, not names',
    ]);
    expect(namingProblems('lib/contracts-check.ts', "import { PactsTabs } from './x';")).toHaveLength(1);
  });
});

describe('what each side may still say', () => {
  it('lets a Pacts file use the Pact terms and link to the Contracts screens', () => {
    const source = [
      'Provider Contracts and Consumer Contracts keep their names.',
      "label: 'Contract published',",
      "<Link href=\"/ade/dashboard/contracts\">Contracts</Link>",
    ].join('\n');
    expect(namingProblems('src/app/components/ade/pactWebhooks/x.tsx', source)).toEqual([]);
  });

  it('lets a Contracts file link to the Pacts screens, and does not trip on impact', () => {
    const source = ["<Link href=\"/ade/dashboard/pacts\">Pacts</Link>", 'The impact on compact bodies.'].join('\n');
    expect(namingProblems('src/app/ade/dashboard/contracts/page.tsx', source)).toEqual([]);
  });
});

describe('the app source', () => {
  it('follows the naming rule in every Pacts and Contracts file', () => {
    const files = SOURCE_DIRS.flatMap((dir) => sources(join(ROOT, dir))).filter((file) => namingArea(file) !== null);
    expect(files.length).toBeGreaterThan(50);
    const problems = files.flatMap((file) => namingProblems(file, readFileSync(join(ROOT, file), 'utf8')));
    expect(problems).toEqual([]);
  });
});
