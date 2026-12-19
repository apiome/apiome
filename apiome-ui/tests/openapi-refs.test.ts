/**
 * `$ref` handling of the OpenAPI importer (RCU-68, #7872): the shared reference module, and what
 * an import keeps of referenced parameters, responses, request bodies, headers and path items,
 * of encoded schema names, and of an operation's `security`.
 */

import { describe, expect, jest, test } from '@jest/globals';
import YAML from 'yaml';

jest.mock('../lib/db/db', () => ({}));

import { loadCorpus, readCorpusFile } from '@lib/corpus/corpus';
import { buildPathImportRows } from '../lib/db/import-openapi-paths-security';
import { readPathsForOpenAPIExport } from '../lib/db/helper-paths-export';
import { openApiImporter } from '../lib/importers/openapi';
import { generatePathsForOpenAPI } from '../lib/utils/openapi-paths-generator';
import { applyNamingConventionToClasses } from '../src/app/utils/naming-conventions';
import { extractPaths, parseOpenAPISpec, type ParsedPath } from '../src/app/utils/openapi-import';
import { extractSchemaReferences, getTransitiveDependencies } from '../src/app/utils/schema-tree-utils';
import { findReferenceConflicts } from '../src/app/utils/reference-conflict-detection';
import {
  collectExternalRefs,
  renameSchemaRef,
  localSchemaName,
  resolveRefs,
  resolveLocalPointer,
  schemaNameFromRef,
  schemaRef,
  wholeSchemaNameFromRef,
} from '../src/app/utils/openapi-refs';

/** The text of the one corpus fixture with a feature tag. */
function corpusText(feature: string): string {
  const entries = loadCorpus({ format: 'openapi', feature });
  expect(entries).toHaveLength(1);
  return readCorpusFile(entries[0]);
}

/** One operation of the parsed paths. */
function operation(paths: ParsedPath[], path: string, method: string) {
  return paths.find((p) => p.path === path)!.operations.find((o) => o.method === method)!;
}

/** A document with one `GET /a` operation. */
function docWith(op: Record<string, unknown>, components: Record<string, unknown> = {}) {
  return {
    openapi: '3.1.0',
    info: { title: 'T', version: '1' },
    paths: { '/a': { get: { responses: {}, ...op } } },
    components,
  };
}

