/**
 * #7685 — the one set of OpenAPI / Swagger document normalisations every import path applies.
 *
 * Table-driven per rule, plus the property the ticket is about: a mapping that is data (an example,
 * a default, an enum member, a const, an `x-*` value) is never treated as a Schema Object.
 */

/** OpenAPI documents are walked untyped, like the other OpenAPI import utilities. */
/* eslint-disable @typescript-eslint/no-explicit-any */

import {
  CODE_BOOLEAN_FIELD,
  CODE_BOOLEAN_LITERAL,
  CODE_DEFAULT_TYPE_COERCION,
  CODE_DEPTH_LIMIT,
  CODE_ENUM_DEDUPLICATED,
  CODE_ENUM_TYPE_COERCION,
  CODE_INDEXED_COMPOSITOR,
  CODE_LEGACY_FILE_TYPE,
  CODE_REQUIRED_NORMALIZED,
  CODE_WARNINGS_TRUNCATED,
  MAX_NORMALIZATION_DEPTH,
  SCHEMA_RULES,
  joinPointer,
  normalizationEvents,
  normalizeOpenApiDocument,
} from '../lib/importers/openapi-document-normalization';

/** An OpenAPI 3.0 document with one component schema named `Subject`. */
function withSchema(schema: any, openapi = '3.0.3'): any {
  return { openapi, info: { title: 't', version: '1' }, paths: {}, components: { schemas: { Subject: schema } } };
}

const SUBJECT = '/components/schemas/Subject';

describe('schema rules', () => {
  const cases: Array<{ name: string; schema: any; expected: any; code: string; pointer: string }> = [
    {
      name: 'an integer default written as a string',
      schema: { type: 'integer', default: '100' },
      expected: { type: 'integer', default: 100 },
      code: CODE_DEFAULT_TYPE_COERCION,
      pointer: `${SUBJECT}/default`,
    },
    {
      name: 'a number default written as a string',
      schema: { type: 'number', default: ' 1.5e2 ' },
      expected: { type: 'number', default: 150 },
      code: CODE_DEFAULT_TYPE_COERCION,
      pointer: `${SUBJECT}/default`,
    },
    {
      name: 'an integer enum written as strings',
      schema: { type: 'integer', enum: ['1', 2, '3'] },
      expected: { type: 'integer', enum: [1, 2, 3] },
      code: CODE_ENUM_TYPE_COERCION,
      pointer: `${SUBJECT}/enum`,
    },
    {
      name: 'a boolean default written as a string',
      schema: { type: 'boolean', default: 'False' },
      expected: { type: 'boolean', default: false },
      code: CODE_BOOLEAN_LITERAL,
      pointer: `${SUBJECT}/default`,
    },
    {
      name: 'a boolean enum written as strings',
      schema: { type: 'boolean', enum: ['true', 'false'] },
      expected: { type: 'boolean', enum: [true, false] },
      code: CODE_BOOLEAN_LITERAL,
      pointer: `${SUBJECT}/enum`,
    },
    {
      name: 'repeated enum members',
      schema: { type: 'string', enum: ['a', 'b', 'a'] },
      expected: { type: 'string', enum: ['a', 'b'] },
      code: CODE_ENUM_DEDUPLICATED,
      pointer: `${SUBJECT}/enum`,
    },
    {
      name: "Swagger's file type in a schema",
      schema: { type: 'file' },
      expected: { type: 'string', format: 'binary' },
      code: CODE_LEGACY_FILE_TYPE,
      pointer: `${SUBJECT}/type`,
    },
    {
      name: 'an empty required list',
      schema: { type: 'object', required: [], properties: { a: { type: 'string' } } },
      expected: { type: 'object', properties: { a: { type: 'string' } } },
      code: CODE_REQUIRED_NORMALIZED,
      pointer: `${SUBJECT}/required`,
    },
    {
      name: 'an index-keyed allOf map',
      schema: { allOf: { '1': { type: 'object' }, '0': { $ref: '#/components/schemas/Base' } } },
      expected: { allOf: [{ $ref: '#/components/schemas/Base' }, { type: 'object' }] },
      code: CODE_INDEXED_COMPOSITOR,
      pointer: `${SUBJECT}/allOf`,
    },
  ];

  it.each(cases)('normalises $name', ({ schema, expected, code, pointer }) => {
    const document = withSchema(schema);
    const before = JSON.stringify(document);
    const result = normalizeOpenApiDocument(document);

    expect(result.document.components.schemas.Subject).toEqual(expected);
    expect(result.warnings).toEqual([expect.objectContaining({ code, pointer })]);
    expect(result.warnings[0].message).toEqual(expect.any(String));
    // The submitted document is never changed.
    expect(JSON.stringify(document)).toBe(before);
    expect(result.document).not.toBe(document);
  });

  it('every rule is covered by a case above', () => {
    const covered = new Set(cases.map((c) => c.code));
    // The numeric rule reports enum members under their own code.
    covered.delete(CODE_ENUM_TYPE_COERCION);
    expect([...covered].sort()).toEqual(SCHEMA_RULES.map((rule) => rule.code).sort());
  });
});

