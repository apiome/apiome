/**
 * @jest-environment node
 *
 * `/.well-known/security.txt` (REL-20, #8110).
 */
import { CONTACT_EMAIL_ENV, contactEmail, securityTxtResponse } from '../lib/security-txt';
import { GET, dynamic } from '../src/app/.well-known/security.txt/route';

const EMAIL = 'security@example.com';

describe('contactEmail', () => {
  it('reads a plain address', () => {
    expect(contactEmail({ APIOME_CONTACT_EMAIL: ` ${EMAIL} ` })).toBe(EMAIL);
  });

  it.each([
    undefined,
    '',
    '  ',
    'example.com',
    'https://example.com/report',
    'a@b',
    'a@example.com, b@example.com',
    'a@example.com\nPolicy: https://evil.example',
    'Security <a@example.com>',
  ])('refuses %j', (raw) => {
    expect(contactEmail({ APIOME_CONTACT_EMAIL: raw })).toBeNull();
  });
});

describe('GET /.well-known/security.txt', () => {
  const before = process.env[CONTACT_EMAIL_ENV];
  afterEach(() => {
    if (before === undefined) delete process.env[CONTACT_EMAIL_ENV];
    else process.env[CONTACT_EMAIL_ENV] = before;
  });

  it('names the contact and an expiry less than a year ahead', async () => {
    const response = securityTxtResponse({ APIOME_CONTACT_EMAIL: EMAIL }, new Date('2027-01-01T00:00:00Z'));
    expect(response.status).toBe(200);
    expect(response.headers.get('content-type')).toBe('text/plain; charset=utf-8');
    expect(await response.text()).toBe(`Contact: mailto:${EMAIL}\nExpires: 2027-06-30T00:00:00.000Z\n`);
  });

  it('is answered from the running app’s setting', async () => {
    expect(dynamic).toBe('force-dynamic');
    process.env[CONTACT_EMAIL_ENV] = EMAIL;
    expect(await GET().text()).toContain(`Contact: mailto:${EMAIL}\n`);
    delete process.env[CONTACT_EMAIL_ENV];
    expect(GET().status).toBe(404);
  });
});
