import { describe, expect, it } from 'vitest';
import { generateExample, parseMockSeed } from '../synthesis';

describe('parseMockSeed', () => {
  it('accepts integers and stable string hashes', () => {
    expect(parseMockSeed('42')).toBe(42);
    expect(parseMockSeed('alpha')).toBe(parseMockSeed('alpha'));
    expect(parseMockSeed(null)).toBe(0);
  });
});

describe('generateExample', () => {
  it('prefers explicit example metadata', () => {
    expect(generateExample({ type: 'string', example: 'hello' })).toBe('hello');
    expect(generateExample({ const: 42 })).toBe(42);
    expect(generateExample({ type: 'string', default: 'd' })).toBe('d');
    expect(generateExample({ type: 'string', enum: ['a', 'b'] })).toBe('a');
  });

  it('synthesizes bounded integers', () => {
    const schema = { type: 'integer', minimum: 10, maximum: 12 };
    for (let seed = 0; seed < 20; seed++) {
      const value = generateExample(schema, null, { seed });
      expect(value).toBeGreaterThanOrEqual(10);
      expect(value).toBeLessThanOrEqual(12);
    }
  });

  it('synthesizes objects with required properties', () => {
    const schema = {
      type: 'object',
      required: ['id', 'name'],
      properties: {
        id: { type: 'integer' },
        name: { type: 'string' },
        email: { type: 'string', format: 'email' },
      },
    };
    const value = generateExample(schema, null, { seed: 1 }) as Record<string, unknown>;
    expect(value).toMatchObject({
      id: expect.any(Number),
      name: expect.any(String),
      email: expect.stringContaining('@'),
    });
  });

  it('resolves component refs against the spec root', () => {
    const spec = {
      components: {
        schemas: {
          Pet: {
            type: 'object',
            required: ['name'],
            properties: { name: { type: 'string' } },
          },
        },
      },
    };
    const value = generateExample({ $ref: '#/components/schemas/Pet' }, spec, { seed: 2 }) as Record<
      string,
      unknown
    >;
    expect(value.name).toEqual(expect.any(String));
  });

  it('is deterministic for the same seed', () => {
    const schema = {
      type: 'object',
      required: ['id'],
      properties: { id: { type: 'integer' }, label: { type: 'string' } },
    };
    const first = generateExample(schema, null, { seed: 99 });
    const second = generateExample(schema, null, { seed: 99 });
    expect(first).toEqual(second);
  });

  it('changes output when the seed changes', () => {
    const schema = {
      type: 'object',
      properties: { note: { type: 'string' } },
    };
    const first = generateExample(schema, null, { seed: 1 });
    const second = generateExample(schema, null, { seed: 2 });
    expect(first).not.toEqual(second);
  });
});

describe('generateExample resource limits (#7583)', () => {
  it('clamps a huge minItems to the array cap', () => {
    const out = generateExample({ type: 'array', minItems: 100_000_000, items: { type: 'string' } }) as unknown[];
    expect(out.length).toBeLessThanOrEqual(5);
  });

  it('clamps a huge minLength', () => {
    const out = generateExample({ type: 'string', minLength: 500_000_000 }) as string;
    expect(out.length).toBeLessThanOrEqual(1024);
  });

  it('stops 12-level, 10-way required fan-out with the node budget', () => {
    const defs: Record<string, unknown> = {};
    for (let i = 0; i < 12; i++) {
      const props: Record<string, unknown> = {};
      for (let j = 0; j < 10; j++) props[`p${j}`] = i < 11 ? { $ref: `#/$defs/S${i + 1}` } : { type: 'string' };
      defs[`S${i}`] = { type: 'object', required: Object.keys(props), properties: props };
    }
    const root = { $defs: defs };
    const start = Date.now();
    generateExample({ $ref: '#/$defs/S0' }, root);
    expect(Date.now() - start).toBeLessThan(2000);
  });

  it('answers a self-referencing required schema', () => {
    const root = {
      components: { schemas: { Node: { type: 'object', required: ['parent'], properties: { parent: { $ref: '#/components/schemas/Node' } } } } },
    };
    expect(() => generateExample({ $ref: '#/components/schemas/Node' }, root)).not.toThrow();
  });

  it('survives cyclic allOf and oneOf', () => {
    const root = {
      components: {
        schemas: {
          A: { allOf: [{ $ref: '#/components/schemas/B' }] },
          B: { allOf: [{ $ref: '#/components/schemas/A' }] },
          C: { oneOf: [{ $ref: '#/components/schemas/C' }] },
        },
      },
    };
    expect(() => generateExample({ $ref: '#/components/schemas/A' }, root)).not.toThrow();
    expect(() => generateExample({ $ref: '#/components/schemas/C' }, root)).not.toThrow();
  });

  it('ignores a non-array required', () => {
    expect(() =>
      generateExample({ type: 'object', required: true, properties: { a: { type: 'string' } } })
    ).not.toThrow();
  });
});
