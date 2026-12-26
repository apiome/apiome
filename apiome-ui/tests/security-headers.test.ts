/**
 * Security response headers (RCU-15, #7819): `lib/security-headers.ts` and its wiring in
 * `next.config.ts`.
 *
 * @jest-environment node
 */
import fs from 'node:fs';
import path from 'node:path';
import {
  ALL_ROUTES_SOURCE,
  PERMISSIONS_POLICY,
  SECURITY_HEADERS_SOURCE,
  reportOnlyContentSecurityPolicy,
  securityHeaderRules,
  securityHeaders,
} from '@lib/security-headers';

/**
 * Turn the header list into a lookup by lower-cased name.
 *
 * @param dev Whether to build the `next dev` variant.
 * @returns Header values keyed by lower-cased name.
 */
function headerMap(dev = false): Record<string, string> {
  return Object.fromEntries(securityHeaders({ dev }).map(({ key, value }) => [key.toLowerCase(), value]));
}

/**
 * Whether Next would apply the rule's `source` to a pathname. Next compiles `/((?!x).*)` to an
 * anchored regular expression; this does the same for the one pattern used here.
 *
 * @param pathname The requested path.
 * @returns `true` when the security headers are sent on that path.
 */
function covers(pathname: string): boolean {
  return new RegExp(`^${SECURITY_HEADERS_SOURCE}$`).test(pathname);
}

describe('securityHeaders', () => {
  it('denies framing with both CSP frame-ancestors and X-Frame-Options', () => {
    const headers = headerMap();
    expect(headers['content-security-policy']).toBe("frame-ancestors 'none'");
    expect(headers['x-frame-options']).toBe('DENY');
  });

  it('sends HSTS, nosniff, a strict referrer policy and a permissions policy', () => {
    const headers = headerMap();
    expect(headers['strict-transport-security']).toMatch(/^max-age=\d{8,}; includeSubDomains$/);
    expect(headers['x-content-type-options']).toBe('nosniff');
    expect(headers['referrer-policy']).toBe('strict-origin-when-cross-origin');
    expect(headers['permissions-policy']).toBe(PERMISSIONS_POLICY);
    for (const feature of ['camera', 'microphone', 'geolocation', 'payment', 'usb']) {
      expect(PERMISSIONS_POLICY).toContain(`${feature}=()`);
    }
  });

  it('sends the full policy report-only', () => {
    expect(headerMap()['content-security-policy-report-only']).toBe(reportOnlyContentSecurityPolicy());
  });

  it('names each header once', () => {
    const keys = securityHeaders().map(({ key }) => key.toLowerCase());
    expect(new Set(keys).size).toBe(keys.length);
  });
});

describe('reportOnlyContentSecurityPolicy', () => {
  /**
   * Split a policy into its directives.
   *
   * @param policy The CSP string.
   * @returns Directive name to its source list.
   */
  function directives(policy: string): Record<string, string> {
    return Object.fromEntries(
      policy.split('; ').map((directive) => {
        const [name, ...sources] = directive.split(' ');
        return [name, sources.join(' ')];
      })
    );
  }

  it('locks down defaults, plugins, base URI, forms and framing', () => {
    const policy = directives(reportOnlyContentSecurityPolicy());
    expect(policy['default-src']).toBe("'self'");
    expect(policy['object-src']).toBe("'none'");
    expect(policy['base-uri']).toBe("'self'");
    expect(policy['form-action']).toBe("'self'");
    expect(policy['frame-ancestors']).toBe("'none'");
  });

  it('allows the Turnstile widget and the Monaco CDN', () => {
    const policy = directives(reportOnlyContentSecurityPolicy());
    expect(policy['script-src']).toContain('https://challenges.cloudflare.com');
    expect(policy['frame-src']).toContain('https://challenges.cloudflare.com');
    expect(policy['script-src']).toContain('https://cdn.jsdelivr.net');
    expect(policy['worker-src']).toContain('blob:');
  });

  it("allows 'unsafe-eval' and WebSockets only in dev", () => {
    const prod = directives(reportOnlyContentSecurityPolicy());
    const dev = directives(reportOnlyContentSecurityPolicy({ dev: true }));
    expect(prod['script-src']).not.toContain("'unsafe-eval'");
    expect(prod['connect-src']).not.toContain('ws:');
    expect(dev['script-src']).toContain("'unsafe-eval'");
    expect(dev['connect-src']).toContain('ws:');
  });
});

describe('securityHeaderRules', () => {
  it('sends the security headers, and X-Robots-Tag on every route', () => {
    expect(securityHeaderRules()).toEqual([
      { source: SECURITY_HEADERS_SOURCE, headers: securityHeaders() },
      { source: ALL_ROUTES_SOURCE, headers: [{ key: 'X-Robots-Tag', value: 'noindex, nofollow' }] },
    ]);
  });

  it.each(['/', '/login', '/ade/dashboard', '/admin/tenants', '/api/auth/session', '/design-system'])(
    'covers %s',
    (pathname) => {
      expect(covers(pathname)).toBe(true);
    }
  );

  it.each(['/test-drive/openapi', '/test-drive/graphql', '/test-drive/asyncapi', '/test-drive/vendor/swagger-ui.css'])(
    'leaves the self-framed viewer %s to its own headers',
    (pathname) => {
      expect(covers(pathname)).toBe(false);
    }
  );
});

describe('next.config.ts', () => {
  const source = fs.readFileSync(path.join(__dirname, '..', 'next.config.ts'), 'utf8');

  it('turns off X-Powered-By', () => {
    expect(source).toMatch(/poweredByHeader:\s*false/);
  });

  it('returns the security header rules from headers()', () => {
    expect(source).toMatch(/import \{ securityHeaderRules \} from "\.\/lib\/security-headers";/);
    expect(source).toMatch(/async headers\(\)\s*\{\s*return securityHeaderRules\(/);
  });
});