describe('what the rules leave alone', () => {
  const untouched: Array<{ name: string; schema: any; openapi?: string }> = [
    // #7686: rules that lose or change meaning are not ported.
    { name: 'a multi-type default', schema: { type: ['string', 'integer'], default: '5' }, openapi: '3.1.0' },
    { name: 'a multi-type enum', schema: { type: ['string', 'integer'], enum: ['auto', '1', '2'] }, openapi: '3.1.0' },
    { name: 'a multi-type default of the second type', schema: { type: ['string', 'integer'], default: 5 }, openapi: '3.1.0' },
    { name: 'a multi-type enum with members of both types', schema: { type: ['string', 'integer'], enum: ['auto', 1, 2] }, openapi: '3.1.0' },
    { name: 'a required name no property declares', schema: { type: 'object', required: ['id', 'x'], properties: { x: {} } } },
    { name: 'a named group in a pattern', schema: { type: 'string', pattern: '(?<year>\\d{4})', default: 'in 2020' } },
    { name: 'a mixed enum on an integer schema', schema: { type: 'integer', enum: ['auto', '1'] } },
    { name: 'enum members that differ only by type', schema: { enum: [1, true, '1', 'true'] } },
    { name: 'a non-finite default', schema: { type: 'number', default: 'NaN' } },
    { name: 'an Infinity default', schema: { type: 'number', default: 'Infinity' } },
    { name: 'an integer too large to be exact', schema: { type: 'integer', default: '9007199254740993' } },
    { name: 'a fractional default on an integer schema', schema: { type: 'integer', default: '1.5' } },
    {
      name: 'a required name declared in a referenced schema',
      schema: {
        allOf: [{ $ref: '#/components/schemas/Pet' }, { type: 'object', required: ['name', 'breed'], properties: { breed: {} } }],
      },
    },
    { name: 'a pattern Python cannot compile', schema: { type: 'string', pattern: '^\\p{L}+$', default: 'é' } },
    { name: 'an unanchored pattern and its default', schema: { type: 'string', pattern: '^https?://', default: 'https://example.com' } },
    { name: 'a default outside its enum', schema: { type: 'string', enum: ['a'], default: 'b' } },
    { name: 'a null default without nullable', schema: { type: 'string', default: null } },
    { name: 'an empty default on a formatted string', schema: { type: 'string', format: 'email', default: '' } },
    { name: 'a date-time default without a zone', schema: { type: 'string', format: 'date-time', default: '2020-01-01T00:00:00' } },
    { name: 'a 3.0 boolean exclusive bound', schema: { type: 'integer', minimum: 1, exclusiveMinimum: true } },
    { name: 'a string default on a string schema', schema: { type: 'string', default: '100' } },
  ];

  it.each(untouched)('leaves $name as written', ({ schema, openapi }) => {
    const document = withSchema(schema, openapi);
    const result = normalizeOpenApiDocument(document);

    expect(result.warnings).toEqual([]);
    // Unchanged: the very same object comes back.
    expect(result.document).toBe(document);
  });

  it('leaves a required name declared in a referenced Swagger 2 definition as written', () => {
    const document = {
      swagger: '2.0',
      info: { title: 't', version: '1' },
      paths: {},
      definitions: {
        Base: { type: 'object', properties: { id: { type: 'string' } } },
        Subject: {
          allOf: [{ $ref: '#/definitions/Base' }, { type: 'object', required: ['id', 'x'], properties: { x: { type: 'string' } } }],
        },
      },
    };
    const result = normalizeOpenApiDocument(document);

    expect(result.warnings).toEqual([]);
    expect(result.document).toBe(document);
  });
});

