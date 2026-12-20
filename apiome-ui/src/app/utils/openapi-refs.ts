/**
 * `$ref` reading for the OpenAPI importer (RCU-68, #7872).
 *
 * A `$ref` is a URI reference whose fragment is a JSON Pointer, so a name inside it may be
 * percent-encoded (`Page%C2%ABFoo%C2%BB`) and has `/` and `~` written as `~1` and `~0`. Every
 * importer module reads, resolves and rewrites local references here, so they all agree on which
 * component a `$ref` names.
 *
 * Only references within the document (`#/...`) are read. One that points at another document
 * (`./common.yaml#/components/schemas/X`) names nothing here, even when this document has a
 * component of the same name.
 */

import { applyRefSiblingOverrides } from './openapi-self-references';

/** The pointer every component schema reference starts with. */
const SCHEMA_POINTER = '#/components/schemas/';

/** Whether a value is a non-array object. */
function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/**
 * Decode one segment of a `$ref`'s pointer.
 *
 * @param segment - the segment as written.
 * @returns the member name; a malformed percent escape is taken literally.
 */
function decodeSegment(segment: string): string {
  let decoded = segment;
  try {
    decoded = decodeURIComponent(segment);
  } catch {
    // Not valid percent-encoding (`100%`): the name was written raw.
  }
  return decoded.replace(/~1/g, '/').replace(/~0/g, '~');
}

/**
 * Split a local `$ref` into its decoded pointer segments.
 *
 * @param ref - a `$ref` value.
 * @returns the segments (`[]` for `#`), or null when the value is not a local pointer.
 */
function localPointerSegments(ref: unknown): string[] | null {
  if (ref === '#') return [];
  if (typeof ref !== 'string' || !ref.startsWith('#/')) return null;
  return ref.slice(2).split('/').map(decodeSegment);
}

/**
 * The component schema a `$ref` names or points into.
 *
 * @param ref - a `$ref` value.
 * @returns the decoded schema name, or null when the value is not a local schema reference.
 */
export function schemaNameFromRef(ref: unknown): string | null {
  const segments = localPointerSegments(ref);
  return segments?.[0] === 'components' && segments[1] === 'schemas' ? segments[2] || null : null;
}

/**
 * The component schema a `$ref` names as a whole, for linking the reference to a class.
 *
 * @param ref - a `$ref` value.
 * @returns the decoded schema name, or null when the value is not a local schema reference or
 *   points at a part of the schema (`#/components/schemas/Pet/properties/name`).
 */
export function wholeSchemaNameFromRef(ref: unknown): string | null {
  return localPointerSegments(ref)?.length === 3 ? schemaNameFromRef(ref) : null;
}

/**
 * The schema a local `$ref` names, wherever the document keeps its schemas.
 *
 * @param ref - a `$ref` value.
 * @returns the component schema's name, else the pointer's last segment decoded
 *   (`#/definitions/Pet`, `#/$defs/Pet`); null when the value is not a local reference.
 */
export function localSchemaName(ref: unknown): string | null {
  return schemaNameFromRef(ref) ?? (localPointerSegments(ref)?.pop() || null);
}

/**
 * Write the `$ref` of a component schema; {@link schemaNameFromRef} reads it back.
 *
 * Only what the pointer needs is escaped, so other names stay readable.
 *
 * @param name - the schema name.
 * @returns the local reference.
 */
