import { describe, expect, it } from 'vitest';

import { buildBrowseSpecSchemaGraph } from '../../src/app/components/spec-schema-graph';

/** An OpenAPI document whose schemas refer to each other as `refs` says. */
function openapi(refs: Record<string, string[]>) {
  const schemas = Object.fromEntries(
    Object.entries(refs).map(([name, targets]) => [
      name,
      {
        type: 'object',
        properties: Object.fromEntries(
          targets.map((target, i) => [`p${i}`, { $ref: `#/components/schemas/${target}` }])
        ),
      },
    ])
  );
  return { openapi: '3.1.0', info: { title: 'T', version: '1' }, paths: {}, components: { schemas } };
}

describe('buildBrowseSpecSchemaGraph', () => {
  it('gives every schema its own place', () => {
    const { nodes, edges } = buildBrowseSpecSchemaGraph(
      openapi({ Order: ['Customer', 'Item', 'Address'], Customer: ['Address'], Item: [], Address: [] }),
      'openapi',
      false
    );
    expect(nodes).toHaveLength(4);
    expect(edges).toHaveLength(4);
    const places = nodes.map(({ position }) => `${position.x},${position.y}`);
    expect(new Set(places).size).toBe(4);
    expect(nodes.every(({ position }) => Number.isFinite(position.x) && Number.isFinite(position.y))).toBe(true);
  });

  it('draws schemas named like the properties every JavaScript object has', () => {
    const { nodes, edges } = buildBrowseSpecSchemaGraph(
      openapi({ constructor: ['toString'], toString: [], Pet: ['constructor'] }),
      'openapi',
      false
    );
    expect(nodes).toHaveLength(3);
    expect(edges).toHaveLength(2);
  });
});
