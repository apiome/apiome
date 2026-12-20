/**
 * Keeps `$ref`s pointing at imported classes whose name differs from their schema key (RCU-32, #7836).
 *
 * A class may be stored under another name than the key its schema has in the document: a `title` or
 * `x-class-name`, the class-name map, a naming convention, a prefix or suffix. The document's
 * references still spell the key, so before anything is written they are rewritten here to the class
 * name. References that name no class are listed, so the import can report them.
 */

import type { ParsedMediaTypeContent, ParsedParameter, ParsedPath } from '../../src/app/utils/openapi-import';
import type { NormalizedClass, NormalizedProperty } from './index';

/** The pointer every component schema reference starts with. */
const SCHEMA_POINTER = '#/components/schemas/';

/** Class names by the schema key they were imported from. */
export type SchemaClassNames = ReadonlyMap<string, string>;

/** A reference that names no class, and where it is written. */
export interface UnresolvedSchemaRef {
  /** The `$ref` as written. */
  ref: string;
  /** Where it is, e.g. `class "Order"` or `POST /orders request body`. */
  location: string;
}

/** Keywords whose value is data, not a schema: a `$ref` inside them is a literal. */
const DATA_KEYWORDS = new Set(['example', 'examples', 'default', 'enum', 'const']);

/** Keywords whose value maps free names to schemas, so a member's name is never a keyword. */
const SCHEMA_MAP_KEYWORDS = new Set(['properties', 'patternProperties', 'dependentSchemas', '$defs', 'definitions']);

/** Whether a value is a non-array object. */
function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/**
 * Read a component schema reference.
 *
 * @param ref - a `$ref` value.
 * @returns the schema key (percent and JSON Pointer escapes decoded) and the pointer below the
 *   schema (`''`, or `/properties/id`); null when the value is not a local schema reference.
 */
function readSchemaRef(ref: unknown): { key: string; rest: string } | null {
  if (typeof ref !== 'string' || !ref.startsWith(SCHEMA_POINTER)) return null;
  const pointer = ref.slice(SCHEMA_POINTER.length);
  const slash = pointer.indexOf('/');
  const segment = slash < 0 ? pointer : pointer.slice(0, slash);
  let key = segment;
  try {
    key = decodeURIComponent(segment);
  } catch {
    // Not valid percent-encoding (`100%`): the key was written raw.
  }
  return { key: key.replace(/~1/g, '/').replace(/~0/g, '~'), rest: slash < 0 ? '' : pointer.slice(slash) };
}

/**
 * Point a `$ref` at the class its schema was imported as.
 *
 * @param ref - a `$ref` value.
 * @param names - class names by schema key.
 * @returns the rewritten reference; the reference as written when its schema kept its key as name,
 *   was not imported, or the value is not a local schema reference.
 */
export function renameSchemaRef(ref: string, names: SchemaClassNames): string {
  const target = readSchemaRef(ref);
  const name = target ? names.get(target.key) : undefined;
  if (!target || name === undefined || name === target.key) return ref;
  const segment = name.replace(/%/g, '%25').replace(/~/g, '~0').replace(/\//g, '~1');
  return SCHEMA_POINTER + segment + target.rest;
}

/**
 * Map each imported schema's key to the class it became.
 *
 * When two schemas end up with the same class name the database keeps one class, the first; the
 * other's key is left out, so its references are reported instead of linked to the wrong class.
 *
 * @param classes - the normalized classes, under their final names.
 * @returns class names by schema key.
 */
export function buildSchemaClassNames(
  classes: readonly Pick<NormalizedClass, 'name' | 'originalSchemaKey'>[],
): Map<string, string> {
  const names = new Map<string, string>();
  const taken = new Set<string>();
  for (const { name, originalSchemaKey } of classes) {
    if (taken.has(name)) continue;
    taken.add(name);
    names.set(originalSchemaKey ?? name, name);
  }
  return names;
}

/**
 * Visit every `$ref` and `discriminator.mapping` value of a schema, at any depth.
 *
 * @param schema - a schema, or any value inside one.
 * @param replace - returns what to write in place of a reference (the same string to keep it).
 * @param isNameMap - whether `schema`'s members are free names rather than keywords.
 * @returns the schema itself when nothing changed, else a copy; the input is never mutated.
 */
function mapSchemaRefs<T>(schema: T, replace: (ref: string, isMapping: boolean) => string, isNameMap = false): T {
  if (Array.isArray(schema)) {
    const items = schema.map((item) => mapSchemaRefs(item, replace));
    return items.some((item, i) => item !== schema[i]) ? (items as T) : schema;
  }
  if (!isObject(schema)) return schema;

  const changes: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(schema)) {
    let next: unknown = value;
    if (isNameMap) {
      next = mapSchemaRefs(value, replace);
    } else if (key === '$ref' && typeof value === 'string') {
      next = replace(value, false);
    } else if (key === 'discriminator' && isObject(value) && isObject(value.mapping)) {
      const mapping = Object.entries(value.mapping).map(([k, v]) => [k, typeof v === 'string' ? replace(v, true) : v]);
      if (mapping.some(([k, v]) => v !== (value.mapping as Record<string, unknown>)[k as string])) {
        next = { ...value, mapping: Object.fromEntries(mapping) };
      }
    } else if (!DATA_KEYWORDS.has(key)) {
      next = mapSchemaRefs(value, replace, SCHEMA_MAP_KEYWORDS.has(key));
    }
    if (next !== value) changes[key] = next;
  }
  return Object.keys(changes).length > 0 ? { ...schema, ...changes } : schema;
}

