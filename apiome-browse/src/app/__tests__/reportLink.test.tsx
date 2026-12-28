// @vitest-environment jsdom
/**
 * **Report this API** on the project and version pages (REL-20, #8110): there with a contact address, and
 * gone without one.
 */

import type { ReactNode } from 'react';
import { renderToString } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { query } = vi.hoisted(() => ({ query: vi.fn() }));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
  notFound: () => {
    throw new Error('NEXT_NOT_FOUND');
  },
}));
vi.mock('../../../lib/db/db', () => ({ default: { query }, isStatementTimeout: () => false }));
vi.mock('../components/SpecViewer', () => ({ SpecViewer: () => <div data-testid="spec-viewer" /> }));

import ProjectPage from '../tenant/[tenantSlug]/[projectSlug]/page';
import VersionPage from '../tenant/[tenantSlug]/[projectSlug]/[versionSlug]/page';

/** One row with the columns both loaders read. */
const ROW = {
  id: 'id-1',
  name: 'Payments',
  slug: 'payments',
  tenant_slug: 'acme',
  tenant_name: 'Acme',
  version_id: '2.0.0',
  version_count: 1,
  sidebar_versions: [],
};
const params = Promise.resolve({ tenantSlug: 'acme', projectSlug: 'payments', versionSlug: '2.0.0' });

const PAGES: [string, () => Promise<ReactNode>, string][] = [
  ['project', () => ProjectPage({ params }), '/tenant/acme/payments'],
  ['version', () => VersionPage({ params }), '/tenant/acme/payments/2.0.0'],
];

beforeEach(() => {
  query.mockResolvedValue({ rows: [ROW] });
  vi.stubEnv('BROWSE_PUBLIC_URL', 'https://browse.example.com');
});

afterEach(() => vi.unstubAllEnvs());

/** The report link in a page as the server sends it, or null. */
async function reportLink(page: () => Promise<ReactNode>): Promise<Element | null> {
  const html = document.createElement('div');
  html.innerHTML = renderToString(await page());
  expect(html.querySelector('h1')).not.toBeNull();
  return html.querySelector('[data-testid="report-link"]');
}

describe.each(PAGES)('the %s page', (_name, page, path) => {
  it('has a report link that names the page when the address is set', async () => {
    vi.stubEnv('APIOME_CONTACT_EMAIL', 'security@example.com');
    const link = await reportLink(page);
    expect(link?.textContent).toBe('Report this API');
    const href = link?.getAttribute('href') ?? '';
    expect(href).toMatch(/^mailto:security@example\.com\?/);
    expect(decodeURIComponent(href)).toContain(`Page: https://browse.example.com${path}\r\n`);
  });

  it.each(['', 'not an address'])('has none when the address is %j', async (address) => {
    vi.stubEnv('APIOME_CONTACT_EMAIL', address);
    expect(await reportLink(page)).toBeNull();
  });
});
