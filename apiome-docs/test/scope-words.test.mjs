/**
 * The scope wordlist gate (SCP-5, #8022): a seeded data-product phrase fails, third-party names
 * and quoted standards pass, and the real site passes.
 */
import assert from 'node:assert/strict';
import path from 'node:path';
import {describe, it} from 'node:test';
import {fileURLToPath} from 'node:url';

import {checkScopeText, checkScopeWords} from '../scripts/lib/scope-words.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));

describe('scope wordlist', () => {
  it('fails each banned phrase, naming the line', () => {
    for (const phrase of ['data catalog', 'Data quality', 'data integration', 'a data pipeline', 'ETL', 'CDC']) {
      const problems = checkScopeText(`fine\nApiome is a ${phrase} tool\n`, 'docs/x.md');
      assert.equal(problems.length, 1, phrase);
      assert.match(problems[0], /^docs\/x\.md:2: /);
    }
  });

  it('allows ordinary words, route paths and API quality', () => {
    const text = 'Connect a repository, diff two versions, average API quality.\n`GET /data-quality/shadowing`\n';
    assert.deepEqual(checkScopeText(text, 'docs/x.md'), []);
  });

  it('allows third-party names, quoted standards and a marked line', () => {
    assert.deepEqual(checkScopeText('Debezium change data capture events', 'x'), []);
    assert.deepEqual(checkScopeText('A Kafka Connect change data pipeline schema', 'x'), []);
    assert.equal(checkScopeText('Debezium users get our data catalog', 'x').length, 1);
    assert.deepEqual(checkScopeText('a data catalog scope-wording:allow third-party tool', 'x'), []);
  });

  it('passes the real pages and release notes', () => {
    const docsDir = path.join(here, '..', 'docs');
    assert.deepEqual(checkScopeWords({docsDir, releaseNotesDir: path.join(here, '..', 'release-notes')}), []);
  });
});
