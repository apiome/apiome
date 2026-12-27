/** Browse's public address, from `BROWSE_PUBLIC_URL` (RCB-9, #7588). */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { configuredPublicUrl, publicOrigin, reportPublicUrlProblem, siteRoot } from '../publicUrl';

const request = new Request('http://0.0.0.0:3003/tenant/acme/llms.txt', { headers: { host: 'evil.example' } });
const production = (url?: string) => ({ NODE_ENV: 'production', BROWSE_PUBLIC_URL: url });

afterEach(() => {
  vi.unstubAllEnvs();
});

describe('configuredPublicUrl', () => {
  it('reads an http or https address', () => {
    expect(configuredPublicUrl({ BROWSE_PUBLIC_URL: ' https://apis.example.com/browse ' })?.href).toBe(
      'https://apis.example.com/browse'
    );
    expect(configuredPublicUrl({ BROWSE_PUBLIC_URL: 'http://localhost:3001' })?.origin).toBe('http://localhost:3001');
  });

  it.each([
    undefined,
    '',
    '  ',
    'apis.example.com',
    'javascript:alert(1)',
    'https://user:pw@apis.example.com',
    'https://apis.example.com/?x=1',
    'https://apis.example.com/#top',
  ])('refuses %s', (raw) => {
    expect(configuredPublicUrl({ BROWSE_PUBLIC_URL: raw })).toBeUndefined();
  });
});

describe('publicOrigin and siteRoot', () => {
  it('come from the variable, without a trailing slash', () => {
    const env = production('https://apis.example.com:8443/browse/');
    expect(publicOrigin(request, env)).toBe('https://apis.example.com:8443');
    expect(siteRoot(request, env)).toBe('https://apis.example.com:8443/browse');
    expect(siteRoot(request, production('https://apis.example.com'))).toBe('https://apis.example.com');
  });

  it.each([undefined, 'not a url'])('are not known in production when the variable is %s', (raw) => {
    expect(publicOrigin(request, production(raw))).toBeUndefined();
    expect(siteRoot(request, production(raw))).toBeUndefined();
  });

  it('fall back to the request in development', () => {
    vi.stubEnv('NEXT_PUBLIC_BASE_PATH', '/browse');
    const env = { NODE_ENV: 'development' };
    expect(siteRoot({ url: 'http://127.0.0.1:3001/x', headers: new Headers({ host: 'localhost:3001' }) }, env)).toBe(
      'http://localhost:3001/browse'
    );
    expect(publicOrigin({ url: 'http://127.0.0.1:3001/x', headers: new Headers() }, env)).toBe('http://127.0.0.1:3001');
    expect(publicOrigin({ headers: new Headers() }, env)).toBeUndefined();
  });
});

describe('reportPublicUrlProblem', () => {
  const error = vi.spyOn(console, 'error').mockImplementation(() => {});
  beforeEach(() => error.mockClear());

  it.each([undefined, 'apis.example.com'])('logs one error when the variable is %s', (raw) => {
    reportPublicUrlProblem(production(raw));
    expect(error).toHaveBeenCalledTimes(1);
    expect(error.mock.calls[0][0]).toContain('BROWSE_PUBLIC_URL is not set');
  });

  it('logs one error when its path is not the base path', () => {
    vi.stubEnv('NEXT_PUBLIC_BASE_PATH', '/browse');
    reportPublicUrlProblem(production('https://apis.example.com'));
    expect(error).toHaveBeenCalledTimes(1);
    expect(error.mock.calls[0][0]).toContain('"/browse" (NEXT_PUBLIC_BASE_PATH)');
  });

  it('says nothing when the address fits', () => {
    vi.stubEnv('NEXT_PUBLIC_BASE_PATH', '/browse');
    reportPublicUrlProblem(production('https://apis.example.com/browse/'));
    expect(error).not.toHaveBeenCalled();
  });
});
