/**
 * Local ESLint rule for the scope wordlist (SCP-5, #8022).
 *
 * Apiome manages **APIs**. App copy (string literals, template text and JSX text) must not
 * describe Apiome with data-product words, and a score reads "API quality". The same list guards
 * the docs in `apiome-docs/scripts/lib/scope-words.mjs` (`yarn docs:check`) — keep the two in step.
 * The product-name list stays in `private-suite` and is checked there.
 *
 * Third-party names and quoted standards are allowed through {@link ALLOWED}: the text matching
 * one is blanked before the phrases are looked for. Route paths such as `data-quality/shadowing`
 * are not prose (hyphenated, no whitespace) and never match.
 */

/** The phrases that may not describe Apiome, each with the fix to suggest. */
export const BANNED = [
  { pattern: /\bdata\s+catalogs?\b/i, say: 'API Library' },
  { pattern: /\bdata\s+quality\b/i, say: 'API quality' },
  { pattern: /\bdata\s+integration\b/i, say: 'API integration' },
  { pattern: /\bdata\s+pipelines?\b/i, say: 'a workflow, or the third-party tool by name' },
  { pattern: /\bETL\b/, say: 'the third-party tool by name' },
  { pattern: /\bCDC\b/, say: 'the third-party tool by name' },
];

/** Text allowed to contain a banned phrase: third-party names and quoted standards. */
export const ALLOWED = [
  /\bchange[\s-]+data[\s-]+(?:capture|pipeline)\b/gi, // Debezium / Kafka Connect
  /\bKafka Connect\b/gi,
  /\bDebezium\b/gi,
  /\bOpenDataContract\w*\b/gi, // ODCS, a quoted standard
];

/**
 * Find the banned phrases in one text.
 *
 * @param {string} text - A string literal, template text or JSX text.
 * @returns {{ phrase: string, say: string }[]} The phrases found, with the wording to use.
 */
export function findBanned(text) {
  if (text.includes('scope-wording:allow')) return []; // opted out, with the reason beside it
  const visible = ALLOWED.reduce((rest, allowed) => rest.replace(allowed, ' '), text);
  return BANNED.flatMap(({ pattern, say }) => {
    const hit = visible.match(pattern);
    return hit ? [{ phrase: hit[0], say }] : [];
  });
}

const noDataProductWording = {
  meta: {
    type: 'problem',
    docs: { description: 'Keep app copy about APIs: no data-catalog / data-quality / ETL wording.' },
    schema: [],
    messages: {
      banned:
        "'{{phrase}}' describes Apiome as a data product. Say {{say}}: Apiome manages APIs, and a " +
        'score is API quality. A third-party name or quoted standard goes in ALLOWED in ' +
        'eslint-rules/scope-wording.js.',
    },
  },
  create(context) {
    /** Report each banned phrase of `text` on `node`. */
    const check = (node, text) => {
      if (typeof text !== 'string') return;
      for (const { phrase, say } of findBanned(text)) {
        context.report({ node, messageId: 'banned', data: { phrase, say } });
      }
    };
    return {
      Literal: (node) => check(node, node.value),
      TemplateElement: (node) => check(node, node.value.cooked),
      JSXText: (node) => check(node, node.value),
    };
  },
};

const scopeWordingPlugin = {
  meta: { name: 'scope-wording' },
  rules: { 'no-data-product-wording': noDataProductWording },
};

export default scopeWordingPlugin;
