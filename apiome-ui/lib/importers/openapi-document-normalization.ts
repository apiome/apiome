/**
 * The one set of OpenAPI / Swagger document normalisations an import applies (#7685).
 *
 * Every intake path (the import wizard, the REST spec-import job the CLI, bulk, URL and repository
 * imports run, and a repository auto-refresh) ends in `startImport`, which calls
 * {@link normalizeOpenApiDocument} once. Each change is reported as a warning with the JSON Pointer
 * of what was changed; the document the user submitted is kept unchanged as the version's original.
 *
 * The walk is schema-aware: a rule for Schema Objects runs only on nodes reached through a schema
 * position (`components.schemas.*`, `schema`, `items`, `properties.*`, `allOf` / `anyOf` / `oneOf`,
 * `additionalProperties`, `not`, `$defs`, `definitions.*`, Swagger 2 parameter objects, …). It never
 * descends into `example`, `examples`, `default`, `enum`, `const` or `x-*` values: those are data,
 * and a mapping in them that happens to have a `type` key is not a schema.
 *
 * Only rules that keep the meaning of the document are here. Rules that delete or reinterpret
 * content (pruning `required`, deleting a `pattern`, coercing a multi-type schema to its first type,
 * removing a default that is not in its `enum`, rewriting path keys) are deliberately absent.
 */

/** One change the normaliser made. */
export interface DocumentNormalizationWarning {
  /** Stable machine code of the rule, e.g. `schema_default_type_coercion`. */
  code: string;
  /** What was changed, in words. */
  message: string;
  /** RFC 6901 JSON Pointer of the changed value in the submitted document. */
  pointer: string;
}

/** The result of {@link normalizeOpenApiDocument}. */
export interface DocumentNormalizationResult<T = unknown> {
  /** The normalised document: a copy when anything changed, else the input itself. */
  document: T;
  /** One entry per change, in document order. */
  warnings: DocumentNormalizationWarning[];
}

/** Nesting depth past which the walk stops (and says so) instead of recursing further. */
export const MAX_NORMALIZATION_DEPTH = 200;

export const CODE_DEFAULT_TYPE_COERCION = 'schema_default_type_coercion';
export const CODE_ENUM_TYPE_COERCION = 'schema_enum_type_coercion';
export const CODE_ENUM_DEDUPLICATED = 'schema_enum_deduplicated';
export const CODE_BOOLEAN_LITERAL = 'schema_boolean_literal_normalized';
export const CODE_LEGACY_FILE_TYPE = 'swagger_legacy_type_normalized';
export const CODE_REQUIRED_NORMALIZED = 'schema_required_normalized';
export const CODE_INDEXED_COMPOSITOR = 'indexed_compositor_normalized';
export const CODE_BOOLEAN_FIELD = 'openapi_boolean_field_coerced';
export const CODE_DEPTH_LIMIT = 'normalization_depth_limit_reached';

export const CODE_WARNINGS_TRUNCATED = 'normalization_warnings_truncated';

/** How many normalisation warnings an import reports one by one before summarising the rest. */
export const MAX_NORMALIZATION_EVENTS = 200;

type Json = Record<string, unknown>;

/** Where a schema-like node was reached from: decides which rules may run on it. */
interface SchemaPosition {
  /**
   * True for a Swagger 2 non-body parameter, header or `items` object. These carry schema keywords
   * (`type`, `default`, `enum`) themselves, but `type: file` is valid there and `required` is a boolean.
   */
  swagger2Inline: boolean;
}

interface Walk {
  warnings: DocumentNormalizationWarning[];
  /** Nodes already normalised, so a shared (YAML-anchored) or cyclic node is handled once. */
  seen: WeakSet<object>;
  depthLimitReported: boolean;
}

