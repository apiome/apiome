/**
 * Apache Avro (.avsc / JSON schema) to OpenAPI 3.1.x Converter (for Import) — #239
 *
 * Converts Avro schema JSON to an OpenAPI 3.1–shaped document so the existing
 * import pipeline (components.schemas, $ref) can be reused.
 *
 * - record → object schema with properties
 * - enum → string schema with enum array
 * - array → array of item type
 * - map → object with additionalProperties
 * - union → oneOf (or nullable when union includes "null")
 * - fixed → string format byte
 * - logical types (#2776) → the OpenAPI type and format they stand for, tagged `x-avro-logical-type`
 *   (`decimal` keeps `x-avro-precision` / `x-avro-scale`); an unknown logical type keeps its base type
 */

/** The extension naming the Avro logical type a schema came from (#2776). */
export const AVRO_LOGICAL_TYPE_EXTENSION = 'x-avro-logical-type';

/**
 * What each Avro logical type stands for in OpenAPI (#2776). The underlying Avro type (`int`, `long`,
 * `bytes`, `fixed`, `string`) is how it is encoded; the class models what it means.
 */
const AVRO_LOGICAL_TYPES: Record<string, Record<string, unknown>> = {
  date: { type: 'string', format: 'date' },
  'time-millis': { type: 'string', format: 'time' },
  'time-micros': { type: 'string', format: 'time' },
  'timestamp-millis': { type: 'string', format: 'date-time' },
  'timestamp-micros': { type: 'string', format: 'date-time' },
  'timestamp-nanos': { type: 'string', format: 'date-time' },
  'local-timestamp-millis': { type: 'string', format: 'date-time' },
  'local-timestamp-micros': { type: 'string', format: 'date-time' },
  'local-timestamp-nanos': { type: 'string', format: 'date-time' },
  uuid: { type: 'string', format: 'uuid' },
  duration: { type: 'string', format: 'duration' },
  decimal: { type: 'number' },
};

/**
 * The OpenAPI schema for an Avro schema that carries a `logicalType`, or `null` when it carries none.
 *
 * @param schema - An Avro type object (`{ "type": "long", "logicalType": "timestamp-millis" }`).
 * @param base - The schema its underlying type maps to, used for an unknown logical type.
 * @returns The mapped schema, tagged {@link AVRO_LOGICAL_TYPE_EXTENSION}.
 */
function logicalTypeSchema(
  schema: { [k: string]: unknown },
  base: () => Record<string, unknown>
): Record<string, unknown> | null {
  const logical = schema.logicalType;
  if (typeof logical !== 'string' || !logical) return null;
  const mapped = AVRO_LOGICAL_TYPES[logical];
  const result: Record<string, unknown> = mapped ? { ...mapped } : { ...base() };
  result[AVRO_LOGICAL_TYPE_EXTENSION] = logical;
  if (logical === 'decimal') {
    if (typeof schema.precision === 'number') result['x-avro-precision'] = schema.precision;
    if (typeof schema.scale === 'number') result['x-avro-scale'] = schema.scale;
  }
  if (schema.doc) result.description = schema.doc;
  return result;
}

export interface AvroConversionResult {
  success: boolean;
  document: any;
  error?: string;
  warnings: string[];
}

type AvroSchema =
  | string
  | { type: string; [k: string]: any }
  | AvroSchema[];

/**
 * Detect if the content looks like an Apache Avro schema (JSON with type/record or type/enum).
 */
export function isAvro(content: string): boolean {
  if (!content || typeof content !== 'string') return false;
  const trimmed = content.trim();
  if (!trimmed.startsWith('{') && !trimmed.startsWith('[')) return false;
  try {
    const data = JSON.parse(trimmed);
    return isAvroSchemaObject(data);
  } catch {
    return false;
  }
}

/**
 * Check if a parsed value is an Avro schema (record, enum, or array of same).
 */
export function isAvroSchemaObject(doc: any): boolean {
  if (!doc || typeof doc !== 'object') return false;
  if (Array.isArray(doc)) {
    return doc.length > 0 && doc.every((item) => isAvroSchemaObject(item) || isAvroRecordOrEnum(item));
  }
  return isAvroRecordOrEnum(doc);
}

function isAvroRecordOrEnum(obj: any): boolean {
  if (!obj || typeof obj !== 'object') return false;
  const t = obj.type;
  if (t === 'record' && Array.isArray(obj.fields)) return true;
  if (t === 'enum' && Array.isArray(obj.symbols)) return true;
  return false;
}