/**
 * Rewrite every reference in a schema to the classes' names.
 *
 * `discriminator.mapping` values are rewritten too, whether written as a `$ref` or as a bare key.
 *
 * @param schema - a schema, or any value inside one.
 * @param names - class names by schema key.
 * @returns the schema itself when nothing changed, else a copy.
 */
export function renameSchemaRefs<T>(schema: T, names: SchemaClassNames): T {
  return mapSchemaRefs(schema, (ref, isMapping) =>
    isMapping && !ref.includes('/') ? names.get(ref) ?? ref : renameSchemaRef(ref, names),
  );
}

/**
 * Rewrite the references of a class: its properties at every depth, and its schema (`allOf`,
 * `oneOf`, `additionalProperties` …).
 *
 * @param cls - the class, with references as the document spells them.
 * @param names - class names by schema key.
 * @returns the class with its references rewritten.
 */
export function renameClassRefs(cls: NormalizedClass, names: SchemaClassNames): NormalizedClass {
  const renameProperty = (p: NormalizedProperty): NormalizedProperty => ({
    ...p,
    data: renameSchemaRefs(p.data, names),
    ...(p.children ? { children: p.children.map(renameProperty) } : {}),
  });
  return { ...cls, schema: renameSchemaRefs(cls.schema, names), properties: cls.properties?.map(renameProperty) };
}

/** Rewrites the schemas of a path's parameters, bodies, responses and headers. */
interface PathSchemaVisitor {
  /** A whole media type, which links to a class when it is a `$ref`. */
  content: (content: ParsedMediaTypeContent, location: string) => ParsedMediaTypeContent;
  /** Any other schema, or an object holding one (a header). */
  schema: <T>(schema: T, location: string) => T;
}

/**
 * Rebuild parsed paths, passing every schema they hold through a visitor.
 *
 * @param paths - the parsed paths.
 * @param visit - what to do with each schema.
 * @returns the rebuilt paths.
 */
function mapPathSchemas(paths: readonly ParsedPath[], visit: PathSchemaVisitor): ParsedPath[] {
  const parameters = (list: ParsedParameter[], location: string): ParsedParameter[] =>
    list.map((p) => (p.schema ? { ...p, schema: visit.schema(p.schema, `${location} parameter "${p.name}"`) } : p));
  const contents = (map: Record<string, ParsedMediaTypeContent>, location: string) =>
    Object.fromEntries(Object.entries(map).map(([type, content]) => [type, visit.content(content, location)]));

  return paths.map((path) => ({
    ...path,
    ...(path.parameters ? { parameters: parameters(path.parameters, path.path) } : {}),
    operations: path.operations.map((op) => {
      const where = `${op.method} ${path.path}`;
      return {
        ...op,
        parameters: parameters(op.parameters ?? [], where),
        ...(op.requestBody
          ? { requestBody: { ...op.requestBody, content: contents(op.requestBody.content, `${where} request body`) } }
          : {}),
        responses: Object.fromEntries(
          Object.entries(op.responses ?? {}).map(([status, response]) => [
            status,
            {
              ...response,
              ...(response.content ? { content: contents(response.content, `${where} response ${status}`) } : {}),
              ...(response.headers
                ? {
                    headers: Object.fromEntries(
                      Object.entries(response.headers).map(([name, header]) => [
                        name,
                        visit.schema(header, `${where} response ${status} header "${name}"`),
                      ]),
                    ),
                  }
                : {}),
            },
          ]),
        ),
      };
    }),
  }));
}