describe('openapi-refs', () => {
  test.each([
    ['#/components/schemas/Pet', 'Pet'],
    ['#/components/schemas/a~1b', 'a/b'],
    ['#/components/schemas/a~01b', 'a~1b'],
    ['#/components/schemas/Page%C2%ABFoo%C2%BB', 'Page«Foo»'],
    ['#/components/schemas/Page«Foo»', 'Page«Foo»'],
    ['#/components/schemas/100%', '100%'],
    ['#/components/schemas/Pet/properties/name', 'Pet'],
    ['./common.yaml#/components/schemas/Pet', null],
    ['https://example.com/a.yaml#/components/schemas/Pet', null],
    ['#/components/parameters/Pet', null],
    ['#/components/schemas/', null],
    ['#', null],
    [undefined, null],
    [42, null],
  ])('schemaNameFromRef(%j) is %j', (ref, expected) => {
    expect(schemaNameFromRef(ref)).toBe(expected);
  });

  test('wholeSchemaNameFromRef refuses a pointer into a schema', () => {
    expect(wholeSchemaNameFromRef('#/components/schemas/a~1b')).toBe('a/b');
    expect(wholeSchemaNameFromRef('#/components/schemas/Pet/properties/name')).toBeNull();
  });

  test('localSchemaName also reads definitions and $defs', () => {
    expect(localSchemaName('#/definitions/a~1b')).toBe('a/b');
    expect(localSchemaName('#/$defs/Pet')).toBe('Pet');
    expect(localSchemaName('./x.json#/$defs/Pet')).toBeNull();
    expect(localSchemaName('#')).toBeNull();
  });

  test.each(['Pet', 'a/b', 'a~b', '100%', '50%25', 'Page«Foo»'])('schemaRef(%j) reads back', (name) => {
    expect(schemaNameFromRef(schemaRef(name))).toBe(name);
  });

  test('renameSchemaRef keeps the rest of the pointer and leaves other refs alone', () => {
    const names = new Map([['a/b', 'AB'], ['Pet', 'PetDto']]);
    expect(renameSchemaRef('#/components/schemas/a~1b', names)).toBe('#/components/schemas/AB');
    expect(renameSchemaRef('#/components/schemas/Pet/properties/x~1y', names)).toBe(
      '#/components/schemas/PetDto/properties/x~1y',
    );
    expect(renameSchemaRef('./x.yaml#/components/schemas/Pet', names)).toBe('./x.yaml#/components/schemas/Pet');
    expect(renameSchemaRef('#/components/schemas/Other', names)).toBe('#/components/schemas/Other');
  });

  test('resolveLocalPointer reads own members only', () => {
    const doc = { paths: { '/a/{id}': { get: 1 } }, list: ['x'] };
    expect(resolveLocalPointer(doc, '#/paths/~1a~1%7Bid%7D/get')).toBe(1);
    expect(resolveLocalPointer(doc, '#/list/0')).toBe('x');
    expect(resolveLocalPointer(doc, '#/constructor')).toBeUndefined();
    expect(resolveLocalPointer(doc, 'other.yaml#/list')).toBeUndefined();
  });

  test('resolveRefs follows a chain, applies sibling overrides and stops on a cycle', () => {
    const doc = {
      components: {
        responses: {
          A: { $ref: '#/components/responses/B' },
          B: { description: 'b', content: {} },
          Loop: { $ref: '#/components/responses/Loop2' },
          Loop2: { $ref: '#/components/responses/Loop' },
        },
      },
    };
    expect(resolveRefs(doc, { $ref: '#/components/responses/A', description: 'mine' })).toEqual({
      description: 'mine',
      content: {},
    });
    expect(resolveRefs(doc, { $ref: '#/components/responses/Loop' })).toBeUndefined();
    expect(resolveRefs(doc, { $ref: '#/components/responses/Nope' })).toBeUndefined();
    expect(doc.components.responses.B.description).toBe('b');
  });

  test('collectExternalRefs lists each external ref once', () => {
    const ref = { $ref: './c.yaml#/X' };
    const cyclic: Record<string, unknown> = { a: ref, b: [ref, { $ref: '#/X' }] };
    cyclic.self = cyclic;
    expect(collectExternalRefs(cyclic)).toEqual(['./c.yaml#/X']);
  });
});

