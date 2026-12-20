/**
 * Specifications whose schemas reference each other, and specifications with malformed parts
 * (RCU-56, #7860).
 *
 * The cycle check and the preview tree used to follow every path through a reference cycle, so each
 * schema added to one multiplied the work by about ten: ten schemas froze the tab for eight seconds
 * and the twelve of the fixture for many minutes. The budgets are generous — the work takes a few
 * milliseconds — and exist so a path walk cannot come back.
 */

import fs from 'node:fs';
import path from 'node:path';

import { analyzeSpecification, extractFileMetadata } from '../src/app/utils/openapi-analyzer';
import { collectDocumentFacts } from '../src/app/utils/openapi-document-facts';
import { findNodesInCycles } from '../src/app/utils/reference-cycles';
import { buildReferrerIndex, buildSchemaTree, visibleSchemaTreeRows } from '../src/app/utils/schema-tree-utils';
import { dropMalformedParts } from '../src/app/utils/spec-malformed-parts';

const CYCLE_SPEC = fs.readFileSync(path.join(__dirname, 'fixtures/openapi-12-schema-cycle.yaml'), 'utf8');
/** Far above what the work takes, far below what a path walk would. */
const BUDGET_MS = 2000;

const ref = (name: string) => ({ $ref: `#/components/schemas/${name}` });
const schemaWith = (...refs: string[]) => ({
  type: 'object',
  properties: Object.fromEntries(refs.map((name) => [name.toLowerCase(), ref(name)])),
});

describe('a 12-schema reference cycle', () => {
  test('is analyzed within the time budget, and every schema on the cycle is reported', async () => {
    const start = performance.now();
    const result = await analyzeSpecification(CYCLE_SPEC, 'cycle.yaml');
    expect(performance.now() - start).toBeLessThan(BUDGET_MS);

    expect(result.isValid).toBe(true);
    expect(result.metrics.schemaCount).toBe(13);
    expect(result.metrics.circularReferences).toHaveLength(12);
    expect(result.metrics.circularReferences).not.toContain('Receipt');
  });

  test('becomes a tree whose unexpanded branches are not built', async () => {
    const { document } = await analyzeSpecification(CYCLE_SPEC, 'cycle.yaml');
    const schemas = document.components.schemas;

    const start = performance.now();
    const roots = buildSchemaTree(schemas, Object.keys(schemas));
    const collapsed = visibleSchemaTreeRows(roots, new Set());
    const expanded = visibleSchemaTreeRows(roots, new Set([collapsed[0].key]));
    expect(performance.now() - start).toBeLessThan(BUDGET_MS);

    expect(collapsed).toHaveLength(13);
    expect(expanded).toHaveLength(13 + 11);
    expect(expanded[1].depth).toBe(1);
  });
});

describe('findNodesInCycles', () => {
  const graph = (edges: Record<string, string[]>) => new Map(Object.entries(edges));

  test('finds nodes on a cycle, not the ones that only lead to or from it', () => {
    expect(findNodesInCycles(graph({ In: ['A'], A: ['B'], B: ['C'], C: ['A', 'Out'], Out: [] }))).toEqual(['A', 'B', 'C']);
  });

  test('counts a self-reference, and ignores edges to unknown nodes', () => {
    expect(findNodesInCycles(graph({ Node: ['Node'], Leaf: ['Missing'] }))).toEqual(['Node']);
  });

  test('finds separate cycles, whichever is entered first', () => {
    expect(findNodesInCycles(graph({ A: ['C', 'B'], B: ['A'], C: ['D'], D: ['C'], E: ['A'] }))).toEqual(['A', 'B', 'C', 'D']);
  });

  test('reports nothing for a layered graph without cycles', () => {
    const edges: Record<string, string[]> = {};
    for (let layer = 0; layer < 12; layer++) {
      for (let i = 0; i < 3; i++) edges[`L${layer}_${i}`] = layer < 11 ? [0, 1, 2].map((n) => `L${layer + 1}_${n}`) : [];
    }
    expect(findNodesInCycles(graph(edges))).toEqual([]);
  });

  test('follows a chain far longer than the call stack is deep', () => {
    const size = 50_000;
    const chain = new Map(Array.from({ length: size }, (_, i) => [`S${i}`, [`S${(i + 1) % size}`]] as const));
    expect(findNodesInCycles(chain)).toHaveLength(size);
  });
});