describe('data is never treated as a schema', () => {
  /** Mappings from the ticket that look like schemas and are not. */
  const lookalikes = [
    { name: 'README.md', type: 'file' },
    { type: 'card', default: null },
    { type: 'image/png', width: 10 },
    { type: 'integer', default: '100', enum: ['1', '1'], required: [] },
    { type: 'boolean', default: 'true' },
    { allOf: { '0': { type: 'file' } } },
  ];

  it.each(lookalikes)('leaves %j alone in every data position', (value) => {
    const document: any = {
      openapi: '3.0.3',
      info: { title: 't', version: '1', 'x-meta': value },
      paths: {
        '/files': {
          get: {
            'x-codegen': value,
            parameters: [
              { name: 'q', in: 'query', schema: { type: 'object', default: value }, example: value, examples: { one: { value } } },
            ],
            requestBody: {
              content: { 'application/json': { schema: { type: 'object' }, example: value, examples: { one: { value } } } },
            },
            responses: {
              '200': {
                description: 'ok',
                content: {
                  'application/json': {
                    schema: {
                      type: 'object',
                      example: value,
                      examples: [value],
                      default: value,
                      enum: [value],
                      const: value,
                      'x-extra': value,
                      properties: { nested: { type: 'object', example: value, default: value } },
                    },
                    example: value,
                  },
                },
              },
            },
          },
        },
      },
      components: {
        schemas: { Holder: { type: 'object', example: value, default: value, enum: [value], const: value, 'x-note': value } },
        examples: { Sample: { value } },
      },
    };

    const result = normalizeOpenApiDocument(document);

    expect(result.warnings).toEqual([]);
    expect(result.document).toBe(document);
  });

  it('does not hoist or flatten a schema whose name is a keyword', () => {
    // A `components.schemas` map with one schema named `type`, and properties named like keywords.
    const document = {
      openapi: '3.0.3',
      info: { title: 't', version: '1' },
      paths: {},
      components: {
        schemas: {
          type: {
            type: 'object',
            properties: {
              type: { type: 'string', enum: ['a', 'b'] },
              default: { type: 'string' },
              enum: { type: 'array', items: { type: 'string' } },
              required: { type: 'boolean' },
              example: { type: 'string' },
            },
          },
        },
      },
    };

    const result = normalizeOpenApiDocument(document);

    expect(result.warnings).toEqual([]);
    expect(result.document).toBe(document);
  });

  it('still normalises the schemas under a property named like a keyword', () => {
    const document = withSchema({
      type: 'object',
      properties: { default: { type: 'integer', default: '7' }, example: { type: 'boolean', default: 'true' } },
    });

    const result = normalizeOpenApiDocument(document);

    expect(result.document.components.schemas.Subject.properties.default.default).toBe(7);
    expect(result.document.components.schemas.Subject.properties.example.default).toBe(true);
    expect(result.warnings.map((w) => w.pointer)).toEqual([
      `${SUBJECT}/properties/default/default`,
      `${SUBJECT}/properties/example/default`,
    ]);
  });
});

