/**
 * Format converters keep what ordinary input says (#7873, RCU-69).
 *
 * Each `describe` is one converter; each test is one case the regex converters lost or invented.
 */

import { describe, expect, it } from '@jest/globals';
import { convertSwaggerToOpenAPI } from '../src/app/utils/swagger-converter';
import {
  convertProtobufToOpenAPI,
  PROTO_FIELD_NUMBERS_EXTENSION,
  PROTO_JSON_NAME_EXTENSION,
  PROTO_PACKAGE_EXTENSION,
  PROTO_UNRESOLVED_TYPE_EXTENSION,
} from '../src/app/utils/protobuf-converter';
import { convertGraphQLToOpenAPI } from '../src/app/utils/graphql-converter';
import { AVRO_ALIASES_EXTENSION, convertAvroToOpenAPI } from '../src/app/utils/avro-converter';
import { convertThriftToOpenAPI } from '../src/app/utils/thrift-converter';
import { convertRAMLToOpenAPI, isRAML } from '../src/app/utils/raml-converter';
import { convertJsonSchemaToOpenAPI } from '../src/app/utils/jsonschema-converter';
import { convertOpenAPI30ToOpenAPI31 } from '../src/app/utils/openapi30-converter';
import { conversionGlobalWarnings, parseOpenAPISpec } from '../src/app/utils/openapi-import';

/** Every `$ref` string in a document. */
function collectRefs(node: unknown, into: string[] = []): string[] {
  if (Array.isArray(node)) node.forEach((item) => collectRefs(item, into));
  else if (node && typeof node === 'object') {
    for (const [key, value] of Object.entries(node)) {
      if (key === '$ref' && typeof value === 'string') into.push(value);
      else collectRefs(value, into);
    }
  }
  return into;
}

/** The local `#/components/<section>/<name>` references of a document that point at nothing. */
function danglingRefs(document: { components?: Record<string, Record<string, unknown> | undefined> }): string[] {
  return collectRefs(document).filter((ref) => {
    const match = /^#\/components\/([^/]+)\/([^/]+)$/.exec(ref);
    return !match || document.components?.[match[1]]?.[match[2]] === undefined;
  });
}