/** The property and schema extension carrying an Avro field's or named type's `aliases`. */
export const AVRO_ALIASES_EXTENSION = 'x-avro-aliases';

/**
 * The full name and namespace of a named Avro type (record, enum, fixed), by the specification's
 * rules: a `name` with dots is already a full name; otherwise the type's own `namespace` applies;
 * otherwise the namespace of the enclosing named type is inherited.
 *
 * @param schema - The named type's schema.
 * @param enclosingNamespace - The namespace of the nearest enclosing named type, if any.
 * @returns `full`: the full name; `namespace`: the namespace types nested in it inherit.
 */
function fullNameOf(
  schema: { [k: string]: unknown },
  enclosingNamespace?: string
): { full: string; namespace?: string } {
  const name = typeof schema.name === 'string' ? schema.name : '';
  const lastDot = name.lastIndexOf('.');
  if (lastDot > 0) return { full: name, namespace: name.slice(0, lastDot) };
  const namespace =
    typeof schema.namespace === 'string' ? schema.namespace || undefined : enclosingNamespace;
  return { full: namespace ? `${namespace}.${name}` : name, namespace };
}

/**
 * Collect all named types (record, enum, fixed) from an Avro schema tree, under their full names.
 *
 * @param schema - The schema (or union, or type reference) to walk.
 * @param into - Full name → the type's kind, schema and namespace; the first definition wins.
 * @param namespace - The namespace of the nearest enclosing named type.
 * @param warnings - Collects a warning when one full name is defined twice.
 */
function collectNamedTypes(
  schema: AvroSchema,
  into: Map<string, NamedAvroType>,
  namespace: string | undefined,
  warnings: string[]
): void {
  if (typeof schema === 'string') return; // reference
  if (Array.isArray(schema)) {
    schema.forEach((s) => collectNamedTypes(s, into, namespace, warnings));
    return;
  }
  if (!schema || typeof schema !== 'object') return;
  const t = schema.type;
  if ((t === 'record' || t === 'error' || t === 'enum' || t === 'fixed') && typeof schema.name === 'string' && schema.name) {
    const { full, namespace: ownNamespace } = fullNameOf(schema, namespace);
    const kind = t === 'error' ? 'record' : t;
    if (into.has(full)) {
      if (into.get(full)!.schema !== schema) {
        warnings.push(`Avro type ${full} is defined more than once; the first definition was kept.`);
      }
      return;
    }
    into.set(full, { type: kind, schema, namespace: ownNamespace });
    if (kind === 'record') {
      (Array.isArray(schema.fields) ? schema.fields : []).forEach((f: any) => {
        if (f && f.type) collectNamedTypes(f.type, into, ownNamespace, warnings);
      });
    }
  } else if (t === 'array' && schema.items) {
    collectNamedTypes(schema.items, into, namespace, warnings);
  } else if (t === 'map' && schema.values) {
    collectNamedTypes(schema.values, into, namespace, warnings);
  } else if (t && typeof t === 'object') {
    // `{ "type": { "type": "record", … } }`: a schema wrapped in a type attribute.
    collectNamedTypes(t as AvroSchema, into, namespace, warnings);
  }
}

/** A named type found in the schema tree. */
interface NamedAvroType {
  type: string;
  schema: any;
  /** The namespace types nested in it (and its type references) resolve against. */
  namespace?: string;
}

/**
 * Resolves a type reference to a `$ref`, or `''` when no named type matches.
 *
 * @param name - The reference as written (`Address`, `com.acme.Address`).
 * @param namespace - The namespace the reference is written in.
 */
type AvroRefResolver = (name: string, namespace: string | undefined) => string;

const AVRO_PRIMITIVES: Record<string, any> = {
  null: { type: 'null' },
  boolean: { type: 'boolean' },
  int: { type: 'integer', format: 'int32' },
  long: { type: 'integer', format: 'int64' },
  float: { type: 'number', format: 'float' },
  double: { type: 'number', format: 'double' },
  bytes: { type: 'string', format: 'byte' },
  string: { type: 'string' },
};

/**
 * Convert an Avro type (a reference, a union or a schema object) to an OpenAPI schema.
 *
 * @param schema - The Avro type.
 * @param named - The named types of the document, by full name.
 * @param warnings - Collects conversion warnings.
 * @param schemaNameToRef - Resolves a type reference to a `$ref`.
 * @param namespace - The namespace of the nearest enclosing named type.
 * @returns The OpenAPI schema.
 */
