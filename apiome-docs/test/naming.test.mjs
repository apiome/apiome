/**
 * The Contracts / Pacts naming gate (SCT-1.1, #7374): a seeded violation fails in each direction,
 * the allowed exceptions pass, and the real docs tree passes.
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {describe, it} from 'node:test';
import {fileURLToPath} from 'node:url';

import {runGate} from '../scripts/lib/gate.mjs';
import {EXPLAINER, checkNaming, checkPageNaming, namingArea} from '../scripts/lib/naming.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const DOCS = path.join(here, '..', 'docs');
const FIXTURES = path.join(here, 'fixtures', 'gate');

/**
 * Check one page's body under a given path.
 *
 * @param {string} relative - The page's path relative to the docs directory.
 * @param {string} body - Its text.
 * @returns {string[]} The problems.
 */
function check(relative, body) {
  return checkPageNaming({relative, source: `---\ntitle: T\n---\n\n${body}\n`});
}

describe('which area a page is in', () => {
  it('reads the area from the folders, not the file name', () => {
    assert.equal(namingArea('ship/pact-broker/overview.mdx'), 'pacts');
    assert.equal(namingArea('ship/pacts-extra/page.mdx'), 'pacts');
    assert.equal(namingArea('ship/contracts/check.mdx'), 'contracts');
    assert.equal(namingArea('ship/contracts-cases/case.mdx'), 'contracts');
    assert.equal(namingArea('ship/contract-testing-and-ci-gates.mdx'), null);
    assert.equal(namingArea('ship/pact-broker.mdx'), null);
  });
});

describe('a Pacts page', () => {
  it('fails when it names the area Contracts', () => {
    const problems = check('ship/pact-broker/overview.mdx', 'Open **Contracts** in the rail.');
    assert.equal(problems.length, 1);
    assert.match(problems[0], /^ship\/pact-broker\/overview\.mdx:5: a Pacts page names the area "Contracts"/);
  });

  it('may say pact, the Pact terms, and link into the Contracts area', () => {
    assert.deepEqual(
      check(
        'ship/pact-broker/overview.mdx',
        [
          'Publish pacts; Provider Contracts and Consumer Contracts keep their Pact names.',
          'A provider contract is published as `contract_published`.',
          'Not sure? See [Contracts and Pacts](../contracts/contracts-vs-pacts.mdx).',
        ].join('\n'),
      ),
      [],
    );
  });
});

describe('a Contracts page', () => {
  it('fails when it mentions pacts', () => {
    const problems = check('ship/contracts/check.mdx', 'Check a payload, like a pact would.');
    assert.equal(problems.length, 1);
    assert.match(problems[0], /^ship\/contracts\/check\.mdx:5: a Contracts page mentions pacts/);
  });

  it('fails on any Pact word: pacticipant, Pact Broker', () => {
    assert.equal(check('ship/contracts/check.mdx', 'Pick a pacticipant.').length, 1);
    assert.equal(check('ship/contracts/check.mdx', 'Unlike the Pact Broker.').length, 1);
  });

  it('may link to the explainer, but not name pacts beside the link', () => {
    assert.deepEqual(
      check('ship/contracts/overview.mdx', 'See [Contracts and Pacts: which one](contracts-vs-pacts.mdx#use-pacts-when).'),
      [],
    );
    assert.equal(
      check('ship/contracts/overview.mdx', 'Pacts differ: see [which one](./contracts-vs-pacts.mdx).').length,
      1,
    );
  });

  it('may link to the Pacts area, and does not trip on words like impact', () => {
    assert.deepEqual(
      check(
        'ship/contracts/check.mdx',
        [
          'For consumer-driven testing, see [Pacts](../pact-broker/overview.mdx).',
          'Or open [the Pacts screens](/ade/dashboard/pacts).',
          'A change with impact on compact payloads.',
        ].join('\n'),
      ),
      [],
    );
  });

  it('allows the one explainer page to talk about both', () => {
    assert.deepEqual(check(EXPLAINER, 'Contracts are not pacts.'), []);
  });
});

describe('the gate', () => {
  it('passes the real docs tree', () => {
    assert.deepEqual(checkNaming(DOCS), []);
  });

  it('fails a site seeded with one violation in each direction, and passes it once removed', () => {
    const site = fs.mkdtempSync(path.join(os.tmpdir(), 'naming-gate-'));
    try {
      fs.cpSync(path.join(FIXTURES, 'valid'), site, {recursive: true});
      const page = (relative, body) => {
        const file = path.join(site, 'docs', relative);
        fs.mkdirSync(path.dirname(file), {recursive: true});
        fs.writeFileSync(file, `---\ntitle: Seeded\ndescription: A seeded page.\n---\n\n${body}\n`);
        return file;
      };
      const pacts = page('ship/pact-broker/seeded.mdx', 'Open the Contracts area.');
      const contracts = page('ship/contracts/seeded.mdx', 'Publish a pact first.');
      const naming = (problems) => problems.filter((problem) => /names the area|mentions pacts/.test(problem));

      const failing = naming(runGate({siteDir: site, lastChange: () => null}));
      assert.equal(failing.length, 2);
      assert.ok(failing.some((problem) => problem.startsWith('ship/pact-broker/seeded.mdx:6')));
      assert.ok(failing.some((problem) => problem.startsWith('ship/contracts/seeded.mdx:6')));

      fs.writeFileSync(pacts, '---\ntitle: Seeded\ndescription: A seeded page.\n---\n\nOpen the Pacts area.\n');
      fs.writeFileSync(contracts, '---\ntitle: Seeded\ndescription: A seeded page.\n---\n\nCheck a payload.\n');
      assert.deepEqual(naming(runGate({siteDir: site, lastChange: () => null})), []);
    } finally {
      fs.rmSync(site, {recursive: true, force: true});
    }
  });
});