describe('Swagger 2 → OpenAPI 3.1', () => {
  const base = { swagger: '2.0', info: { title: 'Pets', version: '1.0.0' } };

  it('keeps a $ref response and copies top-level responses to components', () => {
    const result = convertSwaggerToOpenAPI({
      ...base,
      responses: { NotFound: { description: 'No such pet', schema: { $ref: '#/definitions/Error' } } },
      definitions: { Error: { type: 'object', properties: { message: { type: 'string' } } } },
      paths: { '/pets/{id}': { get: { responses: { 404: { $ref: '#/responses/NotFound' } } } } },
    });
    expect(result.success).toBe(true);
    expect(result.document.paths['/pets/{id}'].get.responses['404']).toEqual({
      $ref: '#/components/responses/NotFound',
    });
    expect(result.document.components.responses.NotFound).toEqual({
      description: 'No such pet',
      content: { 'application/json': { schema: { $ref: '#/components/schemas/Error' } } },
    });
    expect(danglingRefs(result.document)).toEqual([]);
  });

  it('copies top-level parameters to components', () => {
    const result = convertSwaggerToOpenAPI({
      ...base,
      parameters: {
        Limit: { name: 'limit', in: 'query', type: 'integer', minimum: 0, exclusiveMinimum: true },
        NewPet: { name: 'body', in: 'body', required: true, schema: { type: 'object' } },
      },
      paths: { '/pets': { get: { parameters: [{ $ref: '#/parameters/Limit' }], responses: {} } } },
    });
    expect(result.document.components.parameters.Limit).toEqual({
      name: 'limit',
      in: 'query',
      description: undefined,
      required: undefined,
      schema: { type: 'integer', exclusiveMinimum: 0 },
    });
    expect(result.document.components.requestBodies.NewPet.content['application/json'].schema).toEqual({
      type: 'object',
    });
    // The operation still gets the parameter inlined.
    expect(result.document.paths['/pets'].get.parameters[0].name).toBe('limit');
  });

  it('puts a file upload under multipart/form-data', () => {
    const result = convertSwaggerToOpenAPI({
      ...base,
      paths: {
        '/pets/{id}/photo': {
          post: {
            consumes: ['multipart/form-data'],
            parameters: [
              { name: 'caption', in: 'formData', type: 'string' },
              { name: 'photo', in: 'formData', type: 'file', required: true },
            ],
            responses: {},
          },
        },
      },
    });
    const content = result.document.paths['/pets/{id}/photo'].post.requestBody.content;
    expect(Object.keys(content)).toEqual(['multipart/form-data']);
    expect(content['multipart/form-data'].schema).toEqual({
      type: 'object',
      properties: { caption: { type: 'string' }, photo: { type: 'string', format: 'binary' } },
      required: ['photo'],
    });
  });

  it('uses multipart for a file even when consumes does not say so, and urlencoded otherwise', () => {
    const convert = (parameters: object[], consumes?: string[]) =>
      Object.keys(
        convertSwaggerToOpenAPI({
          ...base,
          paths: { '/x': { post: { ...(consumes ? { consumes } : {}), parameters, responses: {} } } },
        }).document.paths['/x'].post.requestBody.content,
      );
    expect(convert([{ name: 'f', in: 'formData', type: 'file' }])).toEqual(['multipart/form-data']);
    expect(convert([{ name: 'a', in: 'formData', type: 'string' }])).toEqual(['application/x-www-form-urlencoded']);
    expect(convert([{ name: 'a', in: 'formData', type: 'string' }], ['application/json'])).toEqual([
      'application/x-www-form-urlencoded',
    ]);
    expect(
      convert([{ name: 'a', in: 'formData', type: 'string' }], ['application/x-www-form-urlencoded', 'multipart/form-data']),
    ).toEqual(['application/x-www-form-urlencoded', 'multipart/form-data']);
  });

  it('rewrites draft-4 boolean exclusiveMinimum / exclusiveMaximum to numbers', () => {
    const result = convertSwaggerToOpenAPI({
      ...base,
      definitions: {
        Price: {
          type: 'object',
          properties: {
            amount: { type: 'number', minimum: 0, exclusiveMinimum: true, maximum: 100, exclusiveMaximum: false },
            orphan: { type: 'number', exclusiveMaximum: true },
          },
        },
      },
    });
    const { amount, orphan } = result.document.components.schemas.Price.properties;
    expect(amount).toEqual({ type: 'number', exclusiveMinimum: 0, maximum: 100 });
    expect(orphan).toEqual({ type: 'number' });
  });

  it('does not invent a host for a basePath without one', () => {
    const result = convertSwaggerToOpenAPI({ ...base, basePath: '/v2' });
    expect(result.document.servers).toEqual([{ url: '/v2' }]);
    const withHost = convertSwaggerToOpenAPI({ ...base, host: 'api.example.com', basePath: '/v2', schemes: ['https'] });
    expect(withHost.document.servers).toEqual([{ url: 'https://api.example.com/v2', description: 'HTTPS server' }]);
  });

  it('leaves out a parameter whose reference does not resolve, with a warning', () => {
    const result = convertSwaggerToOpenAPI({
      ...base,
      paths: {
        '/pets': {
          parameters: [{ $ref: '#/parameters/Missing' }],
          get: { parameters: [{ $ref: '#/parameters/AlsoMissing' }], responses: {} },
        },
      },
    });
    expect(result.document.paths['/pets'].parameters).toEqual([]);
    expect(result.document.paths['/pets'].get.parameters).toBeUndefined();
    expect(result.warnings.filter((w) => w.includes('does not resolve'))).toHaveLength(2);
  });

  it('skips a malformed part with a warning instead of failing the conversion', () => {
    const result = convertSwaggerToOpenAPI({
      ...base,
      schemes: 'https',
      host: 'api.example.com',
      securityDefinitions: { broken: null, key: { type: 'apiKey', name: 'X-Key', in: 'header' } },
      paths: {
        '/null': null,
        '/params': { parameters: 'nope', get: { parameters: [null, { name: 'q', in: 'query', type: 'string' }], responses: { 200: null } } },
        '/ok': { get: { parameters: { not: 'an array' }, responses: { 200: { description: 'ok', headers: { 'X-A': null } } } } },
      },
    });
    expect(result.success).toBe(true);
    expect(Object.keys(result.document.paths)).toEqual(['/params', '/ok']);
    expect(result.document.paths['/params'].get.parameters).toHaveLength(1);
    expect(result.document.paths['/params'].get.responses['200']).toEqual({ description: 'No description' });
    expect(result.document.components.securitySchemes).toEqual({
      key: { type: 'apiKey', name: 'X-Key', in: 'header', description: undefined },
    });
    expect(result.document.servers).toEqual([{ url: 'https://api.example.com/', description: 'HTTPS server' }]);
    expect(result.warnings.join('\n')).toMatch(/Skipped path '\/null'/);
  });
});

