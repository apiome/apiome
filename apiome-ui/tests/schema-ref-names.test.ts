/**
 * @jest-environment node
 *
 * Schemas whose class name differs from their key keep their links on import (RCU-32, #7836).
 *
 * The document is imported through the real importer, path parser and row builder, so a path's
 * `class_id` here is what the database would store.
 */

import * as fs from 'fs';
import * as path from 'path';
import { describe, expect, jest, test } from '@jest/globals';
import YAML from 'yaml';

const mockClassRows: Array<{ id: string; name: string }> = [];
const mockClient = {
  query: async (sql: string) =>
    sql.includes('FROM apiome.classes') ? { rows: mockClassRows, rowCount: mockClassRows.length } : { rows: [], rowCount: 0 },
  release: () => undefined,
};
jest.mock('../lib/db/db', () => ({ query: (sql: string) => mockClient.query(sql), connect: async () => mockClient }));

import { buildPathImportRows, importOpenAPIPathsAndSecurity } from '../lib/db/import-openapi-paths-security';
import { openApiImporter, type NormalizeOptions } from '../lib/importers';
import {
  buildSchemaClassNames,
  describeUnresolvedRefs,
  findUnresolvedClassRefs,
  findUnresolvedPathRefs,
  renamePathRefs,
  renameSchemaRef,
  renameSchemaRefs,
} from '../lib/importers/schema-ref-names';
import { extractPaths } from '../src/app/utils/openapi-import';

const FIXTURE = YAML.parse(
  fs.readFileSync(path.join(__dirname, '../examples/openapi/41-titled-schemas.yaml'), 'utf-8'),
);
const ref = (name: string) => ({ $ref: `#/components/schemas/${name}` });

/** Import a document the way the import job does; a class's id is `id:<name>`. */
function importDocument(document: unknown, options: Partial<NormalizeOptions> = {}) {
  const { classes } = openApiImporter.normalize({ document, options: { selectedSchemas: [], ...options } });
  const paths = renamePathRefs(extractPaths(document), buildSchemaClassNames(classes));
  const classNames = new Set(classes.map((c) => c.name));
  const rows = buildPathImportRows('ver-1', paths, new Map([...classNames].map((name) => [name, `id:${name}`])));
  const unresolved = [...findUnresolvedClassRefs(classes, classNames), ...findUnresolvedPathRefs(paths, classNames)];
  return { classes, paths, rows, unresolved, classNames };
}

/** A document with two schemas, `a` and `b`, and an operation returning each. */
function twoSchemas(a: object, b: object) {
  const returns = (name: string) => ({
    get: { responses: { '200': { description: 'OK', content: { 'application/json': { schema: ref(name) } } } } },
  });
  return { openapi: '3.1.0', paths: { '/a': returns('a'), '/b': returns('b') }, components: { schemas: { a, b } } };
}

