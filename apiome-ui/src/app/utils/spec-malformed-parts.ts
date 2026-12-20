/**
 * Malformed parts of a specification, left out before it is analyzed (RCU-56, #7860).
 *
 * A YAML key with nothing after it parses as `null`, so one empty schema, property, path or
 * operation used to stop the whole import with "Cannot read properties of null". Such a part is
 * left out of the document and reported, and everything else is analyzed and imported.
 *
 * Boolean schemas (`true` / `false`) are valid JSON Schema and are kept.
 */

/** Plain-object view of a node. */
type Json = Record<string, unknown>;

/** A part that was left out. */
export interface MalformedPart {
  /** What it is, for the message: `schema "Pet"`, `property "name" of "Pet"`, `path "/pets"`. */
  label: string;
  /** Where it is, as `components/schemas/Pet`. */
  path: string;
}

/** Result of {@link dropMalformedParts}. */
export interface MalformedPartsResult {
  /** The document without its malformed parts; the input itself when it has none. */
  document: unknown;
  /** What was left out, in document order. */
  dropped: MalformedPart[];
}

/** Keys of a path item that hold an operation. */
const OPERATION_KEYS = new Set(['get', 'put', 'post', 'delete', 'options', 'head', 'patch', 'trace', 'query']);

/** Schema keywords that hold a list of schemas. */
const SCHEMA_LIST_KEYWORDS = ['allOf', 'oneOf', 'anyOf'] as const;

function isPlainObject(value: unknown): value is Json {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** Whether a value can stand where a schema is expected. */
function isSchema(value: unknown): boolean {
  return isPlainObject(value) || typeof value === 'boolean';
}

/** Return `node` with `key` set to `value`, or removed when `value` is undefined; `node` is not changed. */
function withKey(node: Json, key: string, value: unknown): Json {
  if (value !== undefined) return { ...node, [key]: value };
  const copy = { ...node };
  delete copy[key];
  return copy;
}

/**
 * Leave out the schemas, properties, path items and operations that are not objects.
 *
 * @param document - the parsed document. It is not changed.
 * @returns the document to analyze and import, and what was left out of it.
 */
export function dropMalformedParts(document: unknown): MalformedPartsResult {
  const dropped: MalformedPart[] = [];
  /** Schemas already cleaned: YAML aliases share nodes, and an alias may point at its own parent. */
  const cleaned = new Map<object, unknown>();

  /** Clean every entry of a name → value map, leaving out the ones `isValid` refuses. */
  const cleanMap = (
    map: Json,
    path: string,
    labelOf: (name: string) => string,
    isValid: (value: unknown, name: string) => boolean,
    cleanValue: (value: unknown, name: string, path: string) => unknown
  ): Json => {
    let result: Json | null = null;
    for (const [name, value] of Object.entries(map)) {
      const valuePath = `${path}/${name}`;
      if (!isValid(value, name)) {
        dropped.push({ label: labelOf(name), path: valuePath });
        result ??= { ...map };
        delete result[name];
        continue;
      }
      const next = cleanValue(value, name, valuePath);
      if (next !== value) {
        result ??= { ...map };
        result[name] = next;
      }
    }
    return result ?? map;
  };

  /** Clean a schema and the schemas nested in it. `owner` is the named schema, for the messages. */
  const cleanSchema = (schema: unknown, owner: string, path: string): unknown => {
    if (!isPlainObject(schema)) return schema;
    if (cleaned.has(schema)) return cleaned.get(schema);
    cleaned.set(schema, schema);

    let result = schema;
    if (schema.properties !== undefined && schema.properties !== null) {
      const properties = isPlainObject(schema.properties)
        ? cleanMap(
            schema.properties,
            `${path}/properties`,
            (name) => `property "${name}" of "${owner}"`,
            isSchema,
            (value, _name, valuePath) => cleanSchema(value, owner, valuePath)
          )
        : undefined;
      if (properties === undefined) dropped.push({ label: `properties of "${owner}"`, path: `${path}/properties` });
      if (properties !== schema.properties) result = withKey(result, 'properties', properties);
    }
    if (schema.items === null) {
      dropped.push({ label: `items of "${owner}"`, path: `${path}/items` });
      result = withKey(result, 'items', undefined);
    } else if (isPlainObject(schema.items)) {
      const items = cleanSchema(schema.items, owner, `${path}/items`);
      if (items !== schema.items) result = withKey(result, 'items', items);
    }
    for (const keyword of SCHEMA_LIST_KEYWORDS) {
      const list = schema[keyword];
      if (!Array.isArray(list)) continue;
      const next: unknown[] = [];
      list.forEach((item, index) => {
        const itemPath = `${path}/${keyword}/${index}`;
        if (isSchema(item)) next.push(cleanSchema(item, owner, itemPath));
        else dropped.push({ label: `${keyword} entry ${index + 1} of "${owner}"`, path: itemPath });
      });
      if (next.length !== list.length || next.some((item, index) => item !== list[index])) {
        result = withKey(result, keyword, next);
      }
    }
    cleaned.set(schema, result);
    return result;
  };

  /** Clean a name → schema map that sits at `container[key]`. */
  const cleanSchemaMap = (container: Json, key: string, path: string): Json => {
    const map = container[key];
    if (map === undefined || map === null) return container;
    if (!isPlainObject(map)) {
      dropped.push({ label: 'list of schemas', path });
      return withKey(container, key, undefined);
    }
    const next = cleanMap(
      map,
      path,
      (name) => `schema "${name}"`,
      isSchema,
      (value, name, valuePath) => cleanSchema(value, name, valuePath)
    );
    return next === map ? container : withKey(container, key, next);
  };

  if (!isPlainObject(document)) return { document, dropped };

  let result = document;
  if (isPlainObject(result.components)) {
    const components = cleanSchemaMap(result.components, 'schemas', 'components/schemas');
    if (components !== result.components) result = withKey(result, 'components', components);
  }
  result = cleanSchemaMap(result, 'definitions', 'definitions');
  result = cleanSchemaMap(result, '$defs', '$defs');
  if (typeof result.$schema === 'string') {
    // A JSON Schema document is itself a schema.
    result = cleanSchema(result, typeof result.title === 'string' ? result.title : 'root', '') as Json;
  }

  if (result.paths !== undefined && result.paths !== null) {
    const paths = isPlainObject(result.paths)
      ? cleanMap(
          result.paths,
          'paths',
          (name) => `path "${name}"`,
          (value, name) => name.startsWith('x-') || isPlainObject(value),
          (item, pathName, itemPath) =>
            pathName.startsWith('x-')
              ? item
              : cleanMap(
                  item as Json,
                  itemPath,
                  (method) => `operation ${method.toUpperCase()} ${pathName}`,
                  (value, method) => !OPERATION_KEYS.has(method) || isPlainObject(value),
                  (value) => value
                )
        )
      : undefined;
    if (paths === undefined) dropped.push({ label: 'list of paths', path: 'paths' });
    if (paths !== result.paths) result = withKey(result, 'paths', paths);
  }

  return { document: result, dropped };
}