describe('Protobuf → OpenAPI 3.1', () => {
  const convert = (proto: string) => convertProtobufToOpenAPI(`syntax = "proto3";\n${proto}`);

  it('keeps a nested message’s fields out of the enclosing message', () => {
    const { document } = convert(`
      message Outer {
        string id = 1;
        message Inner { string secret = 1; int32 count = 2; }
        Inner inner = 2;
      }`);
    expect(Object.keys(document.components.schemas.Outer.properties)).toEqual(['id', 'inner']);
    expect(Object.keys(document.components.schemas.Outer_Inner.properties)).toEqual(['secret', 'count']);
    expect(document.components.schemas.Outer.properties.inner).toEqual({ $ref: '#/components/schemas/Outer_Inner' });
  });

  it('keeps a field that carries options', () => {
    const { document } = convert(`
      message User {
        string id = 1;
        string old_name = 2 [deprecated = true];
        string display_name = 3 [json_name = "displayName", (validate.rules).string = {min_len: 1, max_len: 64}];
        repeated int32 scores = 4 [packed = true];
      }`);
    const { properties } = document.components.schemas.User;
    expect(Object.keys(properties)).toEqual(['id', 'old_name', 'display_name', 'scores']);
    expect(properties.old_name).toEqual({ type: 'string', deprecated: true });
    expect(properties.display_name).toEqual({ type: 'string', [PROTO_JSON_NAME_EXTENSION]: 'displayName' });
    expect(properties.scores).toEqual({ type: 'array', items: { type: 'integer', format: 'int32' } });
  });

  it('maps google.protobuf well-known types instead of writing a dangling $ref', () => {
    const { document, warnings } = convert(`
      import "google/protobuf/timestamp.proto";
      message Event {
        google.protobuf.Timestamp created_at = 1;
        google.protobuf.Duration ttl = 2;
        google.protobuf.StringValue note = 3;
        repeated google.protobuf.Any details = 4;
        other.pkg.Imported imported = 5;
      }`);
    const { properties } = document.components.schemas.Event;
    expect(properties.created_at).toEqual({ type: 'string', format: 'date-time' });
    expect(properties.ttl).toEqual({ type: 'string', format: 'duration' });
    expect(properties.note).toEqual({ type: ['string', 'null'] });
    expect(properties.details).toEqual({ type: 'array', items: { type: 'object', additionalProperties: true } });
    expect(properties.imported).toEqual({ type: 'object', [PROTO_UNRESOLVED_TYPE_EXTENSION]: 'other.pkg.Imported' });
    expect(danglingRefs(document)).toEqual([]);
    expect(warnings.some((w) => w.includes('other.pkg.Imported'))).toBe(true);
  });

  it('registers same-named nested messages once each, under their own path', () => {
    const { document } = convert(`
      message Order { message Item { string sku = 1; } repeated Item items = 1; }
      message Cart { message Item { int32 quantity = 1; } repeated Item items = 1; }`);
    expect(Object.keys(document.components.schemas).sort()).toEqual(['Cart', 'Cart_Item', 'Order', 'Order_Item']);
    expect(Object.keys(document.components.schemas.Order_Item.properties)).toEqual(['sku']);
    expect(Object.keys(document.components.schemas.Cart_Item.properties)).toEqual(['quantity']);
    expect(document.components.schemas.Order.properties.items.items).toEqual({ $ref: '#/components/schemas/Order_Item' });
    expect(document.components.schemas.Cart.properties.items.items).toEqual({ $ref: '#/components/schemas/Cart_Item' });
  });

  it('does not read option allow_alias or reserved as enum values or fields', () => {
    const { document } = convert(`
      enum Status {
        option allow_alias = true;
        reserved 5, 9 to 11;
        reserved "OLD";
        UNKNOWN = 0;
        STARTED = 1;
        RUNNING = 1 [deprecated = true];
      }
      message Job {
        reserved 2, 15, 9 to 11;
        reserved "foo", "bar";
        option (my.option) = "x; y";
        string id = 1;
      }`);
    expect(document.components.schemas.Status.enum).toEqual(['UNKNOWN', 'STARTED', 'RUNNING']);
    expect(Object.keys(document.components.schemas.Job.properties)).toEqual(['id']);
  });

  it('keeps field numbers and the package', () => {
    const { document } = convert(`
      package shop.v1;
      message Product { string sku = 1; int64 price = 7; shop.v1.Product parent = 12; }`);
    expect(document[PROTO_PACKAGE_EXTENSION]).toBe('shop.v1');
    expect(document.components.schemas.Product[PROTO_FIELD_NUMBERS_EXTENSION]).toEqual({ sku: 1, price: 7, parent: 12 });
    expect(document.components.schemas.Product.properties.parent).toEqual({ $ref: '#/components/schemas/Product' });
  });

  it('names the services it drops', () => {
    const { warnings, document } = convert(`
      message Ping { string id = 1; }
      service Health { rpc Check(Ping) returns (Ping) { option (google.api.http) = { get: "/health" }; } }`);
    expect(warnings).toContain('Dropped 1 service(s): Health.');
    expect(Object.keys(document.components.schemas)).toEqual(['Ping']);
  });

  it('is not confused by braces and semicolons inside strings and comments', () => {
    const { document } = convert(`
      message Note {
        // } not the end
        string text = 1 [(doc) = "a } b; c {"];
        /* message Fake { string x = 1; } */
        string author = 2;
      }`);
    expect(Object.keys(document.components.schemas)).toEqual(['Note']);
    expect(Object.keys(document.components.schemas.Note.properties)).toEqual(['text', 'author']);
  });

  it('ends on malformed input instead of hanging', () => {
    const result = convert(`
      enum Broken { A = 0; ) ] B = 1; }
      message Open { string a = 1 [x = (y]; string b = 2;
      message Tail { string c = 1; }`);
    expect(result.success).toBe(true);
    // The statement holding the stray brackets is skipped; what was read before it is kept.
    expect(result.document.components.schemas.Broken.enum).toEqual(['A']);
    expect(Object.keys(result.document.components.schemas.Open.properties)).toContain('a');
  });
});

