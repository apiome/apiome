/**
 * JSON Schema to OpenAPI 3.1.x Converter
 *
 * Converts JSON Schema documents to OpenAPI 3.1.x format
 * for compatibility with the Apiome import system.
 *
 * Supports:
 * - JSON Schema Draft-04, Draft-06, Draft-07, Draft 2019-09, Draft 2020-12
 * - Single schema files (converted to a single-schema OpenAPI spec)
 * - Multi-schema files with $defs/definitions
 * - $ref resolution within the document
 */

/**
 * Result of a JSON Schema to OpenAPI conversion
 */
export interface JsonSchemaConversionResult {
  success: boolean;
  document: any;
  error?: string;
  warnings: string[];
}

/**
 * Supported JSON Schema draft versions
 */
const SUPPORTED_DRAFTS: Record<string, string> = {
  'http://json-schema.org/draft-04/schema#': 'draft-04',
  'http://json-schema.org/draft-04/schema': 'draft-04',
  'http://json-schema.org/draft-06/schema#': 'draft-06',
  'http://json-schema.org/draft-06/schema': 'draft-06',
  'http://json-schema.org/draft-07/schema#': 'draft-07',
  'http://json-schema.org/draft-07/schema': 'draft-07',
  'https://json-schema.org/draft/2019-09/schema': 'draft-2019-09',
  'https://json-schema.org/draft/2020-12/schema': 'draft-2020-12',
};

/**
 * Converts a JSON Schema document to OpenAPI 3.1.x format
 *
 * @param jsonSchemaDoc - The parsed JSON Schema document
 * @param filename - Optional filename to derive schema name from
 * @returns The converted OpenAPI 3.1.x document with conversion metadata
 */
export function convertJsonSchemaToOpenAPI(
  jsonSchemaDoc: any,
  filename?: string
): JsonSchemaConversionResult {
  const warnings: string[] = [];

  try {
    // Validate input
    if (!jsonSchemaDoc || typeof jsonSchemaDoc !== 'object') {
      return {
        success: false,
        document: null,
        error: 'Invalid JSON Schema document: expected an object',
        warnings: []
      };
    }

    // Detect schema version
    const schemaVersion = detectSchemaVersion(jsonSchemaDoc);
    if (schemaVersion) {
      warnings.push(`Detected JSON Schema ${schemaVersion}`);
    }

    // Create OpenAPI 3.1.0 base structure
    const openApiDoc: any = {
      openapi: '3.1.0',
      info: {
        title: extractTitle(jsonSchemaDoc, filename),
        version: '1.0.0',
        description: jsonSchemaDoc.description || 'Converted from JSON Schema'
      },
      components: {
        schemas: {}
      }
    };

    // Extract schemas from the document
    const schemas = extractSchemas(jsonSchemaDoc, filename, warnings);

    if (Object.keys(schemas).length === 0) {
      return {
        success: false,
        document: null,
        error: 'No schemas found in JSON Schema document',
        warnings
      };
    }

    // Convert each schema
    for (const [name, schema] of Object.entries(schemas)) {
      openApiDoc.components.schemas[name] = convertSchema(schema, warnings, name);
    }

    return {
      success: true,
      document: openApiDoc,
      warnings
    };
  } catch (error) {
    return {
      success: false,
      document: null,
      error: `Conversion failed: ${error instanceof Error ? error.message : String(error)}`,
      warnings
    };
  }
}

/**
 * Detect the JSON Schema draft version
 */
function detectSchemaVersion(doc: any): string | null {
  if (!doc.$schema) {
    return null;
  }

  const version = SUPPORTED_DRAFTS[doc.$schema];
  if (version) {
    return version;
  }

  // Try to extract version from unknown schema URLs
  if (doc.$schema.includes('draft-04')) return 'draft-04';
  if (doc.$schema.includes('draft-06')) return 'draft-06';
  if (doc.$schema.includes('draft-07')) return 'draft-07';
  if (doc.$schema.includes('2019-09')) return 'draft-2019-09';
  if (doc.$schema.includes('2020-12')) return 'draft-2020-12';

  return 'unknown';
}

/**
 * Extract a title from the schema or filename
 */