const OPERATION_METHODS = ['get', 'put', 'post', 'delete', 'options', 'head', 'patch', 'trace', 'query'];
const COMPOSITOR_KEYS = ['allOf', 'anyOf', 'oneOf'];
/** Keywords whose value is one schema. */
const SINGLE_SCHEMA_KEYS = [
  'additionalProperties',
  'additionalItems',
  'not',
  'if',
  'then',
  'else',
  'contains',
  'propertyNames',
  'unevaluatedProperties',
  'unevaluatedItems',
];
/** Keywords whose value is a map of name → schema. The names are not keywords. */
const SCHEMA_MAP_KEYS = ['properties', 'patternProperties', '$defs', 'definitions', 'dependentSchemas'];
const PARAMETER_BOOLEAN_FIELDS = ['required', 'deprecated', 'allowEmptyValue', 'allowReserved'];
const HEADER_BOOLEAN_FIELDS = ['required', 'deprecated'];

const INTEGER_LITERAL = /^-?\d+$/;
const NUMBER_LITERAL = /^-?\d+(\.\d+)?([eE][+-]?\d+)?$/;

function isObject(value: unknown): value is Json {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** Append one reference token to a JSON Pointer (RFC 6901 escaping). */
export function joinPointer(base: string, token: string | number): string {
  return `${base}/${String(token).replace(/~/g, '~0').replace(/\//g, '~1')}`;
}

function show(value: unknown): string {
  return JSON.stringify(value);
}

/** A key that distinguishes JSON values by type and content (`1`, `true` and `"1"` all differ). */
function canonicalKey(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonicalKey).join(',')}]`;
  if (isObject(value)) {
    return `{${Object.keys(value)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${canonicalKey(value[key])}`)
      .join(',')}}`;
  }
  return JSON.stringify(value) ?? 'undefined';
}

/**
 * The number a string spells for a schema of `type`, or `undefined` when it spells none.
 *
 * Only plain decimal literals are read: `"NaN"`, `"Infinity"`, hex, an empty string and an integer
 * too large to be exact are all left as they are.
 */
function numberFromString(value: string, type: 'integer' | 'number'): number | undefined {
  const text = value.trim();
  if (!(type === 'integer' ? INTEGER_LITERAL : NUMBER_LITERAL).test(text)) return undefined;
  const parsed = Number(text);
  if (!Number.isFinite(parsed)) return undefined;
  if (type === 'integer' && !Number.isSafeInteger(parsed)) return undefined;
  return parsed;
}

function booleanFromString(value: unknown): boolean | undefined {
  if (typeof value !== 'string') return undefined;
  const text = value.trim().toLowerCase();
  if (text === 'true') return true;
  if (text === 'false') return false;
  return undefined;
}

// ---------------------------------------------------------------------------------------------
// Schema rules. Each takes one Schema Object and changes only that object's own keywords.
// ---------------------------------------------------------------------------------------------

type SchemaRule = (schema: Json, pointer: string, position: SchemaPosition, walk: Walk) => void;

/** `allOf: {"0": {…}, "1": {…}}` (a list serialised as an index-keyed map) becomes a list. */
const indexedCompositorRule: SchemaRule = (schema, pointer, _position, walk) => {
  for (const key of COMPOSITOR_KEYS) {
    const value = schema[key];
    if (!isObject(value)) continue;
    const indexes = Object.keys(value);
    if (!indexes.length || !indexes.every((index) => /^\d+$/.test(index) && isObject(value[index]))) continue;
    const list = indexes.sort((a, b) => Number(a) - Number(b)).map((index) => value[index]);
    schema[key] = list;
    walk.warnings.push({
      code: CODE_INDEXED_COMPOSITOR,
      message: `Converted the index-keyed ${key} map to a list of ${list.length} schema(s).`,
      pointer: joinPointer(pointer, key),
    });
  }
};

