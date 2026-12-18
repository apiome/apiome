/**
 * The primitive editor's form ⇄ JSON Schema model (RCU-70, #7874).
 *
 * The editor's form models a fixed subset of JSON Schema. It used to rebuild the whole schema from
 * that subset on every save, so opening a type, changing its description and pressing Update
 * dropped whatever the form had no field for: `properties`, `required`, `oneOf`, `$ref`, `title`,
 * `x-*`, a non-trivial `items`.
 *
 * Two rules replace that:
 *
 * 1. **The stored schema is the base.** {@link buildSchemaFromForm} writes only the keys the form
 *    owns ({@link FORM_OWNED_SCHEMA_KEYS}) and carries every other key over untouched.
 * 2. **A schema the form cannot show is not edited through it.** {@link formBlockingKeys} names the
 *    keys that would not survive a round trip; when there are any, the editor opens in Advanced
 *    JSON and the form's schema fields are read-only.
 *
 * Everything here is pure, so the rules are tested without rendering the dialog.
 */

/** The editor form's state: the record's own fields plus the schema subset the form models. */
export interface PrimitiveFormData {
  // Basic
  name: string;
  description: string;
  category: string;
  tags: string;

  // String constraints
  format: string;
  pattern: string;
  minLength: string;
  maxLength: string;

  // Number constraints
  minimum: string;
  maximum: string;
  exclusiveMinimum: boolean;
  exclusiveMaximum: boolean;
  multipleOf: string;

  // Array constraints
  minItems: string;
  maxItems: string;
  uniqueItems: boolean;
  arrayItemType: string;

  // Object constraints
  minProperties: string;
  maxProperties: string;
  additionalProperties: boolean;

  // Common
  enum: string[];
  defaultValue: string;
  nullable: boolean;

  // Examples
  examples: string[];
}

/** The kinds a primitive can be; also the `type` values the form can write. */
export const PRIMITIVE_CATEGORIES = ['string', 'number', 'integer', 'boolean', 'array', 'object'];

/** The form's state for a new, empty primitive. */
export const INITIAL_PRIMITIVE_FORM_DATA: PrimitiveFormData = {
  name: '',
  description: '',
  category: 'string',
  tags: '',
  format: '',
  pattern: '',
  minLength: '',
  maxLength: '',
  minimum: '',
  maximum: '',
  exclusiveMinimum: false,
  exclusiveMaximum: false,
  multipleOf: '',
  minItems: '',
  maxItems: '',
  uniqueItems: false,
  arrayItemType: 'string',
  minProperties: '',
  maxProperties: '',
  additionalProperties: true,
  enum: [],
  defaultValue: '',
  nullable: false,
  examples: [],
};

/**
 * The schema keys the form has a field for. {@link buildSchemaFromForm} replaces exactly these and
 * leaves every other key of the base schema as it was.
 */
export const FORM_OWNED_SCHEMA_KEYS: ReadonlySet<string> = new Set([
  'type',
  'description',
  'format',
  'pattern',
  'minLength',
  'maxLength',
  'minimum',
  'maximum',
  'exclusiveMinimum',
  'exclusiveMaximum',
  'multipleOf',
  'items',
  'minItems',
  'maxItems',
  'uniqueItems',
  'minProperties',
  'maxProperties',
  'additionalProperties',
  'enum',
  'default',
  'examples',
]);

/** A JSON Schema as the registry stores it. */
export type SchemaObject = Record<string, unknown>;

/** The record fields the form shows beside the schema. */
export interface PrimitiveRecordFields {
  name: string;
  description: string;
  category: string;
  tags: string;
}

/**
 * Whether a value is a plain JSON object (not an array, not `null`).
 *
 * @param value Any parsed JSON value.
 * @returns True for `{…}`.
 */