describe('extractPaths with component references (corpus)', () => {
  const paths = extractPaths(YAML.parse(corpusText('component-refs')));

  test('keeps every referenced parameter, path-level ones included', () => {
    const op = operation(paths, '/pets', 'GET');
    expect(op.parameters.map((p) => `${p.in}:${p.name}`)).toEqual([
      'header:X-Trace-Id',
      'query:pageSize',
      'query:cursor',
    ]);
    expect(op.parameters[1]).toMatchObject({
      description: 'How many pets a page holds',
      schema: { type: 'integer', minimum: 1, maximum: 100 },
    });
  });

  test('keeps referenced responses, headers and request bodies', () => {
    const get = operation(paths, '/pets', 'GET');
    expect(get.responses['404']).toMatchObject({
      description: 'No such pet',
      content: { 'application/json': { $ref: '#/components/schemas/Error' } },
    });
    expect(get.responses['200'].headers).toEqual({
      'X-Rate-Limit': { description: 'Calls left in this window', schema: { type: 'integer' } },
    });
    expect(operation(paths, '/pets', 'POST').requestBody).toEqual({
      required: true,
      description: 'The pet to create',
      content: { 'application/json': { $ref: '#/components/schemas/Pet' } },
    });
  });

  test('follows a referenced path item', () => {
    expect(operation(paths, '/health', 'GET').operationId).toBe('getHealth');
  });

  test('keeps alternative, public and inherited security apart', () => {
    expect(operation(paths, '/pets', 'GET').security).toEqual([{ ApiKey: [] }, { OAuth: ['pets.read'] }]);
    expect(operation(paths, '/health', 'GET').security).toEqual([]);
    expect(operation(paths, '/pets', 'POST').security).toBeUndefined();
  });

  test('stores the security of each operation', () => {
    const rows = buildPathImportRows('v1', paths, new Map());
    const security = new Map(
      rows.path_operation_description.map((d) => [
        d.operation_id,
        (d.metadata as { security?: unknown } | null)?.security,
      ]),
    );
    expect(security.get('listPets')).toEqual([{ ApiKey: [] }, { OAuth: ['pets.read'] }]);
    expect(security.get('getHealth')).toEqual([]);
    expect(security.get('createPet')).toBeUndefined();
  });

  test('parses without a warning', () => {
    const result = parseOpenAPISpec(corpusText('component-refs'));
    expect(result.success).toBe(true);
    expect(result.warnings).toEqual([]);
  });
});

describe('extractPaths edge cases', () => {
  test('a parameter that cannot be resolved is left out and reported, not imported unnamed', () => {
    const doc = docWith({
      parameters: [{ $ref: '#/components/parameters/Gone' }, { $ref: './p.yaml#/X' }, { name: 'q', in: 'query' }],
      responses: { 200: { $ref: '#/components/responses/Gone' } },
    });
    const [path] = extractPaths(doc);
    expect(path.operations[0].parameters.map((p) => p.name)).toEqual(['q']);
    expect(Object.keys(path.operations[0].responses)).toEqual(['200']);
    expect(path.unresolvedRefs).toEqual(['#/components/parameters/Gone', '#/components/responses/Gone']);

    const { warnings } = parseOpenAPISpec(JSON.stringify(doc));
    expect(warnings.join('\n')).toContain(
      '/a: 2 references could not be resolved (#/components/parameters/Gone, #/components/responses/Gone)',
    );
    expect(warnings.join('\n')).toContain('./p.yaml#/X');
  });

  test('a path that only references a missing path item is reported', () => {
    const doc = docWith({});
    Object.assign(doc.paths, { '/gone': { $ref: '#/components/pathItems/Gone' } });
    const result = parseOpenAPISpec(JSON.stringify(doc));
    expect(result.paths!.map((p) => p.path)).toEqual(['/a']);
    expect(result.warnings).toEqual([
      '/gone: the path item reference #/components/pathItems/Gone could not be resolved; the path was not imported.',
    ]);
  });

  test('operations written beside a path item $ref are kept with the referenced ones', () => {
    const [path] = extractPaths({
      paths: { '/a': { $ref: '#/components/pathItems/P', summary: 'mine', post: { responses: {} } } },
      components: { pathItems: { P: { summary: 'theirs', get: { responses: {} } } } },
    });
    expect(path.summary).toBe('mine');
    expect(path.operations.map((o) => o.method)).toEqual(['GET', 'POST']);
  });

  test('an optional-security entry is kept; malformed security is not read as public', () => {
    const security = (value: unknown) => extractPaths(docWith({ security: value }))[0].operations[0].security;
    expect(security([{}, { ApiKey: [] }])).toEqual([{}, { ApiKey: [] }]);
    expect(security(['ApiKey'])).toBeUndefined();
    expect(security('ApiKey')).toBeUndefined();
  });
});

