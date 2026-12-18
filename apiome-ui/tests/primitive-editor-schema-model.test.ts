/**
 * The primitive editor's form ⇄ schema model (RCU-70, #7874).
 *
 * The reported defect: Edit a type whose schema has something the form does not model, change only
 * the description, press Update — and the stored schema becomes the form's reconstruction. These
 * pin the two rules that replace the rebuild: the stored schema is the base, and a schema the form
 * cannot represent is reported as such.
 */

import {
  INITIAL_PRIMITIVE_FORM_DATA,
  buildSchemaFromForm,
  categoryOfSchema,
  formBlockingKeys,
  formDataFromSchema,
  jsonEqual,
  parseSchemaJson,
  type SchemaObject,
} from '../src/app/ade/dashboard/primitives/primitiveEditorSchemaModel';

const RECORD = { name: 'Thing', description: '', category: 'object', tags: '' };

/** Read a schema into the form and write it straight back, as an untouched Update does. */
function roundTrip(schema: SchemaObject, category: string): SchemaObject {
  const form = formDataFromSchema(schema, { ...RECORD, category });
  return buildSchemaFromForm(form, schema, { writeDescription: false, isNew: false });
}

describe('buildSchemaFromForm keeps what the form has no field for', () => {
  it('keeps properties and required on an object type', () => {
    const stored = {
      type: 'object',
      properties: { id: { type: 'string' }, at: { type: 'string', format: 'date-time' } },
      required: ['id'],
    };
    expect(roundTrip(stored, 'object')).toEqual(stored);
  });

  it.each([
    ['oneOf', { type: 'string', oneOf: [{ const: 'a' }, { const: 'b' }] }, 'string'],
    ['anyOf', { type: 'string', anyOf: [{ format: 'email' }, { format: 'uri' }] }, 'string'],
    ['allOf', { type: 'object', allOf: [{ $ref: '#/$defs/base' }] }, 'object'],
    ['const', { type: 'string', const: 'fixed' }, 'string'],
    ['title', { type: 'string', title: 'A title' }, 'string'],
    ['x-*', { type: 'integer', 'x-unit': 'ms', minimum: 0 }, 'integer'],
    ['$ref beside a type', { type: 'object', $ref: '#/$defs/other' }, 'object'],
  ])('keeps %s', (_label, stored, category) => {
    expect(roundTrip(stored as SchemaObject, category)).toEqual(stored);
  });

  it('changes only the description when only the description was edited', () => {
    const stored = {
      type: 'object',
      description: 'Old',
      title: 'Order',
      properties: { id: { type: 'string' } },
      required: ['id'],
      'x-owner': 'billing',
    };
    const form = { ...formDataFromSchema(stored, { ...RECORD, description: 'Old' }), description: 'New' };
    const built = buildSchemaFromForm(form, stored, { writeDescription: true, isNew: false });
    expect(built).toEqual({ ...stored, description: 'New' });
  });

  it('leaves the schema description alone while the description field is untouched', () => {
    // The record's description and the schema's are stored separately and may differ.
    const stored = { type: 'string', description: 'Schema text' };
    const form = formDataFromSchema(stored, { ...RECORD, category: 'string', description: 'Record text' });
    const built = buildSchemaFromForm(form, stored, { writeDescription: false, isNew: false });
    expect(built.description).toBe('Schema text');
  });

  it('replaces the keys the form owns', () => {
    const stored = { type: 'string', minLength: 1, maxLength: 5, title: 'Code' };
    const form = { ...formDataFromSchema(stored, { ...RECORD, category: 'string' }), maxLength: '9', minLength: '' };
    const built = buildSchemaFromForm(form, stored, { writeDescription: false, isNew: false });
    expect(built).toEqual({ type: 'string', maxLength: 9, title: 'Code' });
  });

  it('keeps an explicit additionalProperties: true and uniqueItems: false', () => {
    expect(roundTrip({ type: 'object', additionalProperties: true }, 'object')).toEqual({
      type: 'object',
      additionalProperties: true,
    });
    const array = { type: 'array', items: { type: 'string' }, uniqueItems: false };
    expect(roundTrip(array, 'array')).toEqual(array);
  });

  it('starts a new object type with empty properties, and never adds them to a stored one', () => {
    const form = { ...INITIAL_PRIMITIVE_FORM_DATA, category: 'object' };
    expect(buildSchemaFromForm(form, {}, { writeDescription: true, isNew: true })).toEqual({
      type: 'object',
      properties: {},
    });
    expect(buildSchemaFromForm(form, { type: 'object' }, { writeDescription: false, isNew: false })).toEqual({
      type: 'object',
    });
  });
});

