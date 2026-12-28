/** Who to write to about this site: `security.txt` and the report link (REL-20, #8110). */

import { afterEach, describe, expect, it, vi } from 'vitest';
import { GET, dynamic } from '../../src/app/.well-known/security.txt/route';
import { contactEmail, reportHref, securityTxtResponse } from '../contact';

const EMAIL = 'security@example.com';
const NOT_AN_ADDRESS = [
  undefined,
  '',
  '  ',
  'example.com',
  'https://example.com/report',
  'a@b',
  'a@example.com, b@example.com',
  'a@example.com?bcc=x@example.com',
  'a@example.com\nPolicy: https://evil.example',
  'Security <a@example.com>',
];

afterEach(() => vi.unstubAllEnvs());

describe('contactEmail', () => {
  it('reads a plain address', () => {
    expect(contactEmail({ APIOME_CONTACT_EMAIL: ` ${EMAIL} ` })).toBe(EMAIL);
    expect(contactEmail({ APIOME_CONTACT_EMAIL: 'api-reports+browse@mail.example.co.uk' })).toBe(
      'api-reports+browse@mail.example.co.uk'
    );
  });

  it.each(NOT_AN_ADDRESS)('refuses %j', (raw) => {
    expect(contactEmail({ APIOME_CONTACT_EMAIL: raw })).toBeNull();
  });
});

describe('GET /.well-known/security.txt', () => {
  it('names the contact and an expiry less than a year ahead', async () => {
    const response = securityTxtResponse({ APIOME_CONTACT_EMAIL: EMAIL }, new Date('2027-01-01T00:00:00Z'));
    expect(response.status).toBe(200);
    expect(response.headers.get('content-type')).toBe('text/plain; charset=utf-8');
    expect(await response.text()).toBe(`Contact: mailto:${EMAIL}\nExpires: 2027-06-30T00:00:00.000Z\n`);
  });

  it('is answered from the running site’s setting', async () => {
    expect(dynamic).toBe('force-dynamic');
    vi.stubEnv('APIOME_CONTACT_EMAIL', EMAIL);
    expect(await GET().text()).toContain(`Contact: mailto:${EMAIL}\n`);
    vi.stubEnv('APIOME_CONTACT_EMAIL', '');
    expect(GET().status).toBe(404);
  });
});

describe('reportHref', () => {
  const path = '/tenant/acme/payments/2.0.0';

  /** The e-mail a link opens. */
  const mail = (href: string | null) => {
    const url = new URL(href ?? '');
    return { to: url.pathname, subject: url.searchParams.get('subject'), body: url.searchParams.get('body') };
  };

  it('opens an e-mail with the page’s public address filled in', () => {
    const env = { NODE_ENV: 'production', APIOME_CONTACT_EMAIL: EMAIL, BROWSE_PUBLIC_URL: 'https://example.com/browse/' };
    expect(mail(reportHref(path, env))).toEqual({
      to: EMAIL,
      subject: 'Report: acme/payments/2.0.0',
      body: 'Page: https://example.com/browse/tenant/acme/payments/2.0.0\r\n\r\nWhat is wrong with it?\r\n',
    });
  });

  it('keeps a character of the path from adding to the e-mail', () => {
    const { to, body } = mail(reportHref('/tenant/acme/a&bcc=x@example.com', { APIOME_CONTACT_EMAIL: EMAIL }));
    expect(to).toBe(EMAIL);
    expect(body).toContain('/tenant/acme/a&bcc=x@example.com\r\n');
  });

  it('names the path when the public address is not known', () => {
    vi.stubEnv('NEXT_PUBLIC_BASE_PATH', '/browse');
    expect(mail(reportHref(path, { NODE_ENV: 'production', APIOME_CONTACT_EMAIL: EMAIL })).body).toContain(
      `Page: /browse${path}\r\n`
    );
  });

  it.each(NOT_AN_ADDRESS)('has no link when the address is %j', (raw) => {
    expect(reportHref(path, { APIOME_CONTACT_EMAIL: raw })).toBeNull();
  });
});