describe('schema positions', () => {
  const quirk = () => ({ type: 'integer', default: '3' });

  const positions: Array<{ name: string; build: () => any; pointer: string }> = [
    { name: 'properties.*', build: () => withSchema({ properties: { a: quirk() } }), pointer: `${SUBJECT}/properties/a/default` },
    { name: 'items', build: () => withSchema({ type: 'array', items: quirk() }), pointer: `${SUBJECT}/items/default` },
    { name: 'allOf[*]', build: () => withSchema({ allOf: [quirk()] }), pointer: `${SUBJECT}/allOf/0/default` },
    { name: 'anyOf[*]', build: () => withSchema({ anyOf: [{}, quirk()] }), pointer: `${SUBJECT}/anyOf/1/default` },
    { name: 'oneOf[*]', build: () => withSchema({ oneOf: [quirk()] }), pointer: `${SUBJECT}/oneOf/0/default` },
    { name: 'additionalProperties', build: () => withSchema({ additionalProperties: quirk() }), pointer: `${SUBJECT}/additionalProperties/default` },
    { name: 'not', build: () => withSchema({ not: quirk() }), pointer: `${SUBJECT}/not/default` },
    { name: '$defs.*', build: () => withSchema({ $defs: { d: quirk() } }, '3.1.0'), pointer: `${SUBJECT}/$defs/d/default` },
    { name: 'definitions.*', build: () => withSchema({ definitions: { d: quirk() } }), pointer: `${SUBJECT}/definitions/d/default` },
    {
      name: 'a parameter schema',
      build: () => ({
        openapi: '3.0.3',
        paths: { '/a~b/{id}': { get: { parameters: [{ name: 'id', in: 'path', schema: quirk() }] } } },
      }),
      pointer: '/paths/~1a~0b~1{id}/get/parameters/0/schema/default',
    },
    {
      name: 'a request body schema',
      build: () => ({
        openapi: '3.0.3',
        paths: { '/a': { post: { requestBody: { content: { 'application/json': { schema: quirk() } } } } } },
      }),
      pointer: '/paths/~1a/post/requestBody/content/application~1json/schema/default',
    },
    {
      name: 'a response header schema',
      build: () => ({
        openapi: '3.0.3',
        paths: { '/a': { get: { responses: { '200': { headers: { 'X-Rate': { schema: quirk() } } } } } } },
      }),
      pointer: '/paths/~1a/get/responses/200/headers/X-Rate/schema/default',
    },
    {
      name: 'a webhook response schema',
      build: () => ({
        openapi: '3.1.0',
        webhooks: { ping: { post: { responses: { '200': { content: { 'application/json': { schema: quirk() } } } } } } },
      }),
      pointer: '/webhooks/ping/post/responses/200/content/application~1json/schema/default',
    },
    {
      name: 'a Swagger 2 definition',
      build: () => ({ swagger: '2.0', definitions: { Subject: quirk() } }),
      pointer: '/definitions/Subject/default',
    },
    {
      name: 'a Swagger 2 parameter object',
      build: () => ({ swagger: '2.0', paths: { '/a': { get: { parameters: [{ name: 'n', in: 'query', ...quirk() }] } } } }),
      pointer: '/paths/~1a/get/parameters/0/default',
    },
    {
      name: 'a Swagger 2 body parameter schema',
      build: () => ({ swagger: '2.0', parameters: { Body: { name: 'b', in: 'body', schema: quirk() } } }),
      pointer: '/parameters/Body/schema/default',
    },
    {
      name: 'a Swagger 2 response schema',
      build: () => ({ swagger: '2.0', paths: { '/a': { get: { responses: { '200': { schema: quirk() } } } } } }),
      pointer: '/paths/~1a/get/responses/200/schema/default',
    },
  ];

  it.each(positions)('reaches $name', ({ build, pointer }) => {
    const result = normalizeOpenApiDocument(build());

    expect(result.warnings).toEqual([expect.objectContaining({ code: CODE_DEFAULT_TYPE_COERCION, pointer })]);
  });

  it("keeps Swagger 2's own file type on a formData parameter", () => {
    const document = {
      swagger: '2.0',
      paths: { '/upload': { post: { parameters: [{ name: 'f', in: 'formData', type: 'file', required: true }] } } },
    };

    const result = normalizeOpenApiDocument(document);

    expect(result.warnings).toEqual([]);
    expect(result.document).toBe(document);
  });
});