describe('GraphQL SDL → OpenAPI 3.1', () => {
  it('does not let a described directive, schema or extend swallow the types after it', () => {
    const { document, warnings } = convertGraphQLToOpenAPI(`
      """Marks a field as cached."""
      directive @cacheControl(maxAge: Int) on FIELD_DEFINITION | OBJECT

      """The root."""
      schema { query: Query }

      type Query { user(id: ID!): User }

      type User { id: ID! name: String }

      """A product."""
      type Product { sku: ID! }
    `);
    expect(Object.keys(document.components.schemas)).toEqual(['User', 'Product']);
    expect(document.components.schemas.Product.description).toBe('A product.');
    expect(warnings).toContain(
      'Dropped 1 directive definition(s): @cacheControl. Applied directives are kept as x-graphql-directive.',
    );
  });

  it('does not end a type at a } inside a description, or make classes out of prose', () => {
    const { document } = convertGraphQLToOpenAPI(`
      """
      The input object } for creating a user. See type Mutation and enum Role.
      """
      input CreateUser {
        "Use { braces } freely"
        name: String!
        role: Role
      }
      enum Role { ADMIN USER }
    `);
    expect(Object.keys(document.components.schemas)).toEqual(['CreateUser', 'Role']);
    expect(Object.keys(document.components.schemas.CreateUser.properties)).toEqual(['name', 'role']);
    expect(document.components.schemas.CreateUser.properties.name.description).toBe('Use { braces } freely');
  });

  it('adds the fields of extend type to the type instead of replacing it', () => {
    const { document } = convertGraphQLToOpenAPI(`
      type Account { id: ID! }
      extend type Account { email: String! }
      extend type Federated @key(fields: "id") { id: ID! }
    `);
    expect(Object.keys(document.components.schemas.Account.properties)).toEqual(['id', 'email']);
    expect(document.components.schemas.Account.required).toEqual(['id', 'email']);
    expect(Object.keys(document.components.schemas.Federated.properties)).toEqual(['id']);
  });

  it('keeps multi-line arguments as arguments, not properties', () => {
    const { document } = convertGraphQLToOpenAPI(`
      type Shop {
        products(
          "How many"
          first: Int = 10
          after: String
          filter: ProductFilter = { inStock: true }
        ): [Product!]!
        name: String
      }
      type Product { sku: ID! }
      input ProductFilter { inStock: Boolean }
    `);
    const { properties } = document.components.schemas.Shop;
    expect(Object.keys(properties)).toEqual(['products', 'name']);
    expect(properties.products['x-graphql-arguments']).toEqual([
      { name: 'first', description: 'How many', type: 'Int', defaultValue: 10 },
      { name: 'after', description: undefined, type: 'String', defaultValue: undefined },
      { name: 'filter', description: undefined, type: 'ProductFilter', defaultValue: '{inStock: true}' },
    ]);
  });

  it('reads an input field default as a default, not as part of the type', () => {
    const { document } = convertGraphQLToOpenAPI(`
      input Page { limit: Int = 10, order: Order = ASC, tags: [String!] = ["a"], cursor: String = null }
      enum Order { ASC DESC }
    `);
    const { properties } = document.components.schemas.Page;
    expect(properties.limit).toEqual({ type: 'integer', format: 'int32', default: 10 });
    expect(properties.order).toEqual({ $ref: '#/components/schemas/Order', default: 'ASC' });
    expect(properties.tags).toEqual({ type: 'array', items: { type: 'string' }, default: '["a"]' });
    expect(properties.cursor).toEqual({ type: 'string', default: null });
    expect(danglingRefs(document)).toEqual([]);
  });

  it('references a user type that shares a well-known scalar’s name', () => {
    const { document } = convertGraphQLToOpenAPI(`
      type Date { year: Int! }
      enum Currency { USD EUR }
      type URL { host: String }
      scalar JSON
      type Invoice { issued: Date! currency: Currency link: URL payload: JSON }
    `);
    const { properties } = document.components.schemas.Invoice;
    expect(properties.issued).toEqual({ $ref: '#/components/schemas/Date' });
    expect(properties.currency).toEqual({ $ref: '#/components/schemas/Currency' });
    expect(properties.link).toEqual({ $ref: '#/components/schemas/URL' });
    // Declared as a scalar: still the well-known mapping.
    expect(properties.payload).toEqual({ type: 'object', additionalProperties: true });
  });

  it('warns that the root operation types are dropped, and honours schema { … } names', () => {
    const defaults = convertGraphQLToOpenAPI(`
      type Query { a: A b: A }
      type Mutation { set: A }
      type A { id: ID }
    `);
    expect(Object.keys(defaults.document.components.schemas)).toEqual(['A']);
    expect(defaults.warnings.join('\n')).toMatch(
      /Dropped 2 root operation type\(s\): Query \(2 field\(s\)\), Mutation \(1 field\(s\)\)/,
    );

    const renamed = convertGraphQLToOpenAPI(`
      schema { query: RootQuery }
      type RootQuery { a: A }
      type Query { text: String }
      type A { id: ID }
    `);
    expect(Object.keys(renamed.document.components.schemas)).toEqual(['Query', 'A']);
  });

  it('reports a syntax error with its position instead of importing half a schema', () => {
    const result = convertGraphQLToOpenAPI('type A { id: ID }\ntype B { id ID }');
    expect(result.success).toBe(false);
    expect(result.error).toMatch(/could not be parsed: Syntax Error/);
  });

  it('parses a large schema with long top-level descriptions in linear time', () => {
    const description = `"""\n${'A long line of prose about the type.\n'.repeat(40)}"""\n`;
    const types = Array.from({ length: 1500 }, (_, i) => `${description}type T${i} { id: ID! next: T${(i + 1) % 1500} }`);
    const sdl = types.join('\n\n');
    expect(sdl.length).toBeGreaterThan(1_500_000);
    const started = Date.now();
    const result = convertGraphQLToOpenAPI(sdl);
    expect(result.success).toBe(true);
    expect(Object.keys(result.document.components.schemas)).toHaveLength(1500);
    // The regex parser took about 10 s at this size; a linear parse is well under 3 s.
    expect(Date.now() - started).toBeLessThan(3000);
  });
});