/** Swagger's `type: file` in a Schema Object, where it is not a JSON Schema type: string / binary. */
const legacyFileTypeRule: SchemaRule = (schema, pointer, position, walk) => {
  if (position.swagger2Inline || schema.type !== 'file') return;
  schema.type = 'string';
  schema.format = 'binary';
  walk.warnings.push({
    code: CODE_LEGACY_FILE_TYPE,
    message: "Schema type 'file' is not a JSON Schema type; stored as type 'string' with format 'binary'.",
    pointer: joinPointer(pointer, 'type'),
  });
};

/** `"true"` / `"false"` as the default or the enum members of a `type: boolean` schema. */
const booleanLiteralRule: SchemaRule = (schema, pointer, _position, walk) => {
  if (schema.type !== 'boolean') return;
  const parsedDefault = booleanFromString(schema.default);
  if (parsedDefault !== undefined) {
    walk.warnings.push({
      code: CODE_BOOLEAN_LITERAL,
      message: `Boolean schema default ${show(schema.default)} was stored as ${parsedDefault}.`,
      pointer: joinPointer(pointer, 'default'),
    });
    schema.default = parsedDefault;
  }
  const members = schema.enum;
  if (Array.isArray(members) && members.some((member) => typeof member === 'string')) {
    const parsed = members.map((member) => (typeof member === 'boolean' ? member : booleanFromString(member)));
    if (parsed.every((member) => member !== undefined)) {
      walk.warnings.push({
        code: CODE_BOOLEAN_LITERAL,
        message: `Boolean schema enum ${show(members)} was stored as ${show(parsed)}.`,
        pointer: joinPointer(pointer, 'enum'),
      });
      schema.enum = parsed;
    }
  }
};

/**
 * A numeric literal written as a string, as the default or the enum members of a schema whose one
 * declared type is `integer` or `number`. A schema with several types (`type: [string, integer]`)
 * accepts the string as it is, so it is left alone.
 */
const numericLiteralRule: SchemaRule = (schema, pointer, _position, walk) => {
  const type = schema.type;
  if (type !== 'integer' && type !== 'number') return;
  if (typeof schema.default === 'string') {
    const parsed = numberFromString(schema.default, type);
    if (parsed !== undefined) {
      walk.warnings.push({
        code: CODE_DEFAULT_TYPE_COERCION,
        message: `Schema default ${show(schema.default)} was stored as the ${type} ${parsed}, the schema's declared type.`,
        pointer: joinPointer(pointer, 'default'),
      });
      schema.default = parsed;
    }
  }
  const members = schema.enum;
  if (Array.isArray(members) && members.some((member) => typeof member === 'string')) {
    const parsed = members.map((member) => (typeof member === 'string' ? numberFromString(member, type) : member));
    // All or nothing: an enum with one member that is no number is not a mistyped numeric enum.
    if (parsed.every((member) => member !== undefined)) {
      walk.warnings.push({
        code: CODE_ENUM_TYPE_COERCION,
        message: `Schema enum ${show(members)} was stored as ${show(parsed)}, the schema's declared type ${type}.`,
        pointer: joinPointer(pointer, 'enum'),
      });
      schema.enum = parsed;
    }
  }
};