function avroTypeToOpenAPI(
  schema: AvroSchema,
  named: Map<string, NamedAvroType>,
  warnings: string[],
  schemaNameToRef: AvroRefResolver,
  namespace?: string
): any {
  if (typeof schema === 'string') {
    const prim = AVRO_PRIMITIVES[schema];
    if (prim) return { ...prim };
    const ref = schemaNameToRef(schema, namespace);
    if (ref) return { $ref: ref };
    warnings.push(`Unknown Avro type reference: ${schema}`);
    return { type: 'string' };
  }
  if (Array.isArray(schema)) {
    const nonNull = schema.filter((s) => s !== 'null' && (typeof s !== 'string' || s !== 'null'));
    const hasNull = schema.some((s) => s === 'null');
    if (nonNull.length === 0) return { type: 'string', description: 'null' };
    if (nonNull.length === 1) {
      const inner = avroTypeToOpenAPI(nonNull[0], named, warnings, schemaNameToRef, namespace);
      return hasNull ? { oneOf: [{ type: 'null' }, inner] } : inner;
    }
    const oneOf = schema.map((s) =>
      s === 'null' ? { type: 'null' } : avroTypeToOpenAPI(s, named, warnings, schemaNameToRef, namespace)
    );
    return { oneOf };
  }
  if (!schema || typeof schema !== 'object') return { type: 'string' };

  const t = schema.type;
  const logical = logicalTypeSchema(schema, () => avroTypeToOpenAPI(t, named, warnings, schemaNameToRef, namespace));
  if (logical) return logical;
  switch (t) {
    case 'null':
      return { type: 'null' };
    case 'boolean':
      return { type: 'boolean' };
    case 'int':
      return { type: 'integer', format: 'int32' };
    case 'long':
      return { type: 'integer', format: 'int64' };
    case 'float':
      return { type: 'number', format: 'float' };
    case 'double':
      return { type: 'number', format: 'double' };
    case 'bytes':
      return { type: 'string', format: 'byte' };
    case 'string':
      return { type: 'string' };
    case 'record':
    case 'error': {
      const { full, namespace: ownNamespace } = fullNameOf(schema, namespace);
      if (schema.name && named.has(full)) {
        const ref = schemaNameToRef(full, undefined);
        if (ref) return { $ref: ref };
      }
      return recordToSchema(schema, named, warnings, schemaNameToRef, ownNamespace);
    }
    case 'enum': {
      const { full } = fullNameOf(schema, namespace);
      if (schema.name && named.has(full)) {
        const ref = schemaNameToRef(full, undefined);
        if (ref) return { $ref: ref };
      }
      return enumToSchema(schema);
    }
    case 'array':
      return {
        type: 'array',
        items: avroTypeToOpenAPI(schema.items, named, warnings, schemaNameToRef, namespace),
      };
    case 'map':
      return {
        type: 'object',
        additionalProperties: avroTypeToOpenAPI(schema.values, named, warnings, schemaNameToRef, namespace),
      };
    case 'fixed':
      return { type: 'string', format: 'byte', description: `Fixed size ${schema.size ?? 0} bytes` };
    default:
      if (Array.isArray(t) || (t && typeof t === 'object') || (typeof t === 'string' && t)) {
        // `{ "type": <schema, union or named-type reference> }`: the wrapped type is the type.
        if (typeof t !== 'string' || schemaNameToRef(t, namespace)) {
          return avroTypeToOpenAPI(t as AvroSchema, named, warnings, schemaNameToRef, namespace);
        }
      }
      warnings.push(`Unsupported Avro type: ${t}`);
      return { type: 'string' };
  }
}

/**
 * Convert a record to an object schema. Each field keeps its `doc` (as `description`), its
 * `default` and its `aliases` (as {@link AVRO_ALIASES_EXTENSION}).
 *
 * @param schema - The record schema.
 * @param named - The named types of the document, by full name.
 * @param warnings - Collects conversion warnings.
 * @param schemaNameToRef - Resolves a type reference to a `$ref`.
 * @param namespace - The record's own namespace, which its fields' types resolve against.
 * @returns The object schema.
 */
function recordToSchema(
  schema: any,
  named: Map<string, NamedAvroType>,
  warnings: string[],
  schemaNameToRef: AvroRefResolver,
  namespace: string | undefined
): Record<string, unknown> {
  const properties: Record<string, unknown> = {};
  const required: string[] = [];
  for (const f of Array.isArray(schema.fields) ? schema.fields : []) {
    if (!f || f.name == null) continue;
    const property = avroTypeToOpenAPI(f.type, named, warnings, schemaNameToRef, namespace);
    if (typeof f.doc === 'string' && f.doc) property.description = f.doc;
    if (f.default !== undefined) property.default = f.default;
    if (Array.isArray(f.aliases) && f.aliases.length > 0) property[AVRO_ALIASES_EXTENSION] = f.aliases;
    properties[f.name] = property;
    if (f.default === undefined && !isOptional(f.type)) required.push(f.name);
  }
  return {
    type: 'object',
    properties,
    ...(required.length ? { required } : {}),
    ...(schema.doc ? { description: schema.doc } : {}),
    ...(Array.isArray(schema.aliases) && schema.aliases.length > 0
      ? { [AVRO_ALIASES_EXTENSION]: schema.aliases }
      : {}),
  };
}