describe('Avro → OpenAPI 3.1', () => {
  it('gives nested records the inherited namespace, so same-named records do not collide', () => {
    const schemas = [
      {
        type: 'record',
        name: 'Customer',
        namespace: 'com.acme.crm',
        fields: [
          { name: 'address', type: { type: 'record', name: 'Address', fields: [{ name: 'street', type: 'string' }] } },
          { name: 'previous', type: ['null', 'Address'], default: null },
        ],
      },
      {
        type: 'record',
        name: 'Warehouse',
        namespace: 'com.acme.stock',
        fields: [
          { name: 'address', type: { type: 'record', name: 'Address', fields: [{ name: 'dock', type: 'int' }] } },
        ],
      },
    ];
    const { document } = convertAvroToOpenAPI(schemas);
    const names = Object.keys(document.components.schemas).sort();
    expect(names).toEqual([
      'com_acme_crm_Address',
      'com_acme_crm_Customer',
      'com_acme_stock_Address',
      'com_acme_stock_Warehouse',
    ]);
    expect(Object.keys(document.components.schemas.com_acme_crm_Address.properties)).toEqual(['street']);
    expect(Object.keys(document.components.schemas.com_acme_stock_Address.properties)).toEqual(['dock']);
    expect(document.components.schemas.com_acme_crm_Customer.properties.address).toEqual({
      $ref: '#/components/schemas/com_acme_crm_Address',
    });
    // A bare reference resolves in the namespace it is written in.
    expect(document.components.schemas.com_acme_crm_Customer.properties.previous.oneOf[1]).toEqual({
      $ref: '#/components/schemas/com_acme_crm_Address',
    });
    expect(document.components.schemas.com_acme_stock_Warehouse.properties.address).toEqual({
      $ref: '#/components/schemas/com_acme_stock_Address',
    });
    expect(danglingRefs(document)).toEqual([]);
  });

  it('emits field doc, default and aliases', () => {
    const { document } = convertAvroToOpenAPI({
      type: 'record',
      name: 'Pet',
      aliases: ['Animal'],
      fields: [
        { name: 'name', type: 'string', doc: 'What it answers to', aliases: ['nickname'] },
        { name: 'legs', type: 'int', default: 4 },
        { name: 'owner', type: ['null', 'string'], default: null, doc: 'May be a stray' },
      ],
    });
    const pet = document.components.schemas.Pet;
    expect(pet[AVRO_ALIASES_EXTENSION]).toEqual(['Animal']);
    expect(pet.properties.name).toEqual({
      type: 'string',
      description: 'What it answers to',
      [AVRO_ALIASES_EXTENSION]: ['nickname'],
    });
    expect(pet.properties.legs).toEqual({ type: 'integer', format: 'int32', default: 4 });
    expect(pet.properties.owner).toMatchObject({ default: null, description: 'May be a stray' });
    expect(pet.required).toEqual(['name']);
  });
});