describe('boolean fields', () => {
  it('reads "true" / "false" in the fields OpenAPI defines as booleans', () => {
    const document: any = {
      openapi: '3.0.3',
      paths: {
        '/a': {
          get: {
            deprecated: 'true',
            parameters: [{ name: 'q', in: 'query', required: 'true', deprecated: 'FALSE', allowEmptyValue: ' true ' }],
            requestBody: { required: 'false', content: {} },
            responses: { '200': { headers: { 'X-A': { required: 'true' } } } },
          },
        },
      },
      components: { parameters: { P: { name: 'p', in: 'query', required: 'yes' } } },
    };

    const result = normalizeOpenApiDocument(document);
    const get = result.document.paths['/a'].get;

    expect(get.deprecated).toBe(true);
    expect(get.parameters[0]).toMatchObject({ required: true, deprecated: false, allowEmptyValue: true });
    expect(get.requestBody.required).toBe(false);
    expect(get.responses['200'].headers['X-A'].required).toBe(true);
    // Only the two literals are read: "yes", 1 and the like are left for the importer to judge.
    expect(result.document.components.parameters.P.required).toBe('yes');
    expect(result.warnings.every((w) => w.code === CODE_BOOLEAN_FIELD)).toBe(true);
    expect(result.warnings.map((w) => w.pointer)).toEqual([
      '/paths/~1a/get/deprecated',
      '/paths/~1a/get/parameters/0/required',
      '/paths/~1a/get/parameters/0/deprecated',
      '/paths/~1a/get/parameters/0/allowEmptyValue',
      '/paths/~1a/get/requestBody/required',
      '/paths/~1a/get/responses/200/headers/X-A/required',
    ]);
  });

  it('does not read a schema property named required as a boolean field', () => {
    const document = withSchema({ type: 'object', properties: { required: { type: 'string', default: 'true' } } });

    expect(normalizeOpenApiDocument(document).warnings).toEqual([]);
  });
});

describe('guards', () => {
  it('stops at the depth limit and says so once', () => {
    let schema: any = { type: 'integer', default: '1' };
    for (let i = 0; i < MAX_NORMALIZATION_DEPTH + 20; i += 1) schema = { type: 'array', items: schema };
    const document = withSchema(schema);

    const result = normalizeOpenApiDocument(document);

    expect(result.warnings.map((w) => w.code)).toEqual([CODE_DEPTH_LIMIT]);
    // The quirk below the limit was not reached, so nothing changed.
    expect(result.document).toBe(document);
  });

  it('handles a schema that contains itself', () => {
    const node: any = { type: 'object', properties: {} };
    node.properties.self = node;
    node.properties.count = { type: 'integer', default: '2' };
    const document = withSchema(node);

    const result = normalizeOpenApiDocument(document);

    expect(result.document.components.schemas.Subject.properties.count.default).toBe(2);
    expect(result.warnings).toHaveLength(1);
    expect(node.properties.count.default).toBe('2');
  });

  it.each([null, undefined, 'text', 7, [], { asyncapi: '3.0.0' }, { type: 'file' }])(
    'returns %j as it is',
    (value) => {
      expect(normalizeOpenApiDocument(value)).toEqual({ document: value, warnings: [] });
    },
  );

  it('ignores schema positions that hold the wrong kind of value', () => {
    const document = {
      openapi: '3.0.3',
      paths: { '/a': 'nope', '/b': { get: { parameters: 'nope', responses: [], requestBody: 3 } } },
      components: { schemas: { A: true, B: [1], C: { properties: 'nope', items: [1, { type: 'integer', default: '4' }], allOf: 'x' } } },
    };

    const result = normalizeOpenApiDocument(document);

    expect(result.warnings.map((w) => w.pointer)).toEqual(['/components/schemas/C/items/1/default']);
  });

  it('is idempotent', () => {
    const once = normalizeOpenApiDocument(withSchema({ type: 'integer', default: '1', enum: ['1', '1'], required: [] }));
    const twice = normalizeOpenApiDocument(once.document);

    expect(twice.warnings).toEqual([]);
    expect(twice.document).toBe(once.document);
  });
});

describe('joinPointer', () => {
  it('escapes ~ and / (RFC 6901)', () => {
    expect(joinPointer('/paths', '/a~b')).toBe('/paths/~1a~0b');
    expect(joinPointer('', 0)).toBe('/0');
  });
});

describe('normalizationEvents', () => {
  const warning = (n: number) => ({ code: 'c', message: `m${n}`, pointer: `/p/${n}` });

  it('reports each warning with its pointer as context', () => {
    expect(normalizationEvents([warning(1)])).toEqual([{ code: 'c', message: 'm1', context: { pointer: '/p/1' } }]);
    expect(normalizationEvents([])).toEqual([]);
  });

  it('summarises what is past the limit', () => {
    const events = normalizationEvents([warning(1), warning(2), warning(3)], 2);

    expect(events).toHaveLength(3);
    expect(events[2]).toEqual({
      code: CODE_WARNINGS_TRUNCATED,
      message: expect.stringContaining('1 more'),
      context: { omitted: 1 },
    });
  });
});