/**
 * Rewrite every schema reference in parsed paths to the classes' names.
 *
 * @param paths - paths parsed from the imported document.
 * @param names - class names by schema key.
 * @returns the paths, with request bodies, responses, parameters and headers pointing at the classes.
 */
export function renamePathRefs(paths: readonly ParsedPath[], names: SchemaClassNames): ParsedPath[] {
  return mapPathSchemas(paths, {
    content: (content) => ({
      ...content,
      ...(content.$ref ? { $ref: renameSchemaRef(content.$ref, names) } : {}),
      ...(content.schema ? { schema: renameSchemaRefs(content.schema, names) } : {}),
    }),
    schema: (schema) => renameSchemaRefs(schema, names),
  });
}

/** Collects unresolved references, each once per location. */
class UnresolvedRefs {
  private readonly found = new Map<string, UnresolvedSchemaRef>();

  /** @param classNames - the names of the classes a reference may point at. */
  constructor(private readonly classNames: ReadonlySet<string>) {}

  /** Record a reference. */
  add(ref: string, location: string): void {
    this.found.set(`${location}\n${ref}`, { ref, location });
  }

  /** Record the references inside a schema that name no class. */
  addFrom(schema: unknown, location: string): void {
    mapSchemaRefs(schema, (ref, isMapping) => {
      const target = isMapping ? null : readSchemaRef(ref);
      if (target && !this.classNames.has(target.key)) this.add(ref, location);
      return ref;
    });
  }

  /** @returns what was recorded, in document order. */
  list(): UnresolvedSchemaRef[] {
    return [...this.found.values()];
  }
}

/**
 * List the schema references in paths that name no class.
 *
 * A media type whose whole schema is a `$ref` links to a class, so any such reference that does not
 * name one is listed; elsewhere, only references to component schemas are.
 *
 * @param paths - the paths, after {@link renamePathRefs}.
 * @param classNames - the names of the version's classes.
 * @returns the unresolved references.
 */
export function findUnresolvedPathRefs(
  paths: readonly ParsedPath[],
  classNames: ReadonlySet<string>,
): UnresolvedSchemaRef[] {
  const unresolved = new UnresolvedRefs(classNames);
  mapPathSchemas(paths, {
    content: (content, location) => {
      if (content.$ref) {
        const target = readSchemaRef(content.$ref);
        if (!target || target.rest || !classNames.has(target.key)) unresolved.add(content.$ref, location);
      } else {
        unresolved.addFrom(content.schema, location);
      }
      return content;
    },
    schema: (schema, location) => {
      unresolved.addFrom(schema, location);
      return schema;
    },
  });
  return unresolved.list();
}

/**
 * List the schema references in classes that name no class.
 *
 * @param classes - the classes, after {@link renameClassRefs}.
 * @param classNames - the names of every class the version will have.
 * @returns the unresolved references.
 */
export function findUnresolvedClassRefs(
  classes: readonly NormalizedClass[],
  classNames: ReadonlySet<string>,
): UnresolvedSchemaRef[] {
  const unresolved = new UnresolvedRefs(classNames);
  for (const cls of classes) {
    const location = `class "${cls.name}"`;
    const addProperties = (properties: readonly NormalizedProperty[] | undefined): void => {
      for (const p of properties ?? []) {
        unresolved.addFrom(p.data, location);
        addProperties(p.children);
      }
    };
    addProperties(cls.properties);
    unresolved.addFrom(cls.schema, location);
  }
  return unresolved.list();
}

/** How many references a warning names before summing up the rest. */
const MAX_LISTED_REFS = 10;

/**
 * Word the import warning for references that name no class.
 *
 * @param refs - the unresolved references.
 * @returns the warning, or undefined when there are none.
 */
export function describeUnresolvedRefs(refs: readonly UnresolvedSchemaRef[]): string | undefined {
  if (refs.length === 0) return undefined;
  const listed = refs.slice(0, MAX_LISTED_REFS).map(({ ref, location }) => `${ref} (${location})`);
  if (refs.length > MAX_LISTED_REFS) listed.push(`and ${refs.length - MAX_LISTED_REFS} more`);
  const subject = refs.length === 1 ? '1 schema reference matches' : `${refs.length} schema references match`;
  return `${subject} no imported class and ${refs.length === 1 ? 'is' : 'are'} not linked: ${listed.join(', ')}.`;
}