describe('Thrift → OpenAPI 3.1', () => {
  it('reads past a field with an annotation or a default containing a comma', () => {
    const { document, warnings } = convertThriftToOpenAPI(`
      struct Config {
        1: string name (py.name = "config_name", deprecated),
        2: list<string> tags = ["a", "b", "c"],
        3: map<string, i32> limits = {"cpu": 2, "mem": 4};
        4: string url = "http://example.com/#anchor"
        5: required i64 createdAt
      }
    `);
    expect(Object.keys(document.components.schemas.Config.properties)).toEqual([
      'name',
      'tags',
      'limits',
      'url',
      'createdAt',
    ]);
    expect(document.components.schemas.Config.required).toEqual(['createdAt']);
    expect(warnings.filter((w) => w.includes('could not be read'))).toEqual([]);
  });

  it('splits a nested map at its own comma', () => {
    const { document } = convertThriftToOpenAPI(`
      struct Index {
        1: map<string, map<string, list<i32>>> byRegion
        2: map<string, set<string>> tags
      }
    `);
    const { properties } = document.components.schemas.Index;
    expect(properties.byRegion.additionalProperties).toEqual({
      type: 'object',
      additionalProperties: { type: 'array', items: { type: 'integer', format: 'int32' } },
      description: 'Map type (keys are strings in JSON)',
    });
    expect(properties.tags.additionalProperties).toEqual({
      type: 'array',
      items: { type: 'string' },
      uniqueItems: true,
    });
  });

  it('warns about a line it cannot read and goes on with the next field', () => {
    const { document, warnings } = convertThriftToOpenAPI(`
      struct Odd {
        1: string first
        2: ??? broken
        3: string last
      }
    `);
    expect(Object.keys(document.components.schemas.Odd.properties)).toEqual(['first', 'last']);
    expect(warnings.some((w) => w.includes('struct Odd') && w.includes('could not be read'))).toBe(true);
  });

  it('does not read enum annotations as values', () => {
    const { document } = convertThriftToOpenAPI(`
      enum Color { RED = 1 (label = "r"), GREEN = 2, BLUE }
    `);
    expect(document.components.schemas.Color.enum).toEqual(['RED', 'GREEN', 'BLUE']);
  });
});

