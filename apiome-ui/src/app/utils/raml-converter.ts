/**
 * RAML to OpenAPI 3.1.x Converter (for Import) — #237
 *
 * Converts RAML 0.8 / 1.0 definition files to an OpenAPI 3.1–shaped document
 * so the existing import pipeline (components.schemas, $ref) can be reused.
 *
 * - RAML 1.0: types (and legacy schemas alias) → components.schemas (JSON Schema)
 * - RAML 0.8: schemas (JSON Schema strings or inline) → components.schemas
 * - baseUri → servers; title/version/description → info
 * - type expressions: `T[]` → array, `A | B` → anyOf, `T?` → T or null
 * - resources, methods, traits, resource types and security schemes are not imported; each is
 *   named in a warning
 */

export interface RAMLConversionResult {
  success: boolean;
  document: any;
  error?: string;
  warnings: string[];
}

/** Root keys that only a JSON Schema has: a document carrying one is not RAML. */
const JSON_SCHEMA_ROOT_KEYS = ['$schema', '$id', '$defs', 'definitions', 'properties', 'type', 'allOf', 'anyOf', 'oneOf'];

/**
 * Whether a parsed document is a RAML root: the `#%RAML` marker, or a `title` plus a RAML root
 * key (`baseUri`, `version`, `types`, `schemas`).
 *
 * A JSON Schema may also have a `title` and a string `version`; it is recognised by its own root
 * keywords (`$schema`, `type`, `properties`, …) and is not RAML.
 *
 * @param doc - The parsed document.
 * @returns `true` when the document should be converted as RAML.
 */
export function isRAML(doc: any): boolean {
  if (doc == null || typeof doc !== 'object' || Array.isArray(doc)) return false;
  if (doc['#%RAML']) return true;
  if (doc.openapi || doc.swagger || doc.asyncapi) return false;
  if (JSON_SCHEMA_ROOT_KEYS.some((key) => doc[key] !== undefined)) return false;
  const hasTitle = typeof doc.title === 'string';
  const hasRamlIndicator =
    typeof doc.baseUri === 'string' ||
    typeof doc.version === 'string' ||
    (doc.types && typeof doc.types === 'object') ||
    (doc.schemas && typeof doc.schemas === 'object');
  return hasTitle && Boolean(hasRamlIndicator);
}

/** RAML built-in types and the JSON Schema each stands for. `any` is the empty schema. */
const RAML_PRIMITIVES: Record<string, Record<string, unknown>> = {
  string: { type: 'string' },
  number: { type: 'number' },
  integer: { type: 'integer' },
  boolean: { type: 'boolean' },
  object: { type: 'object' },
  array: { type: 'array' },
  'date-only': { type: 'string', format: 'date' },
  'time-only': { type: 'string', format: 'time' },
  'datetime-only': { type: 'string' },
  datetime: { type: 'string', format: 'date-time' },
  file: { type: 'string', format: 'binary' },
  nil: { type: 'null' },
  any: {},
};

/**
 * Split a type expression at its top-level `|` (not inside parentheses).
 *
 * @param expression - A RAML type expression.
 * @returns The trimmed alternatives; one entry when the expression is not a union.
 */
function splitUnion(expression: string): string[] {
  const parts: string[] = [];
  let depth = 0;
  let current = '';
  for (const c of expression) {
    if (c === '(') depth++;
    else if (c === ')') depth--;
    if (c === '|' && depth === 0) {
      parts.push(current.trim());
      current = '';
    } else {
      current += c;
    }
  }
  parts.push(current.trim());
  return parts.filter(Boolean);
}

/**
 * Convert a RAML type expression to a JSON Schema fragment.
 *
 * - `string` → `{ type: 'string' }`; `TypeName` → a `$ref`
 * - `T[]` → an array of `T`, for a built-in type (`integer[]`) as well as a declared one
 * - `A | B` → `anyOf`; `(A | B)[]` → an array of that
 * - `T?` → `T` or null
 * - a name that is neither built in nor declared → `{ type: 'string' }`
 *
 * @param expression - The type expression.
 * @param typeNames - The names of the document's declared types.
 * @returns The JSON Schema fragment.
 */