function extractTitle(doc: any, filename?: string): string {
  if (doc.title) {
    return doc.title;
  }

  if (filename) {
    // Remove extension and convert to title case
    const name = filename
      .replace(/\.(json|yaml|yml)$/i, '')
      .replace(/[-_]/g, ' ')
      .replace(/\b\w/g, c => c.toUpperCase());
    return name;
  }

  return 'JSON Schema';
}

/** Keywords whose value is data, not a schema: a `$ref` key inside them is not a reference. */
const DATA_KEYWORDS = new Set(['enum', 'const', 'default', 'example', 'examples']);

/** Keywords whose value maps arbitrary names to schemas: a key in them is a name, not a keyword. */
const NAME_MAP_KEYWORDS = new Set([
  'properties',
  'patternProperties',
  '$defs',
  'definitions',
  'dependentSchemas',
  'dependencies'
]);

/**
 * Escape one JSON Pointer segment (RFC 6901).
 *
 * @param segment - The raw key.
 * @returns The key with `~` and `/` escaped.
 */
function escapePointerSegment(segment: string): string {
  return segment.replace(/~/g, '~0').replace(/\//g, '~1');
}

/**
 * Resolve a local JSON Pointer reference (`#/a/b`) against the document.
 *
 * @param doc - The JSON Schema document.
 * @param ref - A reference that starts with `#`.
 * @returns The value it points at, or `undefined` when it points at nothing.
 */
function resolveLocalPointer(doc: unknown, ref: string): unknown {
  if (ref === '#' || ref === '#/') return doc;
  if (!ref.startsWith('#/')) return undefined;
  let current: unknown = doc;
  for (const rawSegment of ref.slice(2).split('/')) {
    let segment = rawSegment;
    try {
      segment = decodeURIComponent(rawSegment);
    } catch {
      // Not percent-encoded: use as written.
    }
    segment = segment.replace(/~1/g, '/').replace(/~0/g, '~');
    if (current === null || typeof current !== 'object' || !Object.prototype.hasOwnProperty.call(current, segment)) {
      return undefined;
    }
    current = (current as Record<string, unknown>)[segment];
  }
  return current;
}

/**
 * Visit every object of a JSON Schema document, depth first.
 *
 * @param node - The value to walk.
 * @param pointer - Its JSON Pointer reference (`#`, `#/properties/a`).
 * @param parentKey - The key the value sits under, or `null` at the root.
 * @param visit - Called for each object with its pointer and the key it sits under.
 * @param seen - Objects already visited (a document built in memory may share or cycle).
 */
function walkSchemaDocument(
  node: unknown,
  pointer: string,
  parentKey: string | null,
  visit: (node: Record<string, unknown>, pointer: string, parentKey: string | null, isNameMap: boolean) => void,
  isNameMap = false,
  seen: WeakSet<object> = new WeakSet()
): void {
  if (node === null || typeof node !== 'object' || seen.has(node)) return;
  seen.add(node);
  if (Array.isArray(node)) {
    node.forEach((item, index) => walkSchemaDocument(item, `${pointer}/${index}`, parentKey, visit, false, seen));
    return;
  }
  visit(node as Record<string, unknown>, pointer, parentKey, isNameMap);
  for (const [key, value] of Object.entries(node)) {
    // Inside a name map (`properties`, `$defs`) every key is a name; elsewhere data keywords hold data.
    if (!isNameMap && DATA_KEYWORDS.has(key)) continue;
    const base = pointer === '#' ? '#' : pointer;
    walkSchemaDocument(
      value,
      `${base}/${escapePointerSegment(key)}`,
      key,
      visit,
      !isNameMap && NAME_MAP_KEYWORDS.has(key),
      seen
    );
  }
}

/**
 * A deep copy of a schema with every local `$ref` that names a hoisted schema rewritten to
 * `#/components/schemas/<name>`.
 *
 * @param node - The schema (or any value inside it).
 * @param refNames - Local reference (`#`, `#/$defs/A`, `#/properties/a`) → component name.
 * @param isNameMap - Whether `node` maps names to schemas (its keys are not keywords).
 * @param seen - Objects on the current path, to stop at a cycle in an in-memory document.
 * @returns The copy.
 */
function rewriteLocalRefs(
  node: unknown,
  refNames: Map<string, string>,
  isNameMap = false,
  seen: WeakSet<object> = new WeakSet()
): unknown {
  if (node === null || typeof node !== 'object') return node;
  if (seen.has(node)) return node;
  seen.add(node);
  let copy: unknown;
  if (Array.isArray(node)) {
    copy = node.map((item) => rewriteLocalRefs(item, refNames, false, seen));
  } else {
    const object: Record<string, unknown> = {};
    copy = object;
    for (const [key, value] of Object.entries(node)) {
      if (!isNameMap && key === '$ref' && typeof value === 'string') {
        const name = refNames.get(value === '#/' ? '#' : value);
        object[key] = name !== undefined ? `#/components/schemas/${name}` : value;
      } else if (!isNameMap && DATA_KEYWORDS.has(key)) {
        object[key] = value;
      } else {
        object[key] = rewriteLocalRefs(value, refNames, !isNameMap && NAME_MAP_KEYWORDS.has(key), seen);
      }
    }
  }
  seen.delete(node);
  return copy;
}

/**
 * Extract all schemas from a JSON Schema document.
 *
 * Every schema a local reference can point at becomes a component, and every local `$ref` is
 * rewritten to it:
 *
 * - the entries of the root's `$defs` and `definitions`, under their own names;
 * - the root schema itself, under its title (`{"$ref": "#"}` points at it). A root whose name is
 *   already a definition's is renamed (`OrderRoot`) so neither replaces the other;
 * - the entries of `$defs` / `definitions` nested inside another schema;
 * - any other schema a `$ref` points into (`#/properties/address`).
 *
 * @param doc - The JSON Schema document.
 * @param filename - The file's name, used to name the root when it has no title.
 * @param warnings - Collects conversion warnings.
 * @returns Component name → schema, with local references rewritten.
 */
function extractSchemas(
  doc: any,
  filename?: string,
  warnings: string[] = []
): Record<string, any> {
  const schemas: Record<string, any> = {};
  const refNames = new Map<string, string>();

  /** A name no component uses yet: the preferred one, or it with a number appended. */
  const uniqueName = (preferred: string): string => {
    const base = preferred || 'Schema';
    if (!(base in schemas)) return base;
    let counter = 2;
    while (`${base}${counter}` in schemas) counter++;
    return `${base}${counter}`;
  };

  /** Register a schema as a component and remember which reference points at it. */
  const register = (pointer: string, preferred: string, schema: unknown): string => {
    const name = uniqueName(preferred);
    if (name !== preferred) {
      warnings.push(`Schema "${preferred}" at ${pointer} was imported as "${name}": the name was already used`);
    }
    schemas[name] = schema;
    refNames.set(pointer, name);
    return name;
  };

  // $defs (JSON Schema 2019-09+), then definitions (draft-04 to draft-07)
  for (const keyword of ['$defs', 'definitions']) {
    const container = doc[keyword];
    if (container && typeof container === 'object' && !Array.isArray(container)) {
      for (const [name, schema] of Object.entries(container)) {
        register(`#/${keyword}/${escapePointerSegment(name)}`, name, schema);
      }
    }
  }

  // If the root document is itself a schema (has type or properties)
  if (isSchemaDefinition(doc)) {
    let rootName = extractRootSchemaName(doc, filename);
    if (rootName in schemas) {
      const renamed = uniqueName(`${rootName}Root`);
      warnings.push(
        `The root schema and a definition are both named "${rootName}"; the root schema was imported as "${renamed}"`
      );
      rootName = renamed;
    }
    // Create a copy without $schema, $defs, definitions
    const rootSchema = { ...doc };
    delete rootSchema.$schema;
    delete rootSchema.$defs;
    delete rootSchema.definitions;
    delete rootSchema.$id;
    schemas[rootName] = rootSchema;
    refNames.set('#', rootName);
  }

  // If no schemas found, treat the whole document as a schema (only if it has some content)
  if (Object.keys(schemas).length === 0) {
    // Check if the document has any meaningful content
    const hasContent = Object.keys(doc).some(key =>
      !['$schema', '$id', '$comment'].includes(key)
    );

    if (hasContent) {
      const rootName = extractRootSchemaName(doc, filename);
      schemas[rootName] = doc;
      refNames.set('#', rootName);
      warnings.push(`Treating entire document as schema "${rootName}"`);
    }
  }

  // Definitions nested inside another schema: hoisted, so a reference to them still resolves.
  walkSchemaDocument(doc, '#', null, (node, pointer, _parentKey, isNameMap) => {
    if (pointer === '#' || isNameMap) return;
    for (const keyword of ['$defs', 'definitions']) {
      const container = node[keyword];
      if (!container || typeof container !== 'object' || Array.isArray(container)) continue;
      for (const [name, schema] of Object.entries(container)) {
        const nestedPointer = `${pointer}/${keyword}/${escapePointerSegment(name)}`;
        if (!refNames.has(nestedPointer)) register(nestedPointer, name, schema);
      }
    }
  });

  // Any other schema a local reference points into (`#/properties/address`) is hoisted too.
  const unresolved = new Set<string>();
  walkSchemaDocument(doc, '#', null, (node, _pointer, _parentKey, isNameMap) => {
    const ref = isNameMap ? undefined : node.$ref;
    if (typeof ref !== 'string' || !ref.startsWith('#')) return;
    const pointer = ref === '#/' ? '#' : ref;
    if (refNames.has(pointer)) return;
    const target = resolveLocalPointer(doc, pointer);
    if (target !== null && typeof target === 'object' && !Array.isArray(target)) {
      const lastSegment = pointer.split('/').pop() ?? '';
      register(pointer, normalizeSchemaName(lastSegment) || 'Schema', target);
    } else if (pointer === '#' || !/^#\/[^/]+$/.test(pointer)) {
      unresolved.add(ref);
    }
  });
  for (const ref of unresolved) {
    warnings.push(`Reference "${ref}" does not resolve inside the document`);
  }

  const rewritten: Record<string, unknown> = {};
  for (const [name, schema] of Object.entries(schemas)) {
    rewritten[name] = rewriteLocalRefs(schema, refNames);
  }
  return rewritten;
}

/**
 * Check if an object looks like a schema definition
 */
function isSchemaDefinition(obj: any): boolean {
  if (!obj || typeof obj !== 'object') return false;

  // Has explicit type
  if (obj.type) return true;

  // Has properties (implies object type)
  if (obj.properties) return true;

  // Has items (implies array type)
  if (obj.items) return true;

  // Has composition keywords
  if (obj.allOf || obj.anyOf || obj.oneOf) return true;

  // Has enum
  if (obj.enum) return true;

  // Has const
  if (obj.const !== undefined) return true;

  return false;
}

/**
 * Extract a name for the root schema: its title, else the last segment of its `$id`, else the
 * file's name, else `Root`. A candidate that has no letter or digit in it is passed over.
 *
 * @param doc - The JSON Schema document.
 * @param filename - The file's name, if known.
 * @returns A non-empty schema name.
 */
function extractRootSchemaName(doc: any, filename?: string): string {
  const candidates: string[] = [];
  if (typeof doc.title === 'string') candidates.push(doc.title);
  if (typeof doc.$id === 'string') {
    const idName = doc.$id.split('/').pop()?.replace(/\.json$/i, '');
    if (idName) candidates.push(idName);
  }
  if (filename) candidates.push(filename.replace(/\.(json|yaml|yml)$/i, ''));

  for (const candidate of candidates) {
    const name = normalizeSchemaName(candidate);
    if (name) return name;
  }
  return 'Root';
}

/**
 * Normalize a string to be a valid schema name (PascalCase). Letters and digits of every script
 * are kept, so a title such as `注文` or `Commande Récente` still names its class.
 *
 * @param name - The title, `$id` segment or file name.
 * @returns The name, or `''` when it has no letter or digit.
 */
function normalizeSchemaName(name: string): string {
  return name
    .replace(/[-_\s]+(.)?/gu, (_, c) => (c ? c.toUpperCase() : ''))
    .replace(/^./u, c => c.toUpperCase())
    .replace(/[^\p{L}\p{N}]/gu, '');
}

/**
 * Convert a single schema from JSON Schema to OpenAPI 3.1 format
 */
function convertSchema(schema: any, warnings: string[], context?: string): any {
  if (!schema || typeof schema !== 'object') {
    return schema;
  }

  // Handle boolean schemas (JSON Schema 2019-09+)
  if (typeof schema === 'boolean') {
    return schema ? {} : { not: {} };
  }

  const converted: any = { ...schema };

  // Convert $ref paths
  if (converted.$ref && typeof converted.$ref === 'string') {
    converted.$ref = convertRefPath(converted.$ref);
    return converted;
  }

  // Remove JSON Schema specific fields that don't apply to OpenAPI
  delete converted.$schema;
  delete converted.$id;
  delete converted.$comment;

  // Nested definitions are components of their own (see extractSchemas), and every reference to
  // them points there: the copies inside this schema are not needed.
  delete converted.definitions;
  delete converted.$defs;

  // Convert properties recursively
  if (converted.properties) {
    const newProperties: any = {};
    for (const [propName, propSchema] of Object.entries<any>(converted.properties)) {
      newProperties[propName] = convertSchema(propSchema, warnings, `${context}.${propName}`);
    }
    converted.properties = newProperties;
  }

  // Convert items in array types
  if (converted.items) {
    if (Array.isArray(converted.items)) {
      // Tuple validation - convert to prefixItems (OpenAPI 3.1)
      converted.prefixItems = converted.items.map((item: any, index: number) =>
        convertSchema(item, warnings, `${context}.items[${index}]`)
      );
      delete converted.items;
    } else {
      converted.items = convertSchema(converted.items, warnings, `${context}.items`);
    }
  }

  // Convert additionalItems to items (for tuple validation)
  if (converted.additionalItems !== undefined && converted.prefixItems) {
    if (typeof converted.additionalItems === 'boolean') {
      if (!converted.additionalItems) {
        converted.items = false;
      }
    } else {
      converted.items = convertSchema(converted.additionalItems, warnings, `${context}.additionalItems`);
    }
    delete converted.additionalItems;
  }

  // Convert allOf/anyOf/oneOf schemas recursively
  for (const keyword of ['allOf', 'anyOf', 'oneOf']) {
    if (converted[keyword] && Array.isArray(converted[keyword])) {
      converted[keyword] = converted[keyword].map((subSchema: any, index: number) =>
        convertSchema(subSchema, warnings, `${context}.${keyword}[${index}]`)
      );
    }
  }

  // Convert not schema
  if (converted.not) {
    converted.not = convertSchema(converted.not, warnings, `${context}.not`);
  }

  // Convert if/then/else schemas
  if (converted.if) {
    converted.if = convertSchema(converted.if, warnings, `${context}.if`);
  }
  if (converted.then) {
    converted.then = convertSchema(converted.then, warnings, `${context}.then`);
  }
  if (converted.else) {
    converted.else = convertSchema(converted.else, warnings, `${context}.else`);
  }

  // Convert additionalProperties
  if (converted.additionalProperties && typeof converted.additionalProperties === 'object') {
    converted.additionalProperties = convertSchema(
      converted.additionalProperties,
      warnings,
      `${context}.additionalProperties`
    );
  }

  // Convert patternProperties
  if (converted.patternProperties) {
    const newPatternProps: any = {};
    for (const [pattern, propSchema] of Object.entries<any>(converted.patternProperties)) {
      newPatternProps[pattern] = convertSchema(propSchema, warnings, `${context}.patternProperties.${pattern}`);
    }
    converted.patternProperties = newPatternProps;
  }

  // Convert propertyNames
  if (converted.propertyNames && typeof converted.propertyNames === 'object') {
    converted.propertyNames = convertSchema(
      converted.propertyNames,
      warnings,
      `${context}.propertyNames`
    );
  }

  // Convert contains
  if (converted.contains) {
    converted.contains = convertSchema(converted.contains, warnings, `${context}.contains`);
  }

  // Convert dependentSchemas (JSON Schema 2019-09+)
  if (converted.dependentSchemas) {
    const newDepSchemas: any = {};
    for (const [prop, depSchema] of Object.entries<any>(converted.dependentSchemas)) {
      newDepSchemas[prop] = convertSchema(depSchema, warnings, `${context}.dependentSchemas.${prop}`);
    }
    converted.dependentSchemas = newDepSchemas;
  }

  // Convert dependencies (draft-07 and earlier) to dependentSchemas/dependentRequired
  if (converted.dependencies) {
    const dependentSchemas: any = {};
    const dependentRequired: any = {};

    for (const [prop, dep] of Object.entries<any>(converted.dependencies)) {
      if (Array.isArray(dep)) {
        // Property dependency -> dependentRequired
        dependentRequired[prop] = dep;
      } else {
        // Schema dependency -> dependentSchemas
        dependentSchemas[prop] = convertSchema(dep, warnings, `${context}.dependencies.${prop}`);
      }
    }

    delete converted.dependencies;

    if (Object.keys(dependentSchemas).length > 0) {
      converted.dependentSchemas = dependentSchemas;
    }
    if (Object.keys(dependentRequired).length > 0) {
      converted.dependentRequired = dependentRequired;
    }
  }

  // Handle exclusiveMinimum/exclusiveMaximum (draft-04 format)
  // In draft-04, these are booleans; in draft-06+, they are numbers
  if (typeof converted.exclusiveMinimum === 'boolean') {
    if (converted.exclusiveMinimum && converted.minimum !== undefined) {
      converted.exclusiveMinimum = converted.minimum;
      delete converted.minimum;
    } else {
      delete converted.exclusiveMinimum;
    }
  }
  if (typeof converted.exclusiveMaximum === 'boolean') {
    if (converted.exclusiveMaximum && converted.maximum !== undefined) {
      converted.exclusiveMaximum = converted.maximum;
      delete converted.maximum;
    } else {
      delete converted.exclusiveMaximum;
    }
  }

  // Handle contentEncoding and contentMediaType (keep as-is, supported in OpenAPI 3.1)

  // Handle examples (convert to example if single value)
  if (converted.examples && Array.isArray(converted.examples) && converted.examples.length === 1) {
    converted.example = converted.examples[0];
    delete converted.examples;
  }

  return converted;
}

/**
 * Convert a $ref path from JSON Schema format to OpenAPI format
 */
function convertRefPath(ref: string): string {
  // Already in OpenAPI format
  if (ref.startsWith('#/components/schemas/')) {
    return ref;
  }

  // Convert #/definitions/Name to #/components/schemas/Name
  if (ref.startsWith('#/definitions/')) {
    return ref.replace('#/definitions/', '#/components/schemas/');
  }

  // Convert #/$defs/Name to #/components/schemas/Name
  if (ref.startsWith('#/$defs/')) {
    return ref.replace('#/$defs/', '#/components/schemas/');
  }

  // Handle simple #/Name references
  if (ref.startsWith('#/') && !ref.includes('/definitions/') && !ref.includes('/$defs/')) {
    const parts = ref.split('/');
    if (parts.length === 2) {
      return `#/components/schemas/${parts[1]}`;
    }
  }

  // Handle external references (keep as-is for now, add warning)
  if (!ref.startsWith('#')) {
    // External reference - keep as-is but it may not resolve
    return ref;
  }

  return ref;
}

/**
 * Check if a document is a JSON Schema
 */
export function isJsonSchema(doc: any): boolean {
  if (!doc || typeof doc !== 'object') {
    return false;
  }

  // Has explicit $schema field
  if (doc.$schema && typeof doc.$schema === 'string') {
    return doc.$schema.includes('json-schema.org');
  }

  // Looks like a schema (has type, properties, etc.) but no openapi/swagger fields
  if (doc.openapi || doc.swagger || doc.asyncapi || doc.arazzo) {
    return false;
  }

  // Has schema-like structure
  return isSchemaDefinition(doc);
}

/**
 * Get the JSON Schema version from a document
 */
export function getJsonSchemaVersion(doc: any): string | null {
  if (!doc || !doc.$schema) {
    return null;
  }

  const version = detectSchemaVersion(doc);
  return version;
}

/**
 * Infer a schema type if not explicitly specified
 */
export function inferSchemaType(schema: any): string | null {
  if (schema.type) {
    return Array.isArray(schema.type) ? schema.type[0] : schema.type;
  }

  if (schema.properties || schema.additionalProperties || schema.patternProperties) {
    return 'object';
  }

  if (schema.items || schema.prefixItems || schema.contains) {
    return 'array';
  }

  if (schema.minimum !== undefined || schema.maximum !== undefined ||
      schema.exclusiveMinimum !== undefined || schema.exclusiveMaximum !== undefined ||
      schema.multipleOf !== undefined) {
    return 'number';
  }

  if (schema.minLength !== undefined || schema.maxLength !== undefined ||
      schema.pattern !== undefined || schema.format === 'email' ||
      schema.format === 'uri' || schema.format === 'date' ||
      schema.format === 'date-time') {
    return 'string';
  }

  return null;
}