describe('a document whose schema titles differ from their keys', () => {
  test.each<[string, Partial<NormalizeOptions>, (title: string) => string]>([
    ['title / x-class-name', {}, (t) => t],
    ['naming convention', { applyNamingConvention: true, classNamingConvention: 'snake_case' },
      (t) => ({ Order: 'order', OrderInput: 'order_input', OrderStatus: 'order_status', LineItem: 'line_item' })[t]!],
    ['prefix and suffix', { classPrefix: 'Api', classSuffix: 'Dto' }, (t) => `Api${t}Dto`],
    ['class-name map', { classNameMap: { app__models__order: 'Purchase' } }, (t) => (t === 'Order' ? 'Purchase' : t)],
  ])('links everything to the classes: %s', (_label, options, named) => {
    const { classes, rows, paths, unresolved } = importDocument(FIXTURE, options);

    expect(rows.shared_path_request_body_content).toEqual([
      expect.objectContaining({ media_type: 'application/json', class_id: `id:${named('OrderInput')}`, inline_schema: null }),
    ]);
    const created = rows.shared_path_response.find((r) => r.status_code === '201');
    expect(created).toMatchObject({ class_id: `id:${named('Order')}`, schema_mode: 'class', inline_schema: null });
    const listed = rows.shared_path_response.find((r) => r.status_code === '200');
    expect(listed?.inline_schema).toEqual({ type: 'array', items: ref(named('Order')) });

    const [list] = paths[0].operations;
    expect(list.parameters[0].schema).toEqual(ref(named('OrderStatus')));
    expect(list.responses['200'].headers).toMatchObject({ 'X-First-Status': { schema: ref(named('OrderStatus')) } });

    const input = classes.find((c) => c.name === named('OrderInput'))!;
    const data = Object.fromEntries(input.properties.map((p) => [p.name, p.data]));
    expect(data.status).toEqual(ref(named('OrderStatus')));
    expect(data.lines.items).toEqual(ref(named('LineItem')));
    expect(data.gift.oneOf[0]).toEqual(ref(named('LineItem')));
    expect(classes.find((c) => c.name === named('Order'))!.schema.allOf[0]).toEqual(ref(named('OrderInput')));

    expect(unresolved).toEqual([]);
  });

  test('the document itself is not changed', () => {
    const before = JSON.stringify(FIXTURE);
    importDocument(FIXTURE, { classPrefix: 'Api' });
    expect(JSON.stringify(FIXTURE)).toBe(before);
  });

  test('a reference to a schema left out of the import is reported, not linked', () => {
    const selectedSchemas = ['app__models__order_base', 'app__models__order'];
    const { unresolved } = importDocument(FIXTURE, { selectedSchemas });
    const status = '#/components/schemas/app__models__order_status';
    const line = '#/components/schemas/app__models__line';
    expect(unresolved).toEqual([
      { ref: status, location: 'class "OrderInput"' },
      { ref: line, location: 'class "OrderInput"' },
      { ref: status, location: 'GET /orders parameter "status"' },
      { ref: status, location: 'GET /orders response 200 header "X-First-Status"' },
    ]);
  });
});

describe('class names that overlap schema keys', () => {
  test('two schemas titled with each other\'s key are not mixed up', () => {
    const document = twoSchemas(
      { title: 'b', type: 'object', properties: { other: ref('b') } },
      { title: 'a', type: 'object', properties: { other: ref('a') } },
    );
    for (const [options, prefix] of [[{}, ''], [{ classPrefix: 'X' }, 'X']] as const) {
      const { classes, rows } = importDocument(document, options);
      expect(classes.map((c) => [c.name, c.properties[0].data])).toEqual([
        [`${prefix}b`, ref(`${prefix}a`)],
        [`${prefix}a`, ref(`${prefix}b`)],
      ]);
      expect(rows.shared_path_response.map((r) => r.class_id)).toEqual([`id:${prefix}b`, `id:${prefix}a`]);
    }
  });

  test('when two schemas share a title, the second is reported instead of linked to the first', () => {
    const { rows, unresolved } = importDocument(
      twoSchemas({ title: 'Item', type: 'object' }, { title: 'Item', type: 'object' }),
    );
    expect(rows.shared_path_response.map((r) => r.class_id)).toEqual(['id:Item', null]);
    expect(unresolved).toEqual([{ ref: '#/components/schemas/b', location: 'GET /b response 200' }]);
  });
});

describe('renameSchemaRef', () => {
  const names = new Map([['shop/Order', 'Order'], ['Page«Order»', 'OrderPage'], ['Pet', 'Pet'], ['x', 'a/b']]);
  test.each([
    ['#/components/schemas/shop~1Order', '#/components/schemas/Order'],
    ['#/components/schemas/Page%C2%ABOrder%C2%BB', '#/components/schemas/OrderPage'],
    ['#/components/schemas/shop~1Order/properties/id', '#/components/schemas/Order/properties/id'],
    ['#/components/schemas/x', '#/components/schemas/a~1b'],
    ['#/components/schemas/Pet', '#/components/schemas/Pet'],
    ['#/components/schemas/Unknown', '#/components/schemas/Unknown'],
    ['#/components/schemas/100%', '#/components/schemas/100%'],
    ['./common.yaml#/components/schemas/x', './common.yaml#/components/schemas/x'],
    ['#/components/responses/x', '#/components/responses/x'],
  ])('%s -> %s', (from, to) => expect(renameSchemaRef(from, names)).toBe(to));
});