/** Repeated `enum` members. Members are compared by type and value, so `1` and `true` both stay. */
const enumDuplicateRule: SchemaRule = (schema, pointer, _position, walk) => {
  const members = schema.enum;
  if (!Array.isArray(members) || members.length < 2) return;
  const seen = new Set<string>();
  const unique = members.filter((member) => {
    const key = canonicalKey(member);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  if (unique.length === members.length) return;
  schema.enum = unique;
  walk.warnings.push({
    code: CODE_ENUM_DEDUPLICATED,
    message: `Removed ${members.length - unique.length} repeated enum member(s); ${unique.length} remain.`,
    pointer: joinPointer(pointer, 'enum'),
  });
};

/** `required: []` says nothing and is invalid in OpenAPI 3.0. A non-empty list is never changed. */
const emptyRequiredRule: SchemaRule = (schema, pointer, position, walk) => {
  if (position.swagger2Inline) return;
  if (!Array.isArray(schema.required) || schema.required.length) return;
  delete schema.required;
  walk.warnings.push({
    code: CODE_REQUIRED_NORMALIZED,
    message: 'Removed an empty required list.',
    pointer: joinPointer(pointer, 'required'),
  });
};

/** The schema rules, in the order they run on each Schema Object. */
export const SCHEMA_RULES: ReadonlyArray<{ code: string; apply: SchemaRule }> = [
  { code: CODE_INDEXED_COMPOSITOR, apply: indexedCompositorRule },
  { code: CODE_LEGACY_FILE_TYPE, apply: legacyFileTypeRule },
  { code: CODE_BOOLEAN_LITERAL, apply: booleanLiteralRule },
  { code: CODE_DEFAULT_TYPE_COERCION, apply: numericLiteralRule },
  { code: CODE_ENUM_DEDUPLICATED, apply: enumDuplicateRule },
  { code: CODE_REQUIRED_NORMALIZED, apply: emptyRequiredRule },
];

// ---------------------------------------------------------------------------------------------
// The walk.
// ---------------------------------------------------------------------------------------------

/** True when the walk may enter `node`; reports the depth limit once and refuses past it. */
function enter(node: unknown, pointer: string, depth: number, walk: Walk): node is Json {
  if (!isObject(node)) return false;
  if (depth > MAX_NORMALIZATION_DEPTH) {
    if (!walk.depthLimitReported) {
      walk.depthLimitReported = true;
      walk.warnings.push({
        code: CODE_DEPTH_LIMIT,
        message: `The document nests deeper than ${MAX_NORMALIZATION_DEPTH} levels; nothing below this point was normalised.`,
        pointer,
      });
    }
    return false;
  }
  if (walk.seen.has(node)) return false;
  walk.seen.add(node);
  return true;
}

const OPENAPI_SCHEMA: SchemaPosition = { swagger2Inline: false };
const SWAGGER2_INLINE: SchemaPosition = { swagger2Inline: true };

/** Normalise one Schema Object and the schemas it holds. Never enters example or default values. */
function visitSchema(node: unknown, pointer: string, depth: number, walk: Walk, position = OPENAPI_SCHEMA): void {
  if (!enter(node, pointer, depth, walk)) return;
  for (const rule of SCHEMA_RULES) rule.apply(node, pointer, position, walk);

  // A Swagger 2 `items` object under an inline parameter is inline too; everything else is a schema.
  const below = position.swagger2Inline ? SWAGGER2_INLINE : OPENAPI_SCHEMA;
  for (const key of SCHEMA_MAP_KEYS) {
    const map = node[key];
    if (!isObject(map)) continue;
    const mapPointer = joinPointer(pointer, key);
    for (const name of Object.keys(map)) visitSchema(map[name], joinPointer(mapPointer, name), depth + 1, walk);
  }
  for (const key of SINGLE_SCHEMA_KEYS) visitSchema(node[key], joinPointer(pointer, key), depth + 1, walk);
  for (const key of [...COMPOSITOR_KEYS, 'prefixItems']) {
    const list = node[key];
    if (!Array.isArray(list)) continue;
    const listPointer = joinPointer(pointer, key);
    list.forEach((item, index) => visitSchema(item, joinPointer(listPointer, index), depth + 1, walk));
  }
  const items = node.items;
  if (Array.isArray(items)) {
    const itemsPointer = joinPointer(pointer, 'items');
    items.forEach((item, index) => visitSchema(item, joinPointer(itemsPointer, index), depth + 1, walk, below));
  } else {
    visitSchema(items, joinPointer(pointer, 'items'), depth + 1, walk, below);
  }
}

/** `"true"` / `"false"` in a field OpenAPI defines as a boolean (`required`, `deprecated`, …). */
function coerceBooleanFields(node: Json, fields: string[], pointer: string, walk: Walk): void {
  for (const field of fields) {
    const parsed = booleanFromString(node[field]);
    if (parsed === undefined) continue;
    walk.warnings.push({
      code: CODE_BOOLEAN_FIELD,
      message: `${field} was the string ${show(node[field])}; stored as the boolean ${parsed}.`,
      pointer: joinPointer(pointer, field),
    });
    node[field] = parsed;
  }
}

function visitMap(
  map: unknown,
  pointer: string,
  depth: number,
  walk: Walk,
  visit: (node: unknown, pointer: string, depth: number, walk: Walk) => void,
): void {
  if (!isObject(map)) return;
  for (const name of Object.keys(map)) visit(map[name], joinPointer(pointer, name), depth + 1, walk);
}

function visitList(
  list: unknown,
  pointer: string,
  depth: number,
  walk: Walk,
  visit: (node: unknown, pointer: string, depth: number, walk: Walk) => void,
): void {
  if (!Array.isArray(list)) return;
  list.forEach((item, index) => visit(item, joinPointer(pointer, index), depth + 1, walk));
}

function visitMediaType(node: unknown, pointer: string, depth: number, walk: Walk): void {
  if (!enter(node, pointer, depth, walk)) return;
  visitSchema(node.schema, joinPointer(pointer, 'schema'), depth + 1, walk);
  visitSchema(node.itemSchema, joinPointer(pointer, 'itemSchema'), depth + 1, walk);
  const encoding = node.encoding;
  if (!isObject(encoding)) return;
  for (const name of Object.keys(encoding)) {
    const entry = encoding[name];
    if (!isObject(entry)) continue;
    const entryPointer = joinPointer(joinPointer(pointer, 'encoding'), name);
    visitMap(entry.headers, joinPointer(entryPointer, 'headers'), depth + 2, walk, visitHeader);
  }
}

/** An OpenAPI 3 Parameter or Header Object: boolean fields, then `schema` and `content`. */
function visitParameterLike(node: unknown, fields: string[], pointer: string, depth: number, walk: Walk): void {
  if (!enter(node, pointer, depth, walk)) return;
  coerceBooleanFields(node, fields, pointer, walk);
  visitSchema(node.schema, joinPointer(pointer, 'schema'), depth + 1, walk);
  visitMap(node.content, joinPointer(pointer, 'content'), depth + 1, walk, visitMediaType);
}

function visitParameter(node: unknown, pointer: string, depth: number, walk: Walk): void {
  visitParameterLike(node, PARAMETER_BOOLEAN_FIELDS, pointer, depth, walk);
}

function visitHeader(node: unknown, pointer: string, depth: number, walk: Walk): void {
  visitParameterLike(node, HEADER_BOOLEAN_FIELDS, pointer, depth, walk);
}

function visitRequestBody(node: unknown, pointer: string, depth: number, walk: Walk): void {
  if (!enter(node, pointer, depth, walk)) return;
  coerceBooleanFields(node, ['required'], pointer, walk);
  visitMap(node.content, joinPointer(pointer, 'content'), depth + 1, walk, visitMediaType);
}

function visitResponse(node: unknown, pointer: string, depth: number, walk: Walk): void {
  if (!enter(node, pointer, depth, walk)) return;
  visitMap(node.headers, joinPointer(pointer, 'headers'), depth + 1, walk, visitHeader);
  visitMap(node.content, joinPointer(pointer, 'content'), depth + 1, walk, visitMediaType);
}

function visitCallback(node: unknown, pointer: string, depth: number, walk: Walk): void {
  visitMap(node, pointer, depth, walk, visitPathItem);
}

function visitOperation(node: unknown, pointer: string, depth: number, walk: Walk): void {
  if (!enter(node, pointer, depth, walk)) return;
  coerceBooleanFields(node, ['deprecated'], pointer, walk);
  visitList(node.parameters, joinPointer(pointer, 'parameters'), depth + 1, walk, visitParameter);
  visitRequestBody(node.requestBody, joinPointer(pointer, 'requestBody'), depth + 1, walk);
  visitMap(node.responses, joinPointer(pointer, 'responses'), depth + 1, walk, visitResponse);
  visitMap(node.callbacks, joinPointer(pointer, 'callbacks'), depth + 1, walk, visitCallback);
}

function visitPathItem(node: unknown, pointer: string, depth: number, walk: Walk): void {
  if (!enter(node, pointer, depth, walk)) return;
  visitList(node.parameters, joinPointer(pointer, 'parameters'), depth + 1, walk, visitParameter);
  for (const method of OPERATION_METHODS) visitOperation(node[method], joinPointer(pointer, method), depth + 1, walk);
  visitMap(node.additionalOperations, joinPointer(pointer, 'additionalOperations'), depth + 1, walk, visitOperation);
}

/** A Swagger 2 Parameter Object: a body parameter holds a schema, any other is schema-like itself. */
function visitSwagger2Parameter(node: unknown, pointer: string, depth: number, walk: Walk): void {
  if (!isObject(node)) return;
  coerceBooleanFields(node, ['required', 'allowEmptyValue'], pointer, walk);
  if (node.in === 'body') {
    if (enter(node, pointer, depth, walk)) visitSchema(node.schema, joinPointer(pointer, 'schema'), depth + 1, walk);
    return;
  }
  visitSchema(node, pointer, depth, walk, SWAGGER2_INLINE);
}

function visitSwagger2Header(node: unknown, pointer: string, depth: number, walk: Walk): void {
  visitSchema(node, pointer, depth, walk, SWAGGER2_INLINE);
}

function visitSwagger2Response(node: unknown, pointer: string, depth: number, walk: Walk): void {
  if (!enter(node, pointer, depth, walk)) return;
  visitSchema(node.schema, joinPointer(pointer, 'schema'), depth + 1, walk);
  visitMap(node.headers, joinPointer(pointer, 'headers'), depth + 1, walk, visitSwagger2Header);
}

function visitSwagger2PathItem(node: unknown, pointer: string, depth: number, walk: Walk): void {
  if (!enter(node, pointer, depth, walk)) return;
  visitList(node.parameters, joinPointer(pointer, 'parameters'), depth + 1, walk, visitSwagger2Parameter);
  for (const method of OPERATION_METHODS) {
    const operation = node[method];
    const operationPointer = joinPointer(pointer, method);
    if (!enter(operation, operationPointer, depth + 1, walk)) continue;
    coerceBooleanFields(operation, ['deprecated'], operationPointer, walk);
    visitList(operation.parameters, joinPointer(operationPointer, 'parameters'), depth + 2, walk, visitSwagger2Parameter);
    visitMap(operation.responses, joinPointer(operationPointer, 'responses'), depth + 2, walk, visitSwagger2Response);
  }
}

function walkSwagger2(document: Json, walk: Walk): void {
  visitMap(document.definitions, '/definitions', 1, walk, visitSchema);
  visitMap(document.parameters, '/parameters', 1, walk, visitSwagger2Parameter);
  visitMap(document.responses, '/responses', 1, walk, visitSwagger2Response);
  visitMap(document.paths, '/paths', 1, walk, visitSwagger2PathItem);
}

function walkOpenApi3(document: Json, walk: Walk): void {
  const components = document.components;
  if (isObject(components)) {
    visitMap(components.schemas, '/components/schemas', 2, walk, visitSchema);
    visitMap(components.parameters, '/components/parameters', 2, walk, visitParameter);
    visitMap(components.headers, '/components/headers', 2, walk, visitHeader);
    visitMap(components.requestBodies, '/components/requestBodies', 2, walk, visitRequestBody);
    visitMap(components.responses, '/components/responses', 2, walk, visitResponse);
    visitMap(components.callbacks, '/components/callbacks', 2, walk, visitCallback);
    visitMap(components.pathItems, '/components/pathItems', 2, walk, visitPathItem);
  }
  visitMap(document.paths, '/paths', 1, walk, visitPathItem);
  visitMap(document.webhooks, '/webhooks', 1, walk, visitPathItem);
}

/**
 * A deep copy of a parsed document. A node reached twice (a YAML anchor) stays one node in the
 * copy, so a cyclic document copies without looping.
 */
function cloneJson(value: unknown, copies: Map<object, unknown>): unknown {
  if (typeof value !== 'object' || value === null) return value;
  const known = copies.get(value);
  if (known !== undefined) return known;
  if (Array.isArray(value)) {
    const list: unknown[] = [];
    copies.set(value, list);
    for (const item of value) list.push(cloneJson(item, copies));
    return list;
  }
  if (!isObject(value) || value instanceof Date) return value;
  const copy: Json = {};
  copies.set(value, copy);
  for (const key of Object.keys(value)) copy[key] = cloneJson(value[key], copies);
  return copy;
}

/**
 * Normalise an OpenAPI 3.x or Swagger 2.0 document.
 *
 * @param document - The parsed document. It is never changed: when a rule applies, a copy is
 *   normalised and returned.
 * @returns The document to import and one warning per change. A value that is not an OpenAPI or
 *   Swagger mapping is returned as it is, with no warnings.
 */
export function normalizeOpenApiDocument<T>(document: T): DocumentNormalizationResult<T> {
  if (!isObject(document)) return { document, warnings: [] };
  const isSwagger2 = typeof document.swagger === 'string' && document.swagger.trim().startsWith('2.');
  if (!isSwagger2 && typeof document.openapi !== 'string') return { document, warnings: [] };

  const walk: Walk = { warnings: [], seen: new WeakSet(), depthLimitReported: false };
  let copy: Json;
  try {
    copy = cloneJson(document, new Map()) as Json;
  } catch (error) {
    // Nested too deeply to copy on the call stack: import it as written, and say so.
    if (!(error instanceof RangeError)) throw error;
    walk.warnings.push({
      code: CODE_DEPTH_LIMIT,
      message: 'The document nests too deeply to be normalised; it was imported as written.',
      pointer: '',
    });
    return { document, warnings: walk.warnings };
  }
  if (isSwagger2) walkSwagger2(copy, walk);
  else walkOpenApi3(copy, walk);
  // Nothing changed: hand back the caller's own object, so an unchanged import is exactly as before.
  const changed = walk.warnings.some((warning) => warning.code !== CODE_DEPTH_LIMIT);
  return { document: changed ? (copy as T) : document, warnings: walk.warnings };
}

/** One import job event for a normalisation warning. */
export interface NormalizationEvent {
  code: string;
  message: string;
  /** `pointer`: where the change was made. Read by clients as the warning's path. */
  context: { pointer: string } | { omitted: number };
}

/**
 * The import job events that report `warnings`: one per warning, up to `limit`, then one event
 * that counts the rest, so a document with thousands of repeats cannot flood the job's event log.
 *
 * @param warnings - What {@link normalizeOpenApiDocument} returned.
 * @param limit - How many warnings are reported one by one.
 * @returns The events, in document order.
 */
export function normalizationEvents(
  warnings: DocumentNormalizationWarning[],
  limit = MAX_NORMALIZATION_EVENTS,
): NormalizationEvent[] {
  const events: NormalizationEvent[] = warnings.slice(0, limit).map((warning) => ({
    code: warning.code,
    message: warning.message,
    context: { pointer: warning.pointer },
  }));
  const omitted = warnings.length - events.length;
  if (omitted > 0) {
    events.push({
      code: CODE_WARNINGS_TRUNCATED,
      message: `${omitted} more normalisation change(s) were made and are not listed.`,
      context: { omitted },
    });
  }
  return events;
}