function ramlExpressionToJsonSchema(expression: string, typeNames: Set<string>): Record<string, unknown> {
  const s = expression.trim();
  const alternatives = splitUnion(s);
  if (alternatives.length > 1) {
    return { anyOf: alternatives.map((part) => ramlExpressionToJsonSchema(part, typeNames)) };
  }
  if (s.endsWith('[]')) {
    return { type: 'array', items: ramlExpressionToJsonSchema(s.slice(0, -2), typeNames) };
  }
  if (s.endsWith('?')) {
    const inner = ramlExpressionToJsonSchema(s.slice(0, -1), typeNames);
    if (typeof inner.type === 'string' && inner.type !== 'null') return { ...inner, type: [inner.type, 'null'] };
    return { anyOf: [inner, { type: 'null' }] };
  }
  if (s.startsWith('(') && s.endsWith(')')) {
    return ramlExpressionToJsonSchema(s.slice(1, -1), typeNames);
  }
  if (Object.prototype.hasOwnProperty.call(RAML_PRIMITIVES, s)) return { ...RAML_PRIMITIVES[s] };
  if (typeNames.has(s)) return { $ref: `#/components/schemas/${s}` };
  return { type: 'string' };
}

/**
 * Convert a RAML `properties` map to JSON Schema `properties` and `required`.
 *
 * A property is optional when its key ends with `?` or its declaration says `required: false`;
 * every other property is required (RAML's default).
 *
 * @param properties - The RAML `properties` map.
 * @param typeNames - The names of the document's declared types.
 * @returns The converted properties and the names of the required ones.
 */
function ramlPropertiesToJsonSchema(
  properties: Record<string, unknown>,
  typeNames: Set<string>
): { properties: Record<string, unknown>; required: string[] } {
  const props: Record<string, unknown> = {};
  const required: string[] = [];
  for (const [key, value] of Object.entries(properties)) {
    const requiredFacet =
      value !== null && typeof value === 'object' && !Array.isArray(value)
        ? (value as Record<string, unknown>).required
        : undefined;
    const declaredOptional = requiredFacet === false;
    // `name?` with an explicit `required` is a property literally named `name?` (RAML 1.0).
    const hasRequiredFacet = typeof requiredFacet === 'boolean';
    const optionalByName = key.endsWith('?') && !hasRequiredFacet;
    const propName = optionalByName ? key.slice(0, -1) : key;
    if (!optionalByName && !declaredOptional) required.push(propName);
    // A property declared with no value (`name:`) is a string, RAML's default type.
    const propSchema = value == null ? { type: 'string' } : ramlTypeToJsonSchema(value, typeNames);
    if (propSchema) props[propName] = propSchema;
  }
  return { properties: props, required };
}

/**
 * Convert a RAML type (an expression string or a declaration object) to a JSON Schema fragment.
 *
 * @param typeVal - The type expression or declaration.
 * @param typeNames - The names of the document's declared types.
 * @returns The JSON Schema fragment, or `undefined` when there is nothing to convert.
 */