/**
 * Convert an enum to a string schema with its symbols.
 *
 * @param schema - The enum schema.
 * @returns The string schema; an enum's `default` symbol and `aliases` are kept.
 */
function enumToSchema(schema: Record<string, unknown>): Record<string, unknown> {
  return {
    type: 'string',
    enum: Array.isArray(schema.symbols) && schema.symbols.length ? schema.symbols : ['UNKNOWN'],
    ...(schema.doc ? { description: schema.doc } : {}),
    ...(schema.default !== undefined ? { default: schema.default } : {}),
    ...(Array.isArray(schema.aliases) && schema.aliases.length > 0
      ? { [AVRO_ALIASES_EXTENSION]: schema.aliases }
      : {}),
  };
}

function isOptional(schema: AvroSchema): boolean {
  if (Array.isArray(schema)) return schema.includes('null');
  return false;
}

/**
 * Normalize schema name for OpenAPI component key (no dots; use last segment or full with underscores).
 */
function componentKey(name: string): string {
  return name.includes('.') ? name.split('.').join('_') : name;
}

/**
 * Convert one or more Avro schemas (object or array) to OpenAPI 3.1 document.
 */
export function convertAvroToOpenAPI(
  input: any,
  _fileName?: string
): AvroConversionResult {
  const warnings: string[] = [];
  warnings.push(
    'Imported from Apache Avro. Only record, enum, and fixed types are imported as schemas.'
  );

  if (input == null) {
    return {
      success: false,
      document: null,
      error: 'Invalid or empty Avro schema',
      warnings: [],
    };
  }

  const roots: any[] = Array.isArray(input) ? input : [input];
  const named = new Map<string, NamedAvroType>();
  for (const root of roots) {
    if (root && typeof root === 'object') collectNamedTypes(root, named, undefined, warnings);
  }

  if (named.size === 0) {
    return {
      success: false,
      document: null,
      error: 'No Avro record or enum definitions found',
      warnings,
    };
  }

  const schemas: Record<string, any> = {};
  // Short name → full name, only when exactly one type has that short name: a reference that
  // cannot be resolved by the namespace rules still finds it, but never picks one of two.
  const shortNameToFull = new Map<string, string | null>();
  for (const name of named.keys()) {
    const short = name.includes('.') ? name.slice(name.lastIndexOf('.') + 1) : name;
    shortNameToFull.set(short, shortNameToFull.has(short) ? null : name);
  }
  const schemaNameToRef: AvroRefResolver = (name, namespace) => {
    const candidates = name.includes('.') ? [name] : [...(namespace ? [`${namespace}.${name}`] : []), name];
    for (const candidate of candidates) {
      if (named.has(candidate)) return `#/components/schemas/${componentKey(candidate)}`;
    }
    const short = name.includes('.') ? name.slice(name.lastIndexOf('.') + 1) : name;
    const full = shortNameToFull.get(short);
    return full ? `#/components/schemas/${componentKey(full)}` : '';
  };

  for (const [name, { type: kind, schema, namespace }] of named) {
    const key = componentKey(name);
    if (key in schemas) {
      warnings.push(`Dropped Avro type ${name}: another type already uses the schema name ${key}.`);
      continue;
    }
    if (kind === 'record') {
      schemas[key] = recordToSchema(schema, named, warnings, schemaNameToRef, namespace);
    } else if (kind === 'enum') {
      schemas[key] = enumToSchema(schema);
    } else if (kind === 'fixed') {
      schemas[key] = {
        type: 'string',
        format: 'byte',
        description: schema.doc || `Fixed ${schema.size ?? 0} bytes`,
      };
    }
  }

  const openApiDoc = {
    openapi: '3.1.0',
    info: {
      title: 'Imported from Apache Avro',
      version: '1.0.0',
      description: 'Converted from Avro schema. Only record, enum, and fixed types are imported.',
    },
    components: {
      schemas,
    },
  };

  return {
    success: true,
    document: openApiDoc,
    warnings,
  };
}