describe('collectDocumentFacts', () => {
  test('counts everything in one walk, schema keywords only inside schemas', () => {
    const facts = collectDocumentFacts({
      'x-root': true,
      paths: { '/a': { get: { nullable: true, readOnly: true, schema: ref('A') } } },
      components: {
        schemas: {
          A: { 'x-in-schema': 1, nullable: true, properties: { b: { ...ref('B'), readOnly: true }, c: { writeOnly: true } } },
          B: { if: {}, patternProperties: { '^x': {} }, items: { patternProperties: {} }, allOf: [ref('A')] },
        },
      },
    });
    expect([...facts.refs]).toEqual(['#/components/schemas/A', '#/components/schemas/B']);
    expect(facts).toMatchObject({
      refCount: 3,
      customExtensions: ['x-root', 'x-in-schema'],
      circularSchemas: ['A', 'B'],
      nullableCount: 1,
      conditionalCount: 1,
      patternPropertiesCount: 1,
      readWriteOnlyCount: 2,
    });
  });
});

describe('visibleSchemaTreeRows', () => {
  test('expands one occurrence of a schema, not every occurrence of its name', () => {
    const schemas = { A: schemaWith('C'), B: schemaWith('C'), C: schemaWith('D'), D: {} };
    const roots = buildSchemaTree(schemas, ['A', 'B']);
    // C and D are not in the tree's names, so nothing can be expanded.
    expect(visibleSchemaTreeRows(roots, new Set())).toHaveLength(2);

    const all = buildSchemaTree(schemas, Object.keys(schemas));
    const [a] = visibleSchemaTreeRows(all, new Set());
    const withA = visibleSchemaTreeRows(all, new Set([a.key]));
    const names = (rows: typeof withA) => rows.map((row) => `${'-'.repeat(row.depth)}${row.node.name}`);
    expect(names(withA)).toEqual(['A', '-C', 'B', 'C', 'D']);
    expect(names(visibleSchemaTreeRows(all, new Set([a.key, withA[1].key])))).toEqual(['A', '-C', '--D', 'B', 'C', 'D']);
  });
});

describe('buildReferrerIndex', () => {
  test('lists direct referrers in document order, without self-references', () => {
    const index = buildReferrerIndex({ A: schemaWith('C', 'A'), B: schemaWith('C'), C: {} });
    expect(index.get('C')).toEqual(['A', 'B']);
    expect(index.has('A')).toBe(false);
  });
});

describe('documents that are not specifications', () => {
  test.each([
    ['an empty file', '', /document is empty/],
    ['only a comment', '# nothing here\n', /document is empty/],
    ['a list', '[1, 2]', /found a list/],
    ['plain text', 'just some words', /found plain text/],
    ['a number', '42', /found a number/],
  ])('%s is refused with a message that says so', async (_name, content, message) => {
    const result = await analyzeSpecification(content, 'spec.yaml');
    expect(result.isValid).toBe(false);
    expect(result.document).toBeNull();
    expect(result.errors.map((error) => error.message)).toEqual([expect.stringMatching(message)]);
  });

  test('the preview of an empty file says it is empty', () => {
    expect(extractFileMetadata('')).toMatchObject({
      syntaxValid: false,
      formatSupported: false,
      parseError: expect.stringMatching(/document is empty/),
    });
  });

  test('an unquoted AsyncAPI version is still recognised', () => {
    expect(extractFileMetadata('asyncapi: 3.5\ninfo: {}')).toMatchObject({ format: 'asyncapi', version: '3.5' });
  });

  test('an Avro list of records is still a document', async () => {
    const avro = JSON.stringify([{ type: 'record', name: 'User', fields: [{ name: 'id', type: 'string' }] }]);
    expect((await analyzeSpecification(avro, 'user.avsc')).isValid).toBe(true);
  });

  test('a failure inside the analysis is an invalid result, not a rejection', async () => {
    const broken = { syntax: 'json' as const, valid: true, data: { openapi: '3.1.0', get info() { throw new Error('boom'); } } };
    const result = await analyzeSpecification('', 'spec.json', broken);
    expect(result.isValid).toBe(false);
    expect(result.errors[0].message).toBe('This document could not be analyzed: boom');
  });
});