function ramlTypeToJsonSchema(typeVal: any, typeNames: Set<string>): any {
  if (typeVal === undefined || typeVal === null) return undefined;

  if (typeof typeVal === 'string') {
    return ramlExpressionToJsonSchema(typeVal, typeNames);
  }

  if (Array.isArray(typeVal)) {
    // Multiple inheritance (`type: [A, B]`): every listed type applies.
    const parts = typeVal.map((part) => ramlTypeToJsonSchema(part, typeNames)).filter(Boolean);
    return parts.length === 1 ? parts[0] : parts.length > 1 ? { allOf: parts } : undefined;
  }

  if (typeof typeVal === 'object') {
    const out: any = {};
    if (typeVal.type !== undefined) {
      const t = ramlTypeToJsonSchema(typeVal.type, typeNames);
      if (t && t.$ref) {
        out.$ref = t.$ref;
        return out;
      }
      if (t && typeof t === 'object' && Object.keys(t).length > 0) Object.assign(out, t);
    }
    if (typeVal.description) out.description = typeVal.description;
    if (typeVal.enum) out.enum = typeVal.enum;
    if (typeVal.pattern) out.pattern = typeVal.pattern;
    if (typeVal.minLength !== undefined) out.minLength = typeVal.minLength;
    if (typeVal.maxLength !== undefined) out.maxLength = typeVal.maxLength;
    if (typeVal.minimum !== undefined) out.minimum = typeVal.minimum;
    if (typeVal.maximum !== undefined) out.maximum = typeVal.maximum;
    if (typeVal.format) out.format = typeVal.format;
    if (typeVal.default !== undefined) out.default = typeVal.default;
    if (typeVal.properties && typeof typeVal.properties === 'object') {
      const { properties, required } = ramlPropertiesToJsonSchema(typeVal.properties, typeNames);
      out.properties = properties;
      if (required.length) out.required = required;
    }
    if (typeVal.required && Array.isArray(typeVal.required)) out.required = typeVal.required;
    if (typeVal.items) out.items = ramlTypeToJsonSchema(typeVal.items, typeNames);
    return Object.keys(out).length ? out : undefined;
  }

  return undefined;
}

/**
 * Convert one RAML type declaration (value in types/TypeName) to OpenAPI schema.
 */
function convertRAMLTypeDeclaration(
  name: string,
  decl: any,
  allTypeNames: Set<string>,
  schemasAcc: Record<string, any>,
  warnings: string[]
): void {
  if (decl == null) return;

  // String: inline JSON Schema (possibly)
  if (typeof decl === 'string') {
    const trimmed = decl.trim();
    if (trimmed.startsWith('{')) {
      try {
        const parsed = JSON.parse(trimmed);
        if (parsed && typeof parsed === 'object') {
          schemasAcc[name] = parsed;
          return;
        }
      } catch {
        warnings.push(`RAML type "${name}" is a string that could not be parsed as JSON Schema; treated as empty object.`);
      }
    }
    schemasAcc[name] = { type: 'object', description: 'Imported from RAML (string type declaration)' };
    return;
  }

  if (typeof decl !== 'object') return;

  // type: OtherType (inheritance) -> allOf with $ref
  const typeFacet = decl.type ?? decl.schema;
  if (typeof typeFacet === 'string' && allTypeNames.has(typeFacet) && typeFacet !== name) {
    const baseRef = { $ref: `#/components/schemas/${typeFacet}` };
    const schema: any = {
      allOf: [baseRef],
      description: decl.description
    };
    const propSchema = ramlTypeToJsonSchema({ type: 'object', properties: decl.properties }, allTypeNames);
    if (propSchema && propSchema.properties && Object.keys(propSchema.properties).length > 0) {
      schema.allOf.push({ type: 'object', properties: propSchema.properties, required: propSchema.required });
    }
    if (decl.required && Array.isArray(decl.required)) {
      const last = schema.allOf[schema.allOf.length - 1];
      if (last && last.type === 'object') last.required = decl.required;
    }
    schemasAcc[name] = schema;
    return;
  }

  const schema = ramlTypeToJsonSchema(decl, allTypeNames);
  if (schema) {
    if (decl.description) schema.description = decl.description;
    schemasAcc[name] = schema;
    return;
  }

  // Full object with type: object, properties, etc.
  const out: any = {};
  if (decl.description) out.description = decl.description;
  if (decl.type === 'object' && decl.properties) {
    const { properties: props, required } = ramlPropertiesToJsonSchema(decl.properties, allTypeNames);
    out.type = 'object';
    out.properties = props;
    if (required.length) out.required = required;
  } else if (decl.enum) {
    out.enum = decl.enum;
    if (decl.description) out.description = decl.description;
  } else {
    out.type = 'object';
  }
  schemasAcc[name] = out;
}