export function isSchemaObject(value: unknown): value is SchemaObject {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/**
 * Structural equality of two parsed JSON values. Object key order is ignored; array order is not.
 *
 * @param a One value.
 * @param b The other.
 * @returns True when they hold the same JSON.
 */
export function jsonEqual(a: unknown, b: unknown): boolean {
  if (Object.is(a, b)) return true;
  if (Array.isArray(a) || Array.isArray(b)) {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
    return a.every((item, index) => jsonEqual(item, b[index]));
  }
  if (!isSchemaObject(a) || !isSchemaObject(b)) return false;
  const aKeys = Object.keys(a);
  if (aKeys.length !== Object.keys(b).length) return false;
  return aKeys.every((key) => Object.prototype.hasOwnProperty.call(b, key) && jsonEqual(a[key], b[key]));
}

/** `String(value)` for a present value, `''` for an absent one. */
const text = (value: unknown): string => (value !== undefined ? String(value) : '');

/**
 * Read a stored schema into the form's fields.
 *
 * The read is deliberately forgiving: a value the form cannot hold becomes the field's empty state.
 * That is safe only because {@link formBlockingKeys} then reports the key, which locks the form.
 *
 * @param schema The stored schema.
 * @param record The record's own fields (name, description, category, tags), copied through.
 * @returns The form state.
 */
export function formDataFromSchema(schema: SchemaObject, record: PrimitiveRecordFields): PrimitiveFormData {
  const items = isSchemaObject(schema.items) ? schema.items : undefined;
  return {
    name: record.name,
    description: record.description,
    category: record.category,
    tags: record.tags,
    format: typeof schema.format === 'string' ? schema.format : '',
    pattern: typeof schema.pattern === 'string' ? schema.pattern : '',
    minLength: text(schema.minLength),
    maxLength: text(schema.maxLength),
    minimum: schema.minimum !== undefined ? String(schema.minimum) : text(schema.exclusiveMinimum),
    maximum: schema.maximum !== undefined ? String(schema.maximum) : text(schema.exclusiveMaximum),
    exclusiveMinimum: schema.exclusiveMinimum !== undefined,
    exclusiveMaximum: schema.exclusiveMaximum !== undefined,
    multipleOf: text(schema.multipleOf),
    minItems: text(schema.minItems),
    maxItems: text(schema.maxItems),
    uniqueItems: Boolean(schema.uniqueItems),
    arrayItemType: typeof items?.type === 'string' ? items.type : 'string',
    minProperties: text(schema.minProperties),
    maxProperties: text(schema.maxProperties),
    additionalProperties: schema.additionalProperties !== false,
    enum: Array.isArray(schema.enum) ? schema.enum.map(String) : [],
    defaultValue: schema.default !== undefined ? JSON.stringify(schema.default) : '',
    nullable: Array.isArray(schema.type) && schema.type.includes('null'),
    examples: Array.isArray(schema.examples) ? schema.examples.map((example) => JSON.stringify(example)) : [],
  };
}

/** Options for {@link buildSchemaFromForm}. */
export interface BuildSchemaOptions {
  /**
   * Whether the form's description replaces the schema's. False keeps the base schema's own
   * `description`, which is what an untouched description field must do: the record's description
   * and the schema's are stored separately and may differ.
   */
  writeDescription: boolean;
  /** True for a primitive being created: an object type then starts with `properties: {}`. */
  isNew: boolean;
}

/** `JSON.parse`, falling back to the raw text when it is not JSON. */
const parseLoose = (value: string): unknown => {
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
};

/**
 * Build the schema to save from the form, on top of the stored one.
 *
 * Keys the form owns come from the form. Every other key of `base` is carried over as it is, so a
 * save never removes what the form has no field for.
 *
 * @param form The form state.
 * @param base The stored schema (or `{}` for a new primitive).
 * @param options See {@link BuildSchemaOptions}.
 * @returns The schema to save.
 */
export function buildSchemaFromForm(
  form: PrimitiveFormData,
  base: SchemaObject,
  options: BuildSchemaOptions
): SchemaObject {
  const schema: SchemaObject = {
    type: form.nullable ? [form.category, 'null'] : form.category,
  };

  if (options.writeDescription) {
    if (form.description) schema.description = form.description;
  } else if (base.description !== undefined) {
    schema.description = base.description;
  }

  if (form.category === 'string') {
    if (form.format) schema.format = form.format;
    if (form.pattern) schema.pattern = form.pattern;
    if (form.minLength) schema.minLength = parseInt(form.minLength, 10);
    if (form.maxLength) schema.maxLength = parseInt(form.maxLength, 10);
  }

  if (form.category === 'number' || form.category === 'integer') {
    if (form.minimum) {
      schema[form.exclusiveMinimum ? 'exclusiveMinimum' : 'minimum'] = parseFloat(form.minimum);
    }
    if (form.maximum) {
      schema[form.exclusiveMaximum ? 'exclusiveMaximum' : 'maximum'] = parseFloat(form.maximum);
    }
    if (form.multipleOf) schema.multipleOf = parseFloat(form.multipleOf);
  }

  if (form.category === 'array') {
    schema.items = { type: form.arrayItemType };
    if (form.minItems) schema.minItems = parseInt(form.minItems, 10);
    if (form.maxItems) schema.maxItems = parseInt(form.maxItems, 10);
    // An explicit `false` in the stored schema is kept rather than dropped.
    if (form.uniqueItems) schema.uniqueItems = true;
    else if (base.uniqueItems === false) schema.uniqueItems = false;
  }

  if (form.category === 'object') {
    if (form.minProperties) schema.minProperties = parseInt(form.minProperties, 10);
    if (form.maxProperties) schema.maxProperties = parseInt(form.maxProperties, 10);
    // An explicit `true` in the stored schema is kept rather than dropped.
    if (!form.additionalProperties) schema.additionalProperties = false;
    else if (base.additionalProperties === true) schema.additionalProperties = true;
  }

  if (form.enum.length > 0) {
    schema.enum =
      form.category === 'integer'
        ? form.enum.map((value) => parseInt(value, 10))
        : form.category === 'number'
          ? form.enum.map((value) => parseFloat(value))
          : form.enum;
  }

  if (form.defaultValue) schema.default = parseLoose(form.defaultValue);
  if (form.examples.length > 0) schema.examples = form.examples.map(parseLoose);

  // Everything the form has no field for is the stored schema's, untouched.
  for (const [key, value] of Object.entries(base)) {
    if (!FORM_OWNED_SCHEMA_KEYS.has(key)) schema[key] = value;
  }
  if (options.isNew && form.category === 'object' && schema.properties === undefined) {
    schema.properties = {};
  }

  return schema;
}

/**
 * The category a schema's `type` names, when it names exactly one the form knows.
 *
 * @param schema A schema.
 * @returns `string`, `number`, … for `type: "string"` or `type: ["string", "null"]`; otherwise null.
 */
export function categoryOfSchema(schema: SchemaObject): string | null {
  const type = schema.type;
  if (typeof type === 'string') return PRIMITIVE_CATEGORIES.includes(type) ? type : null;
  if (Array.isArray(type) && type.length === 2 && type[1] === 'null' && typeof type[0] === 'string') {
    return PRIMITIVE_CATEGORIES.includes(type[0]) ? type[0] : null;
  }
  return null;
}

/**
 * The keys of a schema that the form cannot represent, in the schema's own order.
 *
 * A key is blocking when the form has no field for it (`properties`, `required`, `oneOf`, `$ref`,
 * `title`, `x-*`, …), or when it has one but reading the value into the form and writing it back
 * gives a different value (`items: {$ref: …}`, a numeric enum on a string type, `minimum` beside
 * `exclusiveMinimum`, a `type` that is not the primitive's category, …). An empty `properties`
 * object is not blocking: it carries nothing and is carried over as it is.
 *
 * @param schema The stored schema.
 * @param category The primitive's category.
 * @returns The blocking keys; empty when the form can edit the schema without loss.
 */
export function formBlockingKeys(schema: SchemaObject, category: string): string[] {
  const form = formDataFromSchema(schema, { name: '', description: '', category, tags: '' });
  const rebuilt = buildSchemaFromForm(form, schema, { writeDescription: false, isNew: false });
  const blocking: string[] = [];

  for (const [key, value] of Object.entries(schema)) {
    if (!FORM_OWNED_SCHEMA_KEYS.has(key)) {
      const emptyProperties = key === 'properties' && isSchemaObject(value) && Object.keys(value).length === 0;
      if (!emptyProperties) blocking.push(key);
    } else if (key === 'description') {
      if (typeof value !== 'string') blocking.push(key);
    } else if (!jsonEqual(rebuilt[key], value)) {
      blocking.push(key);
    }
  }
  // A key the form would add that the stored schema does not have (`type`, an array's `items`).
  for (const key of Object.keys(rebuilt)) {
    if (!Object.prototype.hasOwnProperty.call(schema, key)) blocking.push(key);
  }

  return blocking;
}

/**
 * Parse the Advanced tab's text into a schema object.
 *
 * @param json The editor's text.
 * @returns The schema, or null when the text is not a JSON object.
 */
export function parseSchemaJson(json: string): SchemaObject | null {
  try {
    const parsed: unknown = JSON.parse(json);
    return isSchemaObject(parsed) ? parsed : null;
  } catch {
    return null;
  }
}
