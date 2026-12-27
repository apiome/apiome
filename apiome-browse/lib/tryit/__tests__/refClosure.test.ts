/** The part of a document a schema depends on (RCB-23, #7602). */

import { describe, expect, it } from 'vitest';

import { resolveRef } from '../operation';
import { refClosure } from '../refClosure';

/** The closure as the route receives it. */
function sent(root: unknown, schema: unknown): unknown {
  return JSON.parse(JSON.stringify(refClosure(root, schema)));
}

describe('refClosure', () => {
  it('keeps what is referenced, directly or through another schema, and nothing else', () => {
    const A = { properties: { b: { type: 'array', items: { $ref: '#/components/schemas/B' } } } };
    const B = { oneOf: [{ type: 'string' }, { $ref: '#/definitions/C' }] };
    const C = { type: 'integer' };
    const root = {
      info: { title: 'Pets' },
      components: { schemas: { A, B, Unused: { type: 'string' } }, responses: {} },
      definitions: { C },
    };
    expect(sent(root, { allOf: [{ $ref: '#/components/schemas/A' }] })).toEqual({
      components: { schemas: { A, B } },
      definitions: { C },
    });
  });

  it('is empty when nothing is referenced', () => {
    expect(sent({ components: { schemas: { A: {} } } }, { type: 'string' })).toEqual({});
  });

  it('follows chained and recursive references once', () => {
    const root = {
      defs: {
        Alias: { $ref: '#/defs/Node' },
        Node: { properties: { next: { $ref: '#/defs/Node' }, back: { $ref: '#/defs/Alias' } } },
      },
    };
    expect(sent(root, { $ref: '#/defs/Alias' })).toEqual(root);
  });

  it('keeps a target inside another target, whichever is found first', () => {
    const root = { defs: { Pet: { type: 'object', properties: { tag: { type: 'string' } } } } };
    const inner = { $ref: '#/defs/Pet/properties/tag' };
    const outer = { $ref: '#/defs/Pet' };
    expect(sent(root, { anyOf: [inner, outer] })).toEqual(root);
    expect(sent(root, { anyOf: [outer, inner] })).toEqual(root);
    expect(sent(root, inner)).toEqual({ defs: { Pet: { properties: { tag: { type: 'string' } } } } });
  });

  it('keeps escaped names where the pointer finds them', () => {
    const root = { paths: { '/pets/{id}': { 'a~b': { type: 'string' } } }, other: {} };
    const node = { $ref: '#/paths/~1pets~1{id}/a~0b' };
    expect(resolveRef(sent(root, node), node)).toEqual({ type: 'string' });
  });

  it('leaves out references that are external or name nothing', () => {
    const root = { defs: { list: [{ type: 'string' }], text: 'x' } };
    for (const $ref of ['other.yaml#/A', '#/defs/none', '#/defs/list/0', '#/defs/text', '#/toString']) {
      expect(sent(root, { $ref })).toEqual({});
    }
  });

  it('treats __proto__ as a name and does not touch the document', () => {
    const text = '{"defs":{"__proto__":{"A":{"type":"string"}},"B":{}}}';
    const root = JSON.parse(text);
    expect(JSON.stringify(refClosure(root, { $ref: '#/defs/__proto__/A' }))).toBe(
      '{"defs":{"__proto__":{"A":{"type":"string"}}}}'
    );
    expect(JSON.stringify(root)).toBe(text);
    expect(({} as Record<string, unknown>).A).toBeUndefined();
  });
});
