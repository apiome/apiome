import { describe, expect, it } from 'vitest';
import nextConfig from '../../next.config';
import {
  connectSources,
  isSafeCspSource,
  reportOnlyContentSecurityPolicy,
  reportOnlyPolicyHeader,
  securityHeaders,
  urlOrigin,
  type SecurityHeader,
} from '../security-headers';

/** The value of one header, or `undefined`. */
function header(headers: SecurityHeader[], key: string): string | undefined {
  return headers.find((h) => h.key === key)?.value;
}

/** One directive of a policy, e.g. `connect-src 'self' …`. */
function directive(policy: string, name: string): string | undefined {
  return policy.split('; ').find((d) => d.startsWith(`${name} `));
}

describe('next.config security headers (RCB-10, #7589)', () => {
  it('does not advertise the framework', () => {
    expect(nextConfig.poweredByHeader).toBe(false);
  });

  it('sends the security headers on every route', async () => {
    expect(nextConfig.headers).toBeTypeOf('function');
    const rules = await nextConfig.headers!();
    expect(rules).toHaveLength(1);
    expect(rules[0].source).toBe('/:path*');
    const headers = rules[0].headers;
    expect(header(headers, 'Content-Security-Policy')).toBe("frame-ancestors 'none'");
    expect(header(headers, 'X-Frame-Options')).toBe('DENY');
    expect(header(headers, 'X-Content-Type-Options')).toBe('nosniff');
    expect(header(headers, 'Referrer-Policy')).toBe('strict-origin-when-cross-origin');
    expect(header(headers, 'Strict-Transport-Security')).toBe('max-age=63072000; includeSubDomains');
    // Fixed in the build, so it must not name this deployment's addresses (RCB-29, #7608).
    expect(header(headers, 'Content-Security-Policy-Report-Only')).toBeUndefined();
  });
});

describe('reportOnlyContentSecurityPolicy', () => {
  const policy = reportOnlyContentSecurityPolicy({
    connectSrc: ['https://api.example.com', 'https://mock.example.com'],
  });

  it('denies framing and defaults to this site', () => {
    expect(directive(policy, 'frame-ancestors')).toBe("frame-ancestors 'none'");
    expect(directive(policy, 'default-src')).toBe("default-src 'self'");
    expect(directive(policy, 'object-src')).toBe("object-src 'none'");
  });

  it('lets the browser connect to this site, the REST API and the mock server only', () => {
    expect(directive(policy, 'connect-src')).toBe(
      "connect-src 'self' https://api.example.com https://mock.example.com",
    );
  });

  it('loads nothing from a CDN: Monaco is bundled', () => {
    expect(policy).not.toContain('jsdelivr');
    expect(directive(policy, 'script-src')).toBe("script-src 'self' 'unsafe-inline'");
    expect(directive(policy, 'font-src')).toBe("font-src 'self' data:");
    expect(directive(policy, 'worker-src')).toBe("worker-src 'self' blob:");
  });

  it('allows badges from the REST origin even over plain HTTP', () => {
    const local = reportOnlyContentSecurityPolicy({ connectSrc: ['http://localhost:8000'] });
    expect(directive(local, 'img-src')).toBe("img-src 'self' data: blob: https: http://localhost:8000");
  });

  it('adds eval and WebSockets only under next dev', () => {
    expect(policy).not.toContain("'unsafe-eval'");
    expect(policy).not.toContain('ws:');
    const dev = reportOnlyContentSecurityPolicy({ dev: true, connectSrc: [] });
    expect(directive(dev, 'script-src')).toContain("'unsafe-eval'");
    expect(directive(dev, 'connect-src')).toBe("connect-src 'self' ws: wss:");
  });

  it('defaults connect-src to the local REST API and mock server', () => {
    expect(directive(reportOnlyContentSecurityPolicy(), 'connect-src')).toBe(
      "connect-src 'self' http://localhost:8000 http://localhost:8775",
    );
  });
});

describe('connectSources', () => {
  it('takes the origins of the REST and mock URLs', () => {
    expect(
      connectSources({
        NEXT_PUBLIC_REST_API_BASE_URL: 'https://api.example.com/v1',
        APIOME_MOCK_PUBLIC_BASE_URL: 'https://mock.example.com/',
      }),
    ).toEqual(['https://api.example.com', 'https://mock.example.com']);
  });

  it('falls back to the local defaults, but never in production (RCB-29, #7608)', () => {
    expect(connectSources({})).toEqual(['http://localhost:8000', 'http://localhost:8775']);
    expect(connectSources({ NODE_ENV: 'production' })).toEqual([]);
  });

  it('adds BROWSE_CSP_CONNECT_SRC, once each, and drops unsafe items', () => {
    expect(
      connectSources({
        NEXT_PUBLIC_REST_API_BASE_URL: 'https://api.example.com/v1',
        APIOME_MOCK_PUBLIC_BASE_URL: 'https://mock.example.com',
        BROWSE_CSP_CONNECT_SRC: "https://*.gateway.example.com, wss://events.example.com https://api.example.com 'unsafe-inline' a;b",
      }),
    ).toEqual([
      'https://api.example.com',
      'https://mock.example.com',
      'https://*.gateway.example.com',
      'wss://events.example.com',
    ]);
  });
});

describe('urlOrigin and isSafeCspSource', () => {
  it('keeps only HTTP(S) origins', () => {
    expect(urlOrigin('https://api.example.com:8443/v1?x=1')).toBe('https://api.example.com:8443');
    expect(urlOrigin('javascript:alert(1)')).toBeNull();
    expect(urlOrigin('not a url')).toBeNull();
    expect(urlOrigin('  ')).toBeNull();
    expect(urlOrigin(undefined)).toBeNull();
  });

  it('refuses keywords and directive separators', () => {
    expect(isSafeCspSource('https://*.example.com:443')).toBe(true);
    expect(isSafeCspSource('wss:')).toBe(true);
    expect(isSafeCspSource("'unsafe-eval'")).toBe(false);
    expect(isSafeCspSource('example.com;script-src')).toBe(false);
  });
});

describe('securityHeaders and reportOnlyPolicyHeader', () => {
  it('enforces frame denial', () => {
    const headers = securityHeaders();
    expect(headers.map((h) => h.key)).toEqual([
      'Content-Security-Policy',
      'X-Frame-Options',
      'Strict-Transport-Security',
      'X-Content-Type-Options',
      'Referrer-Policy',
      'Permissions-Policy',
    ]);
    expect(header(headers, 'Permissions-Policy')).toContain('camera=()');
  });

  it('reads the origins and dev mode from the environment', () => {
    const { key, value: policy } = reportOnlyPolicyHeader({
      NODE_ENV: 'development',
      NEXT_PUBLIC_REST_API_BASE_URL: 'https://api.example.com/v1',
      APIOME_MOCK_PUBLIC_BASE_URL: 'https://mock.example.com',
    });
    expect(key).toBe('Content-Security-Policy-Report-Only');
    expect(directive(policy, 'connect-src')).toBe(
      "connect-src 'self' https://api.example.com https://mock.example.com ws: wss:",
    );
  });
});