describe('encoded schema names (corpus)', () => {
  const text = corpusText('encoded-schema-refs');

  test('classes that reference them stay selected', () => {
    const result = parseOpenAPISpec(text);
    expect(result.classes.map((c) => [c.name, c.selected, c.warnings])).toEqual([
      ['shop/Order', true, []],
      ['Page«Order»', true, []],
    ]);
  });

  test('ticking a schema in the preview finds the schemas it uses, and only local ones', () => {
    expect(getTransitiveDependencies('Page«Order»', YAML.parse(text).components.schemas)).toEqual(['shop/Order']);
    expect(extractSchemaReferences({ $ref: './common.yaml#/components/schemas/X' })).toEqual([]);
  });

  test('the preview does not call them broken', () => {
    const document = YAML.parse(text);
    expect(findReferenceConflicts({ document, schemaNames: Object.keys(document.components.schemas) })).toEqual([]);
  });

  test('paths link to the classes', () => {
    const rows = buildPathImportRows(
      'v1',
      extractPaths(YAML.parse(text)),
      new Map([['shop/Order', 'c-order'], ['Page«Order»', 'c-page']]),
    );
    expect(rows.shared_path_request_body_content[0]).toMatchObject({ class_id: 'c-order', inline_schema: null });
    expect(rows.shared_path_response.find((r) => r.status_code === '200')).toMatchObject({ class_id: 'c-page' });
  });

  test('renaming classes rewrites their refs, for a naming convention and for a suffix', () => {
    const [page] = applyNamingConventionToClasses(
      [
        {
          name: 'Page«Order»',
          properties: [{ name: 'content', data: { type: 'array', items: { $ref: '#/components/schemas/shop~1order' } } }],
        },
        { name: 'shop/order', properties: [] },
      ],
      { classNamingConvention: 'PascalCase' },
    );
    expect(schemaNameFromRef(page.properties[0].data.items.$ref)).toBe('Shop/order');

    const { classes } = openApiImporter.normalize({
      document: YAML.parse(text),
      options: { selectedSchemas: [], classSuffix: 'Dto' },
    });
    const content = classes.find((c) => c.name === 'Page«Order»Dto')!.properties!.find((p) => p.name === 'content')!;
    expect(schemaNameFromRef(content.data.items.$ref)).toBe('shop/OrderDto');
  });
});

describe('references to other documents', () => {
  const doc = docWith(
    {},
    {
      schemas: {
        X: { type: 'object', properties: { local: { type: 'string' } } },
        Uses: { allOf: [{ $ref: './common.yaml#/components/schemas/X' }], description: 'Uses an external X' },
      },
    },
  );

  test('are not resolved against the local document, and are reported', () => {
    const result = parseOpenAPISpec(JSON.stringify(doc));
    expect(result.warnings).toEqual([
      '1 reference points outside this document (./common.yaml#/components/schemas/X); ' +
        'it is kept as written and not followed by the import.',
    ]);
    expect(result.classes.find((c) => c.name === 'Uses')!.selected).toBe(true);
    const rows = buildPathImportRows(
      'v1',
      extractPaths(
        docWith({
          responses: {
            200: { content: { 'application/json': { schema: { $ref: './common.yaml#/components/schemas/X' } } } },
          },
        }),
      ),
      new Map([['X', 'c-x']]),
    );
    expect(rows.shared_path_response[0].class_id).toBeNull();
  });
});

describe('security on the way out', () => {
  test('a public operation is exported as public', async () => {
    const answer = (sql: string) => {
      if (sql.includes('FROM apiome.version_path\n')) return [{ id: 'p', pathname: '/health' }];
      if (sql.includes('SELECT po.id')) return [{ id: 'o', version_path_id: 'p', operation: 'GET' }];
      if (sql.includes('path_operation_description')) return [{ op_key: 'o', security: [] }];
      return [];
    };
    const client = { query: async (sql: string) => ({ rows: answer(sql) }) };
    const exported = generatePathsForOpenAPI(await readPathsForOpenAPIExport(client as never, 'v1'));
    expect(exported).toMatchObject({ '/health': { get: { security: [] } } });
  });
});