describe('RAML → OpenAPI 3.1', () => {
  const raml = (types: Record<string, unknown>, extra: Record<string, unknown> = {}) =>
    convertRAMLToOpenAPI({ title: 'Shop', baseUri: 'https://api.example.com', types, ...extra });

  it('imports integer[] as an array of integers', () => {
    const { document } = raml({
      Stats: { type: 'object', properties: { counts: 'integer[]', flags: 'boolean[]', items: 'Item[]' } },
      Item: { type: 'object', properties: { id: 'string' } },
    });
    const { properties } = document.components.schemas.Stats;
    expect(properties.counts).toEqual({ type: 'array', items: { type: 'integer' } });
    expect(properties.flags).toEqual({ type: 'array', items: { type: 'boolean' } });
    expect(properties.items).toEqual({ type: 'array', items: { $ref: '#/components/schemas/Item' } });
  });

  it('imports unions and nullable types', () => {
    const { document } = raml({
      Cat: { type: 'object', properties: { name: 'string' } },
      Dog: { type: 'object', properties: { name: 'string' } },
      Owner: {
        type: 'object',
        properties: { pet: 'Cat | Dog', nickname: 'string?', pets: '(Cat | Dog)[]', id: 'string | integer' },
      },
    });
    const { properties } = document.components.schemas.Owner;
    expect(properties.pet).toEqual({
      anyOf: [{ $ref: '#/components/schemas/Cat' }, { $ref: '#/components/schemas/Dog' }],
    });
    expect(properties.nickname).toEqual({ type: ['string', 'null'] });
    expect(properties.pets).toEqual({
      type: 'array',
      items: { anyOf: [{ $ref: '#/components/schemas/Cat' }, { $ref: '#/components/schemas/Dog' }] },
    });
    expect(properties.id).toEqual({ anyOf: [{ type: 'string' }, { type: 'integer' }] });
  });

  it('honours required: false', () => {
    const { document } = raml({
      User: {
        type: 'object',
        properties: {
          id: 'string',
          email: { type: 'string', required: false },
          'phone?': 'string',
          name: { type: 'string', required: true },
        },
      },
    });
    expect(document.components.schemas.User.required).toEqual(['id', 'name']);
    expect(Object.keys(document.components.schemas.User.properties)).toEqual(['id', 'email', 'phone', 'name']);
  });

  it('warns about dropped resources even when there are types', () => {
    const { warnings } = raml(
      { User: { type: 'object', properties: { id: 'string' } } },
      { '/users': { get: {}, '/{id}': { get: {}, delete: {} } }, traits: { paged: {} } },
    );
    expect(warnings).toContain(
      'Dropped 2 resource(s) and their methods: /users, /users/{id}. Only root-level types are imported from RAML.',
    );
    expect(warnings).toContain('Dropped RAML traits: not imported.');
  });

  it('does not take a JSON Schema with a title and a string version for RAML', () => {
    const schema = { title: 'Order', version: '2', type: 'object', properties: { id: { type: 'string' } } };
    expect(isRAML(schema)).toBe(false);
    const parsed = parseOpenAPISpec(JSON.stringify(schema));
    expect(parsed.success).toBe(true);
    expect(parsed.classes!.map((c) => c.name)).toEqual(['Order']);
    expect(isRAML({ title: 'Shop', version: 'v1', '/users': {} })).toBe(true);
  });
});