describe('renameSchemaRefs', () => {
  const names = new Map([['cat', 'Cat'], ['dog', 'Dog']]);

  test('rewrites references at any depth, and discriminator mappings', () => {
    expect(
      renameSchemaRefs(
        {
          oneOf: [ref('cat'), ref('dog')],
          discriminator: { propertyName: 'kind', mapping: { c: '#/components/schemas/cat', d: 'dog', e: 'other' } },
          additionalProperties: { items: ref('cat') },
        },
        names,
      ),
    ).toEqual({
      oneOf: [ref('Cat'), ref('Dog')],
      discriminator: { propertyName: 'kind', mapping: { c: '#/components/schemas/Cat', d: 'Dog', e: 'other' } },
      additionalProperties: { items: ref('Cat') },
    });
  });

  test('leaves example data alone, but not a property that has a keyword\'s name', () => {
    const schema = { example: ref('cat'), default: ref('cat'), properties: { example: ref('cat'), discriminator: ref('dog') } };
    expect(renameSchemaRefs(schema, names)).toEqual({
      ...schema,
      properties: { example: ref('Cat'), discriminator: ref('Dog') },
    });
  });

  test('returns the same schema when nothing is renamed', () => {
    const schema = { allOf: [ref('other')], nullable: null, anyOf: [true, 'x'] };
    expect(renameSchemaRefs(schema, names)).toBe(schema);
    expect(renameSchemaRefs(undefined, names)).toBeUndefined();
  });
});

describe('reporting', () => {
  test('a media type that points outside the document or into a schema is reported', () => {
    const document = twoSchemas({ type: 'object' }, { type: 'object' });
    const content = (path: '/a' | '/b') => document.paths[path].get.responses['200'].content['application/json'];
    content('/a').schema = { $ref: './common.yaml#/components/schemas/Missing' };
    content('/b').schema = { $ref: '#/components/schemas/b/properties/id' };
    expect(importDocument(document).unresolved.map((u) => u.ref)).toEqual([
      './common.yaml#/components/schemas/Missing',
      '#/components/schemas/b/properties/id',
    ]);
  });

  test('the warning names ten references and counts the rest', () => {
    const refs = Array.from({ length: 12 }, (_, i) => ({ ref: `#/components/schemas/S${i}`, location: 'GET /x' }));
    expect(describeUnresolvedRefs([])).toBeUndefined();
    expect(describeUnresolvedRefs(refs.slice(0, 1))).toBe(
      '1 schema reference matches no imported class and is not linked: #/components/schemas/S0 (GET /x).',
    );
    expect(describeUnresolvedRefs(refs)).toMatch(/^12 schema references match .*S9 \(GET \/x\), and 2 more\.$/);
  });

  test('the paths import returns what it could not link, and nothing when all is linked', async () => {
    const { paths, classNames } = importDocument(FIXTURE);
    mockClassRows.splice(0, Infinity, ...[...classNames].map((name) => ({ id: `id:${name}`, name })));
    expect(await importOpenAPIPathsAndSecurity('ver-1', paths, [])).toEqual({ success: true });

    // A class the database did not keep is reported even though the import normalized it.
    mockClassRows.splice(0, Infinity, ...mockClassRows.filter((c) => c.name !== 'OrderInput'));
    expect(await importOpenAPIPathsAndSecurity('ver-1', paths, [])).toEqual({
      success: true,
      unresolvedRefs: [{ ref: '#/components/schemas/OrderInput', location: 'POST /orders request body' }],
    });
  });
});
