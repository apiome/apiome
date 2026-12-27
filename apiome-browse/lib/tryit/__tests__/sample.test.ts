/**
 * "Generate sample" on a large specification (RCB-23, #7602): the helper is wired to the real route, so
 * the route's size cap decides as it does for a visitor.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { POST } from '../../../src/app/api/try-it/sample/route';
import { extractOperationModel } from '../operation';
import { fetchGeneratedBodySample, SampleSynthesisError } from '../sample';
import { generateExample } from '../synthesis';

/** The route's cap on a request body, in bytes. */
const CAP = 256 * 1024;

/** A specification over the cap, whose one request body needs only two of its schemas. */
const LARGE_SPEC = {
  openapi: '3.1.0',
  paths: {
    '/pets': {
      post: {
        requestBody: {
          content: { 'application/json': { schema: { $ref: '#/components/schemas/Pet' } } },
        },
      },
    },
  },
  components: {
    schemas: {
      Pet: {
        type: 'object',
        required: ['name', 'owner'],
        properties: {
          name: { type: 'string' },
          owner: { $ref: '#/components/schemas/Owner' },
        },
      },
      Owner: { type: 'object', properties: { email: { type: 'string', format: 'email' } } },
      ...Object.fromEntries(
        Array.from({ length: 400 }, (_, index) => [
          `Unrelated${index}`,
          { type: 'object', description: 'x'.repeat(1024) },
        ])
      ),
    },
  },
};

let sentBodies: string[];

beforeEach(() => {
  sentBodies = [];
  vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
    sentBodies.push(String(init.body));
    return POST(new Request(`http://browse.test${path}`, init));
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('fetchGeneratedBodySample (RCB-23, #7602)', () => {
  it('generates a sample for a specification over the size cap', async () => {
    expect(JSON.stringify(LARGE_SPEC).length).toBeGreaterThan(CAP);
    const schema = extractOperationModel(LARGE_SPEC, 'POST', '/pets')!.bodyVariants[0].schema!;

    const { value, seed } = await fetchGeneratedBodySample({ schema, spec: LARGE_SPEC, seed: 3 });

    expect(seed).toBe(3);
    // The same sample the whole document gives: nothing the schema needs was left out.
    expect(value).toEqual(generateExample(schema, LARGE_SPEC, { seed: 3, field: 'requestBody' }));
    expect(value).toMatchObject({ owner: { email: expect.stringContaining('@') } });
  });

  it('does not upload what the schema never refers to', async () => {
    await fetchGeneratedBodySample({
      schema: LARGE_SPEC.components.schemas.Pet,
      spec: LARGE_SPEC,
      seed: 1,
    });
    expect(sentBodies[0]).not.toContain('Unrelated');
    expect(sentBodies[0].length).toBeLessThan(1024);
  });

  it('still reports a schema that is itself over the cap', async () => {
    const request = fetchGeneratedBodySample({
      schema: { type: 'string', description: 'x'.repeat(CAP) },
      spec: LARGE_SPEC,
      seed: 1,
    });
    await expect(request).rejects.toThrow(SampleSynthesisError);
    await expect(request).rejects.toMatchObject({ status: 413 });
  });
});
