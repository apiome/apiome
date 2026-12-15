/**
 * @jest-environment node
 *
 * ESLint's flat-config layer calls `structuredClone`, which `jest-environment-jsdom` does not
 * expose. Nothing here touches the DOM — the rule reads an AST.
 */

/**
 * `scope-wording/no-data-product-wording` — the scope wordlist (SCP-5, #8022): phrases that make
 * Apiome a data product fail, third-party names and route paths pass.
 */

import { RuleTester } from 'eslint';
import scopeWording from '../eslint-rules/scope-wording.js';

const rule = scopeWording.rules['no-data-product-wording'];

const ruleTester = new RuleTester({
  languageOptions: {
    ecmaVersion: 2022,
    sourceType: 'module',
    parserOptions: { ecmaFeatures: { jsx: true } },
  },
});

describe('scope-wording/no-data-product-wording', () => {
  ruleTester.run('no-data-product-wording', rule, {
    valid: [
      { code: "const a = 'Average API quality';" },
      { code: "const a = 'Connect a repository and diff two versions';" },
      // A route path is not prose.
      { code: "fetch('/api/mcp/data-quality/shadowing');" },
      // Third-party names and quoted standards are allowed.
      { code: "const a = 'Debezium change data capture events';" },
      { code: "const a = 'Kafka Connect change data pipeline schema';" },
      { code: 'const a = <p>A change data pipeline carries it</p>;' },
      { code: "const a = 'a data catalog scope-wording:allow third-party tool';" },
    ],
    invalid: [
      { code: "const a = 'Debezium users get our data catalog';", errors: [{ messageId: 'banned' }] },
      { code: "const a = 'Your data catalog';", errors: [{ messageId: 'banned' }] },
      { code: 'const a = <h1>Data quality</h1>;', errors: [{ messageId: 'banned' }] },
      { code: 'const a = `A data pipeline for ${x}`;', errors: [{ messageId: 'banned' }] },
      { code: "const a = 'Run the ETL job';", errors: [{ messageId: 'banned' }] },
      { code: "const a = 'CDC and data integration';", errors: [{ messageId: 'banned' }, { messageId: 'banned' }] },
    ],
  });
});