export function schemaRef(name: string): string {
  return SCHEMA_POINTER + name.replace(/%/g, '%25').replace(/~/g, '~0').replace(/\//g, '~1');
}

/**
 * Point a `$ref` at a schema's new name.
 *
 * @param ref - a `$ref` value.
 * @param names - new schema names, by old name.
 * @returns the rewritten reference (any pointer below the schema is kept), or the reference as
 *   written when it is not a local reference to a renamed schema.
 */
export function renameSchemaRef(ref: string, names: ReadonlyMap<string, string>): string {
  const name = schemaNameFromRef(ref);
  const renamed = name === null ? undefined : names.get(name);
  if (renamed === undefined) return ref;
  const rest = ref.slice(SCHEMA_POINTER.length).split('/').slice(1);
  return [schemaRef(renamed), ...rest].join('/');
}

/**
 * Rewrite the `$ref` of a property's data, and of its `items`, to the schemas' new names.
 *
 * @param data - the property data.
 * @param names - new schema names, by old name.
 * @returns a copy with the references rewritten; a value that is not an object is returned as is.
 */
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- property data is untyped JSON Schema
export function renameSchemaRefsInData(data: any, names: ReadonlyMap<string, string>): any {
  if (!data || typeof data !== 'object') return data;
  const result = { ...data };
  if (typeof result.$ref === 'string') result.$ref = renameSchemaRef(result.$ref, names);
  if (typeof result.items?.$ref === 'string') {
    result.items = { ...result.items, $ref: renameSchemaRef(result.items.$ref, names) };
  }
  return result;
}

/**
 * Read what a local `$ref` points at.
 *
 * @param doc - the document.
 * @param ref - a `$ref` value.
 * @returns the value at the pointer, or undefined when the reference is not local or nothing is there.
 */
export function resolveLocalPointer(doc: unknown, ref: unknown): unknown {
  const segments = localPointerSegments(ref);
  if (!segments) return undefined;
  let node: unknown = doc;
  for (const segment of segments) {
    if (typeof node !== 'object' || node === null || !Object.hasOwn(node, segment)) return undefined;
    node = (node as Record<string, unknown>)[segment];
  }
  return node;
}

/**
 * Replace a Reference Object with the component it points at, following a chain of references.
 *
 * A `summary` / `description` beside a `$ref` overrides the component's own (OA6, #3503). The
 * document is never changed.
 *
 * @param doc - the document.
 * @param node - a component written in place, or a Reference Object.
 * @returns the component; undefined when a reference leads nowhere, to another document, back to
 *   itself, or to something that is not an object.
 */
export function resolveRefs(doc: unknown, node: unknown): Record<string, unknown> | undefined {
  const references: Record<string, unknown>[] = [];
  const seen = new Set<string>();
  let current = node;
  while (isObject(current) && typeof current.$ref === 'string') {
    if (seen.has(current.$ref)) return undefined;
    seen.add(current.$ref);
    references.push(current);
    current = resolveLocalPointer(doc, current.$ref);
  }
  if (!isObject(current)) return undefined;
  // The outermost reference is applied last: it is the one nearest the use.
  return references.reduceRight((target, reference) => applyRefSiblingOverrides(target, reference), current);
}

/**
 * Replace a Path Item that has a `$ref` with the path item it points at.
 *
 * Unlike a Reference Object, a Path Item may declare other fields beside its `$ref`; they are kept
 * and win over the referenced ones.
 *
 * @param doc - the document.
 * @param pathItem - the Path Item Object.
 * @param seen - references already followed.
 * @returns the merged path item and, when a reference could not be followed, that reference.
 */
export function resolvePathItem(
  doc: unknown,
  pathItem: Record<string, unknown>,
  seen: ReadonlySet<string> = new Set(),
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- a path item is walked untyped
): { pathItem: Record<string, any>; unresolved?: string } {
  const { $ref: ref, ...own } = pathItem;
  if (typeof ref !== 'string') return { pathItem };
  const target = seen.has(ref) ? undefined : resolveLocalPointer(doc, ref);
  if (!isObject(target)) return { pathItem: own, unresolved: ref };
  const resolved = resolvePathItem(doc, target, new Set([...seen, ref]));
  return { ...resolved, pathItem: { ...resolved.pathItem, ...own } };
}

/**
 * List the `$ref`s that point at another document.
 *
 * @param node - a document or any part of one.
 * @returns the distinct references, as written, in document order.
 */
export function collectExternalRefs(node: unknown): string[] {
  const external = new Set<string>();
  // YAML aliases share nodes, and may even make a cycle.
  const visited = new Set<object>();
  const walk = (value: unknown): void => {
    if (!value || typeof value !== 'object' || visited.has(value)) return;
    visited.add(value);
    const ref = (value as Record<string, unknown>).$ref;
    if (typeof ref === 'string' && ref && !ref.startsWith('#')) external.add(ref);
    Object.values(value).forEach(walk);
  };
  walk(node);
  return [...external];
}

/**
 * Import warning for references that point at another document.
 *
 * @param refs - the references, as written (see {@link collectExternalRefs}).
 * @returns the warning, or undefined when there are none.
 */
export function describeExternalRefs(refs: readonly string[]): string | undefined {
  if (refs.length === 0) return undefined;
  const [subject, kept] =
    refs.length === 1 ? ['1 reference points', 'it is kept'] : [`${refs.length} references point`, 'they are kept'];
  return `${subject} outside this document (${refs.join(', ')}); ${kept} as written and not followed by the import.`;
}
