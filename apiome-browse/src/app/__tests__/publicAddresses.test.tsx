// @vitest-environment jsdom
/**
 * One Browse image talks to one REST API (RCB-29, #7608): the server reads the addresses when it runs and
 * hands them to the browser as props. `NEXT_PUBLIC_*` in a client component is fixed when the image is
 * built, so nothing here sets it for the components.
 */

import { act, type ReactElement, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { query } = vi.hoisted(() => ({ query: vi.fn() }));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: () => undefined, replace: () => undefined, prefetch: () => undefined }),
  notFound: () => {
    throw new Error('NEXT_NOT_FOUND');
  },
}));
vi.mock('../../../lib/db/db', () => ({ default: { query }, isStatementTimeout: () => false }));

import { SpecViewer } from '../components/SpecViewer';
import { ThemeProvider } from '../components/ThemeProvider';
import McpEndpointPage from '../mcp/[tenantSlug]/[endpointSlug]/page';
import SignInPage from '../portal/sign-in/page';
import ComparePage from '../tenant/[tenantSlug]/[projectSlug]/compare/page';
import ProjectPage from '../tenant/[tenantSlug]/[projectSlug]/page';
import { PactBadges } from '../tenant/[tenantSlug]/[projectSlug]/PactBadges';
import VersionPage from '../tenant/[tenantSlug]/[projectSlug]/[versionSlug]/page';
import TenantPage from '../tenant/[tenantSlug]/page';
import { TenantClient } from '../tenant/[tenantSlug]/TenantClient';
import ProductPage from '../tenant/[tenantSlug]/products/[productSlug]/page';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const REST = 'https://api.example.com/v1';
const MOCK = 'https://mock.example.com';

/** One row with the columns the loaders read, so every page finds what it shows. */
const ROW = {
  id: 'id-1',
  name: 'Payments',
  slug: 'payments',
  tenant_id: 'tenant-1',
  tenant_slug: 'acme',
  tenant_name: 'Acme',
  state: 'published',
  version_id: '2.0.0',
  version_count: 1,
  sidebar_versions: [],
  mock_enabled: true,
  kind: 'project_latest',
  ref: 'id-1',
  project_id: 'id-1',
  project_slug: 'payments',
  current_version_id: 'snapshot-1',
  item_type: 'tool',
  label: '2.0.0',
};

const params = {
  tenantSlug: 'acme',
  projectSlug: 'payments',
  versionSlug: '2.0.0',
  productSlug: 'gold',
  endpointSlug: 'docs',
};

let container: HTMLDivElement;
let root: Root | undefined;
let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  query.mockReset();
  query.mockResolvedValue({ rows: [ROW] });
  fetchMock = vi.fn(async () => new Response(null, { status: 404 }));
  vi.stubGlobal('fetch', fetchMock);
  vi.stubEnv('NEXT_PUBLIC_REST_API_BASE_URL', undefined);
  vi.stubEnv('APIOME_MOCK_PUBLIC_BASE_URL', undefined);
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    value: () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }),
  });
  container = document.createElement('div');
  document.body.appendChild(container);
});

afterEach(() => {
  act(() => root?.unmount());
  root = undefined;
  container.remove();
  Reflect.deleteProperty(window, 'matchMedia');
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

/** Render in the browser and let effects and fetches settle. */
async function mount(element: ReactElement): Promise<void> {
  await act(async () => {
    root = createRoot(container);
    root.render(element);
  });
}

describe('client components use the address the server gives them', () => {
  it('the xRegistry link of an organization', () => {
    const html = renderToStaticMarkup(
      <TenantClient tenant={ROW} projects={[]} tenantSlug="acme" restApiBaseUrl={REST} />
    );
    expect(html).toContain(`href="${REST}/browse/tenants/acme/xregistry"`);
    expect(html).not.toContain('localhost');
  });

  it('the pact badges', async () => {
    await mount(<PactBadges tenantSlug="acme" projectSlug="payments" restApiBaseUrl={REST} />);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0][0])).toMatch(new RegExp(`^${REST}/`));
  });
});

describe('pages hand the addresses set when the server runs to the browser', () => {
  type Page = (props: never) => Promise<ReactNode>;
  const PAGES: [string, Page][] = [
    ['organization', TenantPage],
    ['project', ProjectPage],
    ['version', VersionPage],
    ['compare', ComparePage],
    ['API product', ProductPage],
    ['MCP server', McpEndpointPage],
    ['reader sign-in', SignInPage],
  ];

  /** Every prop of a page's tree as text; server components of the page's own file are rendered. */
  const serialised = (node: ReactNode): string =>
    JSON.stringify(node, (_key, value: unknown) => {
      const element = value as { type?: unknown; props?: object } | null;
      if (typeof element?.type === 'function' && element.type.name === 'MemberRow') {
        return (element.type as (props: object) => unknown)(element.props ?? {});
      }
      return value;
    });

  const render = async (page: Page) =>
    serialised(
      await page({ params: Promise.resolve(params), searchParams: Promise.resolve({ tenant: 'acme' }) } as never)
    );

  it.each(PAGES)('%s page', async (_name, page) => {
    vi.stubEnv('NODE_ENV', 'production');
    vi.stubEnv('NEXT_PUBLIC_REST_API_BASE_URL', REST);
    const tree = await render(page);
    expect(tree).toContain(`"${REST}"`);
    expect(tree).not.toContain('localhost');
  });

  it('the version page names the mock server, and none in production when it is not set', async () => {
    vi.stubEnv('NODE_ENV', 'production');
    vi.stubEnv('NEXT_PUBLIC_REST_API_BASE_URL', REST);
    expect(await render(VersionPage)).toContain('"mockBaseUrl":null');
    vi.stubEnv('APIOME_MOCK_PUBLIC_BASE_URL', MOCK);
    expect(await render(VersionPage)).toContain(`"mockBaseUrl":"${MOCK}/acme/payments/2.0.0"`);
  });
});

describe('a specification that cannot be reached', () => {
  // What fetch rejects with in Chrome, Firefox and Safari.
  it.each(['Failed to fetch', 'NetworkError when attempting to fetch resource.', 'Load failed'])(
    'tells the visitor what to do, not how to run the server (%s)',
    async (message) => {
      fetchMock.mockRejectedValue(new TypeError(message));
      await mount(
        <ThemeProvider>
          <SpecViewer tenantSlug="acme" projectSlug="payments" versionSlug="2.0.0" restApiBaseUrl={REST} />
        </ThemeProvider>
      );
      expect(container.textContent).toContain('Could not load specification');
      expect(container.textContent).toContain('Check your connection, then reload the page.');
      expect(container.textContent).not.toMatch(/CORS|REST API|fetch|api\.example\.com/);
    }
  );
});