/**
 * The paths of every resource of a RAML document (keys that start with `/`), nested ones joined
 * to their parent.
 *
 * @param node - The RAML root, or a resource.
 * @param prefix - The path of the enclosing resource.
 * @returns The full resource paths, in document order.
 */
function collectRAMLResources(node: unknown, prefix = ''): string[] {
  const paths: string[] = [];
  if (!node || typeof node !== 'object' || Array.isArray(node)) return paths;
  for (const [key, value] of Object.entries(node)) {
    if (!key.startsWith('/')) continue;
    const path = `${prefix}${key}`;
    paths.push(path);
    paths.push(...collectRAMLResources(value, path));
  }
  return paths;
}

/**
 * Convert RAML document to OpenAPI 3.1–like document for import.
 */
export function convertRAMLToOpenAPI(doc: any, _fileName?: string): RAMLConversionResult {
  const warnings: string[] = [];

  if (!doc || typeof doc !== 'object') {
    return {
      success: false,
      document: null,
      error: 'Invalid or empty document',
      warnings: []
    };
  }

  if (!isRAML(doc)) {
    return {
      success: false,
      document: null,
      error: 'Document is not a RAML specification',
      warnings: []
    };
  }

  const ramlVersion = doc['#%RAML'] || '1.0';
  const typesSource = doc.types ?? doc.schemas;
  const typeNames = new Set<string>();

  if (typesSource && typeof typesSource === 'object') {
    for (const key of Object.keys(typesSource)) typeNames.add(key);
  }

  const schemas: Record<string, any> = {};

  if (typesSource && typeof typesSource === 'object') {
    for (const name of Object.keys(typesSource)) {
      convertRAMLTypeDeclaration(name, typesSource[name], typeNames, schemas, warnings);
    }
  }

  const schemaCount = Object.keys(schemas).length;
  if (schemaCount === 0) {
    warnings.push('No types or schemas found. RAML resources and bodies are not extracted; only root-level types are imported.');
  }

  // Resources (and their methods) are not imported: say which, whether or not there are types.
  const resources = collectRAMLResources(doc);
  if (resources.length > 0) {
    const shown = resources.slice(0, 20).join(', ');
    const more = resources.length > 20 ? `, and ${resources.length - 20} more` : '';
    warnings.push(
      `Dropped ${resources.length} resource(s) and their methods: ${shown}${more}. Only root-level types are imported from RAML.`
    );
  }
  for (const key of ['traits', 'resourceTypes', 'securitySchemes', 'annotationTypes', 'uses']) {
    if (doc[key] !== undefined && doc[key] !== null) {
      warnings.push(`Dropped RAML ${key}: not imported.`);
    }
  }

  const baseUri = doc.baseUri;
  const servers = baseUri
    ? [{ url: typeof baseUri === 'string' ? baseUri.replace(/\{version\}/g, doc.version || '1.0') : String(baseUri), description: 'From RAML baseUri' }]
    : [];

  const openApiDoc = {
    openapi: '3.1.0',
    info: {
      title: doc.title ?? 'Imported from RAML',
      version: doc.version ?? '1.0.0',
      description: doc.description ?? `Converted from RAML ${ramlVersion}`
    },
    servers: servers.length ? servers : undefined,
    components: {
      schemas: Object.keys(schemas).length ? schemas : undefined
    }
  };

  if (!openApiDoc.components!.schemas) {
    openApiDoc.components = { schemas: {} };
  }

  return {
    success: true,
    document: openApiDoc,
    warnings
  };
}
