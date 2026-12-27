/**
 * The part of a document a schema depends on — RCB-23 (#7602).
 *
 * "Generate sample" needs the document only to resolve the schema's `$ref`s, so it sends this instead
 * of the whole specification.
 */

type JsonObject = Record<string, unknown>;

/** One place in the document that a `$ref` names. */
interface RefTarget {
  segments: string[];
  value: object;
}

/**
 * Find what a local `#/...` reference names, by the rules of `resolveRef` (`lib/tryit/operation.ts`):
 * a pointer passes through objects only.
 *
 * @param root - The document the pointer is relative to.
 * @param ref - The `$ref` string.
 * @returns The target, or null for an external reference or one that names no object.
 */
function findTarget(root: unknown, ref: string): RefTarget | null {
  if (!ref.startsWith('#/')) return null;
  const segments = ref
    .slice(2)
    .split('/')
    .map((segment) => segment.replace(/~1/g, '/').replace(/~0/g, '~'));
  let value: unknown = root;
  for (const segment of segments) {
    if (typeof value !== 'object' || value === null || Array.isArray(value)) return null;
    if (!Object.hasOwn(value, segment)) return null;
    value = (value as JsonObject)[segment];
  }
  return typeof value === 'object' && value !== null ? { segments, value } : null;
}

/**
 * Collect every target reachable from a schema, through the targets' own references too. Each object is
 * visited once, so recursive schemas end.
 */
function collectTargets(root: unknown, schema: unknown): RefTarget[] {
  const targets = new Map<string, RefTarget>();
  const visited = new Set<object>();
  const pending: unknown[] = [schema];
  while (pending.length > 0) {
    const node = pending.pop();
    if (typeof node !== 'object' || node === null || visited.has(node)) continue;
    visited.add(node);
    const ref = (node as JsonObject).$ref;
    if (typeof ref === 'string' && !targets.has(ref)) {
      const target = findTarget(root, ref);
      if (target) {
        targets.set(ref, target);
        pending.push(target.value);
      }
    }
    for (const child of Object.values(node)) pending.push(child);
  }
  return [...targets.values()];
}

/**
 * Cut a document down to what a schema's `$ref`s reach, directly or through one another. Every target
 * keeps its place, so the same pointers resolve in the result as in the document.
 *
 * @param root - The parsed document the references are relative to; not modified.
 * @param schema - The schema whose references are followed.
 * @returns A document with only the referenced parts; empty when nothing is referenced.
 */
export function refClosure(root: unknown, schema: unknown): JsonObject {
  // No prototype, so a schema named `__proto__` is a key like any other.
  const closure: JsonObject = Object.create(null);
  const copiedWhole = new Set<unknown>();
  // Shortest pointer first: a target inside another one is then already there.
  const targets = collectTargets(root, schema).sort((a, b) => a.segments.length - b.segments.length);
  for (const { segments, value } of targets) {
    let parent = closure;
    for (const segment of segments.slice(0, -1)) {
      parent[segment] ??= Object.create(null);
      parent = parent[segment] as JsonObject;
      if (copiedWhole.has(parent)) break;
    }
    if (copiedWhole.has(parent)) continue;
    parent[segments[segments.length - 1]] = value;
    copiedWhole.add(value);
  }
  return closure;
}
