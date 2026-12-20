/**
 * Everything the analyzer counts by visiting the whole document, gathered in one walk
 * (RCU-56, #7860). Each counter used to walk the document on its own, about a dozen times over.
 */

/** OpenAPI documents are walked untyped, like the other OpenAPI import utilities. */
/* eslint-disable @typescript-eslint/no-explicit-any */

import { findNodesInCycles } from './reference-cycles';

/** What one walk of a document finds. */
export interface DocumentFacts {
  /** Distinct `$ref` values, in document order. */
  refs: Set<string>;
  /** How many `$ref`s there are, repeats included. */
  refCount: number;
  /** Distinct `x-` keys, in document order. */
  customExtensions: string[];
  /** Names of the schemas that reference themselves, directly or through others. */
  circularSchemas: string[];
  /** Nodes inside schemas with `nullable: true`. */
  nullableCount: number;
  /** Nodes inside schemas with an `if`. */
  conditionalCount: number;
  /** Nodes inside schemas with a non-empty `patternProperties`. */
  patternPropertiesCount: number;
  /** Nodes inside schemas with `readOnly: true` or `writeOnly: true`. */
  readWriteOnlyCount: number;
}

/**
 * The named schemas of a document.
 *
 * @param doc - an OpenAPI 3 document (`components.schemas`) or one with `definitions`.
 * @returns the schemas by name; empty when the document has none.
 */
export function documentSchemas(doc: any): Record<string, any> {
  return doc?.components?.schemas || doc?.definitions || {};
}

/**
 * Walk a document once and collect every document-wide count.
 *
 * @param doc - the document, with same-document `$ref`s already made local.
 * @returns the facts.
 */
export function collectDocumentFacts(doc: any): DocumentFacts {
  const schemas = documentSchemas(doc);
  const refs = new Set<string>();
  const customExtensions = new Set<string>();
  const schemaRefs = new Map<string, Set<string>>();
  const counts = { refCount: 0, nullableCount: 0, conditionalCount: 0, patternPropertiesCount: 0, readWriteOnlyCount: 0 };

  /**
   * @param node - the value to visit.
   * @param ownRefs - the schemas referenced by the named schema `node` is in; undefined outside one.
   */
  const visit = (node: any, ownRefs?: Set<string>): void => {
    if (!node || typeof node !== 'object') return;

    if (typeof node.$ref === 'string') {
      counts.refCount++;
      if (node.$ref) refs.add(node.$ref);
      const target = node.$ref.split('/').pop();
      if (target && Object.hasOwn(schemas, target)) ownRefs?.add(target);
    }
    if (ownRefs) {
      if (node.nullable === true) counts.nullableCount++;
      if (node.if !== undefined) counts.conditionalCount++;
      if (node.patternProperties && Object.keys(node.patternProperties).length > 0) counts.patternPropertiesCount++;
      if (node.readOnly === true || node.writeOnly === true) counts.readWriteOnlyCount++;
    }

    for (const key of Object.keys(node)) {
      if (key.startsWith('x-')) customExtensions.add(key);
      if (node === schemas) {
        const schemaOwnRefs = new Set<string>();
        schemaRefs.set(key, schemaOwnRefs);
        visit(node[key], schemaOwnRefs);
      } else {
        visit(node[key], ownRefs);
      }
    }
  };
  visit(doc);

  const graph = new Map(Array.from(schemaRefs, ([name, targets]) => [name, Array.from(targets)] as const));
  return {
    refs,
    customExtensions: Array.from(customExtensions),
    circularSchemas: findNodesInCycles(graph),
    ...counts,
  };
}
