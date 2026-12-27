/** The addresses a running Browse gives to browsers (RCB-29, #7608). */

import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { NextRequest } from 'next/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { query } = vi.hoisted(() => ({ query: vi.fn() }));
vi.mock('../db/db', () => ({ default: { query } }));

import { register } from '../../src/instrumentation';
import { proxy } from '../../src/proxy';
import { publicConfig } from '../publicConfig';
import { serverRestBase } from '../rest/restFetch';

const BROWSE_ROOT = path.resolve(__dirname, '..', '..');
const REST = 'https://api.example.com/v1';
const MOCK = 'https://mock.example.com';

beforeEach(() => {
  query.mockResolvedValue({ rows: [] });
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe('publicConfig', () => {
  it('reads the REST and mock addresses', () => {
    expect(
      publicConfig({
        NODE_ENV: 'production',
        NEXT_PUBLIC_REST_API_BASE_URL: ` ${REST} `,
        APIOME_MOCK_PUBLIC_BASE_URL: MOCK,
      })
    ).toEqual({ restApiBaseUrl: REST, mockBaseUrl: MOCK });
  });

  it('uses the local servers in development', () => {
    expect(publicConfig({ NODE_ENV: 'development' })).toEqual({
      restApiBaseUrl: 'http://localhost:8000/v1',
      mockBaseUrl: 'http://localhost:8775',
    });
  });

  it.each([undefined, '', '  '])('refuses %j as the REST address in production', (value) => {
    const env = { NODE_ENV: 'production', NEXT_PUBLIC_REST_API_BASE_URL: value };
    expect(() => publicConfig(env)).toThrow('NEXT_PUBLIC_REST_API_BASE_URL is not set');
    expect(() => serverRestBase(env)).toThrow('NEXT_PUBLIC_REST_API_BASE_URL is not set');
  });

  it('has no mock server in production when none is set', () => {
    expect(publicConfig({ NODE_ENV: 'production', NEXT_PUBLIC_REST_API_BASE_URL: REST }).mockBaseUrl).toBe('');
  });
});

describe('a production server', () => {
  beforeEach(() => {
    vi.stubEnv('NEXT_RUNTIME', 'nodejs');
    vi.stubEnv('NODE_ENV', 'production');
    vi.stubEnv('NEXT_PUBLIC_REST_API_BASE_URL', undefined);
  });

  it('exits without the REST address, even when the internal one is set', async () => {
    // Next.js survives an error thrown from register() and answers every request 500.
    const exit = vi.spyOn(process, 'exit').mockImplementation((() => undefined) as never);
    const error = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    vi.stubEnv('APIOME_REST_INTERNAL_BASE_URL', 'http://rest:8000/v1');
    await register();
    expect(exit).toHaveBeenCalledExactlyOnceWith(1);
    expect(error.mock.calls[0][0]).toContain('not started: NEXT_PUBLIC_REST_API_BASE_URL is not set');
  });

  it('starts with it', async () => {
    const exit = vi.spyOn(process, 'exit').mockImplementation((() => undefined) as never);
    vi.stubEnv('NEXT_PUBLIC_REST_API_BASE_URL', REST);
    await register();
    expect(exit).not.toHaveBeenCalled();
  });

  it('names the addresses it runs with in the report-only policy of a page', () => {
    vi.stubEnv('NEXT_PUBLIC_REST_API_BASE_URL', REST);
    vi.stubEnv('APIOME_MOCK_PUBLIC_BASE_URL', MOCK);
    const response = proxy(new NextRequest('https://browse.example.com/tenant/acme'));
    expect(response.headers.get('x-middleware-next')).toBe('1');
    const policy = response.headers.get('Content-Security-Policy-Report-Only');
    expect(policy).toContain("connect-src 'self' https://api.example.com https://mock.example.com;");
    expect(policy).not.toContain('localhost');
  });
});

describe('the source', () => {
  /** Browse's own modules, tests left out, as paths relative to apiome-browse. */
  const sources = ['src', 'lib'].flatMap((dir) =>
    readdirSync(path.join(BROWSE_ROOT, dir), { recursive: true, encoding: 'utf8' })
      .filter((file) => /\.tsx?$/.test(file) && !file.includes('__tests__') && !/\.test\.tsx?$/.test(file))
      .map((file) => path.join(dir, file))
  );

  it('never reads an address in a way Next fixes when the image is built', () => {
    expect(sources).toContain(path.join('lib', 'publicConfig.ts'));
    const inlined = sources.filter((file) =>
      /process\.env\.NEXT_PUBLIC_(?!BASE_PATH\b)/.test(
        // Prose may name the variable; `NEXT_PUBLIC_…` in a comment is not one.
        readFileSync(path.join(BROWSE_ROOT, file), 'utf8').replace(/^\s*(\/?\*|\/\/).*$/gm, '')
      )
    );
    expect(inlined).toEqual([]);
  });
});