describe('malformed parts of a specification', () => {
  const SPEC = `
openapi: 3.1.0
info: { title: Shop, version: 1.0.0 }
servers: [null]
paths:
  x-note: null
  /empty:
  /pets:
    summary: null
    get:
    post:
      parameters: { wrong: true }
      responses: { '200': { description: ok } }
components:
  schemas:
    Empty:
    Text: hello
    Anything: true
    Pet:
      type: object
      properties:
        name: { type: string }
        nothing:
        tags: { type: array, items: null }
      allOf: [null, { properties: { deep: null } }]
`;

  test('are skipped and reported, and the rest is analyzed', async () => {
    const result = await analyzeSpecification(SPEC, 'shop.yaml');
    expect(result.errors).toEqual([]);
    expect(result.isValid).toBe(true);
    expect(Object.keys(result.document.components.schemas)).toEqual(['Anything', 'Pet']);
    expect(Object.keys(result.document.components.schemas.Pet.properties)).toEqual(['name', 'tags']);
    expect(Object.keys(result.document.paths)).toEqual(['x-note', '/pets']);
    expect(Object.keys(result.document.paths['/pets'])).toEqual(['summary', 'post']);

    const skipped = result.warnings.filter((warning) => warning.message.startsWith('Skipped '));
    expect(skipped.map((warning) => warning.path)).toEqual([
      'components/schemas/Empty',
      'components/schemas/Text',
      'components/schemas/Pet/properties/nothing',
      'components/schemas/Pet/properties/tags/items',
      'components/schemas/Pet/allOf/0',
      'components/schemas/Pet/allOf/1/properties/deep',
      'paths//empty',
      'paths//pets/get',
    ]);
    expect(skipped[2].message).toBe('Skipped property "nothing" of "Pet": it is empty or not an object, so it is not imported.');
  });

  test.each(['swagger: "2.0"\ninfo: { title: T, version: "1" }\npaths:\n  /a:\ndefinitions:\n  Empty:\n  Ok: { type: object }',
    'openapi: 3.0.3\ninfo: { title: T, version: "1" }\npaths:\n  /a:\ncomponents:\n  schemas:\n    Empty:\n    Ok: { type: object }',
    'openapi: 3.2.0\ninfo: { title: T, version: "1" }\npaths:\n  /a:\ncomponents:\n  schemas:\n    Empty:\n    Ok: { type: object }',
  ])('do not stop a conversion (%#)', async (spec) => {
    const result = await analyzeSpecification(spec, 'spec.yaml');
    expect(result.isValid).toBe(true);
    expect(Object.keys(result.document.components.schemas)).toEqual(['Ok']);
  });

  test('a JSON Schema document is itself checked', () => {
    const { document, dropped } = dropMalformedParts({
      $schema: 'https://json-schema.org/draft/2020-12/schema',
      title: 'Pet',
      properties: { a: null, b: {} },
    });
    expect(document).toMatchObject({ properties: { b: {} } });
    expect(dropped).toEqual([{ label: 'property "a" of "Pet"', path: '/properties/a' }]);
  });

  test('a well-formed document is returned as it is, and the input is never changed', () => {
    const good = { components: { schemas: { A: schemaWith('A') } }, paths: { '/a': { get: {} } } };
    expect(dropMalformedParts(good).document).toBe(good);
    const bad = { components: { schemas: { A: null } }, paths: [] };
    expect(dropMalformedParts(bad)).toEqual({
      document: { components: { schemas: {} } },
      dropped: [
        { label: 'schema "A"', path: 'components/schemas/A' },
        { label: 'list of paths', path: 'paths' },
      ],
    });
    expect(bad).toEqual({ components: { schemas: { A: null } }, paths: [] });
  });

  test('a schema that contains itself (a YAML alias) does not loop', () => {
    const node: Record<string, unknown> = { type: 'object' };
    node.properties = { self: node, gone: null };
    const { document } = dropMalformedParts({ components: { schemas: { Node: node } } });
    const cleaned = (document as { components: { schemas: { Node: { properties: object } } } }).components.schemas.Node;
    expect(Object.keys(cleaned.properties)).toEqual(['self']);
  });
});