describe('formBlockingKeys names what the form cannot represent', () => {
  it.each([
    ['a plain string', { type: 'string', format: 'email', minLength: 3, description: 'x' }, 'string'],
    ['a nullable number', { type: ['number', 'null'], minimum: 0, exclusiveMaximum: 10 }, 'number'],
    ['an integer enum', { type: 'integer', enum: [1, 2, 3], default: 1 }, 'integer'],
    ['an array of a bare type', { type: 'array', items: { type: 'integer' }, minItems: 1 }, 'array'],
    ['an object with empty properties', { type: 'object', properties: {}, additionalProperties: false }, 'object'],
    ['examples and a default', { type: 'string', default: 'a', examples: ['a', 'b'] }, 'string'],
  ])('reports nothing for %s', (_label, schema, category) => {
    expect(formBlockingKeys(schema as SchemaObject, category)).toEqual([]);
  });

  it.each([
    ['properties and required', { type: 'object', properties: { a: {} }, required: ['a'] }, 'object', ['properties', 'required']],
    ['oneOf', { type: 'string', oneOf: [{ const: 'a' }] }, 'string', ['oneOf']],
    ['$ref with no type', { $ref: '#/$defs/x' }, 'object', ['$ref', 'type']],
    ['title and x-*', { type: 'string', title: 'T', 'x-a': 1 }, 'string', ['title', 'x-a']],
    ['items that are a $ref', { type: 'array', items: { $ref: '#/$defs/x' } }, 'array', ['items']],
    ['items with more than a type', { type: 'array', items: { type: 'string', format: 'uuid' } }, 'array', ['items']],
    ['an array with no items', { type: 'array' }, 'array', ['items']],
    ['a non-string enum on a boolean', { type: 'boolean', enum: [true] }, 'boolean', ['enum']],
    ['a numeric enum on a string', { type: 'string', enum: [1, 2] }, 'string', ['enum']],
    ['minimum beside exclusiveMinimum', { type: 'number', minimum: 1, exclusiveMinimum: 0 }, 'number', ['minimum', 'exclusiveMinimum']],
    ['a type that is not the category', { type: 'string' }, 'integer', ['type']],
    ['a three-way type', { type: ['string', 'number', 'null'] }, 'string', ['type']],
    ['a schema-valued additionalProperties', { type: 'object', additionalProperties: { type: 'string' } }, 'object', ['additionalProperties']],
    ['a constraint of another kind', { type: 'number', minLength: 2 }, 'number', ['minLength']],
  ])('reports %s', (_label, schema, category, expected) => {
    expect(formBlockingKeys(schema as SchemaObject, category)).toEqual(expected);
  });

  it('agrees with the round trip: a schema with no blocking keys survives an untouched save', () => {
    const schemas: Array<[SchemaObject, string]> = [
      [{ type: 'string', pattern: '^a', maxLength: 4 }, 'string'],
      [{ type: ['integer', 'null'], multipleOf: 5, enum: [5, 10] }, 'integer'],
      [{ type: 'object', minProperties: 1, maxProperties: 3 }, 'object'],
      [{ type: 'array', items: { type: 'boolean' }, uniqueItems: true, maxItems: 2 }, 'array'],
    ];
    for (const [schema, category] of schemas) {
      expect(formBlockingKeys(schema, category)).toEqual([]);
      expect(roundTrip(schema, category)).toEqual(schema);
    }
  });
});

describe('helpers', () => {
  it('jsonEqual ignores key order and respects array order', () => {
    expect(jsonEqual({ a: 1, b: [1, { c: 2 }] }, { b: [1, { c: 2 }], a: 1 })).toBe(true);
    expect(jsonEqual([1, 2], [2, 1])).toBe(false);
    expect(jsonEqual({ a: 1 }, { a: 1, b: undefined })).toBe(false);
    expect(jsonEqual(null, {})).toBe(false);
  });

  it('categoryOfSchema reads a single or nullable type', () => {
    expect(categoryOfSchema({ type: 'integer' })).toBe('integer');
    expect(categoryOfSchema({ type: ['array', 'null'] })).toBe('array');
    expect(categoryOfSchema({ type: ['string', 'number'] })).toBeNull();
    expect(categoryOfSchema({ type: 'null' })).toBeNull();
    expect(categoryOfSchema({ $ref: '#/x' })).toBeNull();
  });

  it('parseSchemaJson accepts only a JSON object', () => {
    expect(parseSchemaJson('{"type":"string"}')).toEqual({ type: 'string' });
    expect(parseSchemaJson('[1]')).toBeNull();
    expect(parseSchemaJson('"x"')).toBeNull();
    expect(parseSchemaJson('{ nope')).toBeNull();
  });
});