describe('JSON Schema → OpenAPI 3.1', () => {
  it('points {"$ref": "#"} at the root schema', () => {
    const { document } = convertJsonSchemaToOpenAPI({
      title: 'Tree Node',
      type: 'object',
      properties: { value: { type: 'string' }, children: { type: 'array', items: { $ref: '#' } } },
    });
    expect(document.components.schemas.TreeNode.properties.children.items).toEqual({
      $ref: '#/components/schemas/TreeNode',
    });
    expect(danglingRefs(document)).toEqual([]);
  });

  it('keeps both the root and a definition that share a name', () => {
    const { document, warnings } = convertJsonSchemaToOpenAPI({
      title: 'Order',
      type: 'object',
      properties: { previous: { $ref: '#/$defs/Order' }, self: { $ref: '#' } },
      $defs: { Order: { type: 'object', properties: { legacyId: { type: 'integer' } } } },
    });
    expect(Object.keys(document.components.schemas).sort()).toEqual(['Order', 'OrderRoot']);
    expect(Object.keys(document.components.schemas.Order.properties)).toEqual(['legacyId']);
    expect(document.components.schemas.OrderRoot.properties.previous).toEqual({ $ref: '#/components/schemas/Order' });
    expect(document.components.schemas.OrderRoot.properties.self).toEqual({ $ref: '#/components/schemas/OrderRoot' });
    expect(warnings.some((w) => w.includes('"OrderRoot"'))).toBe(true);
  });

  it('names the class of a non-Latin title', () => {
    const { document } = convertJsonSchemaToOpenAPI({ title: '注文', type: 'object', properties: {} });
    expect(Object.keys(document.components.schemas)).toEqual(['注文']);
    const accented = convertJsonSchemaToOpenAPI({ title: 'commande récente', type: 'object' });
    expect(Object.keys(accented.document.components.schemas)).toEqual(['CommandeRécente']);
    const symbols = convertJsonSchemaToOpenAPI({ title: '***', type: 'object' }, 'order-line.json');
    expect(Object.keys(symbols.document.components.schemas)).toEqual(['OrderLine']);
  });

  it('hoists nested definitions and anything else a $ref points into', () => {
    const { document } = convertJsonSchemaToOpenAPI({
      title: 'Invoice',
      type: 'object',
      properties: {
        billing: { $ref: '#/definitions/Party/definitions/Address' },
        shipping: { $ref: '#/properties/billing' },
        total: { $ref: '#/definitions/Money' },
        definitions: { type: 'string', description: 'a property that happens to be called definitions' },
      },
      definitions: {
        Party: {
          type: 'object',
          properties: { address: { $ref: '#/definitions/Party/definitions/Address' } },
          definitions: { Address: { type: 'object', properties: { street: { type: 'string' } } } },
        },
        Money: { type: 'object', $defs: { Unused: { type: 'string' } }, properties: { amount: { type: 'number' } } },
      },
    });
    const schemas = document.components.schemas;
    expect(Object.keys(schemas).sort()).toEqual(['Address', 'Billing', 'Invoice', 'Money', 'Party', 'Unused']);
    expect(schemas.Invoice.properties.billing).toEqual({ $ref: '#/components/schemas/Address' });
    expect(schemas.Invoice.properties.shipping).toEqual({ $ref: '#/components/schemas/Billing' });
    expect(schemas.Party.properties.address).toEqual({ $ref: '#/components/schemas/Address' });
    expect(schemas.Party.definitions).toBeUndefined();
    expect(schemas.Money.$defs).toBeUndefined();
    expect(schemas.Invoice.properties.definitions.type).toBe('string');
    expect(danglingRefs(document)).toEqual([]);
  });

  it('warns about a local reference that points at nothing', () => {
    const { warnings } = convertJsonSchemaToOpenAPI({
      title: 'A',
      type: 'object',
      properties: { b: { $ref: '#/$defs/Missing/properties/x' } },
    });
    expect(warnings.some((w) => w.includes('#/$defs/Missing/properties/x'))).toBe(true);
  });
});

describe('OpenAPI 3.0 → 3.1', () => {
  it('adds null to the enum of a nullable schema', () => {
    const result = convertOpenAPI30ToOpenAPI31({
      openapi: '3.0.3',
      info: { title: 'T', version: '1' },
      paths: {},
      components: {
        schemas: {
          Status: { type: 'string', nullable: true, enum: ['a', 'b'] },
          Untyped: { nullable: true, enum: [1, 2] },
          Already: { type: 'string', nullable: true, enum: ['a', null] },
          Plain: { type: 'string', enum: ['a'] },
        },
      },
    });
    const schemas = result.document.components.schemas;
    expect(schemas.Status).toEqual({ type: ['string', 'null'], enum: ['a', 'b', null] });
    expect(schemas.Untyped.enum).toEqual([1, 2, null]);
    expect(schemas.Already.enum).toEqual(['a', null]);
    expect(schemas.Plain).toEqual({ type: 'string', enum: ['a'] });
  });
});

describe('conversion warnings reach the import in full', () => {
  it('lists every conversion note after the summary line', () => {
    expect(conversionGlobalWarnings('RAML', [])).toEqual(['Successfully converted from RAML to OpenAPI 3.1.x']);
    expect(conversionGlobalWarnings('RAML', ['a', 'b'])).toEqual([
      'Converted from RAML to OpenAPI 3.1.x with 2 conversion notes',
      'a',
      'b',
    ]);
  });

  it('carries what a converter dropped into the parse result', () => {
    const result = parseOpenAPISpec(`
      type Query { a: A }
      directive @auth on OBJECT
      type A { id: ID }
    `);
    expect(result.success).toBe(true);
    expect(result.warnings.some((w) => w.startsWith('Dropped 1 root operation type(s): Query'))).toBe(true);
    expect(result.warnings.some((w) => w.startsWith('Dropped 1 directive definition(s): @auth'))).toBe(true);
  });
});
